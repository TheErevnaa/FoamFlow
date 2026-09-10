#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

logger = logging.getLogger(__name__)

import os
import uuid
from pathlib import Path
from typing import Optional

import qasync
from PySide6.QtWidgets import QDialog

from foamflow.base.constants import VectorComponent, FieldType
from foamflow.base.field import CollateralField, SpecieField, UserScalarField, Field
from foamflow.core_utils.collateral_fields import collateralFieldDict
from foamflow.openfoam.solver_field import getSolverFieldName, getSolverComponentName
from foamflow_core import utils
from foamflow_core.mesh import Bounds
from foamflow_core.run import runPostProcessUtility
from widgets.async_message_box import AsyncMessageBox
from widgets.progress_dialog import ProgressDialog
from widgets.rendering.point_widget import PointWidget
from widgets.selector_dialog import SelectorDialog

from foamflow.app import app
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
from foamflow.mesh.vtk_loader import isPointInDataSet
from foamflow.openfoam import parallel
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.services.results.active_pick_service import ActivePickService
from foamflow.openfoam.function_objects import FoDict
from foamflow.openfoam.function_objects.components import foComponentsReport
from foamflow.openfoam.function_objects.mag import foMagReport
from foamflow.openfoam.function_objects.patch_probes import foPatchProbesReport
from foamflow.openfoam.function_objects.probes import foProbesReport
from foamflow.openfoam.post_processing.post_file_reader import readPostFile
from foamflow.view.results.reports.report_export import attachExportButtons
from foamflow.view.results.reports.report_definition_adapter import saveReportDefinitionOptions
from foamflow.view.widgets.post_field_selector import loadFieldsComboBox, connectFieldsToComponents
from .point_report_dialog_ui import Ui_PointReportDialog


def _getRegionForPoint(coordinate: [float, float, float]) -> Optional[str]:
    for rname in coredb.CoreDB().getRegions():
        if isPointInDataSet(coordinate, app.internalMeshActor(rname).dataSet):
            return rname

    return None


class PointReportDialog(QDialog):
    TEXT_FOR_NONE_BOUNDARY = 'None'

    def __init__(self, parent):
        super().__init__(parent)

        self._ui = Ui_PointReportDialog()
        self._ui.setupUi(self)

        self._snapOntoBoundary = None
        self._lastRows = []

        self._renderingView = ActivePickService().view()
        self._bounds = (Bounds(*self._renderingView.getBounds())
                        if self._renderingView is not None else None)
        self._pointWidget = (PointWidget(self._renderingView)
                             if self._renderingView is not None else None)

        loadFieldsComboBox(self._ui.field)

        if self._pointWidget is not None:
            self._pointWidget.outlineOff()
            self._pointWidget.setBounds(self._bounds)
            self._pointWidget.pointMoved.connect(self._pointMoved)
        self.finished.connect(self._cleanupPointWidget)

        self._connectSignalsSlots()
        attachExportButtons(self, self._ui.horizontalLayout_2,
                            self.tr('Export Point Report'),
                            self._exportHeaders, self._exportRows)

        self._load()

    def _connectSignalsSlots(self):
        self._ui.select.clicked.connect(self._selectSnapOntoBoundary)
        self._ui.coordinateX.editingFinished.connect(self._movePointWidget)
        self._ui.coordinateY.editingFinished.connect(self._movePointWidget)
        self._ui.coordinateZ.editingFinished.connect(self._movePointWidget)
        self._ui.compute.clicked.connect(self._compute)
        self._ui.close.clicked.connect(self._accept)

        connectFieldsToComponents(self._ui.field, self._ui.fieldComponent)

    def _load(self):
        self._ui.coordinateX.setText('0')
        self._ui.coordinateY.setText('0')
        self._ui.coordinateZ.setText('0')

        self._setSnapOntoBoundary(None)

        self._movePointWidget()
        if self._pointWidget is not None:
            self._pointWidget.on()

    @qasync.asyncSlot()
    async def _accept(self):
        self.accept()

    def _cleanupPointWidget(self, *_):
        if self._pointWidget is not None:
            self._pointWidget.close()
            self._pointWidget = None

    def _pointMoved(self, point):
        self._ui.coordinateX.setText(f'{point[0]:.9g}')
        self._ui.coordinateY.setText(f'{point[1]:.9g}')
        self._ui.coordinateZ.setText(f'{point[2]:.9g}')

    def _setSnapOntoBoundary(self, bcid):
        self._snapOntoBoundary = bcid
        if bcid is None:
            self._ui.snapOntoBoundary.setText(self.TEXT_FOR_NONE_BOUNDARY)
        else:
            self._ui.snapOntoBoundary.setText(BoundaryDB.getBoundaryText(bcid))

    def _selectSnapOntoBoundary(self):
        self._dialog = SelectorDialog(self, self.tr("Select Boundary"), self.tr("Select Boundary"),
                                      BoundaryDB.getBoundarySelectorItems(), self.TEXT_FOR_NONE_BOUNDARY)
        self._dialog.accepted.connect(self._snapOntoBoundaryChanged)
        self._dialog.open()

    def _snapOntoBoundaryChanged(self):
        self._setSnapOntoBoundary(self._dialog.selectedItem())

    def _movePointWidget(self):
        if self._pointWidget is None or self._bounds is None:
            return
        try:
            point = (
                float(self._ui.coordinateX.text()),
                float(self._ui.coordinateY.text()),
                float(self._ui.coordinateZ.text())
            )

            if self._bounds.includes(point):
                self._pointWidget.setPosition(*point)
                self._pointWidget.on()
            else:
                self._pointWidget.off()

        except Exception:
            logger.exception('Failed to parse point coordinates for point widget')
            self._pointWidget.off()

    @qasync.asyncSlot()
    async def _compute(self):
        saveReportDefinitionOptions(self)
        self._ui.compute.setEnabled(False)

        field: Field = self._ui.field.currentData()
        fieldComponent: VectorComponent = self._ui.fieldComponent.currentData()

        coordinate = [float(self._ui.coordinateX.text()),
                      float(self._ui.coordinateY.text()),
                      float(self._ui.coordinateZ.text())]

        rname = _getRegionForPoint(coordinate)
        if rname is None:
            await AsyncMessageBox().information(
                self, self.tr('Input Error'),
                self.tr('The point is not in the mesh.'))
            return

        seed = str(uuid.uuid4())

        foName = f'delete_me_{seed}_point'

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

        if field.type == FieldType.SCALAR:
            reportFieldName = solverFieldName

        else:  # FieldType.VECTOR
            if fieldComponent == VectorComponent.MAGNITUDE:
                functions['mag1'] = foMagReport(solverFieldName, rname)
            else:
                functions['components1'] = foComponentsReport(solverFieldName, rname)

            reportFieldName = getSolverComponentName(field, fieldComponent)

        self._ui.resultValue.setText('Calculating...')

        if self._snapOntoBoundary:
            boundary = BoundaryDB.getBoundaryName(self._snapOntoBoundary)
            functions[foName] = foPatchProbesReport(boundary, reportFieldName, coordinate, rname)
        else:
            functions[foName] = foProbesReport(reportFieldName, coordinate, rname)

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

        foFiles:  list[Path] = list(foPath.glob(f'**/{reportFieldName}'))

        if len(foFiles) < 1:
            progressDialog.abort(self.tr('Computing failed'))
            self._ui.resultValue.setText('0')
            self._ui.compute.setEnabled(True)

            return

        df = readPostFile(foFiles[0])

        result = str(df.iloc[0, 0])
        self._ui.resultValue.setText(result)
        self._lastRows = [[coordinate[0], coordinate[1], coordinate[2],
                           field.text,
                           getattr(fieldComponent, 'name', str(fieldComponent)),
                           self._ui.snapOntoBoundary.text(),
                           result]]

        utils.rmtree(foPath)

        progressDialog.finish(self.tr('Calculation Completed'))

        self._ui.compute.setEnabled(True)

    def _exportHeaders(self):
        return ['x', 'y', 'z', 'field', 'component', 'boundary', 'value']

    def _exportRows(self):
        return list(self._lastRows)

    def applyReportDefinitionOptions(self, options: dict):
        for key, widget in (('x', self._ui.coordinateX),
                            ('y', self._ui.coordinateY),
                            ('z', self._ui.coordinateZ)):
            if key in options:
                widget.setText(str(options[key]))
        self._setSnapOntoBoundary(options.get('snapBoundary') or None)
        self._setFieldCombo(self._ui.field, options.get('fieldCategory'),
                            options.get('fieldCodeName'))
        component = options.get('fieldComponent')
        if component:
            self._setComboByName(self._ui.fieldComponent, component)
        self._movePointWidget()

    def reportDefinitionOptions(self) -> dict:
        field: Field = self._ui.field.currentData()
        component = self._ui.fieldComponent.currentData()
        return {
            'x': self._ui.coordinateX.text(),
            'y': self._ui.coordinateY.text(),
            'z': self._ui.coordinateZ.text(),
            'snapBoundary': self._snapOntoBoundary or '',
            'fieldCategory': getattr(getattr(field, 'category', None), 'value', ''),
            'fieldCodeName': getattr(field, 'codeName', ''),
            'fieldComponent': getattr(component, 'name', str(component)),
        }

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
        for i in range(combo.count()):
            data = combo.itemData(i)
            if getattr(data, 'name', str(data)) == name:
                combo.setCurrentIndex(i)
                return
