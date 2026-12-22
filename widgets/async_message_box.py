#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QMessageBox


class AsyncMessageBox:
    _messageBoxes = set()  # To keep "AsyncQMessageBox" objects created at the same line with "await"

    def __init__(self):
        self._future = None
        self._mbox = None

    def critical(self, parent, title, text, buttons=QMessageBox.StandardButton.Ok,
                 defaultButton=QMessageBox.StandardButton.NoButton):
        return self._showMessageBox(parent, QMessageBox.Icon.Critical, title, text,
                                    buttons=buttons, defaultButton=defaultButton)

    def information(self, parent, title, text, buttons=QMessageBox.StandardButton.Ok,
                    defaultButton=QMessageBox.StandardButton.NoButton):
        return self._showMessageBox(parent, QMessageBox.Icon.Information, title, text,
                                    buttons=buttons, defaultButton=defaultButton)

    def question(self, parent, title, text, buttons=QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                 defaultButton=QMessageBox.StandardButton.NoButton):
        return self._showMessageBox(parent, QMessageBox.Icon.Question, title, text,
                                    buttons=buttons, defaultButton=defaultButton)

    def warning(self, parent, title, text, buttons=QMessageBox.StandardButton.Ok,
                defaultButton=QMessageBox.StandardButton.NoButton):
        return self._showMessageBox(parent, QMessageBox.Icon.Warning, title, text,
                                    buttons=buttons, defaultButton=defaultButton)

    async def confirm(self, parent, title, text, defaultButton=QMessageBox.StandardButton.NoButton):
        return await self.question(parent, title, text, defaultButton=defaultButton) == QMessageBox.StandardButton.Yes

    def _showMessageBox(self, parent, icon, title, text, buttons, defaultButton):
        self._messageBoxes.add(self)

        loop = asyncio.get_running_loop()
        self._future = loop.create_future()

        self._mbox = QMessageBox(icon, plainTitle(title), text, buttons=buttons, parent=frontParent(parent))
        self._mbox.setWindowModality(Qt.WindowModality.ApplicationModal)
        self._mbox.finished.connect(self._finished)

        if defaultButton != QMessageBox.StandardButton.NoButton:
            self._mbox.setDefaultButton(defaultButton)

        self._mbox.show()

        return self._future

    def _finished(self, result: int):
        if not self._future.cancelled():
            self._future.set_result(result)

        self._messageBoxes.discard(self)


def showWarning(parent, title: str, text: str):
    """FA-A64-7: a non-blocking warning (usable from sync and async code); None when text is empty."""
    if not text:
        return None
    box = QMessageBox(QMessageBox.Icon.Warning, plainTitle(title), text, QMessageBox.StandardButton.Ok, frontParent(parent))
    box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    box.open()
    return box


def frontParent(parent):
    """RG-95: the window a message box belongs to. Without a parent, or with one that stands in no
    visible window, a box has no owner and goes behind the main window at the first click on it; it
    then gets the main window."""
    try:
        if parent is not None and parent.window().isVisible():
            return parent
    except RuntimeError:            # the parent is already deleted
        parent = None
    from foamflow.app import app
    window = getattr(app, 'window', None)
    try:
        return window if window is not None and window.isVisible() else parent
    except (RuntimeError, AttributeError):
        return parent


def plainTitle(title: str) -> str:
    """RG-61: the title shown for a refused entry, in words a user would use."""
    return QCoreApplication.translate('AsyncMessageBox', 'Check your entry') if title == 'Input Error' else title
