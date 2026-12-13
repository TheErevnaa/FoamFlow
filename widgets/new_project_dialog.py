#!/usr/bin/env python
# -*- coding: utf-8 -*-

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QDialog, QVBoxLayout, QDialogButtonBox, QLabel

from foamflow.core_utils.project_path_check import checkProjectPath
from foamflow.view.theming.live import setTone
from .new_project_widget import NewProjectWidget


class NewProjectDialog(QDialog):
    pathSelected = Signal(Path)

    def __init__(self, parent, title, path=None, suffix=None):
        super().__init__(parent)

        self.resize(500, self.size().height())

        self._widget = NewProjectWidget(self, path, suffix)

        layout = QVBoxLayout(self)
        layout.addWidget(self._widget)

        # STB-20: why the path cannot be used (or a warning), under the fields.
        self._pathHint = QLabel(self)
        self._pathHint.setObjectName('pathHint')
        self._pathHint.setWordWrap(True)
        self._pathHint.hide()
        layout.addWidget(self._pathHint)

        self._buttonBox = QDialogButtonBox(self)
        self._buttonBox.setStandardButtons(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel)
        layout.addWidget(self._buttonBox)

        self.setWindowTitle(title)
        self._buttonBox.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)

        self._connectSignalsSlots()

    def projectPath(self):
        return Path(self._widget.projectPath())

    def pathHint(self) -> str:
        return self._pathHint.text() if self._pathHint.isVisibleTo(self) else ''

    def _connectSignalsSlots(self):
        self._widget.pathChanged.connect(self._pathChanged)
        self._buttonBox.button(QDialogButtonBox.StandardButton.Ok).clicked.connect(self._accept)
        self._buttonBox.button(QDialogButtonBox.StandardButton.Cancel).clicked.connect(self.reject)

    def _pathChanged(self, path):
        issues = checkProjectPath(path)
        blocked = any(issue.blocking for issue in issues)
        if issues:
            setTone(self._pathHint, 'danger' if blocked else 'warning')
            self._pathHint.setText(issues[0].message)
            self._pathHint.show()
        else:
            self._pathHint.clear()
            self._pathHint.hide()
        self._buttonBox.button(QDialogButtonBox.StandardButton.Ok).setEnabled(path is not None and not blocked)

    def _accept(self):
        if self._widget.projectPath() is None or any(i.blocking for i in checkProjectPath(self._widget.projectPath())):
            return
        self.pathSelected.emit(self.projectPath())
        self.accept()


# ---- GW.6 lane A (common/01_new_project, owner-approved widget decision 2026-12-07) ------------------------------
# A caller that gives no title gets 'New Project' (the review showed the placeholder 'Title'), and the dialog's
# height fits its content (it opened with ~70 % empty space). Same signals (pathSelected), widgets and checks.
_gw6_new_project_dialog_init_before = NewProjectDialog.__init__


def _gw6NewProjectDialogInit(self, parent, title=None, path=None, suffix=None):
    _gw6_new_project_dialog_init_before(self, parent, title or self.tr('New Project'), path, suffix)
    if not title:
        self.setWindowTitle(self.tr('New Project'))
    self.layout().setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)
    self.resize(500, self.sizeHint().height())


_gw6NewProjectDialogInit.__wrapped__ = _gw6_new_project_dialog_init_before
NewProjectDialog.__init__ = _gw6NewProjectDialogInit
