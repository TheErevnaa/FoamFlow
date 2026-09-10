#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QLabel

from .bc_dialog_base import BCDialogBase


class SymmetryDialog(BCDialogBase):
    """Boundary condition dialog for Symmetry boundaries.

    Symmetry boundaries have no user-configurable parameters.
    This dialog simply displays the boundary info and allows OK/Cancel.
    """
    RELATIVE_XPATH = '/symmetry'

    def __init__(self, parent, bcid):
        super().__init__(parent, bcid, 'Symmetry Boundary Condition')
        self.setMinimumSize(500, 400)

        infoLabel = QLabel(self.tr(
            'Symmetry boundary condition.\n'
            'No additional parameters are required.'))
        infoLabel.setWordWrap(True)
        self.bodyLayout.addWidget(infoLabel)
        self.bodyLayout.addStretch()

        self._okButton.clicked.connect(self.accept)
