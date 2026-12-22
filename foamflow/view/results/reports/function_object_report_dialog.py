# -*- coding: utf-8 -*-
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

# W2-A: case paths, the parallel environment and the dict come from report_runner
# W2-A: case paths, the parallel environment and the dict come from report_runner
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
# W2-A: case paths, the parallel environment and the dict come from report_runner
# W2-A: case paths, the parallel environment and the dict come from report_runner
# W2-A: case paths, the parallel environment and the dict come from report_runner
from foamflow.openfoam.function_objects.expression_resolver import (
    build_expression_function_objects,
    expression_field_name,
)
from foamflow.openfoam.function_objects.registry import get_function_object_registry
from foamflow.openfoam.function_objects.registry_report import build_registry_report_function_object
from foamflow.openfoam.solver_field import getAvailableFields, getSolverFieldName
from foamflow.view.results.reports.report_export import attachExportButtons
from foamflow.view.widgets.region_objects_selector import BoundariesSelector
from foamflow.view.results.reports.report_runner import ReportError, errorText, formatValue, runReport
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
        form.addRow(self.tr('Expression Fields'), _expressionRefsRow(self))   # FA-A78-20: + Remove
        form.addRow(self.tr('Direction'), self._direction); from foamflow.view.widgets.xyz_boxes import replaceField; replaceField(self._direction, separator=' ')  # noqa: E702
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
        first_real_index, refused = None, _energyRefusedKeys()   # FA-RR1-5
        for spec in self._registry.by_workflow('report'):
            if not spec.writer_functions.get('report') or spec.key not in REPORT_BUILDER_KEYS or spec.key in refused:  # no builder -> 'Unsupported' after OK (E0-S4)
                continue
            if spec.category != last_category:
                last_category = spec.category
                label = spec.category.replace('_', ' ').title()
                self._functionObject.addItem(f'── {label} ──')
                from foamflow.view.widgets.combo_items import disableComboItem
                disableComboItem(self._functionObject, self._functionObject.count() - 1)
            self._functionObject.addItem(spec.display_name, spec.key)
            if first_real_index is None:
                first_real_index = self._functionObject.count() - 1
        if first_real_index is not None:
            self._functionObject.setCurrentIndex(first_real_index)

    def _loadRegions(self):
        self._region.addItem('', '')
        if coredb.loaded():
            for rname in CoreDBReader().getRegions():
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
        if self._fields.isEnabled() and _needsDefaultFields(spec.key, self._fields.text()):
            self._fields.setText(_defaultFields(spec.key))   # FA-A51-2: nuEff for Turbulence Fields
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
        message = self._missingRequiredInput()
        if message:
            await AsyncMessageBox().information(self, self.tr('Input Error'), message)
            return
        spec = self._registry.get(self._functionObject.currentData())
        patch_names = [BoundaryDB.getBoundaryName(bcid) for bcid in self._patches]
        fields = [item for item in self._fields.text().replace(',', ' ').split() if item]
        expressionFunctions, expressionFields = build_expression_function_objects(
            self._expressionRefs, self._region.currentData(), report=True)
        fields = fields + [field for field in expressionFields if field not in fields]
        direction = [float(item) for item in self._direction.text().replace(',', ' ').split()]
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
        self._compute.setEnabled(False)
        try:
            output = await runReport(functions, function_name, region=self._region.currentData() or None)
        except ReportError as e:
            self._lastStatus = self.tr('Failed')
            self._showResults(None)
            await AsyncMessageBox().warning(self, self.tr('Computing failed'), str(e))
            return
        except Exception as e:
            logger.exception('function object report failed')
            self._lastStatus = self.tr('Failed')
            await AsyncMessageBox().warning(self, self.tr('Computing failed'), errorText(e))
            return
        finally:
            self._compute.setEnabled(True)
        self._lastStatus = self.tr('Completed')
        self._showResults(output)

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
        return rows + self._resultRows()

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
        return self._invalidLayersOrDirectionMessage() or _blankRegionMessage(self) or self._regionMixMessage()

    def _saveReport(self):
        # Plan R2: gate save on required inputs (compute was already gated).
        message = self._missingRequiredInput()
        if message:
            QMessageBox.warning(self, self.tr('Input Error'), message)
            return
        data = self._currentReportConfig()
        if self._savedReports.currentData() is None:     # S6A: results.reports.fo_report_save
            _command('results.reports.fo_report_save', {'report': _reportDict(data), 'mode': 'add'})
        else:
            _command('results.reports.fo_report_save', {'report': _reportDict(data), 'mode': 'update'})
        self._loadSavedReports()
        self._savedReports.setCurrentIndex(self._savedReports.findText(data.name))

    def _deleteReport(self):
        report = self._savedReports.currentData()
        if report is None:
            return
        _command('results.reports.fo_report_delete', {'report_id': str(report.uuid), 'confirm': True})  # S6A: no question today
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

    # -- W2-A (GFX-027 / D-29): the report shows what the function object wrote --

    def _invalidLayersOrDirectionMessage(self):
        """Direction and layer count are parsed by compute AND save; reject bad text first."""
        try:
            direction = [float(item) for item in self._direction.text().replace(',', ' ').split()]
        except ValueError:
            return self.tr('Direction must contain 3 numbers, e.g. "1 0 0".')
        if len(direction) != 3:
            return self.tr('Direction must contain 3 values.')
        try:
            layers = int(self._layers.text().strip())
        except ValueError:
            return self.tr('Layers must be a whole number, e.g. 3.')
        if layers < 1:
            return self.tr('Layers must be at least 1.')
        return None

    def _regionMixMessage(self):
        """GFX-FU-019: one report runs in ONE region.  The region combo can be
        changed after patches were picked, and an expression keeps its own
        region; either would emit a report for one region over patches or a
        field of another, so the selection is refused before anything runs."""
        from foamflow.openfoam.function_objects.expression_resolver import expressions_by_uuid
        region = self._region.currentData() or ''
        shown = region or self.tr('Default Region')
        foreign = [f'{BoundaryDB.getBoundaryRegion(bcid) or ""}:{BoundaryDB.getBoundaryName(bcid)}'
                   for bcid in self._patches if (BoundaryDB.getBoundaryRegion(bcid) or '') != region]
        if foreign:
            return self.tr('The selected patches are not in region "{}": {}. '
                           'Select patches of that region, or change the region.').format(
                shown, ', '.join(foreign))
        foreign = [f'{expression.name} ({expression.region})'
                   for expression in expressions_by_uuid(self._expressionRefs)
                   if expression.region and expression.region != region]
        if foreign:
            return self.tr('The selected expressions are defined in another region than "{}": {}.').format(
                shown, ', '.join(foreign))
        return None

    def _showResults(self, output):
        """Fill the results table from a ReportOutput (None clears it)."""
        from PySide6.QtWidgets import QTableWidget, QTableWidgetItem
        rows = _outputRows(output) if output is not None else []
        if getattr(self, '_results', None) is None:
            self._results = QTableWidget(0, 3, self)
            self._results.setObjectName('results')
            self._results.setHorizontalHeaderLabels([self.tr('File'), self.tr('Quantity'), self.tr('Value')])
            self._results.horizontalHeader().setStretchLastSection(True)
            self.layout().insertWidget(self.layout().count() - 1, self._results)
        self._resultRowsData = rows
        self._results.setRowCount(len(rows))
        for row, (fileName, quantity, value) in enumerate(rows):
            for column, text in enumerate((fileName, quantity, formatValue(value))):
                self._results.setItem(row, column, QTableWidgetItem(text))
        self._results.resizeColumnsToContents()

    def _resultRows(self):
        return [[f'{fileName}: {quantity}', value]
                for fileName, quantity, value in getattr(self, '_resultRowsData', [])]


def _outputRows(output) -> list:
    """(file, quantity, value) rows: the last data row of every file the FO wrote.

    Time-series files give one row per column (float values, D-27); per-patch
    tables (yPlus.dat, wallShearStress.dat) give one row per patch and column.
    """
    rows = []
    for rel, df in sorted(output.frames.items()):
        if df.empty:
            rows.append((rel, 'no data rows', None))
            continue
        last = df.iloc[-1]
        rows.append((rel, 'Time', float(df.index[-1])))
        rows.extend((rel, str(column), float(value)) for column, value in last.items())
    for rel, (columns, tableRows) in sorted(output.tables.items()):
        for tableRow in tableRows:
            label = str(tableRow[0])
            rows.extend((rel, f'{label} {column}', value) for column, value in zip(columns[1:], tableRow[1:]))
    for rel, reason in sorted(output.unread.items()):
        rows.append((rel, 'not read', reason))
    if output.writtenFields:
        rows.append(('fields written', ', '.join(output.writtenFields), None))
    return rows


from foamflow.coredb.coredb_reader import CoreDBReader  # noqa: E402  W3-B


def _blankRegionMessage(dialog) -> str | None:
    """GFX-FU-033: the blank region entry means the default (unnamed) region.
    A multi-region case has none, and v13 would run the report on a
    `region0` mesh that does not exist, so a region must be chosen.  Defined
    at the end of the module so the lines the register cites stay put."""
    if dialog._region.currentData():
        return None
    try:
        regions = CoreDBReader().getRegions()
    except Exception:
        return None
    if regions and '' not in regions:
        return dialog.tr('Select a region.')
    return None


from foamflow.openfoam.function_objects.registry_report import REPORT_BUILDER_KEYS  # noqa: E402


# ---------------------------------------------------------------------------
# W4 REP unique report names (S-OVR at EOF): ReportManager now refuses a
# name another saved report uses; the Save button shows that refusal
# instead of letting it escape the Qt slot.
_w4OriginalSaveReport = FunctionObjectReportDialog._saveReport


def _w4SaveReport(self):
    from foamflow.base.report.report import DuplicateReportName
    try:
        return _w4OriginalSaveReport(self)
    except DuplicateReportName as exc:
        QMessageBox.warning(self, self.tr('Input Error'), str(exc))
        return None


_w4SaveReport.__wrapped__ = _w4OriginalSaveReport
FunctionObjectReportDialog._saveReport = _w4SaveReport


# W4 D-1 (S-OVR): Compute refuses while the solver runs on this case -- the
# rule results().reports.compute applies (results_api._base.refuse_if_solver_running).
from foamflow.view.results.reports.d1_guard import guardComputeSlot  # noqa: E402

guardComputeSlot(FunctionObjectReportDialog, '_computeReport', 'function object report')

# W4 REP D-1: a report dialog offers static pressure p next to p_rgh.
from foamflow.openfoam.solver_field import reportFields as getAvailableFields  # noqa: E402,F811

# W4 REP D-2: a fieldMinMax field the run cannot read (it would report 0) is
# refused before the run, by name, on compute and on save alike.
_missingRequiredInputAnyField = FunctionObjectReportDialog._missingRequiredInput


def _missingRequiredInputReadable(self):
    message = _missingRequiredInputAnyField(self)
    if not message:     # FA-A51-2: Turbulence Fields takes turbulence names only
        from foamflow.openfoam.function_objects.registry import fields_refusal
        message = fields_refusal(self._functionObject.currentData() or '',
                                 [f for f in self._fields.text().replace(',', ' ').split() if f]) or None
    if message or self._functionObject.currentData() != 'fieldMinMax':
        return message
    from foamflow.services.results_api import _quantity as qc
    fields = [f for f in self._fields.text().replace(',', ' ').split() if f]
    made = build_expression_function_objects(self._expressionRefs, self._region.currentData(), report=True)[1]
    try:
        qc.checkMinMaxFields(fields, made)
    except qc.QuantityRefusal as exc:
        return str(exc)
    return None


FunctionObjectReportDialog._missingRequiredInput = _missingRequiredInputReadable


# W4 REP Phase F: renaming a saved report here (edit Name, Save) refuses an
# empty name the way results().reports.rename does ('a report name is
# required'); before, a blank Name silently renamed the report to a generated
# 'report-N'.  A NEW report with a blank Name still takes the generated name,
# as reports.create does.
_saveReportAnyName = FunctionObjectReportDialog._saveReport


def _saveReportNamed(self):
    if self._savedReports.currentData() is not None and not self._name.text().strip():
        QMessageBox.warning(self, self.tr('Input Error'), self.tr('a report name is required'))
        return None
    return _saveReportAnyName(self)


_saveReportNamed.__wrapped__ = _saveReportAnyName
FunctionObjectReportDialog._saveReport = _saveReportNamed


# W4 REP Phase F: the dialog's expression function objects are the planner's
# (the EXP closure once MON-EXPR registers it, _quantity.expressionFunctions),
# and an expressionRef naming no expression is refused, by id, on compute and
# save -- as results().reports and the Quantities form refuse it.
from foamflow.services.results_api._quantity import expressionFunctions as build_expression_function_objects  # noqa: E402,F811

_missingRequiredInputAnyExpression = FunctionObjectReportDialog._missingRequiredInput


def _missingRequiredInputKnownExpressions(self):
    from foamflow.services.results_api import _quantity as qc
    missing = qc.missingExpressionRefs(self._expressionRefs)
    if missing:
        return str(qc.ExpressionRefRefusal(missing))
    return _missingRequiredInputAnyExpression(self)


FunctionObjectReportDialog._missingRequiredInput = _missingRequiredInputKnownExpressions


# P3 REP-09: a saved Results-workspace definition (kind 'functionObject') is
# applied when the dialog opens and written back on Compute, as the force and
# surface dialogs do (report_definition_adapter).  The options are the
# Quantities form's (quantities_page._foOptions): key, region, patches (bcids),
# fields, expressionRefs, dirX/dirY/dirZ, layerCount.
from foamflow.view.results.reports.report_definition_adapter import saveReportDefinitionOptions  # noqa: E402


def _applyReportDefinitionOptions(self, options: dict):
    key = options.get('key') or options.get('functionObjectKey')
    if key:
        index = self._functionObject.findData(key)
        if index >= 0:
            self._functionObject.setCurrentIndex(index)
    if 'region' in options:
        self._region.setCurrentIndex(max(0, self._region.findData(options.get('region') or '')))
    patches = options.get('patches')
    if patches is not None:
        self._patches = [str(p) for p in (patches.split() if isinstance(patches, str) else patches) if p]
        self._patchesLabel.setText(', '.join(BoundaryDB.getBoundaryText(bcid) for bcid in self._patches)
                                   if self._patches else self.tr('None'))
    fields = options.get('fields')
    if fields is not None:
        self._fields.setText(fields if isinstance(fields, str) else ' '.join(fields))
    refs = options.get('expressionRefs')
    if refs is not None:
        self._setExpressionRefs(refs.split() if isinstance(refs, str) else list(refs))
    direction = [options.get(k) for k in ('dirX', 'dirY', 'dirZ')]
    if all(v not in (None, '') for v in direction):
        self._direction.setText(' '.join(str(v) for v in direction))
    elif options.get('direction'):
        value = options['direction']
        self._direction.setText(value if isinstance(value, str) else ' '.join(str(v) for v in value))
    if options.get('layerCount') not in (None, ''):
        self._layers.setText(str(options['layerCount']))
    self._updatePreview()


def _reportDefinitionOptions(self) -> dict:
    direction = self._direction.text().replace(',', ' ').split()
    direction = (direction + ['', '', ''])[:3] if len(direction) <= 3 else [' '.join(direction), '', '']
    return {'key': self._functionObject.currentData() or '',
            'region': self._region.currentData() or '',
            'patches': ' '.join(str(p) for p in self._patches),
            'fields': ' '.join(f for f in self._fields.text().replace(',', ' ').split() if f),
            'expressionRefs': ' '.join(self._expressionRefs),
            'dirX': direction[0], 'dirY': direction[1], 'dirZ': direction[2],
            'layerCount': self._layers.text().strip()}


FunctionObjectReportDialog.applyReportDefinitionOptions = _applyReportDefinitionOptions
FunctionObjectReportDialog.reportDefinitionOptions = _reportDefinitionOptions

_computeReportUnsaved = getattr(FunctionObjectReportDialog._computeReport, '__wrapped__',
                                FunctionObjectReportDialog._computeReport)


@qasync.asyncSlot()
async def _computeReportSaving(self, *_signalArgs):
    saveReportDefinitionOptions(self)   # the one save per Compute (D-25), as the force dialog
    return await _computeReportUnsaved(self)


_computeReportSaving.__name__ = '_computeReport'
setattr(_computeReportSaving, '_w4D1Guarded', True)
FunctionObjectReportDialog._computeReport = _computeReportSaving


def _defaultFields(key) -> str:
    """FA-A51-2: the Fields a function object starts with ('p'; Turbulence
    Fields, which v13 runs only on turbulence names: registry.DEFAULT_FIELDS)."""
    from foamflow.openfoam.function_objects.registry import DEFAULT_FIELDS
    return DEFAULT_FIELDS.get(key, 'p')


def _needsDefaultFields(key, text) -> bool:
    """FA-A51-2: Fields is empty, or holds what ``key`` cannot run (the 'p'
    left by another function object when Turbulence Fields is chosen)."""
    from foamflow.openfoam.function_objects.registry import fields_refusal
    fields = [f for f in str(text or '').replace(',', ' ').split() if f]
    return not fields or bool(fields_refusal(key, fields))


def _energyRefusedKeys():
    """FA-RR1-5: the report keys that need energy, on a case without it."""
    from foamflow.services.results_api._quantity import energyRefusedKeys
    return energyRefusedKeys()


def _expressionRefsRow(dialog):
    """FA-A78-20: the Expression Fields row: the linked expressions and a
    Remove button that unlinks them all and takes their fields out of Fields
    (before, only New Report cleared them and Compute merged them back in)."""
    from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget
    row = QWidget(dialog)
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(dialog._expressionRefsLabel, 1)
    remove = QPushButton(dialog.tr('Remove'), row)
    remove.setObjectName('removeExpressions')
    remove.clicked.connect(lambda: _removeExpressionRefs(dialog))
    layout.addWidget(remove)
    dialog._removeExpressions = remove
    return row


def _removeExpressionRefs(dialog):
    from foamflow.openfoam.function_objects.expression_resolver import expressions_by_uuid as _byUuid
    try:
        names = {expression_field_name(x) for x in _byUuid(dialog._expressionRefs)}
    except Exception:   # noqa: BLE001 - an expression already deleted: its ref goes anyway
        names = set()
    fields = [f for f in dialog._fields.text().replace(',', ' ').split() if f and f not in names]
    dialog._fields.setText(' '.join(fields))
    dialog._setExpressionRefs([])


# ---------------------------------------------------------------------------
# S6A (S6-1): Save and Delete write through the command layer
# (results.reports.fo_report_save / fo_report_delete), one transaction each.
# A refusal reaches the slot -- and the W4 wrapper above that shows a
# duplicate name -- as the store's own exception, as before.
def _command(op_id, params):
    from foamflow.commands import CommandError, session
    try:
        return session().call(op_id, params)
    except CommandError as exc:
        raise (exc.cause or exc) from None


def _reportDict(data) -> dict:
    """The report the dialog holds, as the operation's plain dict."""
    return {'uuid': str(data.uuid), 'name': data.name, 'functionObjectKey': data.functionObjectKey,
            'region': data.region, 'patches': list(data.patches), 'fields': list(data.fields),
            'expressionRefs': list(data.expressionRefs),
            'direction': [float(data.direction.x), float(data.direction.y), float(data.direction.z)],
            'layerCount': data.layerCount, 'lastValue': data.lastValue}


# ---------------------------------------------------------------------------
# FF-0452 (step 4 S4 phase 2, 2026-11-20): Compute runs the operation
# results.reports.compute while the command layer serves the FoamFlow window (one
# code path with the Quantities page and a script), as the flux, surface, volume
# and point dialogs do.  The operation's ReportResult carries the (file, quantity,
# value) rows of the run (``file_rows``, Time rows included), so the File /
# Quantity / Value table is the one the dialog fills from its own run.  The
# dialog's own body runs only without the command layer.  The one save per
# Compute (_computeReportSaving) stays in front of both.  Appended at the end:
# the lines above are register-cited (FF-H712).
from foamflow.view.results.reports.surface_report_dialog import (  # noqa: E402
    computeThroughOperation, operationErrorText, reportCommandsServe)

_showResultsOfOutput = FunctionObjectReportDialog._showResults


def _showResultRows(self, rows):
    """Fill the results table from (file, quantity, value) rows."""
    from PySide6.QtWidgets import QTableWidget, QTableWidgetItem
    rows = [tuple(r) for r in (rows or ())]
    if getattr(self, '_results', None) is None:
        self._results = QTableWidget(0, 3, self)
        self._results.setObjectName('results')
        self._results.setHorizontalHeaderLabels([self.tr('File'), self.tr('Quantity'), self.tr('Value')])
        self._results.horizontalHeader().setStretchLastSection(True)
        self.layout().insertWidget(self.layout().count() - 1, self._results)
    self._resultRowsData = rows
    self._results.setRowCount(len(rows))
    for row, (fileName, quantity, value) in enumerate(rows):
        for column, text in enumerate((fileName, quantity, formatValue(value))):
            self._results.setItem(row, column, QTableWidgetItem(text))
    self._results.resizeColumnsToContents()


def _showResultsOfOutputRows(self, output):
    """Fill the results table from a ReportOutput (None clears it)."""
    self._showResultRows(_outputRows(output) if output is not None else [])


_showResultsOfOutputRows.__name__ = '_showResults'
_showResultsOfOutputRows.__qualname__ = 'FunctionObjectReportDialog._showResults'
_showResultsOfOutputRows.__wrapped__ = _showResultsOfOutput
FunctionObjectReportDialog._showResultRows = _showResultRows
FunctionObjectReportDialog._showResults = _showResultsOfOutputRows

_computeReportLocal = _computeReportUnsaved


async def _computeReportThroughOperation(self):
    message = self._missingRequiredInput()
    if message:
        await AsyncMessageBox().information(self, self.tr('Input Error'), message)
        return
    self._compute.setEnabled(False)
    try:
        result = await computeThroughOperation('functionObject', self.reportDefinitionOptions())
    except Exception as e:
        logger.info('function object report refused: %s', e)
        self._lastStatus = self.tr('Failed')
        self._showResultRows([])
        await AsyncMessageBox().warning(self, self.tr('Computing failed'), operationErrorText(e))
        return
    finally:
        self._compute.setEnabled(True)
    self._lastStatus = self.tr('Completed')
    self._showResultRows(getattr(result, 'file_rows', ()) or ())


async def _computeReportRouted(self, *_signalArgs):
    if not reportCommandsServe():
        return await _computeReportLocal(self)
    return await _computeReportThroughOperation(self)


_computeReportRouted.__name__ = '_computeReport'
_computeReportRouted.__qualname__ = 'FunctionObjectReportDialog._computeReport'
_computeReportRouted.__wrapped__ = _computeReportLocal
_computeReportUnsaved = _computeReportRouted     # what _computeReportSaving awaits after its save


# GW.6 lane E (widget audit 2026-12-07, results/06, owner approved): the regrouped layout.
# Appended so no register-cited line moves (FF-H712); see report_regroup.py.
from foamflow.view.results.reports import report_regroup as _gw6Regroup  # noqa: E402

_gw6Regroup.install(FunctionObjectReportDialog)
