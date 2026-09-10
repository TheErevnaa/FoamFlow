#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Structured coded / expression boundary-condition editor.

A reusable widget that owns the *structure* around a coded boundary condition —
name, code type, includes, and the C++ body — so the user fills labelled domain
fields instead of typing a raw patchField dictionary. The generator serialises the
body via PyFoam Codestream to the exact ``#{ ... #};`` form.

Two shapes are supported, matching the Foundation-v13 tutorials:
  * ``codedFixedValue`` — a patch-field C++ expression (pipeCyclic swirl).
  * coded ``uniformFixedValue`` — a spatially-uniform coded function
    (pitzDailyPulse pulse).
"""

from PySide6.QtWidgets import QGroupBox, QFormLayout, QLineEdit, QComboBox, QPlainTextEdit
from PySide6.QtGui import QFontDatabase

from foamflow.base.boundary.velocity_inlet import CodedType


class ExpressionBoundaryWidget(QGroupBox):
    def __init__(self, title=None, parent=None):
        super().__init__(title or self.tr('Coded (Expression) Boundary'), parent)

        form = QFormLayout(self)

        self._type = QComboBox()
        self._type.setObjectName('type')
        self._type.addItem(self.tr('Patch field (codedFixedValue)'), CodedType.CODED_FIXED_VALUE.value)
        self._type.addItem(self.tr('Uniform function (uniformFixedValue coded)'), CodedType.UNIFORM_CODED.value)

        self._name = QLineEdit()
        self._name.setObjectName('name')
        self._name.setPlaceholderText(self.tr('unique redistributable name, e.g. swirl'))

        mono = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        self._codeInclude = QPlainTextEdit()
        self._codeInclude.setFont(mono)
        self._codeInclude.setPlaceholderText(self.tr('#include "mathematicalConstants.H"   (optional)'))
        self._codeInclude.setMaximumHeight(80)

        self._code = QPlainTextEdit()
        self._code.setFont(mono)
        self._code.setPlaceholderText(self.tr('C++ body — e.g. operator==(...);  or  return vector(...);'))

        form.addRow(self.tr('Code Type'), self._type)
        form.addRow(self.tr('Name'), self._name)
        form.addRow(self.tr('Code Include'), self._codeInclude)
        form.addRow(self.tr('Code'), self._code)

    # ── value access ────────────────────────────────────────────────────────
    def setValues(self, codedType, name, codeInclude, code):
        idx = self._type.findData(codedType)
        self._type.setCurrentIndex(idx if idx >= 0 else 0)
        self._name.setText(name or '')
        self._codeInclude.setPlainText(codeInclude or '')
        self._code.setPlainText(code or '')

    def codedType(self):
        return self._type.currentData()

    def name(self):
        return self._name.text().strip()

    def codeInclude(self):
        return self._codeInclude.toPlainText()

    def code(self):
        return self._code.toPlainText()

    def validate(self):
        if not self.name():
            return False, self.tr('Coded boundary requires a unique name.')
        if not self.code().strip():
            return False, self.tr('Coded boundary requires a code body.')
        return True, ''
