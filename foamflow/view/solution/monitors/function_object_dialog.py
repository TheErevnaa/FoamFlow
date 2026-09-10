# -*- coding: utf-8 -*-
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import copy

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from foamflow.base.monitor.monitor import FunctionObjectMonitorConfiguration, MonitorManager
from foamflow.base.expression.expression import ExpressionManager
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.openfoam.function_objects.expression_resolver import expression_field_name
from foamflow.openfoam.function_objects.registry import get_function_object_registry
from foamflow.openfoam.solver_field import getAvailableFields, getSolverFieldName
from foamflow.view.widgets.region_objects_selector import BoundariesSelector
from foamflow_core.pfloat import PFloat


class FunctionObjectDialog(QDialog):
    def __init__(self, parent, function_object_key: str | None = None, uuid=None):
        super().__init__(parent)
        self._registry = get_function_object_registry()
        self._uuid = uuid
        self._initial_key = function_object_key
        self._isNew = uuid is None
        self._base = None
        self._patches: list[str] = []
        self._expressionRefs: list[str] = []
        self._dialog = None

        self.setWindowTitle(self.tr('Function Object Monitor'))

        self._name = QLineEdit(self)
        self._name.setObjectName('name')
        self._writeInterval = QLineEdit(self)
        self._writeInterval.setObjectName('writeInterval')
        self._functionObject = QComboBox(self)
        self._functionObject.setObjectName('functionObject')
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
        self._patchesLabel = QLabel(self)
        self._selectPatches = QPushButton(self.tr('Select'), self)
        self._selectPatches.setObjectName('selectPatches')
        self._description = QLabel(self)
        self._description.setWordWrap(True)

        self._loadFunctionObjects()
        self._loadRegions()
        self._loadFields()
        self._loadExpressions()

        patchLayout = QHBoxLayout()
        patchLayout.addWidget(self._patchesLabel, 1)
        patchLayout.addWidget(self._selectPatches)

        form = QFormLayout()
        form.addRow(self.tr('Name'), self._name)
        form.addRow(self.tr('Write Interval'), self._writeInterval)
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

        group = QGroupBox(self.tr('Monitor'), self)
        group.setLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)

        layout = QVBoxLayout(self)
        layout.addWidget(group)
        layout.addWidget(self._description)
        layout.addWidget(buttons)

        self._functionObject.currentIndexChanged.connect(self._updateFunctionObjectUi)
        self._addField.clicked.connect(self._addSelectedField)
        self._addExpression.clicked.connect(self._addSelectedExpression)
        self._selectPatches.clicked.connect(self._selectBoundaries)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

        self._load()

    def getID(self):
        return self._base.uuid

    def _loadFunctionObjects(self):
        for spec in self._registry.by_workflow('monitor'):
            if not spec.writer_functions.get('monitor'):
                continue
            self._functionObject.addItem(spec.display_name, spec.key)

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

    def _load(self):
        if self._isNew:
            key = self._initial_key or self._functionObject.currentData()
            data = MonitorManager.newFunctionObjectMonitor(key)
        else:
            data = MonitorManager.getFunctionObjectMonitor(self._uuid)
            self._functionObject.setEnabled(False)

        self._base = data.monitorBase
        self._name.setText(data.monitorBase.name)
        self._writeInterval.setText(data.monitorBase.writeInterval)
        self._functionObject.setCurrentIndex(self._functionObject.findData(data.functionObjectKey))
        self._region.setCurrentIndex(max(0, self._region.findData(data.region)))
        self._fields.setText(' '.join(data.fields))
        self._setExpressionRefs(data.expressionRefs)
        self._setPatches(data.patches)
        self._updateFunctionObjectUi()

    def _updateFunctionObjectUi(self):
        key = self._functionObject.currentData()
        spec = self._registry.get(key)
        self._description.setText(spec.description)

        needs_patches = 'patches' in spec.required_inputs or 'patch' in spec.required_inputs
        needs_fields = 'fields' in spec.required_inputs or 'field' in spec.required_inputs
        self._selectPatches.setEnabled(needs_patches)
        self._patchesLabel.setEnabled(needs_patches)
        self._fields.setEnabled(needs_fields)
        self._fieldSelector.setEnabled(needs_fields)
        self._addField.setEnabled(needs_fields)
        self._expressionSelector.setEnabled(needs_fields)
        self._addExpression.setEnabled(needs_fields)
        if needs_fields and not self._fields.text().strip():
            self._fields.setText('p')

    def _accept(self):
        name = self._name.text().strip()
        if not name:
            QMessageBox.information(self, self.tr('Input Error'), self.tr('Enter Monitor Name.'))
            return
        if name != self._base.name and MonitorManager.isExistingName(name):
            QMessageBox.information(self, self.tr('Input Error'), self.tr('Name "{0}" already exist.').format(name))
            return

        key = self._functionObject.currentData()
        spec = self._registry.get(key)
        needs_patches = 'patches' in spec.required_inputs or 'patch' in spec.required_inputs
        needs_fields = 'fields' in spec.required_inputs or 'field' in spec.required_inputs

        if needs_patches and not self._patches:
            QMessageBox.information(self, self.tr('Input Error'), self.tr('Select Patches.'))
            return
        fields = [item for item in self._fields.text().replace(',', ' ').split() if item]
        if needs_fields and not fields:
            QMessageBox.information(self, self.tr('Input Error'), self.tr('Enter Fields.'))
            return

        try:
            base = copy.deepcopy(self._base)
            base.name = name
            base.writeInterval = str(PFloat(self._writeInterval.text(), self.tr('Write Interval'),
                                            low=0, lowInclusive=False))
            data = FunctionObjectMonitorConfiguration(
                monitorBase=base,
                functionObjectKey=key,
                region=self._region.currentData(),
                patches=self._patches,
                fields=fields,
                expressionRefs=self._expressionRefs,
            )
            if self._isNew:
                MonitorManager.addFunctionObjectMonitor(data)
            else:
                MonitorManager.updateFunctionObjectMonitor(data)
        except ValueError as e:
            QMessageBox.information(self, self.tr('Input Error'), str(e))
            return

        self.accept()

    def _setPatches(self, patches: list[str]):
        self._patches = patches
        if not patches:
            self._patchesLabel.setText(self.tr('None'))
            return
        self._patchesLabel.setText(', '.join(BoundaryDB.getBoundaryText(bcid) for bcid in patches))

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
        self._setPatches(self._dialog.selectedItems())
        region = self._dialog.region()
        if region is not None:
            index = self._region.findData(region)
            if index >= 0:
                self._region.setCurrentIndex(index)
