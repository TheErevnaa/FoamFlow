# -*- coding: utf-8 -*-
"""Modeless dialog that hosts the Solidification & Melting page (PCM plan s8)."""
from __future__ import annotations

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QMessageBox, QScrollArea, QVBoxLayout

from .solidification_melting_page import SolidificationMeltingPage


class SolidificationMeltingDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Solidification & Melting'))
        self.page = SolidificationMeltingPage(self)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.page)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(scroll)
        layout.addWidget(buttons)
        self.resize(640, 780)

    def accept(self):
        bad = self.page.save()
        if bad:
            QMessageBox.warning(self, self.tr('Solidification & Melting'), '\n'.join(bad))
            return
        super().accept()
