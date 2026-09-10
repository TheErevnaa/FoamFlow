#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Editor for a v13 fvModels cellZone selection — Phase 5 track E.

Two modes: a NAMED zone (uses the parent cell zone, today's behavior) or
CONTAINS POINTS (geometric point-based selection, as in the multicomponentFluid/
filter and multiphaseEuler/injection tutorials). Designed to be reusable across
fvModels; currently wired to massSource. ``load(mass_source)`` reads the
structured dict from ``CellZoneDB.getConstantFvModels``; ``writeTo`` persists it.
"""
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QLabel, QLineEdit, QStackedWidget, QVBoxLayout, QWidget
)

from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback


class CellZoneSelectionWidget(QWidget):
    MODES = [('named', 'Named zone'), ('containsPoints', 'Contains point')]

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self._modeCombo = QComboBox()
        self._modeCombo.setObjectName('modeCombo')
        for value, label in self.MODES:
            self._modeCombo.addItem(self.tr(label), value)
        modeForm = QFormLayout()
        modeForm.setContentsMargins(0, 0, 0, 0)
        modeForm.addRow(self.tr('Cell Zone Selection'), self._modeCombo)

        self._stack = QStackedWidget()
        # named: nothing to configure (uses the parent cell zone)
        named = QWidget()
        namedForm = QFormLayout(named)
        namedForm.setContentsMargins(0, 0, 0, 0)
        namedForm.addRow(QLabel(self.tr('Uses this cell zone.')))
        self._stack.addWidget(named)
        # containsPoints: a single point
        self._x = QLineEdit()
        self._x.setObjectName('x')
        self._y = QLineEdit()
        self._y.setObjectName('y')
        self._z = QLineEdit()
        self._z.setObjectName('z')
        points = QWidget()
        pForm = QFormLayout(points)
        pForm.setContentsMargins(0, 0, 0, 0)
        pForm.addRow(self.tr('Point X'), self._x)
        pForm.addRow(self.tr('Point Y'), self._y)
        pForm.addRow(self.tr('Point Z'), self._z)
        self._stack.addWidget(points)

        self._modeCombo.currentIndexChanged.connect(self._stack.setCurrentIndex)
        outer.addLayout(modeForm)
        outer.addWidget(self._stack)

        for field, label in [(self._x, self.tr('Point X')),
                             (self._y, self.tr('Point Y')),
                             (self._z, self.tr('Point Z'))]:
            apply_numeric_validator_with_feedback(field, 'length', label)

    def load(self, mass_source):
        mass_source = mass_source or {}
        mode = mass_source.get('cellZoneType', 'named')
        modes = [v for v, _ in self.MODES]
        idx = modes.index(mode) if mode in modes else 0
        self._modeCombo.setCurrentIndex(idx)
        self._stack.setCurrentIndex(idx)
        point = mass_source.get('point', {})
        self._x.setText(point.get('x', '0'))
        self._y.setText(point.get('y', '0'))
        self._z.setText(point.get('z', '0'))

    def writeTo(self, db, massSourceXpath):
        db.setValue(massSourceXpath + '/cellZoneType', self._modeCombo.currentData(),
                    self.tr('Cell Zone Selection'))
        db.setValue(massSourceXpath + '/point/x', self._x.text(), self.tr('Point X'))
        db.setValue(massSourceXpath + '/point/y', self._y.text(), self.tr('Point Y'))
        db.setValue(massSourceXpath + '/point/z', self._z.text(), self.tr('Point Z'))
