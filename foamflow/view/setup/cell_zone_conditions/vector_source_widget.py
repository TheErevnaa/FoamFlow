#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Vector-valued cell-zone source term (momentum / U).

The scalar sources — mass, energy, turbulence quantities — are edited by
:class:`VariableSourceWidget`, which offers one value plus a temporal profile.
A momentum source is a *vector*, so it needs X/Y/Z inputs instead; everything
else (the checkable group box, the per-unit-volume vs whole-zone unit choice)
is deliberately kept identical so it reads as one more row of the same
Source Terms group rather than a separate concept.
"""

from PySide6.QtWidgets import (QComboBox, QFormLayout, QGroupBox, QHBoxLayout,
                               QLabel, QLineEdit, QVBoxLayout, QWidget)

from foamflow.coredb import coredb
from foamflow.coredb.cell_zone_db import SpecificationMethod


class VectorSourceWidget(QWidget):
    def __init__(self, title, xpath, units=None):
        super().__init__()
        self._xpath = xpath
        self._title = title
        self._units = units or {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self._group = QGroupBox(title, self)
        self._group.setObjectName('momentumSourceGroup')
        self._group.setCheckable(True)
        self._group.setChecked(False)
        form = QFormLayout(self._group)

        self._specificationMethod = QComboBox(self._group)
        self._specificationMethod.setObjectName('momentumSourceUnit')
        self._specificationMethod.addItem(self.tr('Value per Unit Volume'),
                                          SpecificationMethod.VALUE_PER_UNIT_VOLUME.value)
        self._specificationMethod.addItem(self.tr('Value for Entire Cell Zone'),
                                          SpecificationMethod.VALUE_FOR_ENTIRE_CELL_ZONE.value)
        form.addRow(self.tr('Specification Method'), self._specificationMethod)

        row = QWidget(self._group)
        rowLayout = QHBoxLayout(row)
        rowLayout.setContentsMargins(0, 0, 0, 0)
        self._x = QLineEdit(row); self._x.setObjectName('momentumSourceX')
        self._y = QLineEdit(row); self._y.setObjectName('momentumSourceY')
        self._z = QLineEdit(row); self._z.setObjectName('momentumSourceZ')
        for edit in (self._x, self._y, self._z):
            rowLayout.addWidget(edit)
        self._valueLabel = self.tr('Value')
        self._valueLabelWidget = QLabel(self._valueLabel, self._group)
        form.addRow(self._valueLabelWidget, row)

        outer.addWidget(self._group)

        self._specificationMethod.currentIndexChanged.connect(self._unitChanged)
        self._unitChanged()

    def setChecked(self, checked):
        self._group.setChecked(checked)

    def _unitChanged(self):
        suffix = self._units.get(self._specificationMethod.currentData())
        self._valueLabelWidget.setText(
            self._valueLabel + (f' ({suffix})' if suffix else ''))

    def load(self):
        db = coredb.CoreDB()
        if not db.exists(self._xpath):
            self._group.setChecked(False)
            return
        self._group.setChecked(db.getAttribute(self._xpath, 'disabled') == 'false')
        index = self._specificationMethod.findData(db.getValue(self._xpath + '/unit'))
        if index >= 0:
            self._specificationMethod.setCurrentIndex(index)
        for axis, edit in (('x', self._x), ('y', self._y), ('z', self._z)):
            edit.setText(db.getValue(f'{self._xpath}/constant/{axis}'))

    async def updateDB(self, newDB):
        if not self._group.isChecked():
            newDB.setAttribute(self._xpath, 'disabled', 'true')
            return True

        newDB.setAttribute(self._xpath, 'disabled', 'false')
        newDB.setValue(self._xpath + '/unit', self._specificationMethod.currentData(),
                       self.tr(f'{self._title} Unit'))
        for axis, edit in (('x', self._x), ('y', self._y), ('z', self._z)):
            newDB.setValue(f'{self._xpath}/constant/{axis}', edit.text(),
                           self.tr(f'{self._title} {axis.upper()}'))
        return True
