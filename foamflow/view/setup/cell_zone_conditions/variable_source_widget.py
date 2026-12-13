#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QWidget

from foamflow.coredb import coredb
from foamflow.coredb.cell_zone_db import SpecificationMethod, TemporalProfileType
from foamflow.coredb.general_db import GeneralDB
from foamflow.view.widgets.number_input_dialog import PiecewiseLinearDialog, PolynomialDialog
from foamflow.view.setup.input_refused import InputRefused
from .variable_source_widget_ui import Ui_VariableSourceWidget


class VariableSourceWidget(QWidget):
    def __init__(self, title, xpath, units=None):
        super().__init__()
        self._ui = Ui_VariableSourceWidget()
        self._ui.setupUi(self)

        self._title = title
        self._xpath = xpath
        # Several VariableSourceWidget instances coexist in one cell-zone
        # dialog.  The .ui names identify a control only inside one component;
        # qualify them with the persisted source address so GUI automation can
        # select exactly the field it intends to change.
        address = xpath.strip('/').replace('/', '_')
        for control in ('groupBox', 'specificationMethod',
                        'temporalProfileType', 'constantValue', 'edit'):
            getattr(self._ui, control).setObjectName(f'{address}_{control}')
        self._piecewiseLinear = None
        self._polynomial = None
        self._units = units

        self._ui.groupBox.setTitle(title)
        self._ui.specificationMethod.addEnumItems({
            SpecificationMethod.VALUE_PER_UNIT_VOLUME: self.tr("Value per Unit Volume"),
            SpecificationMethod.VALUE_FOR_ENTIRE_CELL_ZONE: self.tr("Value for Entire Cell Zone"),
        })
        self._ui.temporalProfileType.addEnumItems({
            TemporalProfileType.CONSTANT: self.tr("Constant"),
            TemporalProfileType.PIECEWISE_LINEAR: self.tr("Piecewise Linear"),
            TemporalProfileType.POLYNOMIAL: self.tr("Polynomial"),
        })

        # MA-057: optional Sp (implicit) coefficient, built in code
        from PySide6.QtWidgets import QLineEdit
        self._implicit = QLineEdit(self._ui.groupBox)
        self._implicit.setObjectName(f'{address}_implicitValue')
        self._implicit.setToolTip(self.tr('Implicit (Sp) coefficient; blank = 0'))
        self._ui.formLayout.addRow(self.tr('Implicit Coefficient (Sp)'), self._implicit)

        self._connectSignalsSlots()

    def setChecked(self, checked):
        self._ui.groupBox.setChecked(checked)

    def load(self):
        db = coredb.CoreDB()
        if db.exists(self._xpath):
            self._ui.groupBox.setChecked(db.getAttribute(self._xpath, 'disabled') == 'false')
            self._ui.specificationMethod.setCurrentData(SpecificationMethod(db.getValue(self._xpath + '/unit')))

            if GeneralDB.isTimeTransient():
                self._ui.temporalProfileType.setCurrentData(
                    TemporalProfileType(db.getValue(self._xpath + '/specification')))
            else:
                self._ui.temporalProfileType.setCurrentData(TemporalProfileType(TemporalProfileType.CONSTANT))

            self._ui.constantValue.setText(db.getValue(self._xpath + '/constant'))
            try:
                self._implicit.setText(db.getValue(self._xpath + '/implicit') or '')
            except LookupError:
                self._implicit.setText('')
        else:
            self._ui.groupBox.setChecked(False)
            self._ui.specificationMethod.setCurrentData(SpecificationMethod.VALUE_FOR_ENTIRE_CELL_ZONE)

        self._ui.temporalProfileType.setEnabled(GeneralDB.isTimeTransient())

    def values(self):
        """The settings of cell_zones.condition.set for this source: the
        tables only once edited here (None keeps the stored ones; the command
        refuses an unedited table as this widget did)."""
        return {'enabled': self._ui.groupBox.isChecked(), 'unit': self._ui.specificationMethod.currentValue(),
                'specification': self._ui.temporalProfileType.currentData().value,
                'constant': self._ui.constantValue.text(), 'implicit': self._implicit.text(),
                'piecewise_linear': None if self._piecewiseLinear is None else list(self._piecewiseLinear),
                'polynomial': self._polynomial}
    def _connectSignalsSlots(self):
        # self._ui.groupBox.toggled.connect(self._toggled)
        self._ui.specificationMethod.currentDataChanged.connect(self._specificationMethodChanged)
        self._ui.temporalProfileType.currentDataChanged.connect(self._temporalProfileTypeChanged)
        self._ui.edit.clicked.connect(self._edit)
    #
    # def _toggled(self, on):
    #     if on:
    #         self._temporalProfileTypeChanged(self._ui.temporalProfileType.currentData())

    def _specificationMethodChanged(self, method):
        if self._units:
            self._ui.label.setText(self.tr('Value') + f' ({self._units.get(method, "")})')

    def _temporalProfileTypeChanged(self, temporalProfileType):
        self._ui.edit.setEnabled(temporalProfileType != TemporalProfileType.CONSTANT)
        self._ui.constantValue.setEnabled(temporalProfileType == TemporalProfileType.CONSTANT)

    def _edit(self):
        # FF-0831: a zone added after the materials (mesh re-import) has no source row yet: _stored gives ''
        temporalProfileType = self._ui.temporalProfileType.currentData()
        if temporalProfileType == TemporalProfileType.PIECEWISE_LINEAR:
            if self._piecewiseLinear is None:
                self._piecewiseLinear = [
                    self._stored('/piecewiseLinear/t'),
                    self._stored('/piecewiseLinear/v')
                ]

            self._dialog = PiecewiseLinearDialog(self, self.tr("Piecewise Linear"),
                                                    [self.tr("t"), self._title], self._piecewiseLinear)
            self._dialog.accepted.connect(self._piecewiseLinearAccepted)
            self._dialog.open()
        elif temporalProfileType == TemporalProfileType.POLYNOMIAL:
            if self._polynomial is None:
                self._polynomial = self._stored('/polynomial')

            self._dialog = PolynomialDialog(self, self.tr("Polynomial"), self._polynomial)
            self._dialog.accepted.connect(self._polynomialAccepted)
            self._dialog.open()

    def _stored(self, leaf: str) -> str:
        db = coredb.CoreDB()
        return db.getValue(self._xpath + leaf) if db.exists(self._xpath + leaf) else ''

    def _piecewiseLinearAccepted(self):
        self._piecewiseLinear = self._dialog.getValues()

    def _polynomialAccepted(self):
        self._polynomial = self._dialog.getValues()
