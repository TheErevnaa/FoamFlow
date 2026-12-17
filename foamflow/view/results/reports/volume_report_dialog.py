#!/usr/bin/env python
# -*- coding: utf-8 -*-

# W2-A: case paths, the parallel environment and the dict come from report_runner
import uuid
# W2-A: case paths, the parallel environment and the dict come from report_runner

import qasync
from PySide6.QtWidgets import QDialog

# W2-A: case paths, the parallel environment and the dict come from report_runner
from foamflow_core.natural_name_uuid import uuidToNnstr
from foamflow.view.results.reports.report_runner import ReportError, errorText, firstValue, formatValue, runReport
from widgets.async_message_box import AsyncMessageBox
from widgets.progress_dialog import ProgressDialog
from widgets.selector_dialog import SelectorDialog

from foamflow.base.constants import FieldType, VectorComponent
from foamflow.base.field import CollateralField, Field, SpecieField, UserScalarField
from foamflow.coredb.cell_zone_db import CellZoneDB
from foamflow.coredb.monitor_db import MonitorDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
import logging
from foamflow.core_utils.collateral_fields import collateralFieldDict
# W2-A: case paths, the parallel environment and the dict come from report_runner
from foamflow.openfoam.function_objects.vol_field_value import volumeWeightingRefusal
from foamflow.openfoam.function_objects.components import foComponentsReport
from foamflow.openfoam.function_objects.mag import foMagReport
from foamflow.openfoam.function_objects.vol_field_value import VolumeReportType, VolumeType, foVolFieldValueReport
logger = logging.getLogger(__name__)
from foamflow.openfoam.solver_field import getSolverComponentName, getSolverFieldName
from foamflow.view.results.reports import report_units
from foamflow.view.results.reports.report_export import attachExportButtons
from foamflow.view.results.reports.report_definition_adapter import saveReportDefinitionOptions
from foamflow.view.widgets.post_field_selector import loadFieldsComboBox, connectFieldsToComponents
from .volume_report_dialog_ui import Ui_VolumeReportDialog


class VolumeReportDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)

        self._ui = Ui_VolumeReportDialog()
        self._ui.setupUi(self)

        self._volume = None
        self._lastRows = []

        for t in VolumeReportType:
            self._ui.reportType.addItem(MonitorDB.volumeReportTypeToText(t), t)

        loadFieldsComboBox(self._ui.fieldVariable)

        self._connectSignalsSlots()
        attachExportButtons(self, self._ui.horizontalLayout_3,
                            self.tr('Export Volume Report'),
                            self._exportHeaders, self._exportRows)

        self._load()

    def _connectSignalsSlots(self):
        # self._ui.reportType.currentIndexChanged.connect(self._updateInputFields)
        self._ui.select.clicked.connect(self._selectVolumes)
        self._ui.compute.clicked.connect(self._compute)
        self._ui.close.clicked.connect(self._accept)

        connectFieldsToComponents(self._ui.fieldVariable, self._ui.fieldComponent)

    def _load(self):
        pass

    @qasync.asyncSlot()
    async def _accept(self):
        self.accept()

    @qasync.asyncSlot()
    async def _compute(self):
        saveReportDefinitionOptions(self)
        self._ui.compute.setEnabled(False)

        reportType: VolumeReportType = self._ui.reportType.currentData()

        field: Field = self._ui.fieldVariable.currentData()
        fieldComponent: VectorComponent = self._ui.fieldComponent.currentData()

        if refusal := self._inputRefusal(reportType):
            await AsyncMessageBox().information(self, self.tr('Input Error'), refusal)
            self._ui.compute.setEnabled(True)
            return

        rname = CellZoneDB.getCellZoneRegion(self._volume)

        seed = uuidToNnstr(uuid.uuid4())
        foName = f'delete_me_{seed}_volume'

        functions = {}

        solverFieldName = getSolverFieldName(field)

        if isinstance(field, CollateralField):
            functions.update(collateralFieldDict([field], [rname]))  # FO for generating the collateral field

        elif isinstance(field, SpecieField):
            if field.codeName not in MaterialDB.getSpecies(RegionDB.getMaterial(rname)):
                await AsyncMessageBox().information(self, self.tr("Input Error"),
                                                    self.tr("The region where the material is configured does not contain selected surface."))
                self._ui.compute.setEnabled(True)
                return

        elif isinstance(field, UserScalarField):
            if rname != UserDefinedScalarsDB.getRegion(field.codeName):
                await AsyncMessageBox().information(self, self.tr("Input Error"),
                                                    self.tr("The region where the scalar field is configured does not contain selected surface."))
                self._ui.compute.setEnabled(True)
                return

        name = CellZoneDB.getCellZoneName(self._volume)
        if CellZoneDB.isRegion(name):
            volumeType = VolumeType.All
            volumeName = None
        else:
            volumeType = VolumeType.CELLZONE
            volumeName = name

        reportFieldName = solverFieldName
        if field.type == FieldType.SCALAR:
            functions[foName] = foVolFieldValueReport(volumeType, volumeName, solverFieldName, reportType, rname)

        else:  # FieldType.VECTOR
            if fieldComponent == VectorComponent.MAGNITUDE:
                functions['mag1'] = foMagReport(solverFieldName, rname)
            else:
                functions['components1'] = foComponentsReport(solverFieldName, rname)

            solverComponentName = getSolverComponentName(field, fieldComponent)
            reportFieldName = solverComponentName
            functions[foName] = foVolFieldValueReport(volumeType, volumeName, solverComponentName, reportType, rname)

        self._ui.resultValue.setText('Calculating...')

        progressDialog = ProgressDialog(self, self.tr('Volume Report'), openDelay=500)
        progressDialog.setLabelText(self.tr('Generating Report...'))
        progressDialog.open()

        try:
            # GFX-020/021: the standalone contract writes the dict OpenFOAM 13 runs, and
            # only what THIS run of `foName` wrote is read (a stale file never counts).
            output = await runReport(functions, foName)
            row = output.lastRow('volFieldValue.dat')
            value = firstValue(row)
        except Exception as e:
            if not isinstance(e, ReportError):
                logger.exception('volume report failed')
            progressDialog.abort(self.tr('Computing failed'))
            self._ui.resultValue.setText('')
            self._lastRows = []
            self._ui.compute.setEnabled(True)
            await AsyncMessageBox().warning(self, self.tr('Computing failed'), errorText(e))
            return

        # D-21: min/max-location types write `location (x y z)` and `cell`; show them.
        # D-27: every number stays a float so the export precision applies.
        location, cell = self._location(row)
        # GH U-2: shown by the display rule (kinematic pressure in Pa, °C ...)
        display = report_units.volumeDisplay(reportType, reportFieldName, rname)
        value = report_units.shown(value, display)
        self._ui.resultValue.setText(_resultText(value, location, cell, display))
        self._ui.resultValue.setToolTip(display.tooltip)
        self._lastRows = [[CellZoneDB.getCellZoneText(self._volume),
                           MonitorDB.volumeReportTypeToText(reportType) or reportType.value,
                           field.text,
                           getattr(fieldComponent, 'name', str(fieldComponent)),
                           value, *(location or (None, None, None)), cell, display.unit]]

        progressDialog.finish(self.tr('Calculation Completed'))

        self._ui.compute.setEnabled(True)

    def _inputRefusal(self, reportType):
        """Why Compute cannot run on the selection, or None (W1-A weighting gate)."""
        if not self._volume:
            return self.tr('Select Volume.')
        refusal = volumeWeightingRefusal(reportType)
        if refusal:
            return self.tr('This report type cannot run on this case: ') + refusal
        return None

    def _exportHeaders(self):
        """D-21: the location columns stay empty for the non-location report types."""
        return ['volume', 'reportType', 'field', 'component', 'value',
                'locationX', 'locationY', 'locationZ', 'cell', 'unit']

    def _exportRows(self):
        return list(self._lastRows)

    @staticmethod
    def _location(row):
        """((x, y, z), cell) of a min/max-location row, or (None, None)."""
        if 'location_x' not in row.index:
            return None, None
        cell = float(row['cell']) if 'cell' in row.index else None
        return tuple(float(row[f'location_{c}']) for c in 'xyz'), cell

    def _setVolume(self, volume):
        self._volume = volume
        self._ui.volume.setText(CellZoneDB.getCellZoneText(volume))

    def _selectVolumes(self):
        self._dialog = SelectorDialog(self, self.tr("Select Cell Zone"), self.tr("Select Cell Zone"),
                                      CellZoneDB.getCellZoneSelectorItems())
        self._dialog.open()
        self._dialog.accepted.connect(self._volumeChanged)

    def _volumeChanged(self):
        self._setVolume(self._dialog.selectedItem())

    def applyReportDefinitionOptions(self, options: dict):
        if options.get('volumeId'):
            self._setVolume(options.get('volumeId'))
        self._setComboByValue(self._ui.reportType, options.get('reportType'))
        self._setFieldCombo(self._ui.fieldVariable, options.get('fieldCategory'),
                            options.get('fieldCodeName'))
        self._setComboByName(self._ui.fieldComponent,
                             options.get('fieldComponent'))

    def reportDefinitionOptions(self) -> dict:
        field: Field = self._ui.fieldVariable.currentData()
        component = self._ui.fieldComponent.currentData()
        reportType = self._ui.reportType.currentData()
        return {
            'volumeId': self._volume or '',
            'reportType': getattr(reportType, 'value', str(reportType)),
            'fieldCategory': getattr(getattr(field, 'category', None), 'value', ''),
            'fieldCodeName': getattr(field, 'codeName', ''),
            'fieldComponent': getattr(component, 'name', str(component)),
        }

    @staticmethod
    def _setComboByValue(combo, value):
        if not value:
            return
        for i in range(combo.count()):
            data = combo.itemData(i)
            if getattr(data, 'value', str(data)) == value:
                combo.setCurrentIndex(i)
                return

    @staticmethod
    def _setFieldCombo(combo, category, codeName):
        if not category or not codeName:
            return
        for i in range(combo.count()):
            field = combo.itemData(i)
            if (getattr(getattr(field, 'category', None), 'value', '') == category
                    and getattr(field, 'codeName', '') == codeName):
                combo.setCurrentIndex(i)
                return

    @staticmethod
    def _setComboByName(combo, name):
        if not name:
            return
        for i in range(combo.count()):
            data = combo.itemData(i)
            if getattr(data, 'name', str(data)) == name:
                combo.setCurrentIndex(i)
                return



def _resultText(value, location, cell, display=None) -> str:
    """The displayed result: the value with its unit, and where a min/max-location
    type found it (D-21)."""
    text = formatValue(value) if display is None else report_units.withUnit(formatValue(value), display)
    if location is None:
        return text
    where = ' '.join(formatValue(c) for c in location)
    return f'{text} at ({where})' + ('' if cell is None else f', cell {int(cell)}')


from foamflow.coredb.material_db import MaterialDB  # noqa: E402


# W4 D-1 (S-OVR): Compute refuses while the solver runs on this case -- the
# rule results().reports.compute applies (results_api._base.refuse_if_solver_running).
from foamflow.view.results.reports.d1_guard import guardComputeSlot  # noqa: E402

guardComputeSlot(VolumeReportDialog, '_compute', 'volume report')

# W4 REP D-1: a report dialog offers static pressure p next to p_rgh.
from foamflow.view.widgets.post_field_selector import loadReportFieldsComboBox as loadFieldsComboBox  # noqa: E402,F811


# ---------------------------------------------------------------------------
# FF-0464 (step 4 S4, 2026-11-20): Compute runs the operation results.reports.compute
# while the command layer serves the FoamFlow window (one code path with the
# Quantities page and a script); the dialog's own body is kept as _computeLocal and
# runs only without it.  The D-1 guard wraps the routed slot.  Appended at the
# end: the lines above are register-cited (FF-H712).
from foamflow.view.results.reports.surface_report_dialog import (  # noqa: E402
    computeThroughOperation, operationErrorText, reportCommandsServe, resultNumber)


def _operationLocation(result):
    """((x, y, z), cell) of the operation's min/max-location row, or (None, None):
    the same pair _location reads from the run's row."""
    headers = list(result.headers or ())
    row = result.rows[0]
    if 'Location x' not in headers:
        return None, None
    at = headers.index('Location x')
    location = tuple(float(c) for c in row[at:at + 3])
    cell = float(row[headers.index('Cell')]) if 'Cell' in headers else None
    return location, cell


_computeGuardedLocal = VolumeReportDialog._compute
VolumeReportDialog._computeLocal = _computeGuardedLocal.__wrapped__   # the D-1 guard and the own body


async def _computeThroughOperation(self):
    saveReportDefinitionOptions(self)
    self._ui.compute.setEnabled(False)
    reportType = self._ui.reportType.currentData()
    field = self._ui.fieldVariable.currentData()
    fieldComponent = self._ui.fieldComponent.currentData()
    if refusal := self._inputRefusal(reportType):
        await AsyncMessageBox().information(self, self.tr('Input Error'), refusal)
        self._ui.compute.setEnabled(True)
        return
    rname = CellZoneDB.getCellZoneRegion(self._volume)
    reportFieldName = (getSolverFieldName(field) if field.type == FieldType.SCALAR
                       else getSolverComponentName(field, fieldComponent))
    self._ui.resultValue.setText('Calculating...')
    progressDialog = ProgressDialog(self, self.tr('Volume Report'), openDelay=500)
    progressDialog.setLabelText(self.tr('Generating Report...'))
    progressDialog.open()
    try:
        result = await computeThroughOperation('volume', self.reportDefinitionOptions())
        value = resultNumber(result, 0, 1)
        location, cell = _operationLocation(result)
    except Exception as e:
        if not isinstance(e, ReportError):
            logger.info('volume report refused: %s', e)
        progressDialog.abort(self.tr('Computing failed'))
        self._ui.resultValue.setText('')
        self._lastRows = []
        self._ui.compute.setEnabled(True)
        await AsyncMessageBox().warning(self, self.tr('Computing failed'), operationErrorText(e))
        return
    # the operation's value is already shown by the display rule; its unit and
    # tooltip are the same rule's
    display = report_units.volumeDisplay(reportType, reportFieldName, rname)
    self._ui.resultValue.setText(_resultText(value, location, cell, display))
    self._ui.resultValue.setToolTip(display.tooltip)
    self._lastRows = [[CellZoneDB.getCellZoneText(self._volume),
                       MonitorDB.volumeReportTypeToText(reportType) or reportType.value,
                       field.text,
                       getattr(fieldComponent, 'name', str(fieldComponent)),
                       value, *(location or (None, None, None)), cell, display.unit]]
    progressDialog.finish(self.tr('Calculation Completed'))
    self._ui.compute.setEnabled(True)


async def _computeRouted(self, *_signalArgs):
    if not reportCommandsServe():
        return await VolumeReportDialog._computeLocal(self)
    return await _computeThroughOperation(self)


_computeRouted.__name__ = '_compute'
_computeRouted.__wrapped__ = _computeGuardedLocal
VolumeReportDialog._compute = qasync.asyncSlot()(_computeRouted)
guardComputeSlot(VolumeReportDialog, '_compute', 'volume report')


# GW.6 lane E (widget audit 2026-12-07, results/02, owner approved): the regrouped layout.
# Appended so no register-cited line moves (FF-H712); see report_regroup.py.
from foamflow.view.results.reports import report_regroup as _gw6Regroup  # noqa: E402

_gw6Regroup.install(VolumeReportDialog)


# R11.14 lane E (FF-1114h): the field list of this Results report is the foamPostProcess one (+ sigmaEq and the
# sigma components of a solidDisplacement region).  Appended so no register-cited line moves.
from foamflow.view.widgets.post_field_selector import loadPostProcessReportFieldsComboBox as loadFieldsComboBox  # noqa: E402,F811
