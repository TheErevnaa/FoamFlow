#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""'Pick from 3D view' buttons for the scaffold construction dialogs.

A scaffold dialog creates one :class:`PointPickController`, then asks it for a
button per point. All buttons share a single
:class:`~widgets.rendering.coordinate_picker.CoordinatePicker` bound through the
canonical ``ActivePickService``. Arming a button makes the next click on the
model in the 3D view fill that button's coordinate fields. The controller
disarms automatically when the dialog closes so the view's normal interaction is
restored.
"""

import math

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QPushButton
from vtkmodules.vtkFiltersSources import vtkSphereSource
from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper

from foamflow.services.results.active_pick_service import ActivePickService
from foamflow.services.results.viewport_service import ResultsViewportService
from widgets.rendering.coordinate_picker import CoordinatePicker


def insertWidgetAboveButtons(dialog, anchorButton, widget):
    """Insert ``widget`` into ``dialog``'s top layout just above the row that
    holds ``anchorButton`` (the OK/Cancel container). Falls back to the
    next-to-last position when the anchor is not found."""
    layout = dialog.layout()
    container = anchorButton.parentWidget() if anchorButton is not None else None
    index = layout.indexOf(container) if container is not None else -1
    if index < 0:
        index = max(layout.count() - 1, 0)
    layout.insertWidget(index, widget)


def _fmt(value: float) -> str:
    return f'{value:.12g}'


class PointPickController(QObject):
    """Builds and coordinates the dialog's pick buttons."""

    picked = Signal()  # emitted after fields are filled from a pick
    armedChanged = Signal(bool)

    def __init__(self, dialog):
        super().__init__(dialog)

        self._pickService = ActivePickService()
        view = self._pickService.view()

        self._picker = CoordinatePicker(view, self)
        self._picker.pointPicked.connect(self._onPicked)
        self._picker.armedChanged.connect(self._onArmedChanged)

        self._fill = None
        self._activeButton = None
        self._labels = {}
        self._markerPoints = []
        self._markerOwner = f'preview:picks:{id(self)}'

        dialog.finished.connect(self._onDialogFinished)

    @property
    def available(self) -> bool:
        return self._picker.available

    def button(self, xEdit, yEdit, zEdit, label=None) -> QPushButton:
        """A pick button that fills three separate x/y/z line edits."""
        def fill(x, y, z):
            xEdit.setText(_fmt(x))
            yEdit.setText(_fmt(y))
            zEdit.setText(_fmt(z))
        return self._makeButton(fill, label)

    def vectorButton(self, lineEdit, label=None) -> QPushButton:
        """A pick button that fills a single ``x,y,z`` line edit."""
        def fill(x, y, z):
            lineEdit.setText(f'{_fmt(x)},{_fmt(y)},{_fmt(z)}')
        return self._makeButton(fill, label)

    def _makeButton(self, fill, label) -> QPushButton:
        text = label or self.tr('Pick from 3D view')
        btn = QPushButton(text)
        btn.setObjectName(f'makeButtonBtn_{len(self._labels)}')   # one controller builds several: stamp each
        self._labels[btn] = text
        # GW.6-D: a pick is a secondary action; Create / Update stays the dialog's default button.
        btn.setAutoDefault(False)
        if self._picker.available:
            btn.setToolTip(self.tr('Click this, then click a point on the model in the 3D view.'))
        else:
            btn.setEnabled(False)
            btn.setToolTip(self.tr('Open the 3D results view to pick coordinates from the screen.'))
        btn.clicked.connect(lambda: self._toggle(btn, fill))
        return btn

    def _toggle(self, btn, fill):
        if self._picker.isArmed() and self._activeButton is btn:
            self._picker.disarm()
            return
        self._fill = fill
        self._activeButton = btn
        self._pickService.setHint(self.tr('Pick a point in the Results viewport — Esc to cancel'))
        self._picker.arm()

    def _onPicked(self, x, y, z):
        x, y, z = self._short((x, y, z))
        self._markerPoints.append((x, y, z))
        self._updateMarkers()
        if self._fill is not None:
            self._fill(x, y, z)
            self._fill = None
        self.picked.emit()

    @staticmethod
    def _short(point):
        from foamflow.view.results.workspace.drag_numbers import shortPoint
        canvas = ResultsViewportService().canvas
        try:
            return shortPoint(point, canvas.view().renderer().ComputeVisiblePropBounds())
        except Exception:       # noqa: BLE001 - no view: the point as it is
            return point

    def _onArmedChanged(self, armed):
        self.armedChanged.emit(armed)
        if self._activeButton is None:
            return
        if armed:
            self._activeButton.setText(self.tr('Click a point in 3D view...'))
        else:
            self._activeButton.setText(
                self._labels.get(self._activeButton, self.tr('Pick from 3D view')))
            self._activeButton = None
            self._pickService.clearHint()

    def _onDialogFinished(self, _result):
        self._picker.disarm()
        self._pickService.clearHint()
        ResultsViewportService().layers.remove(self._markerOwner)

    def _updateMarkers(self):
        """Show each accepted pick immediately in the canonical viewport."""
        service = ResultsViewportService()
        canvas = service.canvas
        if canvas is None:
            return
        try:
            bounds = canvas.view().renderer().ComputeVisiblePropBounds()
            diagonal = sum((bounds[i + 1] - bounds[i]) ** 2
                           for i in (0, 2, 4)) ** .5
            if not math.isfinite(diagonal) or diagonal <= 0:
                diagonal = 1.0
        except Exception:
            diagonal = 1.0
        radius = max(diagonal * .008, 1e-6)
        actors = []
        for point in self._markerPoints:
            source = vtkSphereSource()
            source.SetCenter(*point)
            source.SetRadius(radius)
            source.SetThetaResolution(16)
            source.SetPhiResolution(12)
            mapper = vtkPolyDataMapper()
            mapper.SetInputConnection(source.GetOutputPort())
            actor = vtkActor()
            actor.SetMapper(mapper)
            actor.GetProperty().SetColor(1.0, .72, .05)
            actor.GetProperty().SetOpacity(.95)
            actor.PickableOff()
            actors.append(actor)
        service.layers.replace(self._markerOwner, actors)
