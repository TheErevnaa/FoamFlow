#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Mouse-mapping presets for the Results 3D view (G3-T3)."""
from __future__ import annotations

from PySide6.QtCore import QSettings

from widgets.rendering.rendering_widget import MouseHandler, RenderingWidget


SETTINGS_ORG = 'FOAMFlow'
SETTINGS_APP = 'FOAMFlow'
SETTINGS_KEY = 'results/mouseMappingPreset'

FLUENT = 'fluent'
PARAVIEW = 'paraview'


class ParaViewMouseHandler(MouseHandler):
    """ParaView-style left drag modifiers.

    Plain left-drag rotates, Shift+left pans, Ctrl+left dollies. Middle and
    right button behavior stays with VTK's trackball camera style.
    """
    def __init__(self, style):
        super().__init__(style)
        self._mode = None

    def _leftButtonPressed(self, x, y):
        interactor = self._style.GetInteractor()
        if interactor.GetShiftKey():
            self._mode = 'pan'
            self._style.StartPan()
            return True
        if interactor.GetControlKey():
            self._mode = 'dolly'
            self._style.StartDolly()
            return True
        self._mode = 'rotate'
        self._style.StartRotate()
        return True

    def _mouseMoved(self, x, y, px, py):
        if not self._pressed or self._mode is None:
            return False
        if self._mode == 'pan':
            self._style.Pan()
        elif self._mode == 'dolly':
            self._style.Dolly()
        else:
            self._style.Rotate()
        return True

    def _leftButtonReleased(self, x, y):
        if self._mode == 'pan':
            self._style.EndPan()
        elif self._mode == 'dolly':
            self._style.EndDolly()
        elif self._mode == 'rotate':
            self._style.EndRotate()
        self._mode = None
        return True


def currentPreset() -> str:
    settings = QSettings(SETTINGS_ORG, SETTINGS_APP)
    value = settings.value(SETTINGS_KEY, FLUENT)
    return value if value in (FLUENT, PARAVIEW) else FLUENT


def savePreset(preset: str):
    settings = QSettings(SETTINGS_ORG, SETTINGS_APP)
    settings.setValue(SETTINGS_KEY, preset if preset in (FLUENT, PARAVIEW) else FLUENT)


def applyPreset(view: RenderingWidget, preset: str):
    if preset == PARAVIEW:
        view.setMouseHandler(ParaViewMouseHandler(view.interactor().GetInteractorStyle()))
    else:
        view.resetMouseHandler()
