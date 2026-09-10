#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from foamflow_core.pfloat import PFloat
from widgets.async_message_box import AsyncMessageBox

from foamflow.base.boundary.boundary_patch import PressureInletPatch
from foamflow.base.boundary.pressure_port import PressureInlet
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.region_db import RegionDB
from foamflow.services.boundary.boundary_service import BoundaryService
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from .pressure_inlet_dialog_ui import Ui_PressureInletDialog
from .conditional_widget_helper import ConditionalWidgetHelper


class PressureInletDialog(ResizableDialog):
    RELATIVE_XPATH = '/pressureInlet'

    def __init__(self, parent, bcid):
        super().__init__(parent)
        self._ui = Ui_PressureInletDialog()
        self._ui.setupUi(self)

        # P3-C: Enforce minimum boundaries
        self.setMinimumSize(500, 400)

        # P1-E: Programmatic QScrollArea wrapping
        from PySide6.QtWidgets import QScrollArea
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        self.layout().removeWidget(self._ui.dialogContents)
        scroll.setWidget(self._ui.dialogContents)
        self.layout().insertWidget(0, scroll)

        self._bcid = bcid
        self._xpath = BoundaryDB.getXPath(bcid)

        # Apply numeric validators with live feedback
        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback
        apply_numeric_validator_with_feedback(self._ui.totalPressure, 'pressure', self.tr('Total Pressure'), xpath=self._xpath + '/pressure/totalPressure')

        self._turbulenceWidget = None
        self._temperatureWidget = None
        self._scalarsWidget = None
        self._speciesWidget = None

        # Total vs static, the same choice the pressure OUTLET has always had.
        # An inlet that simply holds a static level (capillaryRise's p_rgh inlet
        # is a plain fixedValue 0) could not be expressed before this.
        from PySide6.QtWidgets import QGroupBox, QFormLayout, QComboBox
        self._pressureSpecCombo = QComboBox(self)
        self._pressureSpecCombo.setObjectName('pressureSpecification')
        self._pressureSpecCombo.addItem(self.tr('Total pressure'), 'totalPressure')
        self._pressureSpecCombo.addItem(self.tr('Static pressure'), 'staticPressure')
        self._pressureSpecCombo.setToolTip(self.tr(
            'Total pressure adds the dynamic head, so the imposed level varies '
            'with the inflow speed; static pressure holds the stated value.'))
        _specGroup = QGroupBox(self.tr('Pressure Specification'), self)
        _specForm = QFormLayout(_specGroup)
        _specForm.addRow(self.tr('Specification'), self._pressureSpecCombo)
        self._ui.dialogContents.layout().addWidget(_specGroup)

        layout = self._ui.dialogContents.layout()
        rname = BoundaryDB.getBoundaryRegion(bcid)
        self._turbulenceWidget = ConditionalWidgetHelper.turbulenceWidget(self._xpath, layout)
        self._temperatureWidget = ConditionalWidgetHelper.temperatureWidget(self._xpath, bcid, layout)
        self._volumeFractionWidget = ConditionalWidgetHelper.volumeFractionWidget(rname, layout)
        self._scalarsWidget = ConditionalWidgetHelper.userDefinedScalarsWidget(rname, layout)
        self._speciesWidget = ConditionalWidgetHelper.speciesWidget(RegionDB.getMaterial(rname), layout)

        self._connectSignalsSlots()
        self._load()

    @qasync.asyncSlot()
    async def _accept(self):
        #
        # Validation check for parameters
        #
        valid, msg = self._volumeFractionWidget.validate()
        if not valid:
            await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
            return

        valid, msg = ConditionalWidgetHelper.validateWidgets(
            self._turbulenceWidget, self._temperatureWidget, self._scalarsWidget, self._speciesWidget)
        if not valid:
            await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
            return

        try:
            writer = CoreDBWriter()

            if not self._turbulenceWidget.appendToWriter(writer):
                return

            if not self._temperatureWidget.appendToWriter(writer):
                return

            if not await self._volumeFractionWidget.appendToWriter(writer, self._xpath + '/volumeFractions'):
                return

            if not self._scalarsWidget.appendToWriter(writer, self._xpath + '/userDefinedScalars'):
                return

            if not await self._speciesWidget.appendToWriter(writer, self._xpath + '/species'):
                return

            data = PressureInletPatch(
                pressureInlet=PressureInlet(
                    pressure=str(PFloat(self._ui.totalPressure.text(), self.tr("Total Pressure")))),
                turbulence=self._turbulenceWidget.data())

            BoundaryService.updateBoundaryCondition(self._bcid, data, writer)
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
            return

        # Optional element (absent = total pressure), so written directly rather
        # than through CoreDBWriter, which cannot create one.
        try:
            with coredb.CoreDB() as db:
                _spec = self._xpath + self.RELATIVE_XPATH + '/pressureSpecification'
                _value = self._pressureSpecCombo.currentData() or 'totalPressure'
                if not db.exists(_spec):
                    db.addElementFromString(
                        self._xpath + self.RELATIVE_XPATH,
                        f'<pressureSpecification xmlns="https://foamflow.org">'
                        f'{_value}</pressureSpecification>')
                else:
                    db.setValue(_spec, _value)
        except Exception as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
            return

        self.accept()

    def _load(self):
        db = coredb.CoreDB()
        path = self._xpath + self.RELATIVE_XPATH

        self._ui.totalPressure.setText(db.getValue(path + '/pressure'))
        _specPath = path + '/pressureSpecification'
        _spec = (db.getValue(_specPath) if db.exists(_specPath) else 'totalPressure')
        self._pressureSpecCombo.setCurrentIndex(
            max(0, self._pressureSpecCombo.findData(_spec or 'totalPressure')))

        self._turbulenceWidget.load()
        self._temperatureWidget.load()
        self._temperatureWidget.freezeProfileToConstant()
        self._volumeFractionWidget.load(self._xpath + '/volumeFractions')
        self._scalarsWidget.load(self._xpath + '/userDefinedScalars')
        self._speciesWidget.load(self._xpath + '/species')

    def _connectSignalsSlots(self):
        self._ui.ok.clicked.connect(self._accept)
