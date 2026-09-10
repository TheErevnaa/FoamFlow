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
from widgets.selector_dialog import SelectorDialog, SelectorItem

from foamflow.base.constants import FieldType, VectorComponent
from foamflow.base.field import VELOCITY, CollateralField, Field, SpecieField, UserScalarField
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.monitor_db import MonitorDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
from foamflow.core_utils.collateral_fields import collateralFieldDict
from foamflow.openfoam import parallel
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.openfoam.function_objects import FoDict
from foamflow.openfoam.function_objects.components import foComponentsReport
from foamflow.openfoam.function_objects.mag import foMagReport
from foamflow.openfoam.function_objects.surface_field_value import (SurfaceReportType, foSurfaceFieldValueReport,
                                                                    foSurfaceFieldValueSampledReport)
from foamflow.openfoam.function_objects.scaffold_sampled_surface import isScaffoldReportable, scaffoldSampledSurface
from foamflow.openfoam.post_processing.post_file_reader import readPostFile
from foamflow.openfoam.solver_field import getSolverComponentName, getSolverFieldName
from foamflow.view.results.reports.report_export import attachExportButtons
from foamflow.view.results.reports.report_definition_adapter import saveReportDefinitionOptions
from foamflow.view.widgets.post_field_selector import loadFieldsComboBox, connectFieldsToComponents

from .surface_report_dialog_ui import Ui_SurfaceReportDialog


class SurfaceReportDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)

        self._ui = Ui_SurfaceReportDialog()
        self._ui.setupUi(self)

        self._surface = None
        self._lastRows = []

        for t in SurfaceReportType:
            text: str = MonitorDB.surfaceReportTypeToText(t) or ''
            self._ui.reportType.addItem(text, t)

        loadFieldsComboBox(self._ui.field)

        self._ui.field.setCurrentIndex(0)

        field: Field = self._ui.field.currentData()
        if field.type == FieldType.VECTOR:
            self._ui.fieldComponent.setEnabled(True)
            self._ui.fieldComponent.setCurrentIndex(0)
        else:
            self._ui.fieldComponent.setEnabled(False)

        self._connectSignalsSlots()
        attachExportButtons(self, self._ui.horizontalLayout_2,
                            self.tr('Export Surface Report'),
                            self._exportHeaders, self._exportRows)

        self._load()

    def _connectSignalsSlots(self):
        self._ui.select.clicked.connect(self._selectSurface)
        self._ui.reportType.currentIndexChanged.connect(self._updateInputFields)
        self._ui.field.currentIndexChanged.connect(self._updateInputFields)
        self._ui.compute.clicked.connect(self._compute)
        self._ui.close.clicked.connect(self._accept)

        connectFieldsToComponents(self._ui.field, self._ui.fieldComponent)

    def _load(self):
        pass

    @qasync.asyncSlot()
    async def _accept(self):
        self.accept()

    @qasync.asyncSlot()
    async def _compute(self):
        saveReportDefinitionOptions(self)
        self._ui.compute.setEnabled(False)

        reportType: SurfaceReportType = self._ui.reportType.currentData()

        field: Field = self._ui.field.currentData()
        fieldComponent: VectorComponent = self._ui.fieldComponent.currentData()

        if not self._surface:
            await AsyncMessageBox().information(self, self.tr("Input Error"), self.tr("Select Surface."))
            self._ui.compute.setEnabled(True)
            return

        kind, ident = self._surface
        if kind == 'boundary':
            rname = BoundaryDB.getBoundaryRegion(ident)
        else:
            # A scaffold cut spans the internal mesh; report against the first
            # region (single-region cases). Multi-region selection is a TODO.
            regions = coredb.CoreDB().getRegions()
            rname = regions[0] if regions else ''

        seed = uuidToNnstr(uuid.uuid4())

        foName = f'delete_me_{seed}_surface'

        functions = {}

        if reportType == SurfaceReportType.MASS_FLOW_RATE:
            solverFieldName = 'phi'
            functions[foName] = self._makeReport(solverFieldName, reportType, rname)

        elif reportType == SurfaceReportType.VOLUME_FLOW_RATE:
            solverFieldName = 'U'
            functions[foName] = self._makeReport(solverFieldName, reportType, rname)

        else:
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

            if field.type == FieldType.SCALAR:
                functions[foName] = self._makeReport(solverFieldName, reportType, rname)

            else:  # FieldType.VECTOR
                if fieldComponent == VectorComponent.MAGNITUDE:
                    functions['mag1'] = foMagReport(solverFieldName, rname)
                else:
                    functions['components1'] = foComponentsReport(solverFieldName, rname)

                solverComponentName = getSolverComponentName(field, fieldComponent)
                functions[foName] = self._makeReport(solverComponentName, reportType, rname)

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

        foFiles:  list[Path] = list(foPath.glob('**/surfaceFieldValue.dat'))

        if len(foFiles) < 1:
            progressDialog.abort(self.tr('Computing failed'))
            self._ui.resultValue.setText('0')
            self._ui.compute.setEnabled(True)
            return

        df = readPostFile(foFiles[0])

        result = str(df.iloc[0, 0])
        self._ui.resultValue.setText(result)
        self._lastRows = [[self._surfaceLabel(),
                           MonitorDB.surfaceReportTypeToText(reportType) or reportType.value,
                           field.text,
                           getattr(fieldComponent, 'name', str(fieldComponent)),
                           result]]

        utils.rmtree(foPath)

        progressDialog.finish(self.tr('Calculation Completed'))

        self._ui.compute.setEnabled(True)

    def _exportHeaders(self):
        return ['surface', 'reportType', 'field', 'component', 'value']

    def _exportRows(self):
        return list(self._lastRows)

    def _setSurface(self, surface):
        self._surface = surface
        self._ui.surface.setText(self._surfaceLabel())

    def _surfaceLabel(self) -> str:
        if not self._surface:
            return ''
        kind, ident = self._surface
        if kind == 'boundary':
            return BoundaryDB.getBoundaryText(ident)
        return ScaffoldsDB().getScaffold(ident).name

    def _makeReport(self, fieldName, reportType, rname):
        """Build the surfaceFieldValue FO for the selected surface — a boundary
        patch, or a scaffold cut via an OpenFOAM sampledSurface."""
        kind, ident = self._surface
        if kind == 'boundary':
            return foSurfaceFieldValueReport(BoundaryDB.getBoundaryName(ident),
                                             fieldName, reportType, rname)
        scaffold = ScaffoldsDB().getScaffold(ident)
        sampled = scaffoldSampledSurface(scaffold)
        return foSurfaceFieldValueSampledReport(scaffold.name, sampled, fieldName,
                                                reportType, rname)

    def _selectSurface(self):
        items = [SelectorItem(item.label, item.text, ('boundary', item.data))
                 for item in BoundaryDB.getBoundarySelectorItems()]
        for scaffold in ScaffoldsDB().getScaffolds().values():
            if isScaffoldReportable(scaffold):
                items.append(SelectorItem(scaffold.name, scaffold.name,
                                          ('scaffold', scaffold.uuid)))
        self._dialog = SelectorDialog(self, self.tr("Select Surface"), self.tr("Select Surface"),
                                      items)
        self._dialog.accepted.connect(self._surfaceChanged)
        self._dialog.open()

    def _surfaceChanged(self):
        self._setSurface(self._dialog.selectedItem())

    def _updateInputFields(self):
        reportType: SurfaceReportType = self._ui.reportType.currentData()

        if reportType in [SurfaceReportType.MASS_FLOW_RATE, SurfaceReportType.VOLUME_FLOW_RATE]:
            self._ui.field.setEnabled(False)
            index = self._ui.field.findData(VELOCITY)
            self._ui.field.setCurrentIndex(index)

            self._ui.fieldComponent.setEnabled(False)
            index = self._ui.fieldComponent.findData(VectorComponent.MAGNITUDE)
            self._ui.fieldComponent.setCurrentIndex(index)

        else:
            self._ui.field.setEnabled(True)
            field: Field = self._ui.field.currentData()

            if field.type == FieldType.VECTOR:
                self._ui.fieldComponent.setEnabled(True)
            else:
                self._ui.fieldComponent.setEnabled(False)

    def applyReportDefinitionOptions(self, options: dict):
        kind = options.get('surfaceKind')
        ident = options.get('surfaceId')
        if kind and ident:
            if kind == 'scaffold':
                try:
                    ident = uuid.UUID(str(ident))
                except Exception:
                    pass
            self._setSurface((kind, ident))
        self._setComboByValue(self._ui.reportType, options.get('reportType'))
        self._setFieldCombo(self._ui.field, options.get('fieldCategory'),
                            options.get('fieldCodeName'))
        self._setComboByName(self._ui.fieldComponent,
                             options.get('fieldComponent'))
        self._updateInputFields()

    def reportDefinitionOptions(self) -> dict:
        field: Field = self._ui.field.currentData()
        component = self._ui.fieldComponent.currentData()
        kind, ident = self._surface if self._surface else ('', '')
        reportType = self._ui.reportType.currentData()
        return {
            'surfaceKind': kind,
            'surfaceId': str(ident),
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
