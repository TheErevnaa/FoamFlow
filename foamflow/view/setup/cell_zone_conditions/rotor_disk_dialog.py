# -*- coding: utf-8 -*-
"""Global rotorDisk editor launched from Cell Zone Conditions."""
import json

from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QMessageBox, QScrollArea, QVBoxLayout, QWidget)

from foamflow.coredb import coredb
from foamflow.openfoam.feature_availability import FeatureAvailability
from foamflow.view.setup.models.fvmodel_editor import FvModelEditor, FieldSpec
from foamflow.view.setup.models.rotor_disk_tables_widget import RotorDiskTablesWidget


class RotorDiskDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Rotor Disk (Rotating Machinery)'))
        self.resize(760, 700)

        outer = QVBoxLayout(self)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        content = QWidget(scroll)
        layout = QVBoxLayout(content)
        choices = []
        db = coredb.CoreDB()
        for region in db.getRegions():
            for _czid, name in db.getCellZones(region):
                label = f'{region}: {name}' if region else name
                choices.append((label, name))
        # FA-A34-4: generatedCellZone.C:100-105 takes `cellZone all` as the
        # whole mesh; the writer maps 'All' to it.
        choices.append((self.tr('All (whole mesh)'), 'All'))
        self._zoneValues = [value for _label, value in choices]

        fields = (
            FieldSpec('cellZone', 'Cell Zone', choices[0][1] if choices else '',
                      'combo', tuple(choices), 'rotorCellZone'),
            FieldSpec('nBlades', 'Number of Blades', '3', object_name='rotorNBlades'),
            FieldSpec('tipEffect', 'Tip Effect', '0.96', object_name='rotorTipEffect'),
            FieldSpec('inletFlowType', 'Inlet Flow Type', 'local', 'combo', (('Fixed', 'fixed'), ('Surface Normal', 'surfaceNormal'), ('Local', 'local')), 'rotorInletFlowType'),  # FA-RW1-5: rotorDisk.C:64-69
            FieldSpec('inletVelocity', 'Inlet Velocity', (0, 0, 0), 'vector', object_name='rotorInletVelocity'),
            FieldSpec('origin', 'Origin', (0, 0, 0), 'vector', object_name='rotorOrigin'),
            FieldSpec('axis', 'Axis', (0, 1, 0), 'vector', object_name='rotorAxis'),
            FieldSpec('refDirection', 'Reference Direction', (0, 0, 1), 'vector', object_name='rotorRefDirection'),
            FieldSpec('omega', 'Omega', '1000 [rpm]', object_name='rotorOmega'),
            FieldSpec('trimModel', 'Trim Model', 'fixedTrim', 'combo', (('Fixed Trim', 'fixedTrim'), ('Target Coefficient Trim', 'targetCoeffTrim')), 'rotorTrimModel'),  # FA-RW1-5: fixedTrim.H:65, targetCoeffTrim.H:150
            # fixedTrim blade pitch (degrees). v13 fixedTrim::read looks all
            # three up unconditionally, so they must be authorable.
            FieldSpec('theta0', 'Collective Pitch theta0 [deg]', '0', object_name='rotorTheta0'),
            FieldSpec('theta1c', 'Cyclic Pitch theta1c [deg]', '0', object_name='rotorTheta1c'),
            FieldSpec('theta1s', 'Cyclic Pitch theta1s [deg]', '0', object_name='rotorTheta1s'),
            FieldSpec('beta0', 'Coning Angle beta0 [deg]', '0', object_name='rotorBeta0'),
            FieldSpec('beta1c', 'Lateral Flapping beta1c [deg]', '0', object_name='rotorBeta1c'),
            FieldSpec('beta2s', 'Longitudinal Flapping beta2s [deg]', '0', object_name='rotorBeta2s'),
            FieldSpec('rhoRef', 'rhoRef', '', object_name='rotorRhoRef'),  # DF-19: empty, v13 has no default
            # AUD-141: no rotorDisk source file reads rhoInf (only rhoRef), so it is not offered.
            # SMC-026 (rotorDisk.C:296-381): auto derives origin/axis from the
            # cell zone and needs pointAbove; targetCoeffTrim body is YAML.
            FieldSpec('geometryMode', 'Geometry Mode', 'specified', 'combo',
                      (('Specified', 'specified'), ('Auto (from cell zone)', 'auto')),
                      'rotorGeometryMode'),
            FieldSpec('pointAbove', 'Point Above (auto mode)', '', object_name='rotorPointAbove'),
            # GAP-V04-69..82: targetCoeffTrim.C:223-250 keywords (trim model targetCoeffTrim).
            FieldSpec('targetCoeffTrim/useCoeffs', 'Target Trim: targets are coefficients (useCoeffs)',
                      True, 'bool', object_name='rotorTrimUseCoeffs'),
            FieldSpec('targetCoeffTrim/thrust', 'Target Trim: thrust (coefficient, or [N])', '0',
                      object_name='rotorTrimThrust'),
            FieldSpec('targetCoeffTrim/pitch', 'Target Trim: pitch moment (coefficient, or [N m])', '0',
                      object_name='rotorTrimPitch'),
            FieldSpec('targetCoeffTrim/roll', 'Target Trim: roll moment (coefficient, or [N m])', '0',
                      object_name='rotorTrimRoll'),
            FieldSpec('targetCoeffTrim/theta0Ini', 'Target Trim: initial collective pitch theta0Ini [deg]',
                      '0', object_name='rotorTrimTheta0Ini'),
            FieldSpec('targetCoeffTrim/theta1cIni', 'Target Trim: initial cyclic pitch theta1cIni [deg]',
                      '0', object_name='rotorTrimTheta1cIni'),
            FieldSpec('targetCoeffTrim/theta1sIni', 'Target Trim: initial cyclic pitch theta1sIni [deg]',
                      '0', object_name='rotorTrimTheta1sIni'),
            FieldSpec('targetCoeffTrim/calcFrequency', 'Target Trim: calculation frequency [time steps]',
                      '1', object_name='rotorTrimCalcFrequency'),
            FieldSpec('targetCoeffTrim/alpha', 'Target Trim: coefficient conversion alpha', '1',
                      object_name='rotorTrimAlpha'),
            FieldSpec('targetCoeffTrim/nIter', 'Target Trim: max iterations nIter (blank = 50)', '',
                      object_name='rotorTrimNIter', omit_blank=True),
            FieldSpec('targetCoeffTrim/tol', 'Target Trim: tolerance tol (blank = 1e-8)', '',
                      object_name='rotorTrimTol', omit_blank=True),
            FieldSpec('targetCoeffTrim/relax', 'Target Trim: relaxation relax (blank = 1)', '',
                      object_name='rotorTrimRelax', omit_blank=True),
            FieldSpec('targetCoeffTrim/dTheta', 'Target Trim: pitch perturbation dTheta [deg] (blank = 0.1)',
                      '', object_name='rotorTrimDTheta', omit_blank=True),
            FieldSpec('targetTrim', 'targetCoeffTrim body (YAML, replaces the Target Trim fields)', '',
                      object_name='rotorTargetTrim'),
            FieldSpec('inletNormalVelocity', 'Inlet Normal Velocity (surfaceNormal)', '', object_name='rotorInletNormalVelocity'),
            FieldSpec('UName', 'Velocity Field Name (blank = U)', '', object_name='rotorUName'),
        )
        self._editor = FvModelEditor(
            self.tr('Global Rotor Disk'), 'rotor_disk', 'rotorDisk', fields, content)
        self._editor.bind(
            self, enable_attr='_rotorEnable', fields={
                'cellZone': '_rotorCellZone', 'nBlades': '_rotorNBlades',
                'tipEffect': '_rotorTipEffect', 'inletFlowType': '_rotorInletFlowType',
                'inletVelocity': '_rotorInletVel', 'origin': '_rotorOrigin',
                'axis': '_rotorAxis', 'refDirection': '_rotorRefDir',
                'omega': '_rotorOmega', 'trimModel': '_rotorTrimModel',
                'rhoRef': '_rotorRhoRef',
                'geometryMode': '_rotorGeometryMode', 'pointAbove': '_rotorPointAbove',
                'targetTrim': '_rotorTargetTrim',
                'inletNormalVelocity': '_rotorInletNormalVelocity', 'UName': '_rotorUName'})
        # FF-0854 (owner decision 2026-12-02): the Deactivate button only unchecks Enable; OK saves
        # enabled=false through cell_zones.rotor_disk.set and Cancel discards it, as every other edit here.
        # cell_zones.rotor_disk.deactivate stays for the API.
        self._editor.deactivate_button.clicked.disconnect(self._editor.deactivate)
        self._editor.deactivate_button.clicked.connect(self._deactivate)
        layout.addWidget(self._editor)
        # FA-A34-4: a stored zone the mesh does not hold (the schema default
        # rotatingZone) is not offered; the first real zone is shown instead.
        stray = self._rotorCellZone.findData(self._rotorCellZone.currentData())
        if self._rotorCellZone.currentData() not in self._zoneValues and stray >= 0:
            self._rotorCellZone.removeItem(stray)
            self._rotorCellZone.setCurrentIndex(0)
        self._rotorTables = RotorDiskTablesWidget(content)
        layout.addWidget(self._rotorTables)
        self._rotorTables.setEnabled(self._rotorEnable.isChecked())
        self._rotorEnable.toggled.connect(self._rotorTables.setEnabled)
        layout.addStretch()
        scroll.setWidget(content)
        outer.addWidget(scroll)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        self._loadTables()

    @staticmethod
    def _json(text, default):
        try:
            return json.loads(text) if text else default
        except (TypeError, ValueError):
            return default

    def _loadTables(self):
        db = coredb.CoreDB()
        base = '/models/fvModels/rotorDisk'
        try:
            blade = self._json(db.getValue(base + '/blade'), [])
            profiles = self._json(db.getValue(base + '/profiles'), {})
        except LookupError:
            blade, profiles = [], {}
        self._rotorTables.setData(blade, profiles)

    def settings(self) -> dict:
        """The dialog's values, as the settings of cell_zones.rotor_disk.set."""
        values = {'enabled': self._editor.enable.isChecked(),
                  'blade': self._rotorTables.bladeData(), 'profiles': self._rotorTables.profilesData()}
        for spec in self._editor.field_specs:
            control = self._editor.controls[spec.key]
            if spec.kind == 'vector':
                values[spec.key] = [edit.text() for edit in control.edits]
            elif spec.kind == 'combo':
                values[spec.key] = control.currentData()
            elif spec.kind in ('bool', 'bool_yes'):
                values[spec.key] = control.isChecked()
            else:
                values[spec.key] = control.text()
        return values

    def _refusalLines(self, refusal):
        """AUD-108/120: the reasons an enabled rotor disk is refused, as the dialog words them."""
        return [self.tr('Select a cell zone of the mesh or All.') if error['field'] == 'settings.cellZone'
                else error['message'] for error in refusal.errors]

    def _accept(self):
        from foamflow.commands import session
        from foamflow.commands.errors import ValidationFailed
        try:
            session().call('cell_zones.rotor_disk.set', {'settings': self.settings()})
        except ValidationFailed as refusal:
            if refusal.details.get('reason') != 'rotor_disk_cannot_be_saved':
                raise       # a value the store refuses leaves the slot, as before (S3_PROGRESS.md defect)
            QMessageBox.warning(
                self, self.tr('Rotor Disk'),
                self.tr('Rotor Disk cannot be saved:') + chr(10) + chr(10).join(self._refusalLines(refusal)))
            return
        self.accept()

    def _deactivate(self):
        self._editor.enable.setChecked(False)
        self._editor.refresh_state()


# FF-0351: a mesh cell zone named All is the same value as the fixed
# "All (whole mesh)" item (the writer maps All to v13's `cellZone all`,
# generatedCellZone.C:100-105), so the combo keeps only the fixed item.
_initWithMeshAll = RotorDiskDialog.__init__


def _initOneAll(self, parent=None):
    _initWithMeshAll(self, parent)
    combo = self._rotorCellZone
    alls = [i for i in range(combo.count()) if combo.itemData(i) == 'All']
    if len(alls) > 1:
        selected = combo.currentData() == 'All'
        for i in reversed(alls[:-1]):
            combo.removeItem(i)
        if selected:
            combo.setCurrentIndex(combo.findData('All'))
    self._zoneValues = [v for v in self._zoneValues if v != 'All'] + ['All']


_initOneAll.__wrapped__ = _initWithMeshAll
RotorDiskDialog.__init__ = _initOneAll


# FF-0344: every refusal is shown and the dialog stays open: a value the store
# refuses (validation_failed without the reason) and a failed write
# (persistence_failed) as well as rotor_disk_cannot_be_saved.
_acceptCannotBeSavedOnly = RotorDiskDialog._accept


def _acceptShowingEveryRefusal(self):
    from foamflow.commands.errors import CommandError, ValidationFailed
    try:
        return _acceptCannotBeSavedOnly(self)
    except ValidationFailed as refusal:
        lines = self._refusalLines(refusal) or [str(refusal)]
        QMessageBox.warning(self, self.tr('Rotor Disk'),
                            self.tr('Rotor Disk cannot be saved:') + chr(10) + chr(10).join(lines))
    except CommandError as error:
        QMessageBox.warning(self, self.tr('Rotor Disk'),
                            self.tr('Rotor Disk could not be saved: {0}').format(error.cause or error))


_acceptShowingEveryRefusal.__wrapped__ = _acceptCannotBeSavedOnly
RotorDiskDialog._accept = _acceptShowingEveryRefusal


# GW.6 lane A (cellzones/02_rotor_disk, owner yes 2026-12-07; appended so no cited line moves).
# The 34-row list becomes Enable and Cell Zone above three tabs: Rotor & Geometry, Trim, Blade & Profiles.
# Rows are moved, not rebuilt: every control, objectName, legacy attribute and the settings() read stay; a row
# hidden by its selector (Geometry Mode, Inlet Flow Type, Trim Model) still loads and saves. DF-19: rhoRef starts
# empty; the placeholder names the density of the zone's region material.
from PySide6.QtWidgets import QFormLayout as _QFormLayout, QGroupBox as _QGroupBox, QLabel as _QLabel, \
    QTabWidget as _QTabWidget  # noqa: E402

_ROTOR_GROUPS = (
    ('rotorTabGeometry', 'Rotor & Geometry', (
        ('rotorGroupRotor', 'Rotor', ('nBlades', 'tipEffect', 'omega', 'rhoRef', 'UName')),
        ('rotorGroupGeometry', 'Geometry', ('geometryMode', 'origin', 'axis', 'refDirection', 'pointAbove')),
        ('rotorGroupInletFlow', 'Inlet Flow', ('inletFlowType', 'inletVelocity', 'inletNormalVelocity')),
        ('rotorGroupFlapping', 'Blade Flapping', ('beta0', 'beta1c', 'beta2s')))),
    ('rotorTabTrim', 'Trim', (
        ('rotorGroupTrimModel', '', ('trimModel',)),
        ('rotorGroupFixedTrim', 'Fixed Trim: Blade Pitch', ('theta0', 'theta1c', 'theta1s')),
        ('rotorGroupTargetTargets', 'Target Coefficient Trim: Targets',
         ('targetCoeffTrim/useCoeffs', 'targetCoeffTrim/thrust', 'targetCoeffTrim/pitch', 'targetCoeffTrim/roll')),
        ('rotorGroupTargetInitial', 'Target Coefficient Trim: Initial Pitch Angles',
         ('targetCoeffTrim/theta0Ini', 'targetCoeffTrim/theta1cIni', 'targetCoeffTrim/theta1sIni')),
        ('rotorGroupTargetSolver', 'Target Coefficient Trim: Trim Solver',
         ('targetCoeffTrim/calcFrequency', 'targetCoeffTrim/alpha', 'targetCoeffTrim/nIter',
          'targetCoeffTrim/tol', 'targetCoeffTrim/relax', 'targetCoeffTrim/dTheta')))),
)
# Row captions inside their titled group (the 'Target Trim:' prefix is the group title now).
_ROTOR_CAPTIONS = {
    'nBlades': 'Number of Blades', 'tipEffect': 'Tip Effect', 'omega': 'Omega', 'rhoRef': 'Reference Density rhoRef',
    'UName': 'Velocity Field Name', 'geometryMode': 'Geometry Mode', 'origin': 'Origin', 'axis': 'Axis',
    'refDirection': 'Reference Direction', 'pointAbove': 'Point Above', 'inletFlowType': 'Inlet Flow Type',
    'inletVelocity': 'Inlet Velocity', 'inletNormalVelocity': 'Inlet Normal Velocity',
    'beta0': 'Coning Angle beta0', 'beta1c': 'Lateral Flapping beta1c', 'beta2s': 'Longitudinal Flapping beta2s',
    'trimModel': 'Trim Model', 'theta0': 'Collective Pitch theta0', 'theta1c': 'Cyclic Pitch theta1c',
    'theta1s': 'Cyclic Pitch theta1s',
    'targetCoeffTrim/useCoeffs': 'Targets are coefficients (useCoeffs)',
    'targetCoeffTrim/thrust': 'Thrust (coefficient, or N)', 'targetCoeffTrim/pitch': 'Pitch moment (coefficient, or N m)',
    'targetCoeffTrim/roll': 'Roll moment (coefficient, or N m)',
    'targetCoeffTrim/theta0Ini': 'Collective pitch theta0Ini', 'targetCoeffTrim/theta1cIni': 'Cyclic pitch theta1cIni',
    'targetCoeffTrim/theta1sIni': 'Cyclic pitch theta1sIni',
    'targetCoeffTrim/calcFrequency': 'Calculation frequency', 'targetCoeffTrim/alpha': 'Coefficient conversion alpha',
    'targetCoeffTrim/nIter': 'Max iterations nIter', 'targetCoeffTrim/tol': 'Tolerance tol',
    'targetCoeffTrim/relax': 'Relaxation relax', 'targetCoeffTrim/dTheta': 'Pitch perturbation dTheta',
}
# Units after the field.
_ROTOR_UNITS = {'omega': 'rad/s or [rpm]', 'rhoRef': 'kg/m\u00b3', 'inletVelocity': 'm/s', 'origin': 'm',
                'pointAbove': 'm', 'inletNormalVelocity': 'm/s', 'beta0': 'deg', 'beta1c': 'deg', 'beta2s': 'deg',
                'theta0': 'deg', 'theta1c': 'deg', 'theta1s': 'deg', 'targetCoeffTrim/theta0Ini': 'deg',
                'targetCoeffTrim/theta1cIni': 'deg', 'targetCoeffTrim/theta1sIni': 'deg',
                'targetCoeffTrim/calcFrequency': 'time steps', 'targetCoeffTrim/dTheta': 'deg'}
# v13 defaults of the blank-means-absent rows, as placeholders (targetCoeffTrim.C:223-250), never filled in.
_ROTOR_PLACEHOLDERS = {'targetCoeffTrim/nIter': '50 (v13 default)', 'targetCoeffTrim/tol': '1e-8 (v13 default)',
                       'targetCoeffTrim/relax': '1 (v13 default)', 'targetCoeffTrim/dTheta': '0.1 (v13 default)',
                       'UName': 'U (v13 default)', 'pointAbove': '(x y z)'}


def _withUnit(parent, control, unit):
    from PySide6.QtWidgets import QHBoxLayout, QWidget
    host = QWidget(parent)
    row = QHBoxLayout(host)
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(control, 1)
    label = _QLabel(unit, host)
    label.setObjectName(f'{control.objectName() or "rotorField"}Unit')
    row.addWidget(label)
    return host


def _captionVector(control):
    """x / y / z captions before the three edits of a vector row."""
    layout = control.layout()
    for edit, axis in zip(control.edits, 'xyz'):
        layout.insertWidget(layout.indexOf(edit), _QLabel(axis, control))


def _rotorRegroup(self):
    editor = self._editor
    form = editor.form
    self._rotorRows = {}            # key -> (group form, field widget)
    groups = {}
    tabs = _QTabWidget(editor.form_host)
    tabs.setObjectName('rotorDiskTabs')
    taken = {}
    for spec in editor.field_specs:
        if spec.key == 'cellZone':
            continue
        control = editor.controls[spec.key]
        result = form.takeRow(control)
        if result.labelItem is not None and result.labelItem.widget() is not None:
            result.labelItem.widget().hide()
            result.labelItem.widget().deleteLater()
        taken[spec.key] = control
    for tab_name, tab_title, group_specs in _ROTOR_GROUPS:
        page = QWidget(tabs)
        page.setObjectName(tab_name)
        page_layout = QVBoxLayout(page)
        for group_name, group_title, keys in group_specs:
            box = _QGroupBox(self.tr(group_title), page) if group_title else QWidget(page)
            box.setObjectName(group_name)
            box_form = _QFormLayout(box)
            box_form.setFieldGrowthPolicy(_QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            for key in keys:
                control = taken.pop(key)
                if hasattr(control, 'edits'):
                    _captionVector(control)
                elif key in _ROTOR_PLACEHOLDERS:
                    control.setPlaceholderText(self.tr(_ROTOR_PLACEHOLDERS[key]))
                field = _withUnit(box, control, _ROTOR_UNITS[key]) if key in _ROTOR_UNITS else control
                caption = _QLabel(self.tr(_ROTOR_CAPTIONS.get(key, key)), box)
                caption.setWordWrap(True)
                box_form.addRow(caption, field)
                self._rotorRows[key] = (box_form, field)
            groups[group_name] = box
            page_layout.addWidget(box)
        if tab_name == 'rotorTabTrim':
            from foamflow.view.widgets.collapsible_group import CollapsibleGroup
            advanced = CollapsibleGroup(self.tr('Advanced'), 'rotorTrimAdvanced', page)
            body = QWidget(advanced.body())
            body_form = _QFormLayout(body)
            control = taken.pop('targetTrim')
            caption = _QLabel(self.tr('targetCoeffTrim body (YAML, replaces the fields above)'), body)
            caption.setWordWrap(True)
            body_form.addRow(caption)
            body_form.addRow(control)
            advanced.setBodyWidget(body)
            page_layout.addWidget(advanced)
            self._rotorTrimAdvanced = advanced
        page_layout.addStretch()
        tabs.addTab(page, self.tr(tab_title))
    blade_page = QWidget(tabs)
    blade_page.setObjectName('rotorTabBlade')
    blade_layout = QVBoxLayout(blade_page)
    self._rotorTables.setParent(blade_page)
    blade_layout.addWidget(self._rotorTables)
    blade_layout.addStretch()
    tabs.addTab(blade_page, self.tr('Blade & Profiles'))
    assert not taken, taken                      # every row has a place
    form.addRow(tabs)
    self._rotorTabs = tabs
    self._rotorGroups = groups
    for combo in (self._rotorGeometryMode, self._rotorInletFlowType, self._rotorTrimModel):
        combo.currentIndexChanged.connect(self._rotorApplyVisibility)
    self._rotorCellZone.currentIndexChanged.connect(self._rotorUpdateRhoRefHint)
    self._rotorApplyVisibility()
    self._rotorUpdateRhoRefHint()


def _rotorApplyVisibility(self, *_):
    """Rows of the chosen Geometry Mode, Inlet Flow Type and Trim Model only (the values the save reads)."""
    def show(key, visible):
        box_form, field = self._rotorRows[key]
        box_form.setRowVisible(field, visible)
    auto = self._rotorGeometryMode.currentData() == 'auto'
    show('origin', not auto)
    show('axis', not auto)
    show('pointAbove', auto)
    inlet = self._rotorInletFlowType.currentData()
    show('inletVelocity', inlet == 'fixed')
    show('inletNormalVelocity', inlet == 'surfaceNormal')
    target = self._rotorTrimModel.currentData() == 'targetCoeffTrim'
    self._rotorGroups['rotorGroupFixedTrim'].setVisible(not target)
    for name in ('rotorGroupTargetTargets', 'rotorGroupTargetInitial', 'rotorGroupTargetSolver'):
        self._rotorGroups[name].setVisible(target)
    self._rotorTrimAdvanced.setVisible(target)


def _rotorRhoRefHint(cell_zone) -> str:
    """'e.g. 1.225 (air)': the constant density of the material of the zone's region, when known."""
    try:
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.coredb.region_db import RegionDB
        db = coredb.CoreDB()
        regions = list(db.getRegions())
        region = next((r for r in regions for _czid, name in db.getCellZones(r) if name == cell_zone),
                      regions[0] if regions else '')
        mid = RegionDB.getMaterial(region)
        xpath = MaterialDB.getXPath(mid)
        density = (db.getValue(xpath + '/density/constant') or '').strip()
        name = (db.getValue(xpath + '/name') or '').strip()
        if density and float(density) > 0:
            return f'e.g. {density} ({name})' if name else f'e.g. {density}'
    except Exception:  # noqa: BLE001 - no material known: the tutorial hint
        pass
    return 'e.g. 1000 (water, rotorDisk tutorial)'


def _rotorUpdateRhoRefHint(self, *_):
    edit = self._rotorRhoRef
    edit.setPlaceholderText(_rotorRhoRefHint(self._rotorCellZone.currentData()))
    edit.setToolTip(self.tr(
        'Reference density for an incompressible case, kg/m\u00b3. OpenFOAM v13 rotorDisk reads rhoRef only if it '
        'is present (rotorDisk.C:107-111) and needs it only for incompressible flow (rotorDisk.C:556-560); a '
        'compressible case uses the solver density. Blank is not written; an incompressible case refuses it blank.'))


_initBeforeRotorTabs = RotorDiskDialog.__init__


def _initWithRotorTabs(self, parent=None):
    _initBeforeRotorTabs(self, parent)
    _rotorRegroup(self)


_initWithRotorTabs.__wrapped__ = _initBeforeRotorTabs
RotorDiskDialog.__init__ = _initWithRotorTabs
RotorDiskDialog._rotorApplyVisibility = _rotorApplyVisibility
RotorDiskDialog._rotorUpdateRhoRefHint = _rotorUpdateRhoRefHint
