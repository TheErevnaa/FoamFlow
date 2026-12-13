#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QLabel

from .bc_dialog_base import BCDialogBase


class EmptyDialog(BCDialogBase):
    """Boundary condition dialog for Empty boundaries.

    Empty boundaries are used for 2D simulations and have
    no user-configurable parameters.
    """
    RELATIVE_XPATH = '/empty'

    def __init__(self, parent, bcid):
        super().__init__(parent, bcid, 'Empty Boundary Condition')
        self.setMinimumSize(500, 400)

        infoLabel = QLabel(self.tr(
            'Empty boundary condition for 2D simulations.\n'
            'No additional parameters are required.'))
        infoLabel.setWordWrap(True)
        self.bodyLayout.addWidget(infoLabel)
        self.bodyLayout.addStretch()

        self._okButton.clicked.connect(self.accept)
