#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Click-to-pick a 3D world coordinate from the shared render view.

Reuses the existing ``MouseHandler`` / ``vtkPropPicker`` pattern already used by
``RotationCenterWidget`` and ``RulerWidget``: arming installs a temporary mouse
handler on the rendering widget; the next left-click that lands on a rendered
actor reports the picked world position and auto-disarms. Dragging (rotate) is
left untouched because a pick only fires when press and release share a pixel.
"""

from PySide6.QtCore import QObject, Signal
from vtkmodules.vtkRenderingCore import vtkPropPicker

from widgets.rendering.rendering_widget import MouseHandler


class _ClickPickHandler(MouseHandler):
    picked = Signal(tuple)

    def __init__(self, view):
        super().__init__(view.interactor().GetInteractorStyle())
        self._renderer = view.renderer()

    def _leftButtonClicked(self, x, y):
        picker = vtkPropPicker()
        if picker.PickProp(x, y, self._renderer, self._renderer.GetActors()) != 0:
            self.picked.emit(picker.GetPickPosition())
        return False


class CoordinatePicker(QObject):
    """Pick a single world coordinate by clicking the model in the 3D view.

    ``view`` is the ``RenderingWidget`` (e.g. ``app.renderingView.view()``) or
    ``None`` when no view is available, in which case the picker is inert and
    ``available`` reports ``False``.
    """

    pointPicked = Signal(float, float, float)
    armedChanged = Signal(bool)

    def __init__(self, view, parent=None):
        super().__init__(parent)
        self._view = view
        self._handler = None

    @property
    def available(self) -> bool:
        return self._view is not None

    def isArmed(self) -> bool:
        return self._handler is not None

    def arm(self) -> bool:
        if self._view is None:
            return False
        if self._handler is None:
            self._handler = _ClickPickHandler(self._view)
            self._handler.picked.connect(self._onPicked)
            self._view.setMouseHandler(self._handler)
            self.armedChanged.emit(True)
        return True

    def disarm(self):
        if self._handler is None:
            return
        self._view.resetMouseHandler()
        self._handler = None
        self.armedChanged.emit(False)

    def _onPicked(self, pos):
        self.disarm()
        self.pointPicked.emit(pos[0], pos[1], pos[2])
