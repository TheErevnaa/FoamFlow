#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""GW.7 PF-17: the Viscoelastic Stress group of the velocity and flow-rate inlet dialogs.

Shown only where the region solves sigma (Maxwell, Giesekus or PTT). The six components go to
0/sigma as the inlet's fixedValue; the rules are group viscoelastic_stress (commands/boundary).
"""
from PySide6.QtWidgets import QGridLayout, QGroupBox, QLabel, QLineEdit

from foamflow.commands.boundary import viscoelastic_stress as _stress
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB


class ViscoelasticStressWidget(QGroupBox):
    def __init__(self, bcid, bctype):
        super().__init__()
        self._xpath = BoundaryDB.getXPath(bcid)
        self._type = bctype
        self._on = _stress.active(BoundaryDB.getBoundaryRegion(bcid))
        self._edits = {}
        self.setObjectName('viscoelasticStressGroup')
        self.setTitle(self.tr('Viscoelastic Stress (m²/s²)'))
        self.setToolTip(self.tr('The extra stress sigma the fluid carries in (0/sigma, fixedValue). Zero is fluid '
                                'with no stress history.'))
        grid = QGridLayout(self)
        for i, (name, component) in enumerate(zip(_stress.NAMES, _stress.COMPONENTS)):
            edit = QLineEdit(self)
            edit.setObjectName(f'viscoelasticStress_{component}')
            label = QLabel(component.upper(), self)
            label.setBuddy(edit)
            grid.addWidget(label, i // 3, 2 * (i % 3))
            grid.addWidget(edit, i // 3, 2 * (i % 3) + 1)
            self._edits[name] = edit
        if self._on:
            for edit, text in zip(self._edits.values(), _stress.stored(coredb.CoreDB(), self._xpath, bctype)):
                edit.setText(text)
        self.setVisible(self._on)

    def values(self):
        """The group's values (None: the region solves no sigma); ValueError with the refusal's text."""
        if not self._on:
            return None
        values = {name: edit.text() for name, edit in self._edits.items()}
        refused = _stress.refusal(values)
        if refused:
            raise ValueError(refused[2])
        return values

    def steps(self, db) -> list:
        values = self.values()
        return [] if values is None else _stress.steps(db, self._xpath, self._type, values)


def addTo(dialog, bctype):
    """The group of an inlet dialog, directly above its closed Advanced section."""
    widget = ViscoelasticStressWidget(dialog._bcid, bctype)
    body = dialog._ui.dialogContents.layout()
    at = body.indexOf(dialog._advancedSection)
    body.insertWidget(at if at >= 0 else body.count(), widget)
    widget.setVisible(widget._on)
    dialog._viscoelasticStressWidget = widget


def valuesOf(dialog):
    widget = getattr(dialog, '_viscoelasticStressWidget', None)
    return None if widget is None else widget.values()
