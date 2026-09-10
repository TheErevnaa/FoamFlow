#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Editor for the v13 massSource ``massFlowRate`` (Function1) — Phase 5 track D.

Supports the three tutorial-proven forms: a constant scalar, a ``square`` pulse
(multiphaseEuler/bed), and a ``scale``/``squarePulse`` ramp (filter, injection).
Self-contained: ``load(rate_dict)`` populates from the structured dict that
``CellZoneDB.getConstantFvModels`` returns, and ``writeTo(db, massSourceXpath)``
persists it under ``<massSource>/massFlowRate/...``.
"""
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QLineEdit, QStackedWidget, QVBoxLayout, QWidget
)

from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback


class MassFlowRateWidget(QWidget):
    # (db value, display label) — order must match the stacked pages below.
    RATE_TYPES = [
        ('constant', 'Constant'),
        ('square', 'Square'),
        ('scale', 'Scale (squarePulse)'),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self._typeCombo = QComboBox()
        self._typeCombo.setObjectName('typeCombo')
        for value, label in self.RATE_TYPES:
            self._typeCombo.addItem(self.tr(label), value)
        typeForm = QFormLayout()
        typeForm.setContentsMargins(0, 0, 0, 0)
        typeForm.addRow(self.tr('Rate Type'), self._typeCombo)

        self._stack = QStackedWidget()

        # constant
        self._constant = QLineEdit()
        self._constant.setObjectName('constant')
        self._stack.addWidget(self._page([(self.tr('Value (kg/s)'), self._constant)]))

        # square
        self._sqAmplitude = QLineEdit()
        self._sqAmplitude.setObjectName('sqAmplitude')
        self._sqFrequency = QLineEdit()
        self._sqFrequency.setObjectName('sqFrequency')
        self._sqLevel = QLineEdit()
        self._sqLevel.setObjectName('sqLevel')
        self._sqMarkSpace = QLineEdit()
        self._sqMarkSpace.setObjectName('sqMarkSpace')
        self._stack.addWidget(self._page([
            (self.tr('Amplitude'), self._sqAmplitude),
            (self.tr('Frequency'), self._sqFrequency),
            (self.tr('Level'), self._sqLevel),
            (self.tr('Mark/Space'), self._sqMarkSpace),
        ]))

        # scale -> squarePulse
        self._scStart = QLineEdit()
        self._scStart.setObjectName('scStart')
        self._scDuration = QLineEdit()
        self._scDuration.setObjectName('scDuration')
        self._scValue = QLineEdit()
        self._scValue.setObjectName('scValue')
        self._stack.addWidget(self._page([
            (self.tr('Start'), self._scStart),
            (self.tr('Duration'), self._scDuration),
            (self.tr('Value'), self._scValue),
        ]))

        self._typeCombo.currentIndexChanged.connect(self._stack.setCurrentIndex)
        outer.addLayout(typeForm)
        outer.addWidget(self._stack)

        for field, label in [
            (self._constant, self.tr('Value')),
            (self._sqAmplitude, self.tr('Amplitude')), (self._sqFrequency, self.tr('Frequency')),
            (self._sqLevel, self.tr('Level')), (self._sqMarkSpace, self.tr('Mark/Space')),
            (self._scStart, self.tr('Start')), (self._scDuration, self.tr('Duration')),
            (self._scValue, self.tr('Value')),
        ]:
            apply_numeric_validator_with_feedback(field, 'generic', label)

    def _page(self, rows):
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(0, 0, 0, 0)
        for label, field in rows:
            form.addRow(label, field)
        return page

    def load(self, rate):
        rate = rate or {}
        values = [v for v, _ in self.RATE_TYPES]
        rate_type = rate.get('type', 'constant')
        idx = values.index(rate_type) if rate_type in values else 0
        self._typeCombo.setCurrentIndex(idx)
        self._stack.setCurrentIndex(idx)

        self._constant.setText(rate.get('constant', '0'))
        sq = rate.get('square', {})
        self._sqAmplitude.setText(sq.get('amplitude', '0'))
        self._sqFrequency.setText(sq.get('frequency', '0'))
        self._sqLevel.setText(sq.get('level', '0'))
        self._sqMarkSpace.setText(sq.get('markSpace', '1'))
        sc = rate.get('scale', {})
        self._scStart.setText(sc.get('start', '0'))
        self._scDuration.setText(sc.get('duration', '0'))
        self._scValue.setText(sc.get('value', '0'))

    def writeTo(self, db, massSourceXpath):
        base = massSourceXpath + '/massFlowRate'
        db.setValue(base + '/type', self._typeCombo.currentData(), self.tr('Mass Flow Rate Type'))
        db.setValue(base + '/constant', self._constant.text(), self.tr('Mass Flow Rate'))
        db.setValue(base + '/square/amplitude', self._sqAmplitude.text(), self.tr('Amplitude'))
        db.setValue(base + '/square/frequency', self._sqFrequency.text(), self.tr('Frequency'))
        db.setValue(base + '/square/level', self._sqLevel.text(), self.tr('Level'))
        db.setValue(base + '/square/markSpace', self._sqMarkSpace.text(), self.tr('Mark/Space'))
        db.setValue(base + '/scale/start', self._scStart.text(), self.tr('Start'))
        db.setValue(base + '/scale/duration', self._scDuration.text(), self.tr('Duration'))
        db.setValue(base + '/scale/value', self._scValue.text(), self.tr('Value'))
