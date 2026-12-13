#!/usr/bin/env python
# -*- coding: utf-8 -*-

from pathlib import Path

from PySide6.QtWidgets import QWizardPage, QVBoxLayout, QLineEdit, QLabel

from app_properties import flowAppProperties
from widgets.new_project_widget import NewProjectWidget

from foamflow.coredb.app_settings import AppSettings
from foamflow.core_utils.project_path_check import projectPathError
from foamflow.view.theming.live import setTone


class WorkspacePage(QWizardPage):
    def __init__(self, parent, path=None):
        super(WorkspacePage, self).__init__(parent)

        self._widget = None
        self._projectPath = QLineEdit()
        self._projectPath.setObjectName('projectPath')

        self._complete = False

        if path is None:
            self._widget = NewProjectWidget(self, Path(AppSettings.getRecentLocation()).resolve(),
                                            flowAppProperties.projectSuffix)
        else:
            self._widget = NewProjectWidget(self)
            self._widget.setFixedProjectPath(path)
            self._projectPath.setText(str(path))

        layout = QVBoxLayout(self)
        layout.addWidget(self._widget)
        # STB-20: why a chosen folder cannot hold a project.
        self._pathHint = QLabel(self)
        self._pathHint.setObjectName('pathHint')
        self._pathHint.setWordWrap(True)
        setTone(self._pathHint, 'danger')
        self._pathHint.hide()
        layout.addWidget(self._pathHint)
        layout.addWidget(self._projectPath)
        layout.addStretch()

        self._projectPath.hide()

        self.registerField('projectPath*', self._projectPath)

        self._dialog = None

        self._connectSignalsSlots()

    def isComplete(self):
        complete = len(self._projectPath.text()) > 0

        if complete != self._complete:
            self._complete = complete
            self.completeChanged.emit()

        return complete

    def _connectSignalsSlots(self):
        self._widget.pathChanged.connect(self._updateProjectPath)

    def _updateProjectPath(self, path):
        problem = projectPathError(path) if path is not None else None
        if path is None or problem is not None:
            self._projectPath.clear()
        else:
            self._projectPath.setText(str(path))
        self._pathHint.setText(problem or '')
        self._pathHint.setVisible(bool(problem))
