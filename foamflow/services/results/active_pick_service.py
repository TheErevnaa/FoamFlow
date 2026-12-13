#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Resolves picking against the visible canonical canvas."""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal


class ActivePickService(QObject):
    activeViewChanged = Signal(object)
    hintChanged = Signal(str)

    _instance: 'ActivePickService | None' = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        super().__init__()
        self._initialized = True
        self._canvas = None
        self._hint = ''

    def bindCanvas(self, canvas) -> None:
        if canvas is self._canvas:
            return
        self._canvas = canvas
        self.activeViewChanged.emit(self.view())

    def unbindCanvas(self, canvas=None) -> None:
        if canvas is not None and canvas is not self._canvas:
            return
        self._canvas = None
        self._hint = ''
        self.activeViewChanged.emit(None)
        self.hintChanged.emit('')

    def canvas(self):
        return self._canvas

    def view(self):
        canvas = self._canvas
        if canvas is None or not canvas.isVisibleTo(canvas.window()):
            return None
        return canvas.view() if hasattr(canvas, 'view') else None

    def setHint(self, text: str) -> None:
        text = str(text or '')
        if text == self._hint:
            return
        self._hint = text
        self.hintChanged.emit(text)

    def clearHint(self) -> None:
        self.setHint('')

