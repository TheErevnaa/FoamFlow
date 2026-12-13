#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QLabel

from .bc_dialog_base import BCDialogBase


class WedgeDialog(BCDialogBase):
    """Boundary condition dialog for Wedge boundaries.

    Wedge boundaries are used for axisymmetric simulations and have
    no user-configurable parameters.
    """
    RELATIVE_XPATH = '/wedge'

    def __init__(self, parent, bcid):
        super().__init__(parent, bcid, 'Wedge Boundary Condition')
        self.setMinimumSize(500, 400)

        infoLabel = QLabel(self.tr(
            'Wedge boundary condition for axisymmetric simulations.\n'
            'No additional parameters are required.'))
        infoLabel.setWordWrap(True)
        self.bodyLayout.addWidget(infoLabel)
        self.bodyLayout.addStretch()

        self._okButton.clicked.connect(self.accept)
