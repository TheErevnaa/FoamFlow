#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Live, transaction-scoped scaffold previews in the canonical viewport."""
from __future__ import annotations

import asyncio
import copy
import logging
import math

from PySide6.QtCore import QObject
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox,
                               QLineEdit, QSpinBox)
from vtkmodules.vtkCommonCore import vtkCommand, vtkPoints
from vtkmodules.vtkCommonDataModel import (vtkCellArray, vtkImageData, vtkPlane,
                                           vtkPolyData)
from vtkmodules.vtkFiltersCore import vtkCutter
from vtkmodules.vtkFiltersSources import (vtkDiskSource, vtkLineSource,
                                          vtkOutlineSource, vtkSphereSource)
from vtkmodules.vtkInteractionWidgets import (
    vtkLineRepresentation, vtkLineWidget2, vtkPointWidget,
    vtkSphereRepresentation, vtkSphereWidget2)
from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper

from foamflow.services.results.viewport_service import ResultsViewportService
from foamflow.view.results.workspace.plane_manipulator import PlaneManipulator

logger = logging.getLogger(__name__)


def _number(edit, default=0.0):
    try:
        return float(edit.text())
    except (AttributeError, TypeError, ValueError):
        return float(default)


def _triple(ui, prefix, default=(0.0, 0.0, 0.0)):
    return tuple(_number(getattr(ui, prefix + axis, None), default[index])
                 for index, axis in enumerate(('X', 'Y', 'Z')))


def _format(value):
    return f'{float(value):.12g}'  # W1-E C-09: same precision as the dialogs


def boundedPlanePolygon(origin, normal, box) -> vtkPolyData:
    """The plane (origin, normal) clipped to the axis-aligned ``box``
    (xmin, xmax, ymin, ymax, zmin, zmax): what PlaneScaffold.getDataSet keeps
    of a bounded cut.  Cutting the box as one voxel yields that polygon."""
    voxel = vtkImageData()
    voxel.SetDimensions(2, 2, 2)
    voxel.SetOrigin(box[0], box[2], box[4])
    voxel.SetSpacing(box[1] - box[0], box[3] - box[2], box[5] - box[4])
    plane = vtkPlane()
    plane.SetOrigin(*origin)
    plane.SetNormal(*normal)
    cutter = vtkCutter()
    cutter.SetInputData(voxel)
    cutter.SetCutFunction(plane)
    cutter.Update()
    return cutter.GetOutput()


def boundaryDatasets(boundaries, keys) -> list:
    """Datasets of the selected patches. W1-E C-12: match on (region, name),
    not name alone -- multi-region cases repeat patch names across regions.
    A single-region mesh may key its region differently from CoreDB (e.g. ''
    vs 'region0'), so there, and only there, the name alone decides."""
    regions = {region for region, _name in boundaries}
    if len(regions) <= 1:
        names = {name for _region, name in keys}
        return [d for (_region, name), d in boundaries.items() if name in names]
    return [d for key, d in boundaries.items() if key in keys]


class SurfacePreviewController(QObject):
    """Owns preview props/widgets and removes every observer on dialog close.

    The model is not mutated while editing. Numeric fields are the draft source
    of truth; interactive handles write back into those fields. Accepting the
    existing dialog commits the draft, while Cancel only tears this controller
    down.
    """

    def __init__(self, dialog, scaffold):
        super().__init__(dialog)
        self._dialog = dialog
        self._scaffold = scaffold
        self._service = ResultsViewportService()
        self._canvas = self._service.canvas
        self._view = self._canvas.view() if self._canvas is not None else None
        self._owner = f'preview:surface:{getattr(scaffold, "uuid", id(self))}'
        self._widget = None
        self._auxWidgets = []
        self._observerTags = []
        self._busy = False
        self._closed = False
        self._generation = 0
        self._task = None
        if self._view is None:
            return
        for edit in dialog.findChildren(QLineEdit):
            edit.textChanged.connect(self.update)
        for combo in dialog.findChildren(QComboBox):
            combo.currentIndexChanged.connect(self.update)
        for spin in (*dialog.findChildren(QSpinBox),
                     *dialog.findChildren(QDoubleSpinBox)):
            spin.valueChanged.connect(self.update)
        for check in dialog.findChildren(QCheckBox):
            check.toggled.connect(self.update)
        # Boundary selection is represented by a list rather than a field.
        boundaries = getattr(getattr(dialog, '_ui', None), 'boundaries', None)
        if boundaries is not None:
            model = boundaries.model()
            model.rowsInserted.connect(self.update)
            model.rowsRemoved.connect(self.update)
            model.modelReset.connect(self.update)
        dialog.finished.connect(self.close)
        self.update()

    @property
    def active(self):
        return self._view is not None and not self._closed

    def _bounds(self):
        try:
            values = tuple(float(v) for v in self._view.renderer().ComputeVisiblePropBounds())
            if (len(values) == 6 and all(math.isfinite(v) for v in values)
                    and values[1] >= values[0]):
                return values
        except Exception:
            logger.debug('Could not compute preview bounds', exc_info=True)
        return (-1.0, 1.0, -1.0, 1.0, -1.0, 1.0)

    def _replaceWidget(self, widget, representation, callback):
        self._clearWidget()
        self._widget = widget
        self._enableWidget(widget, representation, callback)

    def _addWidget(self, widget, representation, callback):
        self._auxWidgets.append(widget)
        self._enableWidget(widget, representation, callback)

    def _enableWidget(self, widget, representation, callback):
        widget.SetInteractor(self._view.interactor())
        if representation is not None:
            widget.SetRepresentation(representation)
        for event in (vtkCommand.InteractionEvent, vtkCommand.EndInteractionEvent):
            self._observerTags.append(
                (widget, widget.AddObserver(event, callback)))
        widget.SetEnabled(1)

    def _clearWidget(self):
        widgets = ([self._widget] if self._widget is not None else []) \
            + list(self._auxWidgets)
        if not widgets:
            return
        for widget, tag in self._observerTags:
            try:
                widget.RemoveObserver(tag)
            except Exception:
                logger.debug('Preview observer already removed', exc_info=True)
        self._observerTags.clear()
        for widget in widgets:
            try:
                if isinstance(widget, PlaneManipulator):
                    widget.close()      # its observers and props go with it
                    widget.deleteLater()
                else:
                    widget.SetEnabled(0)
            except Exception:
                logger.debug('Preview widget already disposed', exc_info=True)
        self._widget = None
        self._auxWidgets.clear()

    def _planeManipulator(self, callback, *, sheet):
        """The shared plane manipulator (GH S18), made once per plane/disk preview."""
        if not isinstance(self._widget, PlaneManipulator):
            self._clearWidget()
            interactor = self._view.interactor() if self._view is not None else None
            manipulator = PlaneManipulator(interactor)
            manipulator.setBounds(self._bounds())
            manipulator.planeMoved.connect(callback)
            manipulator.interactionFinished.connect(callback)
            self._widget = manipulator
            manipulator.show()
        self._widget.setSheetVisible(sheet)
        return self._widget

    @staticmethod
    def _actor(data, *, opacity=.45, color=(0.85, 0.15, 0.85)):
        mapper = vtkPolyDataMapper()
        if hasattr(data, 'GetOutputPort'):
            mapper.SetInputConnection(data.GetOutputPort())
        else:
            mapper.SetInputData(data)
        actor = vtkActor()
        actor.SetMapper(mapper)
        actor.GetProperty().SetColor(*color)
        actor.GetProperty().SetOpacity(opacity)
        actor.GetProperty().SetLineWidth(3)
        return actor

    def update(self, *_):
        if self._busy or not self.active:
            return
        name = type(self._scaffold).__name__
        try:
            if name == 'PlaneScaffold':
                self._plane()
            elif name == 'PointScaffold':
                self._point()
            elif name in ('LineScaffold', 'RakeScaffold'):
                self._line()
            elif name == 'SphereScaffold':
                self._sphere()
            elif name == 'DiskScaffold':
                self._disk()
            elif name == 'Parallelogram':
                self._parallelogram()
            elif name == 'BoundaryScaffold':
                self._boundary()
            elif name in ('IsoSurface', 'IsoClipScaffold'):
                self._scheduleDataPreview(name)
        except Exception:
            logger.debug('Surface preview update skipped', exc_info=True)

    def _plane(self):
        ui = self._dialog._ui
        origin = _triple(ui, 'origin')
        normal = _triple(ui, 'normal', (1, 0, 0))
        if sum(v * v for v in normal) < 1e-24:
            return
        box = self._planeBox()
        # GH S18: the shared manipulator; its sheet spans the visible model.
        manipulator = self._planeManipulator(self._planeMoved, sheet=box is None)
        manipulator.setPlane(origin, normal)
        self._planeLayer(origin, normal, box)
        self._service.requestRender('plane-preview')

    def _planeLayer(self, origin, normal, box):
        if box is None:
            self._service.layers.remove(self._owner)
        else:
            # W1-E C-11: a bounded plane is clipped to its box in the result,
            # so preview exactly that polygon (plus the box outline) instead
            # of the unbounded plane.
            outline = vtkOutlineSource()
            outline.SetBounds(*box)
            outline.Update()
            self._service.layers.replace(
                self._owner,
                [self._actor(boundedPlanePolygon(origin, normal, box), opacity=.35, color=(.9, .2, .9)),
                 self._actor(outline.GetOutput(), opacity=.8, color=(.9, .2, .9))])

    def _planeBox(self):
        """(xmin, xmax, ymin, ymax, zmin, zmax) when the dialog's plane is
        bounded and its box parses with min < max on every axis, else None."""
        bounded = getattr(self._dialog, '_bounded', None)
        if bounded is None or not bounded.isChecked():
            return None
        try:
            lo = [float(v) for v in self._dialog._boundsMin.text().split(',')]
            hi = [float(v) for v in self._dialog._boundsMax.text().split(',')]
        except (AttributeError, ValueError):
            return None
        if len(lo) != 3 or len(hi) != 3 or not all(
                math.isfinite(a) and math.isfinite(b) and a < b for a, b in zip(lo, hi)):
            return None
        return (lo[0], hi[0], lo[1], hi[1], lo[2], hi[2])

    def _planeMoved(self, *_):
        origin, normal = self._widget.plane()
        ui = self._dialog._ui
        self._writeTriples(((ui.originX, ui.originY, ui.originZ, origin),
                            (ui.normalX, ui.normalY, ui.normalZ, normal)))
        # the bounded-plane polygon follows the handle (a voxel cut, cheap)
        self._planeLayer(origin, normal, self._planeBox())

    def _point(self):
        edits = (self._dialog._x, self._dialog._y, self._dialog._z)
        point = tuple(_number(edit) for edit in edits)
        if not isinstance(self._widget, vtkPointWidget):
            widget = vtkPointWidget()
            widget.PlaceWidget(self._bounds())
            widget.GetProperty().SetColor(.9, .2, .9)
            widget.GetSelectedProperty().SetColor(1, .8, .1)
            self._replaceWidget(widget, None, self._pointMoved)
        self._widget.SetPosition(*point)
        self._service.layers.remove(self._owner)
        self._service.requestRender('point-preview')

    def _pointMoved(self, *_):
        self._writeTriples(((self._dialog._x, self._dialog._y,
                             self._dialog._z, self._widget.GetPosition()),))

    def _line(self):
        ui = self._dialog._ui
        p1, p2 = _triple(ui, 'point1'), _triple(ui, 'point2')
        if not isinstance(self._widget, vtkLineWidget2):
            rep = vtkLineRepresentation()
            rep.PlaceWidget(self._bounds())
            self._replaceWidget(vtkLineWidget2(), rep, self._lineMoved)
        rep = self._widget.GetRepresentation()
        rep.SetPoint1WorldPosition(p1)
        rep.SetPoint2WorldPosition(p2)
        source = vtkLineSource()
        source.SetPoint1(*p1)
        source.SetPoint2(*p2)
        self._service.layers.replace(self._owner, [self._actor(source)])

    def _lineMoved(self, *_):
        rep = self._widget.GetRepresentation()
        p1 = rep.GetPoint1WorldPosition()
        p2 = rep.GetPoint2WorldPosition()
        ui = self._dialog._ui
        self._writeTriples(((ui.point1X, ui.point1Y, ui.point1Z, p1),
                            (ui.point2X, ui.point2Y, ui.point2Z, p2)))

    def _sphere(self):
        ui = self._dialog._ui
        center = _triple(ui, 'center')
        radius = max(1e-12, _number(ui.radius, 1.0))
        if not isinstance(self._widget, vtkSphereWidget2):
            rep = vtkSphereRepresentation()
            rep.PlaceWidget(self._bounds())
            self._replaceWidget(vtkSphereWidget2(), rep, self._sphereMoved)
        rep = self._widget.GetRepresentation()
        rep.SetCenter(*center)
        rep.SetRadius(radius)
        source = vtkSphereSource()
        source.SetCenter(*center)
        source.SetRadius(radius)
        source.SetThetaResolution(36)
        source.SetPhiResolution(24)
        self._service.layers.replace(self._owner, [self._actor(source, opacity=.25)])

    def _sphereMoved(self, *_):
        rep = self._widget.GetRepresentation()
        ui = self._dialog._ui
        self._writeTriples(((ui.centerX, ui.centerY, ui.centerZ, rep.GetCenter()),))
        self._busy = True
        ui.radius.setText(_format(rep.GetRadius()))
        self._busy = False

    def _disk(self):
        ui = self._dialog._ui
        center = _triple(ui, 'center')
        normal = _triple(ui, 'normal', (0, 0, 1))
        outer = max(1e-12, _number(ui.outerRadius, 1.0))
        inner = max(0.0, min(outer, _number(ui.innerRadius, 0.0)))
        # GH S18: the shared manipulator without its sheet; the disk is drawn below.
        self._planeManipulator(self._diskMoved, sheet=False).setPlane(center, normal)
        self._diskLayer(center, normal, inner, outer)

    def _diskLayer(self, center, normal, inner, outer):
        source = vtkDiskSource()
        source.SetInnerRadius(inner)
        source.SetOuterRadius(outer)
        source.SetCircumferentialResolution(72)
        source.Update()
        from vtkmodules.vtkCommonTransforms import vtkTransform
        from vtkmodules.vtkFiltersGeneral import vtkTransformPolyDataFilter
        transform = vtkTransform()
        transform.PostMultiply()
        z = (0., 0., 1.)
        length = math.sqrt(sum(v * v for v in normal))
        n = tuple(v / length for v in normal) if length else z
        axis = (-n[1], n[0], 0.)
        axisLength = math.hypot(axis[0], axis[1])
        angle = math.degrees(math.acos(max(-1., min(1., n[2]))))
        if axisLength > 1e-12:
            transform.RotateWXYZ(angle, *axis)
        elif n[2] < 0:
            transform.RotateX(180)
        transform.Translate(*center)
        transformed = vtkTransformPolyDataFilter()
        transformed.SetTransform(transform)
        transformed.SetInputConnection(source.GetOutputPort())
        self._service.layers.replace(self._owner, [self._actor(transformed)])

    def _diskMoved(self, *_):
        center, normal = self._widget.plane()
        ui = self._dialog._ui
        self._writeTriples(((ui.centerX, ui.centerY, ui.centerZ, center),
                            (ui.normalX, ui.normalY, ui.normalZ, normal)))
        # the disk follows the handle (a 72-segment source, cheap)
        outer = max(1e-12, _number(ui.outerRadius, 1.0))
        inner = max(0.0, min(outer, _number(ui.innerRadius, 0.0)))
        self._diskLayer(center, normal, inner, outer)

    def _parallelogram(self):
        ui = self._dialog._ui
        origin, p1, p2 = (_triple(ui, 'origin'), _triple(ui, 'point1'),
                          _triple(ui, 'point2'))
        if not isinstance(self._widget, vtkLineWidget2):
            first = vtkLineRepresentation()
            first.PlaceWidget(self._bounds())
            self._replaceWidget(
                vtkLineWidget2(), first, self._parallelogramMoved)
            second = vtkLineRepresentation()
            second.PlaceWidget(self._bounds())
            self._addWidget(
                vtkLineWidget2(), second, self._parallelogramMoved)
        first = self._widget.GetRepresentation()
        second = self._auxWidgets[0].GetRepresentation()
        first.SetPoint1WorldPosition(origin)
        first.SetPoint2WorldPosition(p1)
        second.SetPoint1WorldPosition(origin)
        second.SetPoint2WorldPosition(p2)
        p3 = tuple(p1[i] + p2[i] - origin[i] for i in range(3))
        points = vtkPoints()
        for point in (origin, p1, p3, p2):
            points.InsertNextPoint(*point)
        cells = vtkCellArray()
        cells.InsertNextCell(4)
        for index in range(4):
            cells.InsertCellPoint(index)
        data = vtkPolyData()
        data.SetPoints(points)
        data.SetPolys(cells)
        self._service.layers.replace(self._owner, [self._actor(data)])

    def _parallelogramMoved(self, *_):
        first = self._widget.GetRepresentation()
        second = self._auxWidgets[0].GetRepresentation()
        origin = first.GetPoint1WorldPosition()
        p1 = first.GetPoint2WorldPosition()
        p2 = second.GetPoint2WorldPosition()
        # Keep both edge handles attached to the same origin.
        second.SetPoint1WorldPosition(origin)
        ui = self._dialog._ui
        self._writeTriples(((ui.originX, ui.originY, ui.originZ, origin),
                            (ui.point1X, ui.point1Y, ui.point1Z, p1),
                            (ui.point2X, ui.point2Y, ui.point2Z, p2)))

    def _writeTriples(self, values):
        self._busy = True
        try:
            for x, y, z, vector in values:
                x.setText(_format(vector[0]))
                y.setText(_format(vector[1]))
                z.setText(_format(vector[2]))
        finally:
            self._busy = False
        self._service.requestRender('surface-handle')

    def _boundary(self):
        self._clearWidget()
        from foamflow.coredb.boundary_db import BoundaryDB
        from foamflow.services.mesh_dataset_provider import MeshDatasetProvider
        keys = set()
        for boundary_id in getattr(self._dialog, '_boundaries', ()):
            try:
                keys.add((BoundaryDB.getBoundaryRegion(boundary_id) or '',
                          BoundaryDB.getBoundaryName(boundary_id)))
            except Exception:
                continue
        datasets = boundaryDatasets(MeshDatasetProvider().snapshot().boundaries, keys)
        self._service.layers.replace(
            self._owner,
            [self._actor(dataset, opacity=.55, color=(.95, .45, .12))
             for dataset in datasets])

    def _scheduleDataPreview(self, kind):
        canvas = self._service.canvas
        graphic = getattr(canvas, '_graphic', None) if canvas is not None else None
        poly_mesh = getattr(graphic, 'polyMesh', None)
        if poly_mesh is None:
            self._service.layers.remove(self._owner)
            return
        draft = copy.copy(self._scaffold)
        if kind == 'IsoSurface':
            ui = self._dialog._ui
            draft.field = ui.field.currentData()
            draft.fieldComponent = ui.fieldComponent.currentData()
            draft.isoValues = ui.isoValues.text().strip()
            draft.surfacePerValue = ui.surfacesPerValue.value()
            draft.spacing = ui.spacing.text().strip()
            if not draft.isoValues:
                return
        else:
            draft.field = self._dialog._field.currentData()
            draft.fieldComponent = self._dialog._fieldComponent.currentData()
            draft.minValue = self._dialog._minValue.text()
            draft.maxValue = self._dialog._maxValue.text()
            try:
                if float(draft.maxValue) <= float(draft.minValue):
                    return
            except ValueError:
                return
        self._generation += 1
        generation = self._generation
        if self._task is not None and not self._task.done():
            self._task.cancel()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        async def build():
            try:
                dataset = await draft.getDataSet(poly_mesh)
            except asyncio.CancelledError:
                return
            except Exception:
                logger.debug('Data-derived surface preview failed',
                             exc_info=True)
                return
            if self._closed or generation != self._generation:
                return
            self._service.layers.replace(
                self._owner,
                [self._actor(dataset, opacity=.42, color=(.15, .75, .95))])

        self._task = loop.create_task(build())

    def close(self, *_):
        if self._closed:
            return
        self._closed = True
        self._generation += 1
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = None
        self._clearWidget()
        self._service.layers.remove(self._owner)
        self._view = None
