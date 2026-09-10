# -*- coding: utf-8 -*-
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import os
from pathlib import Path
import uuid

import qasync
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from foamflow.base.report.report import FunctionObjectReportConfiguration, ReportManager
from foamflow.base.expression.expression import ExpressionManager
from foamflow.base.xml_helper import Vector
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.openfoam import parallel
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.openfoam.function_objects import FoDict
from foamflow.openfoam.function_objects.expression_resolver import (
    build_expression_function_objects,
    expression_field_name,
)
from foamflow.openfoam.function_objects.registry import get_function_object_registry
from foamflow.openfoam.function_objects.registry_report import build_registry_report_function_object
from foamflow.openfoam.solver_field import getAvailableFields, getSolverFieldName
from foamflow.view.results.reports.report_export import attachExportButtons
from foamflow.view.widgets.region_objects_selector import BoundariesSelector
from foamflow_core.run import runPostProcessUtility
from foamflow_core.pfloat import PFloat
from widgets.async_message_box import AsyncMessageBox


class FunctionObjectReportDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Function Object Report'))
        self._registry = get_function_object_registry()
        self._patches: list[str] = []
        self._expressionRefs: list[str] = []
        self._lastStatus = self.tr('Not run')
        self._dialog = None

        self._functionObject = QComboBox(self)
        self._functionObject.setObjectName('functionObject')
        self._savedReports = QComboBox(self)
        self._savedReports.setObjectName('savedReports')
        self._name = QLineEdit(self)
        self._name.setObjectName('name')
        self._region = QComboBox(self)
        self._region.setObjectName('region')
        self._fields = QLineEdit(self)
        self._fields.setObjectName('fields')
        self._fieldSelector = QComboBox(self)
        self._fieldSelector.setObjectName('fieldSelector')
        self._addField = QPushButton(self.tr('Add Field'), self)
        self._addField.setObjectName('addField')
        self._expressionSelector = QComboBox(self)
        self._expressionSelector.setObjectName('expressionSelector')
        self._addExpression = QPushButton(self.tr('Add Expression'), self)
        self._addExpression.setObjectName('addExpression')
        self._expressionRefsLabel = QLabel(self.tr('None'), self)
        self._direction = QLineEdit('1 0 0', self)
        self._direction.setObjectName('direction')
        self._layers = QLineEdit('3', self)
        self._layers.setObjectName('layers')
        self._patchesLabel = QLabel(self.tr('None'), self)
        self._selectPatches = QPushButton(self.tr('Select'), self)
        self._selectPatches.setObjectName('selectPatches')
        self._description = QLabel(self)
        self._description.setWordWrap(True)

        # Plan R3: standardized read-only preview of the generated function
        # object, so a no-code user can see what OpenFOAM will run.
        self._previewGroup = QGroupBox(self.tr('Generated Function Object (preview)'), self)
        _previewForm = QFormLayout(self._previewGroup)
        self._previewType = QLabel(self)
        self._previewRegion = QLabel(self)
        self._previewFields = QLabel(self)
        self._previewFields.setWordWrap(True)
        self._previewPatches = QLabel(self)
        self._previewPatches.setWordWrap(True)
        self._previewOutput = QLabel(self)
        self._previewOutput.setWordWrap(True)
        self._previewTiming = QLabel(self)
        _previewForm.addRow(self.tr('Type:'), self._previewType)
        _previewForm.addRow(self.tr('Region:'), self._previewRegion)
        _previewForm.addRow(self.tr('Fields:'), self._previewFields)
        _previewForm.addRow(self.tr('Patches:'), self._previewPatches)
        _previewForm.addRow(self.tr('Output path:'), self._previewOutput)
        _previewForm.addRow(self.tr('Write/control:'), self._previewTiming)

        self._compute = QPushButton(self.tr('Compute'), self)
        self._compute.setObjectName('compute')
        self._save = QPushButton(self.tr('Save'), self)
        self._save.setObjectName('save')
        self._delete = QPushButton(self.tr('Delete'), self)
        self._delete.setObjectName('delete')
        self._close = QPushButton(self.tr('Close'), self)
        self._close.setObjectName('close')

        self._loadFunctionObjects()
        self._loadRegions()
        self._loadFields()
        self._loadExpressions()
        self._loadSavedReports()

        patchLayout = QHBoxLayout()
        patchLayout.addWidget(self._patchesLabel, 1)
        patchLayout.addWidget(self._selectPatches)

        form = QFormLayout()
        form.addRow(self.tr('Saved'), self._savedReports)
        form.addRow(self.tr('Name'), self._name)
        form.addRow(self.tr('Function'), self._functionObject)
        form.addRow(self.tr('Region'), self._region)
        form.addRow(self.tr('Patches'), patchLayout)
        form.addRow(self.tr('Fields'), self._fields)
        fieldLayout = QHBoxLayout()
        fieldLayout.addWidget(self._fieldSelector, 1)
        fieldLayout.addWidget(self._addField)
        form.addRow(self.tr('Available Fields'), fieldLayout)
        expressionLayout = QHBoxLayout()
        expressionLayout.addWidget(self._expressionSelector, 1)
        expressionLayout.addWidget(self._addExpression)
        form.addRow(self.tr('Saved Expressions'), expressionLayout)
        form.addRow(self.tr('Expression Fields'), self._expressionRefsLabel)
        form.addRow(self.tr('Direction'), self._direction)
        form.addRow(self.tr('Layers'), self._layers)

        group = QGroupBox(self.tr('Report'), self)
        group.setLayout(form)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self._save)
        buttons.addWidget(self._delete)
        buttons.addWidget(self._compute)
        buttons.addWidget(self._close)
        attachExportButtons(self, buttons,
                            self.tr('Export Function Object Report'),
                            self._exportHeaders, self._exportRows,
                            insertIndex=3)

        layout = QVBoxLayout(self)
        layout.addWidget(group)
        layout.addWidget(self._description)
        layout.addWidget(self._previewGroup)
        layout.addLayout(buttons)

        self._region.currentIndexChanged.connect(self._updatePreview)
        self._fields.textChanged.connect(self._updatePreview)
        self._functionObject.currentIndexChanged.connect(self._updateFunctionObjectUi)
        self._savedReports.currentIndexChanged.connect(self._savedReportChanged)
        self._addField.clicked.connect(self._addSelectedField)
        self._addExpression.clicked.connect(self._addSelectedExpression)
        self._selectPatches.clicked.connect(self._selectBoundaries)
        self._save.clicked.connect(self._saveReport)
        self._delete.clicked.connect(self._deleteReport)
        self._compute.clicked.connect(self._computeReport)
        self._close.clicked.connect(self.close)
        self._updateFunctionObjectUi()

    def _loadFunctionObjects(self):
        # Plan R2: group report-capable specs by category with disabled header
        # rows, so the (previously flat) selector is discoverable. by_workflow
        # already returns specs sorted by (category, display_name).
        last_category = None
        first_real_index = None
        for spec in self._registry.by_workflow('report'):
            if not spec.writer_functions.get('report'):
                continue
            if spec.category != last_category:
                last_category = spec.category
                label = spec.category.replace('_', ' ').title()
                self._functionObject.addItem(f'── {label} ──')
                header = self._functionObject.model().item(self._functionObject.count() - 1)
                header.setEnabled(False)
            self._functionObject.addItem(spec.display_name, spec.key)
            if first_real_index is None:
                first_real_index = self._functionObject.count() - 1
        if first_real_index is not None:
            self._functionObject.setCurrentIndex(first_real_index)

    def _loadRegions(self):
        self._region.addItem('', '')
        if coredb.loaded():
            for rname in coredb.CoreDB().getRegions():
                self._region.addItem(rname or self.tr('Default Region'), rname)

    def _loadFields(self):
        try:
            for field in getAvailableFields():
                self._fieldSelector.addItem(field.text, getSolverFieldName(field))
        except Exception:
            logger.exception('Failed to load available fields, falling back to defaults')
            for fieldName in ['p', 'U', 'T']:
                self._fieldSelector.addItem(fieldName, fieldName)

    def _loadExpressions(self):
        self._expressionSelector.clear()
        for expression in ExpressionManager.getExpressions():
            self._expressionSelector.addItem(expression.name, expression)

    def _loadSavedReports(self):
        self._savedReports.blockSignals(True)
        self._savedReports.clear()
        self._savedReports.addItem(self.tr('New Report'), None)
        for report in ReportManager.getFunctionObjectReports():
            self._savedReports.addItem(report.name, report)
        self._savedReports.blockSignals(False)
        self._name.setText(ReportManager.newName())

    def _savedReportChanged(self):
        report = self._savedReports.currentData()
        if report is None:
            self._name.setText(ReportManager.newName())
            self._setExpressionRefs([])
            return
        self._name.setText(report.name)
        self._functionObject.setCurrentIndex(self._functionObject.findData(report.functionObjectKey))
        self._region.setCurrentIndex(max(0, self._region.findData(report.region)))
        self._fields.setText(' '.join(report.fields))
        self._setExpressionRefs(report.expressionRefs)
        self._direction.setText(' '.join(str(v) for v in report.direction.toFloatList()))
        self._layers.setText(str(report.layerCount))
        self._patches = report.patches
        self._patchesLabel.setText(', '.join(BoundaryDB.getBoundaryText(bcid) for bcid in self._patches)
                                   if self._patches else self.tr('None'))

    def _updateFunctionObjectUi(self):
        key = self._functionObject.currentData()
        if key is None:  # disabled category header
            return
        spec = self._registry.get(key)
        self._description.setText(spec.description)
        self._fields.setEnabled('fields' in spec.required_inputs or 'field' in spec.required_inputs)
        self._fieldSelector.setEnabled(self._fields.isEnabled())
        self._addField.setEnabled(self._fields.isEnabled())
        self._expressionSelector.setEnabled(self._fields.isEnabled())
        self._addExpression.setEnabled(self._fields.isEnabled())
        self._selectPatches.setEnabled('patches' in spec.required_inputs or 'patch' in spec.required_inputs)
        is_cut_layer = spec.key == 'cutLayerAverage'
        self._direction.setEnabled(is_cut_layer)
        self._layers.setEnabled(is_cut_layer)
        if self._fields.isEnabled() and not self._fields.text().strip():
            self._fields.setText('p')
        self._updatePreview()

    def _updatePreview(self):
        """Plan R3: refresh the read-only generated-function-object preview."""
        key = self._functionObject.currentData()
        if key is None:
            return
        spec = self._registry.get(key)
        self._previewType.setText(spec.type)
        region = self._region.currentData()
        self._previewRegion.setText(region or self.tr('Default Region'))
        fields = [f for f in self._fields.text().replace(',', ' ').split() if f]
        self._previewFields.setText(', '.join(fields) if fields else '—')
        patch_text = ', '.join(BoundaryDB.getBoundaryText(bcid) for bcid in self._patches)
        self._previewPatches.setText(patch_text or '—')
        self._previewOutput.setText(spec.output_path or '—')
        # Timing mirrors _timing_entries(report=True): writeTime for transient,
        # onEnd for steady.
        from foamflow.coredb.general_db import GeneralDB
        try:
            transient = GeneralDB.isTimeTransient()
        except Exception:
            transient = False
        self._previewTiming.setText('writeTime' if transient else 'onEnd')

    @qasync.asyncSlot()
    async def _computeReport(self):
        spec = self._registry.get(self._functionObject.currentData())
        patch_names = [BoundaryDB.getBoundaryName(bcid) for bcid in self._patches]
        fields = [item for item in self._fields.text().replace(',', ' ').split() if item]
        expressionFunctions, expressionFields = build_expression_function_objects(
            self._expressionRefs, self._region.currentData(), report=True)
        fields = fields + [field for field in expressionFields if field not in fields]
        direction = [float(item) for item in self._direction.text().replace(',', ' ').split()]
        if len(direction) != 3:
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Direction must contain 3 values.'))
            return

        if ('patches' in spec.required_inputs or 'patch' in spec.required_inputs) and not patch_names:
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Select Patches.'))
            return

        function_name = f'report_{uuid.uuid4()}'
        function_object = build_registry_report_function_object(
            spec.key,
            region=self._region.currentData(),
            patches=patch_names,
            fields=fields,
            direction=direction,
            layer_count=int(self._layers.text()),
        )
        if function_object is None:
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Unsupported report function.'))
            return

        functions = dict(expressionFunctions)
        functions[function_name] = function_object
        foDict = FoDict(function_name).build({'functions': functions})
        foDict.write()

        caseRoot = WorkflowAPIFacade.caseRoot()
        dictRelativePath = Path(os.path.relpath(foDict.fullPath(), caseRoot)).as_posix()
        # v13: foamPostProcess -solver <module>; legacy: <solver> -postProcess
        proc = await runPostProcessUtility('-latestTime', '-dict', str(dictRelativePath),
                                           parallel=parallel.getEnvironment(), cwd=caseRoot)
        rc = await proc.wait()
        foDict.fullPath().unlink(missing_ok=True)
        if rc != 0:
            self._lastStatus = self.tr('Failed')
            await AsyncMessageBox().warning(self, self.tr('Warning'), self.tr('Computing failed'))
            return

        self._lastStatus = self.tr('Completed')
        await AsyncMessageBox().information(self, self.tr('Report'), self.tr('Report function completed.'))

    def _exportHeaders(self):
        return ['key', 'value']

    def _exportRows(self):
        spec = self._registry.get(self._functionObject.currentData())
        rows = [
            ['name', self._name.text().strip()],
            ['function', spec.display_name],
            ['region', self._region.currentData()],
            ['patches', ', '.join(BoundaryDB.getBoundaryText(bcid)
                                  for bcid in self._patches)],
            ['fields', self._fields.text().strip()],
            ['expressions', self._expressionRefsLabel.text()],
            ['direction', self._direction.text().strip()],
            ['layers', self._layers.text().strip()],
            ['lastStatus', self._lastStatus],
        ]
        return rows

    def _currentReportConfig(self) -> FunctionObjectReportConfiguration:
        report = self._savedReports.currentData()
        direction = [float(item) for item in self._direction.text().replace(',', ' ').split()]
        data = report or FunctionObjectReportConfiguration.new(self._functionObject.currentData())
        data.name = self._name.text().strip() or ReportManager.newName()
        data.functionObjectKey = self._functionObject.currentData()
        data.region = self._region.currentData()
        data.patches = list(self._patches)
        data.fields = [item for item in self._fields.text().replace(',', ' ').split() if item]
        data.expressionRefs = list(self._expressionRefs)
        data.direction = Vector(*(PFloat(str(item)) for item in direction))
        data.layerCount = int(self._layers.text())
        return data

    def _missingRequiredInput(self):
        """Plan R2: required-input check shared by compute and save.

        Returns an error message string, or None when the current selection has
        all required inputs.
        """
        key = self._functionObject.currentData()
        if key is None:
            return self.tr('Select a function object.')
        spec = self._registry.get(key)
        fields = [f for f in self._fields.text().replace(',', ' ').split() if f]
        if ('fields' in spec.required_inputs or 'field' in spec.required_inputs) and not fields:
            return self.tr('Select at least one field.')
        if ('patches' in spec.required_inputs or 'patch' in spec.required_inputs) and not self._patches:
            return self.tr('Select patches.')
        return None

    def _saveReport(self):
        # Plan R2: gate save on required inputs (compute was already gated).
        message = self._missingRequiredInput()
        if message:
            QMessageBox.warning(self, self.tr('Input Error'), message)
            return
        data = self._currentReportConfig()
        if self._savedReports.currentData() is None:
            ReportManager.addFunctionObjectReport(data)
        else:
            ReportManager.updateFunctionObjectReport(data)
        self._loadSavedReports()
        self._savedReports.setCurrentIndex(self._savedReports.findText(data.name))

    def _deleteReport(self):
        report = self._savedReports.currentData()
        if report is None:
            return
        ReportManager.removeFunctionObjectReport(report.uuid)
        self._loadSavedReports()

    def _selectBoundaries(self):
        self._dialog = BoundariesSelector(self, self._patches)
        self._dialog.accepted.connect(self._boundariesChanged)
        self._dialog.open()

    def _addSelectedField(self):
        fieldName = self._fieldSelector.currentData()
        if not fieldName:
            return
        fields = [item for item in self._fields.text().replace(',', ' ').split() if item]
        if fieldName not in fields:
            fields.append(fieldName)
        self._fields.setText(' '.join(fields))

    def _addSelectedExpression(self):
        expression = self._expressionSelector.currentData()
        if expression is None:
            return
        ref = str(expression.uuid)
        if ref not in self._expressionRefs:
            self._expressionRefs.append(ref)
        fields = [item for item in self._fields.text().replace(',', ' ').split() if item]
        fieldName = expression_field_name(expression)
        if fieldName not in fields:
            fields.append(fieldName)
        self._fields.setText(' '.join(fields))
        self._updateExpressionRefsLabel()

    def _setExpressionRefs(self, refs: list[str]):
        self._expressionRefs = list(refs)
        self._updateExpressionRefsLabel()

    def _updateExpressionRefsLabel(self):
        expressions = {str(expression.uuid): expression.name for expression in ExpressionManager.getExpressions()}
        names = [expressions.get(ref, ref) for ref in self._expressionRefs]
        self._expressionRefsLabel.setText(', '.join(names) if names else self.tr('None'))

    def _boundariesChanged(self):
        self._patches = self._dialog.selectedItems()
        if not self._patches:
            self._patchesLabel.setText(self.tr('None'))
        else:
            self._patchesLabel.setText(', '.join(BoundaryDB.getBoundaryText(bcid) for bcid in self._patches))
        region = self._dialog.region()
        if region is not None:
            index = self._region.findData(region)
            if index >= 0:
                self._region.setCurrentIndex(index)
        self._updatePreview()
