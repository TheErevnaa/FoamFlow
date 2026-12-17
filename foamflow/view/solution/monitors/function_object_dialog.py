# -*- coding: utf-8 -*-
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

from types import SimpleNamespace

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from foamflow.base.expression.expression import ExpressionManager
from foamflow.coredb import coredb  # noqa: F401 -- the region list reads it (commands/monitors/fo_rules.py regions)
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.commands.monitors import fo_rules, rules
from foamflow.commands.monitors.fo_rules import (  # noqa: F401 -- the keys the dialog's groups belong to
    AGE_KEY, AVERAGE_KEY, CUSTOM_KEY, MIN_MAX_KEY, RIGID_BODY_FORCES_KEY, STREAMLINE_KEY)
from foamflow.view.solution.monitors.fo_options_groups import AverageOptions, StreamLineGroup
from foamflow.view.solution.monitors.monitor_options import MonitorOptionsPanel
from foamflow.view.solution.monitors.write_control import addWriteControlRow
from foamflow.openfoam.function_objects.cadence import INTERVAL_FREE_CONTROLS
from foamflow.openfoam.function_objects import cloud_reports, generic_fo
from foamflow.view.solution.monitors.generic_fo_group import GenericFoGroup
from foamflow.openfoam.function_objects.expression_resolver import expression_field_name
from foamflow.openfoam.function_objects.registry import get_function_object_registry
from foamflow.view.widgets.region_objects_selector import BoundariesSelector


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
        # R2-fix5 GFOS: every function object can use every v13 write control
        self._writeControl = addWriteControlRow(SimpleNamespace(writeInterval=self._writeInterval))
        self._cadencePanel = MonitorOptionsPanel('generic', group)
        form.addRow(self._cadencePanel)
        self._cadencePanel.bindWriteControl(self._writeControl)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)

        self._customGroup = self._buildCustomGroup()
        self._averageGroup = self._buildAverageGroup()
        self._averageOptions = AverageOptions(self._averageGroup)  # R2-fix5 GFOS BFS-079
        self._averageGroup.layout().addWidget(self._averageOptions)
        self._minMaxGroup = self._buildMinMaxGroup()  # FA-RH2-8
        self._streamGroup = StreamLineGroup(self)  # R2-fix5 GFOS MA-040
        self._streamGroup.setVisible(False)
        self._rigidBodyGroup = self._buildRigidBodyGroup()
        self._ageGroup = self._buildAgeGroup()
        self._cloudGroup = self._buildCloudGroup()
        self._genericGroup = GenericFoGroup(self)  # R2-fix5 KFOS BFS-083/084

        layout = QVBoxLayout(self)
        layout.addWidget(group)
        layout.addWidget(self._customGroup)
        layout.addWidget(self._averageGroup)
        layout.addWidget(self._minMaxGroup)
        layout.addWidget(self._streamGroup)
        layout.addWidget(self._rigidBodyGroup)
        layout.addWidget(self._ageGroup)
        layout.addWidget(self._cloudGroup)
        layout.addWidget(self._genericGroup)
        layout.addWidget(self._description)
        layout.addWidget(buttons)

        self._functionObject.currentIndexChanged.connect(self._updateFunctionObjectUi)
        self._region.currentIndexChanged.connect(self._loadRigidBodies)
        self._rigidBody.currentIndexChanged.connect(self._rigidBodyChanged)
        self._addField.clicked.connect(self._addSelectedField)
        self._addExpression.clicked.connect(self._addSelectedExpression)
        self._selectPatches.clicked.connect(self._selectBoundaries)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

        self._load()

    def getID(self):
        return self._base.uuid

    def _loadFunctionObjects(self):
        # commands/monitors/fo_rules.py functions: the cloud reports after the rest, custom last (w3p4)
        for text, key in fo_rules.functions(self._initial_key, rigid=_anyRigidBodies):
            self._functionObject.addItem(text, key)

    def _loadRegions(self):
        # FA-RH2-7: no blank choice on a multi-region case (no region is region0, regionFunctionObject.C:55)
        for text, rname in fo_rules.regions():
            self._region.addItem(self.tr(text) if text else text, rname)

    def _loadFields(self):
        for text, name in fo_rules.available_fields():
            self._fieldSelector.addItem(text, name)

    def _loadExpressions(self):
        self._expressionSelector.clear()
        for expression in ExpressionManager.getExpressions():
            self._expressionSelector.addItem(expression.name, expression)

    def _setValues(self, v: dict):
        """Show ``v`` (the command's shape, commands/monitors/fo_rules.py values_of)."""
        self._name.setText(v['name'])
        self._writeInterval.setText(v['write_interval'])
        self._writeControl.setCurrentIndex(max(0, self._writeControl.findData(v['write_control'])))
        self._writeControl.currentIndexChanged.emit(self._writeControl.currentIndex())
        self._cadencePanel.setValues(v['cadence'])
        self._functionObject.setCurrentIndex(self._functionObject.findData(v['function_object']))
        self._region.setCurrentIndex(max(0, self._region.findData(v['region'])))
        self._fields.setText(v['fields'])
        if v['custom'].get('type'):
            self._customType.setCurrentText(v['custom']['type'])
        self._customEntries.setPlainText(v['custom'].get('entries', ''))
        self._prime2Mean.setChecked(bool(v['average'].get('prime2_mean')))
        self._averageOptions.setValues(v['average'])
        self._minMaxMode.setCurrentIndex(max(0, self._minMaxMode.findData(v['min_max_mode'])))
        self._streamGroup.setValues(v['streamline'])
        self._setExpressionRefs(v['expression_refs'])
        self._setPatches(list(v['patches']))
        self._loadRigidBodies()
        if v['rigid_body']:
            self._rigidBody.setCurrentIndex(max(0, self._rigidBody.findText(v['rigid_body'])))
        self._ageExecute.setCurrentIndex(max(0, self._ageExecute.findData(v['age']['execute_control'])))
        self._ageNCorr.setValue(int(v['age']['n_corr']))
        self._ageDiffusion.setChecked(bool(v['age']['diffusion']))
        self._setCloudValues(v['cloud'])
        self._genericGroup.setValues(v['function_object'], v['generic'])
        self._updateFunctionObjectUi()

    def _load(self):
        """The stored (or new) monitor into the widgets."""
        if self._isNew:
            data = fo_rules.new(self._initial_key or self._functionObject.currentData())
        else:
            data = self._storedMonitor(self._uuid)
            self._functionObject.setEnabled(False)

        self._base = data.monitorBase
        self._setValues(fo_rules.values_of(data))

    def _values(self) -> dict:
        """What the dialog shows, in the command's shape (texts as typed)."""
        return dict(
            function_object=self._functionObject.currentData(), name=self._name.text(),
            write_interval=self._writeInterval.text(), write_control=self._writeControl.currentData(),
            cadence=self._cadencePanel.values(),
            region=self._region.currentData(),
            patches=list(self._patches), fields=self._fields.text(), expression_refs=list(self._expressionRefs),
            custom={'type': self._customType.currentText(), 'entries': self._customEntries.toPlainText()},
            average={**self._averageOptions.values(), 'prime2_mean': self._prime2Mean.isChecked()},
            min_max_mode=self._minMaxMode.currentData(), streamline=self._streamGroup.values(),
            rigid_body=self._rigidBody.currentText(),
            age={'execute_control': self._ageExecute.currentData(), 'n_corr': self._ageNCorr.value(),
                 'diffusion': self._ageDiffusion.isChecked()},
            cloud=self._cloudValues(), generic=self._genericGroup.values())

    def _updateFunctionObjectUi(self):
        key = self._functionObject.currentData()
        self._description.setText(fo_rules.description(key))

        needs_patches, needs_fields = fo_rules.needs(key, self._cloudSelection.currentData())
        self._selectPatches.setEnabled(needs_patches)
        self._patchesLabel.setEnabled(needs_patches)
        self._fields.setEnabled(needs_fields)
        self._fieldSelector.setEnabled(needs_fields)
        self._addField.setEnabled(needs_fields)
        self._expressionSelector.setEnabled(needs_fields)
        self._addExpression.setEnabled(needs_fields)
        if needs_fields and not self._fields.text().strip():
            self._fields.setText(fo_rules.default_fields(key))
        self._customGroup.setVisible(key == CUSTOM_KEY)
        self._averageGroup.setVisible(key == AVERAGE_KEY)
        self._minMaxGroup.setVisible(key == MIN_MAX_KEY)
        self._streamGroup.setVisible(key == STREAMLINE_KEY)
        self._rigidBodyGroup.setVisible(key == RIGID_BODY_FORCES_KEY)
        self._ageGroup.setVisible(key == AGE_KEY)
        self._updateCloudUi(key)
        self._genericGroup.setKey(key if generic_fo.isGenericKey(key) else '')
        if key == RIGID_BODY_FORCES_KEY:
            self._rigidBodyChanged()
        own_cadence = fo_rules.own_cadence(key, self._ageExecute.currentData())  # these write at writeTime or their own
        self._writeControl.setEnabled(not own_cadence)
        self._cadencePanel.setEnabled(not own_cadence)
        self._writeInterval.setEnabled(not own_cadence and self._writeControl.currentData() not in INTERVAL_FREE_CONTROLS)

    def _accept(self):
        # the rules and the store: commands/monitors/fo_rules.py save (the check order and texts of this dialog)
        try:
            fo_rules.save(self._values(), self._base, self._isNew,
                          lambda key, fields, needs_fields, _region, _refs: self._refusal(key, fields, needs_fields))
        except rules.Refused as e:
            QMessageBox.information(self, self.tr(e.title), str(e))
            return

        self.accept()

    # R2-fix2 K: the Custom Function Object (any v13 type, entries typed as an
    # OpenFOAM dictionary; custom.py).
    def _buildCustomGroup(self):
        self._customType = QComboBox(self)
        self._customType.setObjectName('customType')
        self._customType.addItems(fo_rules.custom_types())
        self._customStarter = QComboBox(self)
        self._customStarter.setObjectName('customStarter')
        _makeStarterGroup(self)  # GW.7 n2: the starters v13 can run here, listed by group (file tail)
        self._useStarter = QPushButton(self.tr('Use Starter'), self)
        self._useStarter.setObjectName('useStarter')
        self._customEntries = QPlainTextEdit(self)
        self._customEntries.setObjectName('customEntries')
        self._customEntries.setPlaceholderText('writeControl writeTime;')
        self._useStarter.clicked.connect(self._applyStarter)

        starterLayout = QHBoxLayout()
        _addStarterCombos(self, starterLayout)
        starterLayout.addWidget(self._useStarter)
        form = QFormLayout()
        form.addRow(self.tr('Type'), self._customType)
        form.addRow(self.tr('v13 Template'), starterLayout)
        form.addRow(self.tr('Entries'), self._customEntries)
        group = QGroupBox(self.tr('Function Object'), self)
        group.setLayout(form)
        group.setVisible(False)
        return group

    # R2-fix2 K GG-024: fieldAverage's prime2Mean (field_statistics.py).
    def _buildAverageGroup(self):
        self._prime2Mean = QCheckBox(self.tr('Also average the fluctuations (prime2Mean)'), self)
        self._prime2Mean.setObjectName('prime2Mean')
        layout = QVBoxLayout()
        layout.addWidget(self._prime2Mean)
        group = QGroupBox(self.tr('Averaging'), self)
        group.setLayout(layout)
        group.setVisible(False)
        return group

    # FA-RH2-8: fieldMinMax mode (field_statistics.py; written by the v13 coded converter, control_dict_writers.py)
    def _buildMinMaxGroup(self):
        self._minMaxMode = QComboBox(self)
        self._minMaxMode.setObjectName('minMaxMode')
        for value, label in fo_rules.MIN_MAX_MODES:
            self._minMaxMode.addItem(self.tr(label), value)
        form = QFormLayout()
        form.addRow(self.tr('Vector fields'), self._minMaxMode)
        group = QGroupBox(self.tr('Min/Max'), self)
        group.setLayout(form)
        group.setVisible(False)
        return group

    # R2-fix2 K GG-265: the rigid body of a Rigid Body Forces monitor (rigid_body_forces.py).
    def _buildRigidBodyGroup(self):
        self._rigidBody = QComboBox(self)
        self._rigidBody.setObjectName('rigidBody')
        self._bodyPatches = {}
        form = QFormLayout()
        form.addRow(self.tr('Body'), self._rigidBody)
        group = QGroupBox(self.tr('Rigid Body'), self)
        group.setLayout(form)
        group.setVisible(False)
        return group

    # R2-fix3 T GG-353: the Age monitor's solve cadence, correctors and diffusion
    # (age.py; v13 age.C:118-125).
    def _buildAgeGroup(self):
        self._ageExecute = QComboBox(self)
        self._ageExecute.setObjectName('ageExecute')
        for value, label in fo_rules.AGE_EXECUTE:
            self._ageExecute.addItem(self.tr(label), value)
        self._ageNCorr = QSpinBox(self)
        self._ageNCorr.setObjectName('ageNCorr')
        self._ageNCorr.setRange(1, 1000)
        self._ageNCorr.setValue(5)  # DF-24: v13 age.C:118-122
        self._ageDiffusion = QCheckBox(self.tr('Diffusion'), self)
        self._ageDiffusion.setObjectName('ageDiffusion')
        self._ageDiffusion.setChecked(False)  # DF-25: v13 age.C:124
        self._ageExecute.currentIndexChanged.connect(self._updateFunctionObjectUi)
        form = QFormLayout()
        form.addRow(self.tr('Solve'), self._ageExecute)
        form.addRow(self.tr('Correctors'), self._ageNCorr)
        form.addRow(self._ageDiffusion)
        group = QGroupBox(self.tr('Age'), self)
        group.setLayout(form)
        group.setVisible(False)
        return group

    # R2-fix5 FO GG-796: the Cloud group (cloud_reports.py; v13 cloudFunctionObjects /
    # LagrangianFunctionObjects). The entries each report reads are cited there.
    def _buildCloudGroup(self):
        self._cloudName = QComboBox(self)
        self._cloudName.setObjectName('cloudName')
        self._cloudName.addItems(fo_rules.cloud_names())
        self._cloudSelection = QComboBox(self)
        self._cloudSelection.setObjectName('cloudSelection')
        for value, label in fo_rules.CLOUD_SELECTIONS:
            self._cloudSelection.addItem(self.tr(label), value)
        self._cloudSelectionName = QLineEdit(self)
        self._cloudSelectionName.setObjectName('cloudSelectionName')
        self._cloudWeights = QLineEdit(self)
        self._cloudWeights.setObjectName('cloudWeightFields')
        self._cloudNBins = QSpinBox(self)
        self._cloudNBins.setObjectName('cloudNBins')
        self._cloudNBins.setRange(1, 100000)
        self._cloudNBins.setValue(cloud_reports.DEFAULT_N_BINS)
        self._cloudSetFormat = QComboBox(self)
        self._cloudSetFormat.setObjectName('cloudSetFormat')
        self._cloudSetFormat.addItems(cloud_reports.SET_FORMATS)
        self._cloudOperation = QComboBox(self)
        self._cloudOperation.setObjectName('cloudOperation')
        self._cloudOperation.addItems(cloud_reports.OPERATIONS)
        self._cloudWriteLocation = QCheckBox(self.tr('Write the location'), self)
        self._cloudWriteLocation.setObjectName('cloudWriteLocation')
        self._cloudWriteTime = QCheckBox(self.tr('Write at write time'), self)
        self._cloudWriteTime.setObjectName('cloudWriteTime')
        self._cloudSelection.currentIndexChanged.connect(self._updateFunctionObjectUi)
        self._cloudForm = QFormLayout()
        form = self._cloudForm
        form.addRow(self.tr('Cloud'), self._cloudName)
        form.addRow(self.tr('Select Faces By'), self._cloudSelection)
        form.addRow(self.tr('Face Zone / Face Set'), self._cloudSelectionName)
        form.addRow(self.tr('Weight Fields'), self._cloudWeights)
        form.addRow(self.tr('Number of Bins'), self._cloudNBins)
        form.addRow(self.tr('Plot Format'), self._cloudSetFormat)
        form.addRow(self.tr('Operation'), self._cloudOperation)
        form.addRow(self._cloudWriteLocation)
        form.addRow(self._cloudWriteTime)
        group = QGroupBox(self.tr('Cloud Report'), self)
        group.setLayout(form)
        group.setVisible(False)
        return group

    def _updateCloudUi(self, key):
        self._cloudGroup.setVisible(key in cloud_reports.CLOUD_GROUP_KEYS)
        form = self._cloudForm
        form.setRowVisible(self._cloudSelection, key == 'cloudSurfaceDistribution')
        form.setRowVisible(self._cloudSelectionName, key == 'cloudSurfaceDistribution'
                           and self._cloudSelection.currentData() != 'patch')
        form.setRowVisible(self._cloudWeights, key in cloud_reports.FIELD_KEYS)
        form.setRowVisible(self._cloudNBins, key in cloud_reports.DISTRIBUTION_KEYS)
        form.setRowVisible(self._cloudSetFormat, key in cloud_reports.DISTRIBUTION_KEYS)
        form.setRowVisible(self._cloudOperation, key == 'LagrangianFieldValue')
        form.setRowVisible(self._cloudWriteLocation, key == 'LagrangianFieldValue')

    def _setCloudValues(self, c: dict):
        if c['cloud'] and self._cloudName.findText(c['cloud']) < 0:
            self._cloudName.addItem(c['cloud'])       # a stored cloud the case no longer has: shown, then refused
        self._cloudName.setCurrentIndex(max(0, self._cloudName.findText(c['cloud'])))
        self._cloudSelection.setCurrentIndex(max(0, self._cloudSelection.findData(c['selection'])))
        self._cloudSelectionName.setText(c['selection_name'])
        self._cloudWeights.setText(c['weight_fields'])
        self._cloudNBins.setValue(int(c['n_bins']))
        self._cloudSetFormat.setCurrentIndex(max(0, self._cloudSetFormat.findText(c['set_format'])))
        self._cloudOperation.setCurrentIndex(max(0, self._cloudOperation.findText(c['operation'])))
        self._cloudWriteLocation.setChecked(bool(c['write_location']))
        self._cloudWriteTime.setChecked(bool(c['write_time']))

    def _cloudValues(self) -> dict:
        return {'cloud': self._cloudName.currentText(), 'selection': self._cloudSelection.currentData(),
                'selection_name': self._cloudSelectionName.text(), 'weight_fields': self._cloudWeights.text(),
                'n_bins': self._cloudNBins.value(), 'set_format': self._cloudSetFormat.currentText(),
                'operation': self._cloudOperation.currentText(),
                'write_location': self._cloudWriteLocation.isChecked(), 'write_time': self._cloudWriteTime.isChecked()}

    def _loadRigidBodies(self):
        current = self._rigidBody.currentText()
        self._rigidBody.blockSignals(True)
        self._rigidBody.clear()
        self._bodyPatches = fo_rules.rigid_bodies(self._region.currentData())
        self._rigidBody.addItems(list(self._bodyPatches))
        self._rigidBody.setCurrentIndex(max(0, self._rigidBody.findText(current)))
        self._rigidBody.blockSignals(False)

    def _rigidBodyChanged(self):
        # the body's own patches, as the tutorials monitor them, unless patches were chosen;
        # FA-A29-5: patches still equal to the previous body's own follow the new body
        previous = list(self._bodyPatches.get(getattr(self, '_previousRigidBody', None), []))
        if self._functionObject.currentData() == RIGID_BODY_FORCES_KEY and (
                not self._patches or list(self._patches) == previous):
            self._setPatches(list(self._bodyPatches.get(self._rigidBody.currentText(), [])))
        self._previousRigidBody = self._rigidBody.currentText()

    def _applyStarter(self):
        foType, entries = fo_rules.starter(self._customStarter.currentText())
        self._customType.setCurrentText(foType)
        self._customEntries.setPlainText(entries)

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
        fields = fo_rules.words(self._fields.text())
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
        fields = fo_rules.words(self._fields.text())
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

    # A key with a `monitor_action` (probes, patchProbes, surfaceFieldValue,
    # volFieldValue, forces, forceCoeffs) belongs to its own dialog (Points,
    # Surfaces, Volumes, Forces), which supplies writer parameters this one
    # has no control for; saved from here, generation raised "Unknown
    # parameter ... for writer function". _loadFunctionObjects skips them.
    def _storedMonitor(self, uuid):
        """The stored monitor; one whose key left the combo still opens."""
        data = rules.stored('function_object', uuid)
        if self._functionObject.findData(data.functionObjectKey) < 0:
            self._functionObject.addItem(fo_rules.display_name(data.functionObjectKey), data.functionObjectKey)
        return data

    def _refusal(self, key, fields, needs_fields) -> str:
        """Why OK must not save these fields / this region, or '' (W4 MON-EXPR P-RMEX-22: a fieldMinMax
        monitor on a field the run cannot read is refused with the API's rule and message)."""
        return fo_rules.fields_refusal_of(key, fields, needs_fields, self._region.currentData(), self._expressionRefs)


def _anyRigidBodies() -> bool:
    return rules.any_rigid_bodies()  # GG-265 (commands/monitors/rules.py)


# --------------------------------------------------------------------------- #
# R-MW (one code path, 2026-11-18): OK stores through monitors.function_object.create /
# .edit, the operations an API client calls (the other monitor dialogs' route,
# monitor_routes.save). A refusal comes back with the operation's message in the same
# box. The former body stays as _acceptLocal. EOF override; no line above moves.
# --------------------------------------------------------------------------- #
def _FunctionObjectDialog_accept_routed(self):
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    values = self._values()
    params = dict(values, id=str(self._base.uuid))
    if not self._isNew:
        params.pop('function_object', None)     # the stored monitor's function object stays
    op = 'monitors.function_object.' + ('create' if self._isNew else 'edit')
    try:
        session().call(op, params)
    except CommandError as exc:
        QMessageBox.information(self, self.tr(rules.INPUT_ERROR), exc.message)
        return
    self.accept()


FunctionObjectDialog._acceptLocal = FunctionObjectDialog._accept
FunctionObjectDialog._accept = _FunctionObjectDialog_accept_routed


# GW.7 n2: 50 v13 templates are picked by group.  At the file tail so the lines the registers cite stay put.
def _makeStarterGroup(dialog):
    combo = dialog._customStarterGroup = QComboBox(dialog)
    combo.setObjectName('customStarterGroup')
    combo.addItem(dialog.tr('All templates'), '')
    for title in fo_rules.starter_groups():
        combo.addItem(dialog.tr(title), title)

    def listStarters(_=0):
        dialog._customStarter.clear()
        dialog._customStarter.addItems(fo_rules.starters(combo.currentData()))

    combo.currentIndexChanged.connect(listStarters)
    listStarters()


def _addStarterCombos(dialog, layout):
    layout.addWidget(dialog._customStarterGroup)
    layout.addWidget(dialog._customStarter, 1)


# FF-1117l (R11.15): on a new monitor the Write Control follows the chosen function object's default (writeTime for a
# field writer, commands/monitors/fo_rules.py default_write_control) until the user picks one. Appended so no
# register-cited line moves.
_updateFunctionObjectUiBefore1117l = FunctionObjectDialog._updateFunctionObjectUi


def _updateFunctionObjectUi1117l(self, *_signal_args):  # the original takes no argument; signals pass the index
    if self._isNew:
        if not getattr(self, '_writeControlWatched1117l', False):
            self._writeControlWatched1117l = True
            self._writeControl.activated.connect(lambda *_: setattr(self, '_writeControlChosen1117l', True))
        key = self._functionObject.currentData()
        if key and not getattr(self, '_writeControlChosen1117l', False):
            index = self._writeControl.findData(fo_rules.default_write_control(key))
            if index >= 0 and index != self._writeControl.currentIndex():
                self._writeControl.setCurrentIndex(index)
    return _updateFunctionObjectUiBefore1117l(self)


FunctionObjectDialog._updateFunctionObjectUi = _updateFunctionObjectUi1117l

