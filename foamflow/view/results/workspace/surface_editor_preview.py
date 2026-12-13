#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Live preview and drag handles for the inline surface editor (WP-B; mockup
``surfEditor`` "While editing": Live preview "Update the model as I type",
Widget "Show drag handles on the model").

Live preview builds the REAL surface: the editor's draft scaffold runs its own
``getDataSet`` (vtkCutter / iso / clip / probe ... exactly what a graphic draws)
on the canvas graphic's mesh, and the result is shown as a preview layer in the
Results viewport.  Nothing is stored.  The widget is a VTK 3D widget on the same
interactor (implicit plane for planes and disks, line for lines and rakes,
sphere for spheres, point for points); moving it writes the new coordinates
back into the editor's fields, which re-runs the preview.

GH S18: planes and disks use the shared ``plane_manipulator.PlaneManipulator``
(model-sized sheet, constant-size handles).  While any handle is dragged only
the handle and the fields move; the surface itself is built ONCE when the
handle is let go (the draft's ``getDataSet`` runs in the VTK worker), and a
newer request supersedes an older one (latest wins, stale results dropped).
"""
from __future__ import annotations

import asyncio
import logging
import math

from PySide6.QtCore import QObject, QTimer

logger = logging.getLogger(__name__)

_COLOR = (0.15, 0.75, 0.95)


class SurfaceEditorPreview(QObject):
    """One per editor.  ``service`` defaults to ResultsViewportService; ``meshOf``
    returns the multiblock the draft is evaluated on (default: the canvas graphic's
    ``polyMesh``)."""

    def __init__(self, editor, service=None, meshOf=None, delayMs: int = 150):
        super().__init__(editor)
        self._editor = editor
        self._serviceArg = service
        self._meshOf = meshOf
        self._owner = f'preview:surfaceEditor:{id(editor)}'
        self._live = True
        self._widgetOn = True
        self._task = None
        self._generation = 0
        self._busy = False
        self._widget = None
        self._widgetKind = None
        self._observers = []
        self._dragging = False
        self.buildCount = 0           # surface builds started (tests: none mid-drag)
        self.lastDataSet = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(delayMs)
        self._timer.timeout.connect(self.refreshNow)

    # ----------------------------------------------------------- services
    def _service(self):
        if self._serviceArg is not None:
            return self._serviceArg
        from foamflow.services.results.viewport_service import ResultsViewportService
        return ResultsViewportService()

    def _view(self):
        canvas = getattr(self._service(), 'canvas', None)
        try:
            return canvas.view() if canvas is not None else None
        except Exception:
            return None

    def _mesh(self):
        if self._meshOf is not None:
            return self._meshOf()
        canvas = getattr(self._service(), 'canvas', None)
        graphic = getattr(canvas, '_graphic', None) if canvas is not None else None
        return getattr(graphic, 'polyMesh', None)

    # --------------------------------------------------------------- state
    def setLive(self, on: bool):
        self._live = bool(on)
        if self._live:
            self.schedule()
        else:
            self._generation += 1
            self._removeLayer()

    def setWidgetShown(self, on: bool):
        self._widgetOn = bool(on)
        if self._widgetOn:
            self.syncWidget()
        else:
            self._clearWidget()

    def isLive(self) -> bool:
        return self._live

    def isWidgetShown(self) -> bool:
        return self._widgetOn

    def schedule(self, *_):
        if self._busy:
            return
        if self._widgetOn:
            self.syncWidget()
        if self._live and not self._dragging:
            self._timer.start()

    def isDragging(self) -> bool:
        return self._dragging

    # ------------------------------------------------------------- preview
    def refreshNow(self):
        """Build the draft's data set now (async on the running loop)."""
        if not self._live:
            return None
        try:
            draft = self._editor.previewDraft()
        except Exception:
            draft = None
        mesh = self._mesh()
        if draft is None or mesh is None:
            self._removeLayer()
            return None
        self.buildCount += 1
        self._generation += 1
        generation = self._generation
        if self._task is not None and not self._task.done():
            self._task.cancel()

        async def build():
            try:
                data = await draft.getDataSet(mesh)
            except asyncio.CancelledError:
                return None
            except Exception:
                logger.debug('surface editor preview: getDataSet failed', exc_info=True)
                return None
            if generation != self._generation or not self._live:
                return None
            self.lastDataSet = data
            self._showLayer(data)
            return data

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(build())
        self._task = loop.create_task(build())
        return self._task

    def _showLayer(self, data):
        from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper
        from vtkmodules.vtkFiltersGeometry import vtkDataSetSurfaceFilter
        layers = getattr(self._service(), 'layers', None)
        if layers is None:
            return
        poly = data
        if not data.IsA('vtkPolyData'):
            f = vtkDataSetSurfaceFilter()
            f.SetInputData(data)
            f.Update()
            poly = f.GetOutput()
        mapper = vtkPolyDataMapper()
        mapper.SetInputData(poly)
        mapper.ScalarVisibilityOff()
        actor = vtkActor()
        actor.SetMapper(mapper)
        prop = actor.GetProperty()
        prop.SetColor(*_COLOR)
        prop.SetOpacity(0.45)
        prop.SetLineWidth(3)
        prop.SetPointSize(8)
        layers.replace(self._owner, [actor])

    def _removeLayer(self):
        layers = getattr(self._service(), 'layers', None)
        if layers is not None:
            try:
                layers.remove(self._owner)
            except Exception:
                logger.debug('surface editor preview: layer already gone', exc_info=True)

    # -------------------------------------------------------------- widget
    def syncWidget(self):
        """Create / move the drag handle for the editor's current geometry."""
        view = self._view()
        if view is None or not self._widgetOn:
            return
        try:
            geometry = self._editor.widgetGeometry()
        except Exception:
            geometry = None
        if geometry is None:
            self._clearWidget()
            return
        kind = geometry[0]
        if kind != self._widgetKind:
            self._clearWidget()
            self._makeWidget(kind, view)
        if self._widget is None:
            return
        if self._widgetKind in ('plane', 'disk'):
            # the sheet follows what is visible now (data or visibility changed)
            self._widget.setBounds(self._bounds(view))
        self._busy = True
        try:
            self._placeWidget(geometry)
        finally:
            self._busy = False
        try:
            self._service().requestRender('surface-editor-widget')
        except Exception:
            logger.debug('syncWidget: ignored', exc_info=True)

    def _bounds(self, view):
        try:
            b = tuple(float(v) for v in view.renderer().ComputeVisiblePropBounds())
            if len(b) == 6 and all(math.isfinite(v) for v in b) and b[1] >= b[0]:
                return b
        except Exception:
            logger.debug('_bounds: ignored', exc_info=True)
        return (-1.0, 1.0, -1.0, 1.0, -1.0, 1.0)

    def _makeWidget(self, kind, view):
        from vtkmodules.vtkCommonCore import vtkCommand
        from vtkmodules.vtkInteractionWidgets import (
            vtkLineRepresentation, vtkLineWidget2, vtkPointWidget, vtkSphereRepresentation,
            vtkSphereWidget2)
        bounds = self._bounds(view)
        if kind in ('plane', 'disk'):
            from .plane_manipulator import PlaneManipulator
            manipulator = PlaneManipulator(view.interactor())
            manipulator.setBounds(bounds)
            manipulator.setSheetVisible(kind == 'plane')
            manipulator.interactionStarted.connect(self._dragStarted)
            manipulator.planeMoved.connect(self._moved)
            manipulator.interactionFinished.connect(self._dragFinished)
            manipulator.show()
            self._widget, self._widgetKind = manipulator, kind
            return
        if kind == 'line':
            rep = vtkLineRepresentation()
            rep.PlaceWidget(bounds)
            widget = vtkLineWidget2()
        elif kind == 'sphere':
            rep = vtkSphereRepresentation()
            rep.PlaceWidget(bounds)
            widget = vtkSphereWidget2()
        elif kind == 'point':
            rep = None
            widget = vtkPointWidget()
            widget.PlaceWidget(bounds)
        else:
            return
        widget.SetInteractor(view.interactor())
        if rep is not None:
            widget.SetRepresentation(rep)
        self._observers.append(
            widget.AddObserver(vtkCommand.StartInteractionEvent, self._dragStarted))
        self._observers.append(
            widget.AddObserver(vtkCommand.InteractionEvent, self._moved))
        self._observers.append(
            widget.AddObserver(vtkCommand.EndInteractionEvent, self._dragFinished))
        widget.SetEnabled(1)
        self._widget, self._widgetKind = widget, kind

    def _placeWidget(self, geometry):
        kind, values = geometry[0], geometry[1:]
        w = self._widget
        if kind in ('plane', 'disk'):
            w.setPlane(values[0], values[1])
        elif kind == 'line':
            rep = w.GetRepresentation()
            rep.SetPoint1WorldPosition(list(values[0]))
            rep.SetPoint2WorldPosition(list(values[1]))
        elif kind == 'sphere':
            rep = w.GetRepresentation()
            rep.SetCenter(*values[0])
            rep.SetRadius(max(1e-12, float(values[1])))
        elif kind == 'point':
            w.SetPosition(*values[0])

    def _moved(self, *_):
        if self._busy or self._widget is None:
            return
        kind, w = self._widgetKind, self._widget
        if kind in ('plane', 'disk'):
            payload = w.plane()
        elif kind == 'line':
            rep = w.GetRepresentation()
            payload = (tuple(rep.GetPoint1WorldPosition()), tuple(rep.GetPoint2WorldPosition()))
        elif kind == 'sphere':
            rep = w.GetRepresentation()
            payload = (tuple(rep.GetCenter()), float(rep.GetRadius()))
        else:
            payload = (tuple(w.GetPosition()),)
        self._busy = True
        try:
            self._editor.applyWidget(kind, payload)
        finally:
            self._busy = False
        if self._live and not self._dragging:
            self._timer.start()

    def _dragStarted(self, *_):
        """A handle is grabbed: no surface build until it is let go."""
        self._dragging = True
        self._timer.stop()

    def _dragFinished(self, *_):
        """The handle is let go: write the last position, then build ONCE."""
        self._moved()
        self._dragging = False
        if self._live:
            self._timer.stop()
            self.refreshNow()

    def _clearWidget(self):
        self._dragging = False
        if self._widget is None:
            self._widgetKind = None
            return
        if self._widgetKind in ('plane', 'disk'):
            manipulator = self._widget
            for signal in (manipulator.interactionStarted, manipulator.planeMoved,
                           manipulator.interactionFinished):
                try:
                    signal.disconnect()
                except (RuntimeError, TypeError):
                    pass
            manipulator.close()
            manipulator.deleteLater()
            self._widget, self._widgetKind = None, None
            return
        for tag in self._observers:
            try:
                self._widget.RemoveObserver(tag)
            except Exception:
                logger.debug('_clearWidget: ignored', exc_info=True)
        self._observers.clear()
        try:
            self._widget.SetEnabled(0)
        except Exception:
            logger.debug('_clearWidget: ignored', exc_info=True)
        self._widget, self._widgetKind = None, None

    def close(self):
        self._timer.stop()
        self._generation += 1
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = None
        self._clearWidget()
        self._removeLayer()
