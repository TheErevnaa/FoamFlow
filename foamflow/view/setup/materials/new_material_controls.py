#!/usr/bin/env python
# -*- coding: utf-8 -*-

""""New Material" on the Add Material dialog (GG-228).

A phase selector and a button that create a blank non-mixture material from
the phase template (foamflow/coredb/material_templates.py). The dialog then
closes as it does after an add from the database, and the page shows the new
card, which is edited like any other material.
"""

from __future__ import annotations

from PySide6.QtWidgets import QComboBox, QPushButton, QWidget, QHBoxLayout

from foamflow.base.material.material import Phase
from foamflow.commands import session
from foamflow.coredb.material_db import MaterialDB
# S3-2: a blank material is written by the materials.create_blank command


class NewMaterialControls(QWidget):
    def __init__(self, parent, onCreated):
        super().__init__(parent)
        self.setObjectName('newMaterialControls')
        self._onCreated = onCreated
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.phase = QComboBox(self)
        self.phase.setObjectName('newMaterialPhase')
        for phase in (Phase.GAS, Phase.LIQUID, Phase.SOLID):
            self.phase.addItem(MaterialDB.getPhaseText(phase), phase)
        self.phase.setToolTip(self.tr('Phase of the new material'))

        self.button = QPushButton(self.tr('New Material'), self)
        self.button.setObjectName('newMaterial')
        self.button.setToolTip(self.tr(
            'Create a blank material of the chosen phase with generic, editable '
            'properties (a gas near air, a liquid near water, a solid near steel).'))
        self.button.clicked.connect(self.create)

        layout.addWidget(self.phase)
        layout.addWidget(self.button)

    @classmethod
    def attach(cls, dialog, layout, shown: bool, onCreated) -> 'NewMaterialControls':
        controls = cls(dialog, onCreated)
        layout.insertWidget(0, controls)
        controls.setVisible(shown)
        return controls

    def create(self) -> str:
        phase = self.phase.currentData()
        mid = session().call('materials.create_blank', {'phase': phase.value})['mids'][0]
        self._onCreated(mid)
        return mid
