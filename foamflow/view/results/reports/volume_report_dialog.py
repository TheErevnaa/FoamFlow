#!/usr/bin/env python
# -*- coding: utf-8 -*-

import os
import uuid
from pathlib import Path

import qasync
from PySide6.QtWidgets import QDialog

from foamflow_core import utils
from foamflow_core.natural_name_uuid import uuidToNnstr
from foamflow_core.run import runPostProcessUtility
from widgets.async_message_box import AsyncMessageBox
from widgets.progress_dialog import ProgressDialog
from widgets.selector_dialog import SelectorDialog

from foamflow.base.constants import FieldType, VectorComponent
from foamflow.base.field import CollateralField, Field, SpecieField, UserScalarField
from foamflow.coredb.cell_zone_db import CellZoneDB
from foamflow.coredb.monitor_db import MonitorDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
from foamflow.openfoam import parallel
from foamflow.core_utils.collateral_fields import collateralFieldDict
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.openfoam.function_objects import FoDict
from foamflow.openfoam.function_objects.components import foComponentsReport
from foamflow.openfoam.function_objects.mag import foMagReport
from foamflow.openfoam.function_objects.vol_field_value import VolumeReportType, VolumeType, foVolFieldValueReport
from foamflow.openfoam.post_processing.post_file_reader import readPostFile
from foamflow.openfoam.solver_field import getSolverComponentName, getSolverFieldName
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

        if not self._volume:
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Select Volume.'))
            self._ui.compute.setEnabled(True)
            return

        rname = CellZoneDB.getCellZoneRegion(self._volume)

        seed = uuidToNnstr(uuid.uuid4())
        foName = f'delete_me_{seed}_volume'

        functions = {}

        solverFieldName = getSolverFieldName(field)

        if isinstance(field, CollateralField):
            functions.update(collateralFieldDict([field]))  # FO for generating the collateral field

        elif isinstance(field, SpecieField):
            if field.codeName not in RegionDB.getSecondaryMaterials(rname):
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

        if field.type == FieldType.SCALAR:
            functions[foName] = foVolFieldValueReport(volumeType, volumeName, solverFieldName, reportType, rname)

        else:  # FieldType.VECTOR
            if fieldComponent == VectorComponent.MAGNITUDE:
                functions['mag1'] = foMagReport(solverFieldName, rname)
            else:
                functions['components1'] = foComponentsReport(solverFieldName, rname)

            solverComponentName = getSolverComponentName(field, fieldComponent)
            functions[foName] = foVolFieldValueReport(volumeType, volumeName, solverComponentName, reportType, rname)

        self._ui.resultValue.setText('Calculating...')

        data = {
            'functions': functions
        }

        progressDialog = ProgressDialog(self, self.tr('Surface Report'), openDelay=500)
        progressDialog.setLabelText(self.tr('Generating Report...'))
        progressDialog.open()

        foDict = FoDict(f'delete_me_{seed}').build(data)
        foDict.write()

        caseRoot = WorkflowAPIFacade.caseRoot()
        dictRelativePath = Path(os.path.relpath(foDict.fullPath(), caseRoot)).as_posix()  # "as_posix()": OpenFOAM cannot handle double backward slash separators in parallel processing
        # v13: foamPostProcess -solver <module>; legacy: <solver> -postProcess
        proc = await runPostProcessUtility('-latestTime', '-dict', str(dictRelativePath), parallel=parallel.getEnvironment(), cwd=caseRoot)

        rc = await proc.wait()

        foDict.fullPath().unlink()

        if rc != 0:
            progressDialog.abort(self.tr('Computing failed'))
            self._ui.resultValue.setText('0')
            self._ui.compute.setEnabled(True)
            return

        foPath = WorkflowAPIFacade.instance().get_post_processing_path(rname) / foName

        foFiles: list[Path] = list(foPath.glob('**/volFieldValue.dat'))

        if len(foFiles) < 1:
            progressDialog.abort(self.tr('Computing failed'))
            self._ui.resultValue.setText('0')
            self._ui.compute.setEnabled(True)

            return

        df = readPostFile(foFiles[0])

        result = str(df.iloc[0, 0])
        self._ui.resultValue.setText(result)
        self._lastRows = [[CellZoneDB.getCellZoneText(self._volume),
                           MonitorDB.volumeReportTypeToText(reportType) or reportType.value,
                           field.text,
                           getattr(fieldComponent, 'name', str(fieldComponent)),
                           result]]

        utils.rmtree(foPath)

        progressDialog.finish(self.tr('Calculation Completed'))

        self._ui.compute.setEnabled(True)

    def _exportHeaders(self):
        return ['volume', 'reportType', 'field', 'component', 'value']

    def _exportRows(self):
        return list(self._lastRows)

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

