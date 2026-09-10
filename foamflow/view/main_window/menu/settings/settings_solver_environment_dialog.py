# -*- coding: utf-8 -*-
"""Solver Environment Preferences Dialog."""

from PySide6.QtWidgets import QDialog, QVBoxLayout, QDialogButtonBox
from foamflow.view.widgets.solver_environment_widget import SolverEnvironmentWidget


class SettingsSolverEnvironmentDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Solver Environment Preferences"))
        self.resize(580, 400)

        layout = QVBoxLayout(self)

        self.widget = SolverEnvironmentWidget(self)
        layout.addWidget(self.widget)

        self.buttonBox = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self
        )
        layout.addWidget(self.buttonBox)

        self.buttonBox.accepted.connect(self.accept)
        self.buttonBox.rejected.connect(self.reject)

    def accept(self):
        self.widget.save_settings()
        super().accept()
