#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Input lock while case files are built in a worker thread (STB-17).

CaseGenerator.setupCase builds every case file in a worker thread that reads
the settings tree. The progress dialog over the window is the only thing that
stopped the user from editing that tree meanwhile, and it is not enough: Esc
or its Cancel button closes it while the worker still runs, and editor windows
that were already open are not covered by it.

While the worker runs, this filter drops user input (mouse, keys, wheel,
shortcuts, drops, window close) to every window except progress dialogs and
message boxes. It is installed for that span only, so it cannot stay stuck.
"""

import logging

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from widgets.progress_dialog import ProgressDialog
from foamflow.openfoam import case_generator

logger = logging.getLogger(__name__)

_INPUT_EVENTS = frozenset({
    QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick,
    QEvent.Type.Wheel, QEvent.Type.KeyPress, QEvent.Type.KeyRelease, QEvent.Type.ShortcutOverride,
    QEvent.Type.ContextMenu, QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop,
    QEvent.Type.TouchBegin, QEvent.Type.TouchUpdate, QEvent.Type.TouchEnd,
})


class GenerationInputLock(QObject):
    def __init__(self):
        super().__init__()
        self._depth = 0

    @property
    def active(self) -> bool:
        return self._depth > 0

    def setActive(self, active: bool):
        qapp = QApplication.instance()
        if active:
            self._depth += 1
            if self._depth == 1 and qapp is not None:
                qapp.installEventFilter(self)
                QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)
        elif self._depth > 0:
            self._depth -= 1
            if self._depth == 0 and qapp is not None:
                qapp.removeEventFilter(self)
                QApplication.restoreOverrideCursor()

    @staticmethod
    def _allowed(obj) -> bool:
        if not isinstance(obj, QWidget):
            return False
        return isinstance(obj.window(), (ProgressDialog, QMessageBox))

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.Type.Shortcut:
            return True   # menu and keyboard shortcuts of the locked windows
        if kind in _INPUT_EVENTS or (kind == QEvent.Type.Close and event.spontaneous()):
            if isinstance(obj, QWidget) and not self._allowed(obj):
                return True
        return False


_lock = None


def install() -> GenerationInputLock:
    """Lock input whenever case generation reads settings in its worker.
    Idempotent."""
    global _lock
    if _lock is None:
        _lock = GenerationInputLock()
        case_generator.addWorkerReadListener(_lock.setActive)
    return _lock
