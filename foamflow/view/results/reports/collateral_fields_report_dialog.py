#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

import qasync
from PySide6.QtWidgets import QDialog

from foamflow.core_utils.collateral_fields import calculateCollateralField
from widgets.async_message_box import AsyncMessageBox
from widgets.progress_dialog import ProgressDialog

from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.base.field import AGE, HEAT_TRANSFER_COEFF, MACH_NUMBER, Q, TOTAL_PRESSURE, VORTICITY, WALL_HEAT_FLUX, WALL_SHEAR_STRESS, WALL_Y_PLUS
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.view.results.reports.report_definition_adapter import saveReportDefinitionOptions


from .collateral_fields_report_dialog_ui import Ui_CollateralFieldsReportDialog

logger = logging.getLogger(__name__)


class CollateralFieldsReportDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)

        self._ui = Ui_CollateralFieldsReportDialog()
        self._ui.setupUi(self)

        self._progressDialog = None

        isEnergeOn = ModelsDB.isEnergyModelOn()

        self._ui.age.setEnabled(not GeneralDB.isTimeTransient())
        self._ui.heatTransferCoefficient.setEnabled(isEnergeOn)
        self._ui.wallHeatFlux.setEnabled(isEnergeOn)
        self._ui.machNumber.setEnabled(isEnergeOn)
        # FF-0801: a greyed-out field says why and what enables it.
        if GeneralDB.isTimeTransient():
            self._ui.age.setToolTip(self.tr(
                'Age is computed on a steady case only. Set Time to Steady (Setup > General) to compute it.'))
        if not isEnergeOn:
            for box in (self._ui.heatTransferCoefficient, self._ui.wallHeatFlux, self._ui.machNumber):
                box.setToolTip(self.tr(
                    'Needs the temperature field: Energy is off. Turn Energy on (Setup > Models) '
                    'to compute it.'))

        self._connectSignalsSlots()

    def _connectSignalsSlots(self):
        self._ui.compute.clicked.connect(self._compute)

    @qasync.asyncSlot()
    async def _compute(self):
        saveReportDefinitionOptions(self)
        fields = []

        if self._ui.heatTransferCoefficient.isChecked():
            fields.append(HEAT_TRANSFER_COEFF)

        if self._ui.wallHeatFlux.isChecked():
            fields.append(WALL_HEAT_FLUX)

        if self._ui.age.isChecked():
            fields.append(AGE)

        if self._ui.machNumber.isChecked():
            fields.append(MACH_NUMBER)

        if self._ui.q.isChecked():
            fields.append(Q)

        if self._ui.totalPressure.isChecked():
            fields.append(TOTAL_PRESSURE)

        if self._ui.vorticity.isChecked():
            fields.append(VORTICITY)

        if self._ui.wallShearStress.isChecked():
            fields.append(WALL_SHEAR_STRESS)

        if self._ui.wallYPlus.isChecked():
            fields.append(WALL_Y_PLUS)

        if len(fields) == 0:
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Select Fields.'))
            return

        self._progressDialog = ProgressDialog(self, self.tr('Collateral Fields Calculation'))
        self._progressDialog.setLabelText(self.tr('Calculating Collateral Fields'))
        self._progressDialog.open()

        try:   # W2-C: an exception must not leave the progress dialog open
            if GeneralDB.isTimeTransient():
                rc = await calculateCollateralField(fields)
            else:
                rc = await calculateCollateralField(fields, [WorkflowAPIFacade.instance().get_latest_time()])
        except Exception as exc:  # noqa: BLE001
            logger.exception('collateral fields failed')
            self._progressDialog.abort(self.tr('Computing failed') + f': {str(exc)[:500]}')
            return

        if rc != 0:
            self._progressDialog.finish(self.tr('Computing failed'))
        elif GeneralDB.isTimeTransient():
            self._progressDialog.finish(self.tr('Collateral Fields hava been written into time folders!'))
        else:
            self._progressDialog.finish(self.tr('Collateral Fields hava been written into the last time folder!'))

    def applyReportDefinitionOptions(self, options: dict):
        widgets = self._optionWidgets()
        selected = {item for item in options.get('fields', '').split() if item}
        for key, widget in widgets.items():
            widget.setChecked(key in selected)

    def reportDefinitionOptions(self) -> dict:
        selected = [
            key for key, widget in self._optionWidgets().items()
            if widget.isChecked()
        ]
        return {'fields': ' '.join(selected)}

    def _optionWidgets(self):
        return {
            'heatTransferCoefficient': self._ui.heatTransferCoefficient,
            'wallHeatFlux': self._ui.wallHeatFlux,
            'age': self._ui.age,
            'machNumber': self._ui.machNumber,
            'Q': self._ui.q,
            'totalPressure': self._ui.totalPressure,
            'vorticity': self._ui.vorticity,
            'wallShearStress': self._ui.wallShearStress,
            'wallYPlus': self._ui.wallYPlus,
        }


# W4 D-1 (S-OVR): Compute refuses while the solver runs on this case -- the
# rule results().reports.compute applies (results_api._base.refuse_if_solver_running).
from foamflow.view.results.reports.d1_guard import guardComputeSlot  # noqa: E402

guardComputeSlot(CollateralFieldsReportDialog, '_compute', 'collateral report')


# GW.6 lane E (widget audit 2026-12-07, results/08, owner approved): the regrouped layout.
# Appended so no register-cited line moves (FF-H712); see report_regroup.py.
from foamflow.view.results.reports import report_regroup as _gw6Regroup  # noqa: E402

_gw6Regroup.install(CollateralFieldsReportDialog)
