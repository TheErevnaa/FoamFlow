# -*- coding: utf-8 -*-
"""Reusable, solver-family-aware editors for relocated fvModels groups."""
from __future__ import annotations

from dataclasses import dataclass, replace
import json
import logging
# S1-5: xml escaping of the per-phase element moved to foamflow/commands/models/fvmodel_editors.py

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from foamflow.coredb import coredb
from foamflow.openfoam.feature_availability import (
    ApplicabilityState, FeatureAvailability,
)
from foamflow.view.theming import status_colors
from foamflow.view.setup.models.themed_style import themedStyle


FV_MODELS_XPATH = '/models/fvModels'
log = logging.getLogger(__name__)


def _fitNarrow(editor):
    """Make an fvModels editor fit the fixed 420 px settings panel on its own
    (PKG-01): wrap long form rows, shrinkable combos and line edits, and a
    two-line Deactivate button. Layout only: no control is removed."""
    for form in editor.findChildren(QFormLayout):
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    for combo in editor.findChildren(QComboBox):
        if combo.objectName().startswith('qt_'):
            continue
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(12)
        if combo.view() is not None and combo.count():
            combo.view().setMinimumWidth(combo.view().sizeHintForColumn(0) + 24)
        if combo.toolTip() == '':
            combo.setToolTip(combo.currentText())
    for edit in editor.findChildren(QLineEdit):
        if not edit.objectName().startswith('qt_'):
            edit.setMinimumWidth(48)
    button = editor.deactivate_button
    button.setToolTip(button.text())
    button.setText(button.text().replace(' ', chr(10), 1))    # two-line button
    for box in editor.findChildren(QCheckBox):
        box.setMinimumWidth(0)


@dataclass(frozen=True)
class FieldSpec:
    key: str
    label: str
    default: object = ''
    kind: str = 'text'              # text | bool | bool_yes | vector | combo
    choices: tuple[tuple[str, str], ...] = ()
    object_name: str = ''
    # Shown when the model was never configured (its element is absent); the
    # plain `default` applies to a configured model missing this child.
    new_default: object = None
    # A numeric leaf that is minOccurs=0 in the schema: blank means "not written",
    # and an empty string is not a valid xs:double, so blank removes/never creates it.
    omit_blank: bool = False


class FvModelEditor(QGroupBox):
    """A complete fvModel group with the three applicability states."""

    def __init__(self, title, feature, model_key, fields, parent=None,
                 *, enable_label='Enable'):
        super().__init__(title, parent)
        self.feature = feature
        self.model_key = model_key
        self.xpath = f'{FV_MODELS_XPATH}/{model_key}'
        self.field_specs = tuple(fields)
        self.controls = {}
        self.state = ApplicabilityState.HIDDEN_DEFAULT

        outer = QVBoxLayout(self)
        state_row = QHBoxLayout()
        self.enable = QCheckBox(self.tr(enable_label), self)
        self.enable.setObjectName(model_key)
        self.badge = QLabel(self)
        self.badge.setWordWrap(True)
        themedStyle(self.badge, lambda: f'color: {status_colors.warning()}; font-style: italic;')
        self.deactivate_button = QPushButton(self.tr('Deactivate setting'), self)
        self.deactivate_button.setObjectName(f'deactivate_{model_key}')
        self.deactivate_button.clicked.connect(self.deactivate)
        state_row.addWidget(self.enable)
        state_row.addWidget(self.badge, 1)
        state_row.addWidget(self.deactivate_button)
        outer.addLayout(state_row)

        self.form_host = QWidget(self)
        self.form = QFormLayout(self.form_host)
        outer.addWidget(self.form_host)
        for field in self.field_specs:
            control = self._make_control(field)
            self.controls[field.key] = control
            caption = QLabel(self.tr(field.label), self)
            caption.setWordWrap(True)
            self.form.addRow(caption, control)
        _fitNarrow(self)
        self.load()

    def _make_control(self, spec):
        if spec.kind in ('bool', 'bool_yes'):
            widget = QCheckBox(self)
        elif spec.kind == 'combo':
            widget = QComboBox(self)
            for label, value in spec.choices:
                widget.addItem(self.tr(label), value)
        elif spec.kind == 'vector':
            widget = QWidget(self)
            layout = QHBoxLayout(widget)
            layout.setContentsMargins(0, 0, 0, 0)
            widget.edits = tuple(QLineEdit(widget) for _ in range(3))
            for edit, axis in zip(widget.edits, ('x', 'y', 'z')):
                edit.setObjectName(f'{spec.object_name or spec.key}{axis.upper()}')
                layout.addWidget(edit)
        else:
            widget = QLineEdit(self)
        if spec.object_name and spec.kind != 'vector':
            widget.setObjectName(spec.object_name)
        return widget

    def bind(self, owner, *, enable_attr=None, fields=None):
        """Expose legacy attribute names for harness compatibility."""
        if enable_attr:
            setattr(owner, enable_attr, self.enable)
        for key, attr in (fields or {}).items():
            control = self.controls[key]
            setattr(owner, attr, control.edits if hasattr(control, 'edits') else control)

    def _enabled_in_db(self, db):
        try:
            return db.getAttribute(self.xpath, 'disabled') == 'false'
        except Exception:
            return False

    # Q-KRW-1 (owner 2026-11-20, FF-0462): FvModelEditor._ensure is removed.
    # It only called foamflow.commands.models.fvmodels._ensure, which the
    # editors' saves reach through models.fvmodels.save / .raw.save; its one
    # store-layer caller (coredb/solidification_db.py _write_yaml) and the
    # tests now call fvmodels._ensure directly.
    # FF-0025 (kept in fvmodels._ensure): the container is seeded WITH the
    # children its complexType requires, in schema order, in the one insertion.
    # `addElementFromString` validates the whole document where it inserts, so
    # an empty `<phaseChange/>` was invalid before `phases` could be added --
    # and the DocumentInvalid left the dialog's single transaction, which
    # rolled back the solver family, the phase table and every other edit made
    # in that sitting. The required set is derived from the XSD rather than
    # hand-listed, because a hand list is what created the same failure one
    # level down at `saturationTemperature`.
    # (These lines keep the place of the removed method: the lines below are
    # cited by the register, FF-H712.)

    def load(self):
        db = coredb.CoreDB()
        enabled = self._enabled_in_db(db)
        configured = db.exists(self.xpath)
        self.enable.setChecked(enabled)
        for spec in self.field_specs:
            control = self.controls[spec.key]
            path = f'{self.xpath}/{spec.key}'
            try:
                if spec.kind == 'vector':
                    value = db.getVector(path)
                    for edit, component in zip(control.edits, value):
                        edit.setText(str(component))
                else:
                    value = db.getValue(path)
                    if spec.kind == 'combo':
                        index = control.findData(value)
                        if index < 0 and value not in (None, ''):
                            control.addItem(str(value), value)
                            index = control.findData(value)
                        control.setCurrentIndex(index if index >= 0 else 0)
                    elif spec.kind in ('bool', 'bool_yes'):
                        control.setChecked(str(value).lower() in ('true', 'yes', 'on', '1'))
                    else:
                        control.setText(str(value if value is not None else spec.default))
            except Exception:
                self._set_default(control, spec)
            if not configured and spec.new_default is not None:
                self._set_default(control, replace(spec, default=spec.new_default))
        self.refresh_state()

    @staticmethod
    def _set_default(control, spec):
        if spec.kind == 'vector':
            value = spec.default if isinstance(spec.default, (tuple, list)) else (0, 0, 0)
            for edit, component in zip(control.edits, value):
                edit.setText(str(component))
        elif spec.kind == 'combo':
            index = control.findData(spec.default)
            control.setCurrentIndex(index if index >= 0 else 0)
        elif spec.kind in ('bool', 'bool_yes'):
            control.setChecked(bool(spec.default))
        else:
            control.setText(str(spec.default))

    def refresh_state(self, configured=None, active=None):
        availability = FeatureAvailability.from_db()
        self.state = _pending_state(availability, self.feature, configured, active)
        if self.state is ApplicabilityState.ACTIVE:
            self.show()
            self.enable.setEnabled(True)
            self.form_host.setEnabled(True)
            self.badge.hide()
            self.deactivate_button.hide()
        elif self.state is ApplicabilityState.INACTIVE_CONFIGURED:
            self.show()
            self.enable.setEnabled(False)
            self.form_host.setEnabled(False)
            db = coredb.CoreDB()
            deactivated = db.exists(self.xpath) and db.getAttribute(self.xpath, 'disabled') == 'true'
            self.badge.setText(inactive_badge_text(  # FF-0801: names what makes it active
                self, availability, self.feature))
            self.badge.setVisible(not deactivated)
            self.deactivate_button.setVisible(not deactivated)
        else:
            self.hide()
        return self.state

    def deactivate(self):
        from foamflow.commands import session  # models.fvmodels.deactivate: disabled="true",
        # one transaction; an fvModel that is not stored stays absent
        session().call('models.fvmodels.deactivate', {'model_key': self.model_key})
        self.enable.setChecked(False)
        self.refresh_state()

    def masterProblem(self):
        """FA-A28-3: the master side of interRegionHeatTransfer looks up
        heatTransferCoefficientModel (heatTransferCoefficientModel.C:74) and
        needs Av or an AoV field (heatTransferAv.C:35-52)."""
        if self.model_key != 'interRegionHeatTransfer' or 'master' not in self.controls:
            return ''
        from foamflow.commands.models.fvmodel_editors import master_problem
        return master_problem(editor_values(self))

    def save(self, db=None):
        # S1-5: models.fvmodels.save (the plain editor: state gate, inter-region master rule)
        return _fvmodel_save(self, db, apply_rules=False)['written']


class RawFvModelsEditor(QGroupBox):
    """Applicability-aware owner for a raw YAML/string fvModels field."""

    def __init__(self, title, feature, leaf, label, parent=None, validator=None):
        super().__init__(title, parent)
        self.feature = feature
        self._validator = validator
        self.path = f'{FV_MODELS_XPATH}/{leaf}'
        self.state = ApplicabilityState.HIDDEN_DEFAULT
        layout = QVBoxLayout(self)
        status = QHBoxLayout()
        self.badge = QLabel(self)
        self.badge.setWordWrap(True)
        themedStyle(self.badge, lambda: f'color: {status_colors.warning()}; font-style: italic;')
        self.deactivate_button = QPushButton(self.tr('Deactivate setting'), self)
        self.deactivate_button.setObjectName(f'deactivate_{leaf}')
        self.deactivate_button.clicked.connect(self.deactivate)
        status.addWidget(self.badge, 1)
        status.addWidget(self.deactivate_button)
        layout.addLayout(status)
        form = QFormLayout()
        self.edit = QLineEdit(self)
        self.edit.setObjectName('edit')
        caption = QLabel(self.tr(label), self)
        caption.setWordWrap(True)
        form.addRow(caption, self.edit)
        layout.addLayout(form)
        _fitNarrow(self)
        # SMC-030: optional advisory validation of the typed text.
        self.problems = QLabel(self)
        self.problems.setObjectName('validationProblems')
        self.problems.setWordWrap(True)
        themedStyle(self.problems, lambda: f'color: {status_colors.warning()};')
        self.problems.setVisible(False)
        layout.addWidget(self.problems)
        if validator is not None:
            self.edit.textChanged.connect(self.validate)
        self.load()

    def validate(self, *_):
        messages = list(self._validator(self.edit.text())) if self._validator else []
        self.problems.setText('\n'.join(messages))
        self.problems.setVisible(bool(messages))
        return messages

    def load(self):
        db = coredb.CoreDB()
        try:
            value = db.getValue(self.path) or ''
        except Exception:
            value = ''
        self.edit.setText(value)
        availability = FeatureAvailability.from_db(db)
        self.state = availability.state(self.feature, configured=bool(value.strip()))
        if self.state is ApplicabilityState.ACTIVE:
            self.show()
            self.edit.setEnabled(True)
            self.badge.hide()
            self.deactivate_button.hide()
        elif self.state is ApplicabilityState.INACTIVE_CONFIGURED:
            self.show()
            self.edit.setEnabled(False)
            self.badge.setText(inactive_badge_text(  # FF-0801: names what makes it active
                self, availability, self.feature))
            self.badge.show()
            self.deactivate_button.show()
        else:
            self.hide()

    def deactivate(self):
        # This legacy raw field has no disabled attribute in the schema.  Clear
        # only this field; all other stored multiphase values remain untouched.
        # models.fvmodels.raw.deactivate (one transaction)
        _call_or_cause('models.fvmodels.raw.deactivate', {'leaf': self.path.rsplit('/', 1)[1]})
        self.edit.clear()
        self.load()

    def save(self, db=None):
        from foamflow.commands.models import fvmodel_editors as cmd
        leaf = self.path.rsplit('/', 1)[1]
        if cmd.RAW_LEAVES.get(leaf) == self.feature:   # S1-5: models.fvmodels.raw.save
            return _call_or_cause('models.fvmodels.raw.save', {'leaf': leaf, 'text': self.edit.text()})['written']
        return cmd.save_raw(db or coredb.CoreDB(), self.path, self.feature, self.edit.text())


class PerPhaseSourcesEditor(QGroupBox):
    """Expert JSON owner for multiphaseEuler per-phase source elements."""

    def __init__(self, parent=None):
        super().__init__(self.tr('Per-Phase Sources (expert)'), parent)
        form = QFormLayout(self)
        self.phase_combustion = QLineEdit(self)
        self.phase_combustion.setObjectName('phase_combustion')
        self.phase_chemistry = QLineEdit(self)
        self.phase_chemistry.setObjectName('phase_chemistry')
        self.field_sources = QLineEdit(self)
        self.field_sources.setObjectName('field_sources')
        form.addRow(self.tr('Phase Combustion (JSON)'), self.phase_combustion)
        form.addRow(self.tr('Phase Chemistry (JSON)'), self.phase_chemistry)
        form.addRow(self.tr('PBE Field Sources (JSON)'), self.field_sources)
        # KPBE (BFS-016/017/018): the structured table over the same data; the
        # JSON line stays as the expert view and the two follow each other.
        from foamflow.view.setup.models.field_sources_widget import FieldSourcesWidget
        self.field_sources_table = FieldSourcesWidget(self)
        self._fsTableEdited = False
        self._fsSync = False
        form.addRow(self.field_sources_table)
        self.field_sources_table.changed.connect(self._tableToJson)
        self.field_sources.textChanged.connect(self._jsonToTable)
        self.load()

    def _tableToJson(self):
        if self._fsSync:
            return
        self._fsSync = True
        try:
            self._fsTableEdited = True
            specs = self.field_sources_table.toSpecs()
            self.field_sources.setText(json.dumps(specs) if specs else '')
        finally:
            self._fsSync = False

    def _jsonToTable(self, *_):
        if self._fsSync:
            return
        self._fsSync = True
        try:
            self.field_sources_table.setSpecs(self._parse(self.field_sources))
        finally:
            self._fsSync = False

    def _base(self, db):
        from foamflow.coredb.region_db import RegionDB
        regions = db.getRegions()
        return (RegionDB.getXPath(regions[0])
                + '/phaseInteractions/interactionModels/eulerEuler') if regions else ''

    def load(self):
        db = coredb.CoreDB()
        base = self._base(db)
        combustion, chemistry, sources = [], [], []
        if base and db.exists(base):
            try:
                for element in db.getElements(base + '/phaseCombustion'):
                    combustion.append({
                        'phase': element.get('phase', ''),
                        'model': element.findtext('{https://foamflow.org}model') or 'PaSR',
                        'Cmix': element.findtext('{https://foamflow.org}Cmix') or '',  # DF-05: no invented 1.0
                        **{k: element.findtext('{https://foamflow.org}' + k) for k in COMBUSTION_KEYS
                           if element.findtext('{https://foamflow.org}' + k)},  # FA-RP3-11
                    })
            except Exception:
                log.debug('could not load phaseCombustion entries', exc_info=True)
            try:
                for element in db.getElements(base + '/phaseChemistry'):
                    item = {'phase': element.get('phase', '')}
                    for child in element:
                        item[child.tag.split('}', 1)[-1]] = child.text or ''
                    chemistry.append(item)
            except Exception:
                log.debug('could not load phaseChemistry entries', exc_info=True)
            try:
                for element in db.getElements(base + '/rawFieldSources'):
                    sources.append({
                        'field': element.get('field', ''),
                        'body': element.text or '',
                    })
            except Exception:
                log.debug('could not load rawFieldSources entries', exc_info=True)
        self.phase_combustion.setText(json.dumps(combustion) if combustion else '')
        self.phase_chemistry.setText(json.dumps(chemistry) if chemistry else '')
        self.field_sources.setText(json.dumps(sources) if sources else '')
        configured = any(w.text().strip() for w in (
            self.phase_combustion, self.phase_chemistry, self.field_sources))
        self.state = FeatureAvailability.from_db(db).state(
            'per_phase_sources', configured=configured)
        self.setVisible(self.state is not ApplicabilityState.HIDDEN_DEFAULT)
        self.setEnabled(self.state is ApplicabilityState.ACTIVE)

    @staticmethod
    def _parse(widget):
        try:
            data = json.loads(widget.text().strip() or '[]')
            data = data if isinstance(data, list) else [data]
            return [d for d in data if isinstance(d, dict)]   # FA-A02-7: only objects are specs
        except Exception:
            return []

    def problems(self):
        """FA-A02-7: one message per JSON field that is not an object or a list of objects."""
        from foamflow.commands.models.fvmodel_editors import per_phase_problems
        return per_phase_problems(self.phase_combustion.text(), self.phase_chemistry.text(),
                                  self.field_sources.text())

    def save(self, db=None):
        # S1-5: models.fvmodels.per_phase_sources.save. Field sources are written
        # for any solver family; phaseCombustion / phaseChemistry only where the
        # Euler predicate holds (the command checks it in the open transaction).
        return _call_or_cause('models.fvmodels.per_phase_sources.save', {
            'phase_combustion': self.phase_combustion.text(),
            'phase_chemistry': self.phase_chemistry.text(),
            'field_sources': self.field_sources.text(),
            'table_edited': bool(self._fsTableEdited)})['written']


def editor_specs():
    """Field definitions shared by destination dialogs and parity tests."""
    return {
        'vof_turbulence': (
            FieldSpec('delta', 'Damping Delta', '1e-4', object_name='vofTurbulenceDampingDelta'),),
        'phase_limit': (
            FieldSpec('field', 'Stabilisation Field', 'sigma.liquid', object_name='phaseLimitField'),
            FieldSpec('rate', 'Stabilisation Rate', 'rLambda.liquid', object_name='phaseLimitRate'),
            FieldSpec('residualAlpha', 'Residual Alpha', '5e-3', object_name='phaseLimitResidualAlpha'),
        ),
        'phase_turbulence': (
            FieldSpec('alphaInversion', 'Alpha Inversion', '0.1', object_name='ptsAlphaInversion'),
            # GG-585: blank = every moving phase. FA-A02-11: a new model starts
            # blank; 'gas' (the hydrofoil name) matched no phase in most cases.
            FieldSpec('phases', 'Phases (blank = all moving)', '', object_name='ptsPhases'),),
        'phase_change': (
            FieldSpec('mechanism', 'Mechanism', 'heatTransferLimitedPhaseChange', 'combo', (
                ('Heat-transfer limited', 'heatTransferLimitedPhaseChange'),
                ('Mass-diffusion limited', 'massDiffusionLimitedPhaseChange'),
                # GAP-V04-5 coefficientPhaseChange.C:43-48, GAP-V04-4 coefficientMassTransfer.C:43-46
                ('Coefficient phase change', 'coefficientPhaseChange'),
                ('Coefficient mass transfer', 'coefficientMassTransfer')),
                'pcMechanism'),
            FieldSpec('phases', 'Phases', '', object_name='pcPhases'),
            FieldSpec('saturationTemperature/type', 'Saturation Type', 'constant', 'combo', (('Constant', 'constant'), ('Antoine', 'Antoine'), ('Polynomial', 'polynomial'), ('Function1 table Tsat(p)', 'function1')), 'pcSatType'),
            FieldSpec('saturationTemperature/value', 'Saturation Value', '372.76', object_name='pcSatValue'), FieldSpec('saturationTemperature/A', 'Antoine A [-]', '', object_name='pcSatA', omit_blank=True), FieldSpec('saturationTemperature/B', 'Antoine B [K]', '', object_name='pcSatB', omit_blank=True), FieldSpec('saturationTemperature/C', 'Antoine C [K]', '', object_name='pcSatC', omit_blank=True), FieldSpec('saturationTemperature/coefficients', 'Polynomial C0 .. C7', '', object_name='pcSatCoefficients', omit_blank=True),
            # GAP-V05-45: function1 Tsat(p) as an inline table (function1Temperature.C:54-56)
            FieldSpec('saturationTemperature/values', 'Tsat(p) table: (p [Pa] Tsat [K]) rows', '', object_name='pcSatValues', omit_blank=True),
            FieldSpec('energySemiImplicit', 'Energy semi-implicit', True, 'bool', object_name='pcEnergySemiImplicit'),
            FieldSpec('pressureImplicit', 'Pressure implicit', False, 'bool', object_name='pcPressureImplicit'),
            FieldSpec('interfaceComposition', 'Interface Composition (YAML)', '', object_name='pcInterfaceComposition'),
            FieldSpec('diffusiveBlending', 'Diffusive Blending', 'heatAndDiffusiveMassTransfer', object_name='pcDiffusiveBlending'),
            # GAP-V05-23/24: the v13 diffusiveMassTransferModels (Frossling.H:69 reads Le;
            # sphericalDiffusiveMassTransfer.H:65 reads nothing)
            FieldSpec('diffusiveCorrelation', 'Diffusive Correlation', 'Frossling', 'combo', (
                ('Frossling (uses Le)', 'Frossling'), ('spherical', 'spherical')),
                'pcDiffusiveCorrelation'),
            FieldSpec('diffusiveLe', 'Diffusive Le', '1.0', object_name='pcDiffusiveLe'),
            FieldSpec('C', 'Transfer Coefficient C [kg/m^2/s] (coefficient mechanisms)', '0.1',
                      object_name='pcCoefficientC'),
        ),
        # GAP-V05-10/12..22: wallBoiling / phaseSurfaceBoiling with their four
        # sub-models (wallBoiling.C:242-293; phaseSurfaceBoiling.C:59-94,261).
        # Defaults follow tutorials/multiRegion/CHT/wallBoiling fluid/fvModels.
        'wall_boiling': (
            FieldSpec('model', 'Model', 'wallBoiling', 'combo', (
                ('Wall boiling (wall patches)', 'wallBoiling'),
                ('Phase surface boiling (on a solid phase)', 'phaseSurfaceBoiling')),
                'wbModel'),
            FieldSpec('phase', 'Solid Phase (surface boiling)', '', object_name='wbPhase', omit_blank=True),
            FieldSpec('phases', 'Phases (liquid vapour)', '(liquid gas)', object_name='wbPhases'),
            FieldSpec('energySemiImplicit', 'Energy semi-implicit', False, 'bool_yes', object_name='wbEnergySemiImplicit'),
            FieldSpec('saturationTemperature/type', 'Saturation Type', 'constant', 'combo', (('Constant', 'constant'), ('Antoine', 'Antoine'), ('Polynomial', 'polynomial'), ('Function1 table Tsat(p)', 'function1')), 'wbSatType'),
            FieldSpec('saturationTemperature/value', 'Saturation Value [K]', '372.76', object_name='wbSatValue'),
            FieldSpec('saturationTemperature/A', 'Antoine A [-]', '', object_name='wbSatA', omit_blank=True),
            FieldSpec('saturationTemperature/B', 'Antoine B [K]', '', object_name='wbSatB', omit_blank=True),
            FieldSpec('saturationTemperature/C', 'Antoine C [K]', '', object_name='wbSatC', omit_blank=True),
            FieldSpec('saturationTemperature/coefficients', 'Polynomial C0 .. C7', '', object_name='wbSatCoefficients', omit_blank=True),
            FieldSpec('saturationTemperature/values', 'Tsat(p) table: (p [Pa] Tsat [K]) rows', '', object_name='wbSatValues', omit_blank=True),
            FieldSpec('partitioningModel', 'Partitioning Model', 'Lavieville', 'combo', (
                ('Lavieville', 'Lavieville'), ('cosine', 'cosine'), ('linear', 'linear'),
                ('phaseFraction', 'phaseFraction')), 'wbPartitioning'),
            FieldSpec('alphaCrit', 'alphaCrit [-]', '0.2', object_name='wbAlphaCrit', omit_blank=True),
            FieldSpec('alphaLiquid0', 'alphaLiquid0 [-]', '', object_name='wbAlphaLiquid0', omit_blank=True),
            FieldSpec('alphaLiquid1', 'alphaLiquid1 [-]', '', object_name='wbAlphaLiquid1', omit_blank=True),
            FieldSpec('nucleationSiteModel', 'Nucleation Site Model', 'LemmertChawla', 'combo', (
                ('LemmertChawla', 'LemmertChawla'),
                ('KocamustafaogullariIshii', 'KocamustafaogullariIshii')), 'wbNucleation'),
            FieldSpec('Cn', 'Cn [-] (blank = 1)', '', object_name='wbCn', omit_blank=True),
            FieldSpec('NRef', 'NRef [1/m2] (blank = 9.922e5)', '', object_name='wbNRef', omit_blank=True),
            FieldSpec('deltaTRef', 'deltaTRef [K] (blank = 10)', '', object_name='wbDeltaTRef', omit_blank=True),
            FieldSpec('departureDiameterModel', 'Departure Diameter Model', 'TolubinskiKostanchuk', 'combo', (
                ('TolubinskiKostanchuk', 'TolubinskiKostanchuk'),
                ('KocamustafaogullariIshii', 'KocamustafaogullariIshii')), 'wbDepartureDiameter'),
            FieldSpec('dRef', 'dRef [m] (blank = 6e-4)', '', object_name='wbDRef', omit_blank=True),
            FieldSpec('dMax', 'dMax [m] (blank = 0.0014)', '', object_name='wbDMax', omit_blank=True),
            FieldSpec('dMin', 'dMin [m] (blank = 1e-6)', '', object_name='wbDMin', omit_blank=True),
            FieldSpec('phi', 'Contact angle phi [deg]', '', object_name='wbPhi', omit_blank=True),
            FieldSpec('departureFrequencyModel', 'Departure Frequency Model', 'KocamustafaogullariIshii', 'combo', (
                ('KocamustafaogullariIshii', 'KocamustafaogullariIshii'), ('Cole', 'Cole')),
                'wbDepartureFrequency'),
            FieldSpec('Cf', 'Cf [-] (blank = 1.18)', '', object_name='wbCf', omit_blank=True),
            FieldSpec('tolerance', 'Tolerance (blank = rootSmall)', '', object_name='wbTolerance', omit_blank=True),
            FieldSpec('useLiquidTemperatureWallFunction', 'Liquid temperature wall function', '', 'combo', (
                ('(not written: yes)', ''), ('yes', 'yes'), ('no', 'no')), 'wbLiquidTWallFunction'),
            FieldSpec('Prt', 'Prt [-] (blank = 0.85)', '', object_name='wbPrt', omit_blank=True),
            FieldSpec('bubbleWaitingTimeRatio', 'Bubble waiting time ratio (blank = 0.8)', '', object_name='wbBubbleWaitingTimeRatio', omit_blank=True),
        ),
        # GAP-V05-5/7/8/9/11: multiphaseEuler fvModels (reactionDrivenPhaseChange.C:49-52,
        # phaseChange.C:45,101-122; homogeneousCondensation.C:46-53;
        # homogeneousLiquidPhaseSeparation.C:52-70; KochFriedlanderSintering.C:54-65,87-91;
        # interfaceTurbulenceDamping.C:188-200). Defaults follow titaniaSynthesis/constant/fvModels
        # and the Usage examples of homogeneousCondensation.H, homogeneousLiquidPhaseSeparation.H,
        # interfaceTurbulenceDamping.H.
        'reaction_driven_phase_change': (
            FieldSpec('phases', 'Phases (from to)', '(vapour particles)', object_name='rdpcPhases', omit_blank=True),
            FieldSpec('species', 'Species (space separated)', 'TiO2', object_name='rdpcSpecies', omit_blank=True),
            FieldSpec('energySemiImplicit', 'Energy semi-implicit', False, 'bool_yes', object_name='rdpcEnergySemiImplicit'),
        ),
        'homogeneous_condensation': (
            FieldSpec('phases', 'Phases (from to)', '(gas water)', object_name='hcPhases', omit_blank=True),
            FieldSpec('specie', 'Condensing specie', 'H2O', object_name='hcSpecie', omit_blank=True),
            FieldSpec('energySemiImplicit', 'Energy semi-implicit', False, 'bool_yes', object_name='hcEnergySemiImplicit'),
            FieldSpec('pSatType', 'Saturation pressure model', 'ArdenBuck', 'combo', (
                ('ArdenBuck', 'ArdenBuck'), ('constant', 'constant'), ('Antoine', 'Antoine')), 'hcPSatType'),
            FieldSpec('pSatValue', 'pSat [Pa]', '', object_name='hcPSatValue', omit_blank=True),
            FieldSpec('A', 'Antoine A [-]', '', object_name='hcPSatA', omit_blank=True),
            FieldSpec('B', 'Antoine B [K]', '', object_name='hcPSatB', omit_blank=True),
            FieldSpec('C', 'Antoine C [K]', '', object_name='hcPSatC', omit_blank=True),
        ),
        'homogeneous_liquid_phase_separation': (
            FieldSpec('phases', 'Phases (from to)', '(liquid sugar)', object_name='hlpsPhases', omit_blank=True),
            FieldSpec('specie', 'Separating specie', 'C6H12O6', object_name='hlpsSpecie', omit_blank=True),
            FieldSpec('energySemiImplicit', 'Energy semi-implicit', False, 'bool_yes', object_name='hlpsEnergySemiImplicit'),
            FieldSpec('solubilityType', 'Solubility Y(T)', 'constant', 'combo', (
                ('constant', 'constant'), ('table Y(T)', 'table')), 'hlpsSolubilityType'),
            FieldSpec('solubilityValue', 'Solubility [-]', '0.9', object_name='hlpsSolubilityValue', omit_blank=True),
            FieldSpec('solubilityValues', 'Solubility table: (T [K] Y [-]) rows', '', object_name='hlpsSolubilityValues', omit_blank=True),
        ),
        'koch_friedlander_sintering': (
            FieldSpec('populationBalance', 'Population balance', 'aggregates', object_name='kfsPopulationBalance', omit_blank=True),
            FieldSpec('Cs', 'Cs [m^-n K^-m s]', '8.3e24', object_name='kfsCs', omit_blank=True),
            FieldSpec('n', 'Diameter exponent n [-]', '4.0', object_name='kfsN', omit_blank=True),
            FieldSpec('m', 'Temperature exponent m [-]', '1.0', object_name='kfsM', omit_blank=True),
            FieldSpec('Ta', 'Activation temperature Ta [K]', '3700.0', object_name='kfsTa', omit_blank=True),
            FieldSpec('dpMin', 'Minimum primary diameter dpMin [m] (blank = 0)', '', object_name='kfsDpMin', omit_blank=True),
        ),
        'interface_turbulence_damping': (
            FieldSpec('phase', 'Phase', 'water', object_name='itdPhase', omit_blank=True),
            FieldSpec('delta', 'Interface thickness delta [m]', '1e-4', object_name='itdDelta', omit_blank=True),
            FieldSpec('C2', 'C2 [-] (blank = 1.92)', '', object_name='itdC2', omit_blank=True),
            FieldSpec('betaStar', 'betaStar [-] (blank = 0.09)', '', object_name='itdBetaStar', omit_blank=True),
            FieldSpec('beta', 'beta [-] (blank = 0.072)', '', object_name='itdBeta', omit_blank=True),
        ),
        'isotropic_damping': (
            FieldSpec('origin', 'Origin', (0, 0, 0), 'vector', object_name='isoOrigin'),
            FieldSpec('direction', 'Direction', (-1, 0, 0), 'vector', object_name='isoDirection'),
            FieldSpec('scaleStart', 'Scale Start', '0', object_name='isoScaleStart'),
            FieldSpec('scaleDuration', 'Scale Duration', '600', object_name='isoScaleDuration'),
            FieldSpec('lambda', 'Lambda', '0.5', object_name='isoLambda'),
            FieldSpec('value', 'Value', (0, 0, 0), 'vector', object_name='isoValue'),
            FieldSpec('scaleType', 'Scale Ramp Type', 'halfCosineRamp', 'combo',
                      (('halfCosineRamp', 'halfCosineRamp'), ('linearRamp', 'linearRamp'), ('quadraticRamp', 'quadraticRamp'), ('quarterCosineRamp', 'quarterCosineRamp'), ('quarterSineRamp', 'quarterSineRamp')), 'isoScaleType'),
            FieldSpec('UName', 'Velocity Field (blank = U)', '', object_name='isoUName'),
        ),
        'wave_forcing': (
            FieldSpec('liquidPhase', 'Liquid Phase', 'water', object_name='waveLiquid'),
            FieldSpec('origins', 'Origins', '', object_name='waveOrigins'),
            FieldSpec('directions', 'Directions', '', object_name='waveDirections'),
            FieldSpec('scaleStart', 'Scale Start', '0', object_name='waveScaleStart'),
            FieldSpec('scaleDuration', 'Scale Duration', '0.5', object_name='waveScaleDuration'),
            FieldSpec('lambdaCoeff', 'Lambda Coeff', '5', object_name='waveLambda'),
            FieldSpec('lambdaBoundaryCoeff', 'Lambda Boundary Coeff', '0',
                      object_name='waveLambdaBoundary'),
            FieldSpec('lambdaSpecification', 'Lambda Specification', 'lambdaCoeff',
                      'combo', (('Lambda Coeff (wave-relative)', 'lambdaCoeff'),
                                ('Lambda (absolute)', 'lambda')),
                      'waveLambdaSpec'),
            FieldSpec('lambdaValue', 'Lambda', '0.5', object_name='waveLambdaValue'),
            FieldSpec('writeForceFields', 'Write Force Fields', False, 'bool',
                      object_name='waveWriteForceFields'),
            FieldSpec('scaleType', 'Scale Ramp Type', 'halfCosineRamp', 'combo',
                      (('halfCosineRamp', 'halfCosineRamp'), ('linearRamp', 'linearRamp'), ('quadraticRamp', 'quadraticRamp'), ('quarterCosineRamp', 'quarterCosineRamp'), ('quarterSineRamp', 'quarterSineRamp')), 'waveScaleType'),
            FieldSpec('UName', 'Velocity Field (blank = U)', '', object_name='waveUName'),
        ),
        # GAP-V04-12: verticalDamping.C:45-79, forcing.C:45-103 (lambda [1/s] required;
        # lambdaBoundary default 0, writeForceFields default false, U default "U").
        'vertical_damping': (
            FieldSpec('origin', 'Origin [m]', (0, 0, 0), 'vector', object_name='vdOrigin'),
            FieldSpec('direction', 'Direction', (1, 0, 0), 'vector', object_name='vdDirection'),
            FieldSpec('scaleType', 'Scale Ramp Type', 'halfCosineRamp', 'combo',
                      (('halfCosineRamp', 'halfCosineRamp'), ('linearRamp', 'linearRamp'), ('quadraticRamp', 'quadraticRamp'), ('quarterCosineRamp', 'quarterCosineRamp'), ('quarterSineRamp', 'quarterSineRamp')), 'vdScaleType'),
            FieldSpec('scaleStart', 'Scale Start [m]', '0', object_name='vdScaleStart'),
            FieldSpec('scaleDuration', 'Scale Duration [m]', '600', object_name='vdScaleDuration'),
            FieldSpec('lambda', 'Lambda (damping coefficient) [1/s]', '1', object_name='vdLambda'),
            FieldSpec('lambdaBoundary', 'Lambda Boundary [1/s] (blank = 0)', '',
                      object_name='vdLambdaBoundary', omit_blank=True),
            FieldSpec('writeForceFields', 'Write Force Fields', False, 'bool',
                      object_name='vdWriteForceFields'),
            FieldSpec('UName', 'Velocity Field (blank = U)', '', object_name='vdUName'),
        ),
        'ou_force': (
            FieldSpec('sigma', 'Sigma', '0.090295', object_name='ouSigma'),
            FieldSpec('alpha', 'Alpha', '0.81532', object_name='ouAlpha'),
            FieldSpec('kUpper', 'kUpper', '10', object_name='ouKUpper'),
            FieldSpec('kLower', 'kLower', '7', object_name='ouKLower'),
        ),
        'zero_d': (
            FieldSpec('pressure', 'Pressure', '101325', object_name='zeroDPressure'),),
        # GAP-V04-2: buoyancyEnergy.C:51-60; GAP-V04-13: viscousHeating.C:50-53
        'buoyancy_energy': (
            FieldSpec('phase', 'Phase (blank = none)', '', object_name='buoyancyEnergyPhase'),
            FieldSpec('UName', 'Velocity Field (blank = U)', '', object_name='buoyancyEnergyUName'),
        ),
        'viscous_heating': (
            FieldSpec('phase', 'Phase (blank = none)', '', object_name='viscousHeatingPhase'),),
        # GAP-V04-7: heatTransfer.C:53-68 (+ heatTransferAv.C:50-56, htc models
        # constant.C:62, function1.C:52-66, variable.C:54-60), as inter_region_heat
        'heat_transfer': (
            FieldSpec('cellZone', 'Cell Zone', 'all', object_name='htCellZone'),
            FieldSpec('semiImplicit', 'Semi-implicit', False, 'bool', object_name='htSemi'),
            FieldSpec('Ta', 'Ambient Temperature Ta [K]', '', object_name='htTa'),
            FieldSpec('Av', 'Av, area per unit volume [1/m]', '', object_name='htAv'),
            FieldSpec('AoV', 'AoV [1/m] (used when Av is blank)', '', object_name='htAoV'),
            FieldSpec('heatTransferCoefficientModel', 'Heat Transfer Coefficient Model', 'constant',
                      'combo', (('constant', 'constant'), ('function1', 'function1'),
                                ('variable', 'variable')), 'htHtcModel'),
            FieldSpec('htc', 'htc [W/m^2/K] (constant)', '', object_name='htHtc'),
            FieldSpec('htcFunc', 'htcFunc (function1 of |U|)', '', object_name='htHtcFunc'),
            FieldSpec('htcU', 'U field name (function1, variable; blank = U)', '', object_name='htHtcU'),
            FieldSpec('htcA', 'a (variable)', '', object_name='htHtcA'),
            FieldSpec('htcB', 'b (variable)', '', object_name='htHtcB'),
            FieldSpec('htcC', 'c (variable)', '', object_name='htHtcC'),
            FieldSpec('htcL', 'L [m] (variable)', '', object_name='htHtcL'),
            FieldSpec('htcPr', 'Pr (variable)', '', object_name='htHtcPr'),
            FieldSpec('phase', 'Phase (blank = none)', '', object_name='htPhase'),
            FieldSpec('TName', 'Temperature Field (blank = T)', '', object_name='htTName'),
        ),
        # GAP-V04-14: zeroDimensionalMassSource.C:45-57 (Function1, [kg/s])
        'zero_d_mass_source': (
            FieldSpec('massFlowRate', 'Mass Flow Rate [kg/s]', '1e-4',
                      object_name='zeroDMassFlowRate'),),
        'xi_ignition': (
            FieldSpec('type', 'Ignition Type', 'bXiIgnited', 'combo', (
                ('bXiIgnited', 'bXiIgnited'),
                ('constantbXiIgnition', 'constantbXiIgnition'),
                ('multiCycleConstantbXiIgnition', 'multiCycleConstantbXiIgnition')),
                'xiIgnitionType'),
            FieldSpec('cellZone', 'Ignition Cell Zone', 'ignition', object_name='xiIgnitionCellZone'),
            FieldSpec('start', 'Ignition Start', '-15', object_name='xiIgnitionStart'),
            FieldSpec('duration', 'Ignition Duration', '20', object_name='xiIgnitionDuration'),
            FieldSpec('strength', 'Ignition Strength', '2', object_name='xiIgnitionStrength'),
            FieldSpec('period', 'Ignition Period [CAD]', '720', object_name='xiIgnitionPeriod'),
            FieldSpec('combustionDuration', 'Combustion Duration [CAD]', '245', object_name='xiIgnitionCombustionDuration'),
            FieldSpec('xiCorr/type', 'XiCorr Type', 'spherical', 'combo',
                      (('spherical', 'spherical'), ('cylindrical', 'cylindrical')), 'xiCorrType'),
            FieldSpec('xiCorr/cellZone', 'XiCorr Cell Zone', 'all', object_name='xiCorrCellZone'),
            FieldSpec('xiCorr/thickness', 'XiCorr Thickness [m]', '0.001', object_name='xiCorrThickness'),
            FieldSpec('xiCorr/cylinderFraction', 'XiCorr Cylinder Fraction', '0.25', object_name='xiCorrCylinderFraction'),
            FieldSpec('xiCorr/bMin', 'XiCorr bMin (blank = 0.001)', '', object_name='xiCorrBMin', omit_blank=True),
            FieldSpec('xiCorr/sphereFraction', 'XiCorr Sphere Fraction (spherical)', '', object_name='xiCorrSphereFraction', omit_blank=True),
        ),
        'inter_region_heat': (
            FieldSpec('nbrRegion', 'Neighbour Region', '', object_name='irhtNbr'),
            FieldSpec('master', 'Master', False, 'bool', object_name='irhtMaster'),
            FieldSpec('interpolationMethod', 'Interpolation Method', 'intersection', object_name='irhtInterp'),
            FieldSpec('semiImplicit', 'Semi-implicit', False, 'bool', object_name='irhtSemi'),
            # SMC-001/002: master-side area per unit volume + heat transfer
            # coefficient model (blank = not written).
            FieldSpec('Av', 'Av (area per unit volume)', '', object_name='irhtAv'),
            FieldSpec('AoV', 'AoV (used when Av is blank)', '', object_name='irhtAoV'),
            FieldSpec('heatTransferCoefficientModel', 'Heat Transfer Coefficient Model', '',
                      'combo', (('(not written)', ''), ('constant', 'constant'),
                                ('function1', 'function1'), ('function2', 'function2'),
                                ('variable', 'variable')), 'irhtHtcModel'),
            FieldSpec('htc', 'htc (constant)', '', object_name='irhtHtc'),
            FieldSpec('htcFunc', 'htcFunc (function1 / function2)', '', object_name='irhtHtcFunc'),
            FieldSpec('htcU', 'U field name (function1/2, variable)', '', object_name='irhtHtcU'),
            FieldSpec('htcUNbr', 'UNbr field name (function2)', '', object_name='irhtHtcUNbr'),
            FieldSpec('htcA', 'a (variable)', '', object_name='irhtHtcA'),
            FieldSpec('htcB', 'b (variable)', '', object_name='irhtHtcB'),
            FieldSpec('htcC', 'c (variable)', '', object_name='irhtHtcC'),
            FieldSpec('htcL', 'L (variable)', '', object_name='irhtHtcL'),
            FieldSpec('htcPr', 'Pr (variable)', '', object_name='irhtHtcPr'),
            # MA-069 (interRegionHeatTransfer.C:57-58): T=...; TNbr=... (blank = T)
            FieldSpec('fieldNames', 'Field names (T=..; TNbr=..)', '', object_name='irhtFieldNames'),
        ),
        'inter_region_porosity': (
            FieldSpec('nbrRegion', 'Neighbour Region', '', object_name='irpfNbr'),
            FieldSpec('interpolationMethod', 'Interpolation Method', 'intersection', object_name='irpfInterp'),
            FieldSpec('d', 'd', (0, 0, 0), 'vector', object_name='irpfD'),
            FieldSpec('f', 'f', (0, 0, 0), 'vector', object_name='irpfF'),
            FieldSpec('origin', 'Origin', (0, 0, 0), 'vector', object_name='irpfOrigin'),
            FieldSpec('e1', 'e1', (0, 1, 0), 'vector', object_name='irpfE1'),
            FieldSpec('e2', 'e2', (0, 0, 1), 'vector', object_name='irpfE2'),
            # MA-069 (interRegionPorosityForce.C:56 U; coordinateSystemNew.C:36-41)
            FieldSpec('fieldNames', 'Field names (U=..)', '', object_name='irpfFieldNames'),
            FieldSpec('coordinateSystemName', 'Global coordinate system (blank = inline e1/e2)', '',
                      object_name='irpfCoordinateSystem'),
        ),
    }


class PhaseChangeEditor(FvModelEditor):
    """The Euler Phase Change group, which never offers heat-transfer limited
    phase change for a pair with a non-pure phase.

    v13 heatTransferLimitedPhaseChange supports pure phases only (.H:38) and
    stops at solver start when either phase is multicomponent (see
    phase_properties_euler.impurePhaseChangeError). So for such a pair the
    'Heat-transfer limited' item is hidden from the Mechanism list and its
    tooltip says why. A project that already holds it keeps it visible and
    selected -- never silently swapped -- with a warning beside the form,
    and the save is refused with the reason until the user changes it.

    The Multiphase dialog still constructs a plain `FvModelEditor(...)` and
    hands it to `adopt`: the harvest tools find editors by that literal
    construction call (derive_fvmodel_editor_addresses), so a subclass
    constructor there would drop the group's addresses from the feature space.

    `adopt` binds this behaviour onto that instance and never reassigns its
    `__class__`: changing the Python type of a live PySide (Shiboken) wrapper
    corrupted the heap, and every later widget construction could then crash
    the process with an access violation (0xC0000005), far from the cause.
    So the methods below call `FvModelEditor` explicitly instead of `super()`,
    which works the same on a constructed subclass and on an adopted editor.
    """
    HTL = 'heatTransferLimitedPhaseChange'

    def __init__(self, *args, **kwargs):
        self._purityNote = None
        super().__init__(*args, **kwargs)
        self._attach()

    @classmethod
    def adopt(cls, editor):
        """Give a constructed phase-change FvModelEditor this behaviour,
        bound on the instance (its type stays FvModelEditor)."""
        import types
        editor.HTL = cls.HTL
        editor._purityNote = None
        for name in ('_attach', 'load', 'impure_phases', 'refresh_mechanisms', 'save',
                     'refresh_saturation', 'saturation_problem',
                     '_attachComposition', 'load_composition', 'refresh_composition',
                     'composition_problem', 'store_composition'):
            setattr(editor, name, types.MethodType(getattr(cls, name), editor))
        editor._attach()
        return editor

    def _attach(self):
        self._purityNote = QLabel(self)
        self._purityNote.setObjectName('pcPurityNote')
        self._purityNote.setWordWrap(True)
        themedStyle(self._purityNote, lambda: f'color: {status_colors.warning()};')
        self.form.addRow(self._purityNote)
        self.controls['phases'].textChanged.connect(self.refresh_mechanisms)
        self.controls['mechanism'].currentIndexChanged.connect(self.refresh_mechanisms)
        self.enable.toggled.connect(self.refresh_mechanisms)
        self.refresh_mechanisms()
        self.controls['saturationTemperature/type'].currentIndexChanged.connect(
            self.refresh_saturation)
        self.controls['mechanism'].currentIndexChanged.connect(self.refresh_saturation)
        self.refresh_saturation()
        self._attachComposition()   # GAP-V05-25/28

    def load(self):
        FvModelEditor.load(self)
        if getattr(self, '_purityNote', None) is not None:
            self.refresh_mechanisms()
            self.refresh_saturation()
            if getattr(self, '_icControls', None) is not None:
                self.load_composition()   # GAP-V05-25/28

    def impure_phases(self):
        from foamflow.openfoam.constant.phase_properties_euler import impurePhases
        try:
            return impurePhases(self.controls['phases'].text())
        except Exception:  # an unreadable project must not break the dialog
            log.exception('phase purity check failed')
            return []

    def refresh_mechanisms(self, *_):
        from PySide6.QtCore import Qt
        combo = self.controls['mechanism']
        index = combo.findData(self.HTL)
        impure = self.impure_phases()
        if index < 0 or getattr(self, '_purityNote', None) is None:
            return impure
        selected = combo.currentIndex() == index
        view = combo.view()
        if hasattr(view, 'setRowHidden'):  # a non-list view cannot hide rows
            view.setRowHidden(index, bool(impure) and not selected)
        item = combo.model().item(index) if hasattr(combo.model(), 'item') else None
        if item is not None:
            item.setEnabled(not impure or selected)
        tip = self.tr('Heat-transfer limited phase change needs two single-species, non-reacting '
                      '(pure) phases (no mixture, no phase combustion or chemistry): OpenFOAM v13 transfers no species with it. '
                      'For a multicomponent phase use Mass-diffusion limited.')
        combo.setItemData(index, tip, Qt.ItemDataRole.ToolTipRole)
        combo.setToolTip(tip)
        if impure and selected and self.enable.isChecked():
            self._purityNote.setText(self.tr(
                'Heat-transfer limited cannot be used here: {0} is a mixture or a '
                'reacting phase (phase combustion or chemistry). Choose Mass-diffusion limited; the settings will not '
                'save while this is selected.').format(', '.join(impure)))
            self._purityNote.show()
        else:
            self._purityNote.hide()
        return impure

    def save(self, db=None):
        # S1-5: models.fvmodels.save with the group's rules: heat-transfer limited
        # purity and saturation, the transfer coefficient C, and the structured
        # interface composition (GAP-V05-25/28), which the command turns into
        # the YAML leaf; the raw text follows what was composed.
        rows = None
        if getattr(self, '_icControls', None) is not None:
            raw = self.controls['interfaceComposition']
            if raw.text() != getattr(self, '_icSynced', raw.text()):
                self.load_composition()   # the raw text was edited: it wins
            elif not getattr(self, '_icRaw', False):
                rows = PhaseChangeEditor._compositionRows(self)
        try:
            result = _fvmodel_save(self, db, apply_rules=True, composition=rows)
        except Exception as exc:
            if rows is not None and not getattr(exc, 'fvmodel_rule', False):
                # the composition was put in the leaf before the write failed
                from foamflow.commands.models.fvmodel_editors import composition_text
                PhaseChangeEditor._syncComposition(
                    self, composition_text(PhaseChangeEditor._phaseNames(self), rows))
            raise
        if result.get('interface_composition') is not None:
            PhaseChangeEditor._syncComposition(self, result['interface_composition'])
        return result['written']

    def _compositionRows(self):
        """The structured rows as the command takes them, one object per phase."""
        rows = []
        for controls in self._icControls:
            row = {}
            for key, _label, _default, kind, _choices in PhaseChangeEditor._IC_ROWS:
                control = controls[key]
                row[key] = (control.currentData() or '') if kind == 'combo' else control.text()
            rows.append(row)
        return rows

    def _syncComposition(self, text):
        self.controls['interfaceComposition'].setText(text)
        self._icSynced = text

    COEFFICIENT = ('coefficientPhaseChange', 'coefficientMassTransfer')

    # ml-wsat (06_INTEGRATION_PLAN 6.5): v13 saturationTemperatureModel types
    # constant (value), Antoine (A B C) and polynomial (C<8>); only the inputs of
    # the chosen type are shown, and a save with a missing or malformed
    # coefficient is refused with the reason (saturation_models).
    _SATURATION_ROWS = {
        'constant': ('saturationTemperature/value',),
        'Antoine': ('saturationTemperature/A', 'saturationTemperature/B',
                    'saturationTemperature/C'),
        'polynomial': ('saturationTemperature/coefficients',),
        'function1': ('saturationTemperature/values',),   # GAP-V05-45
    }

    def refresh_saturation(self, *_):
        rows = PhaseChangeEditor._SATURATION_ROWS
        model = self.controls['saturationTemperature/type'].currentData() or 'constant'
        heat = self.controls['mechanism'].currentData() == PhaseChangeEditor.HTL
        self.form.setRowVisible(self.controls['saturationTemperature/type'], heat)
        for kind, keys in rows.items():
            for key in keys:
                self.form.setRowVisible(self.controls[key], heat and kind == model)
        if 'C' in self.controls:  # GAP-V04-4/5: C only for the coefficient mechanisms
            mechanism = self.controls['mechanism'].currentData()
            self.form.setRowVisible(self.controls['C'], mechanism in PhaseChangeEditor.COEFFICIENT)
            self.form.setRowVisible(self.controls['energySemiImplicit'],
                                    mechanism != 'coefficientMassTransfer')

    def saturation_problem(self):
        """'' when the chosen saturation model can be written, else why not."""
        from foamflow.commands.models.fvmodel_editors import saturation_problem
        return saturation_problem(editor_values(self))

    # GAP-V05-25/28: the interfaceComposition entry of massDiffusionLimitedPhaseChange
    # as one structured group per phase of the pair. OpenFOAM 13 keys the entry
    # <phase1>_<phase2>_inThe_<phase>, and every model reads species and Le
    # (interfaceCompositionModel.C:53-54). saturated reads pSat (saturated.C:66) and
    # needs exactly one species (saturated.C:68-75); pSat is a bare number (constant
    # [Pa]), a model word, or a dictionary (saturationPressureModelNew.C:43-73).
    # Henry reads k, one solubility per species (Henry.C:50,62-67). The stored value
    # stays the YAML leaf, which this group writes; YAML it cannot show (another
    # model type, or a frame that is not one of the two phases) keeps the raw row.
    _IC_TYPES = (('None', ''), ('saturated (volatile species)', 'saturated'),
                 ('Henry (dissolved species)', 'Henry'))
    _IC_PSAT = (('ArdenBuck', 'ArdenBuck'), ('constant', 'constant'), ('Antoine', 'Antoine'))
    _IC_ROWS = (
        ('type', 'Model', '', 'combo', _IC_TYPES),
        ('species', 'Species (space separated)', '', 'text', ()),
        ('Le', 'Lewis number Le [-]', '1.0', 'text', ()),
        ('pSat', 'Saturation pressure model', 'ArdenBuck', 'combo', _IC_PSAT),
        ('pSatValue', 'pSat [Pa]', '', 'text', ()),
        ('A', 'Antoine A [-]', '', 'text', ()),
        ('B', 'Antoine B [K]', '', 'text', ()),
        ('C', 'Antoine C [K]', '', 'text', ()),
        ('k', 'Henry k [-], one per species', '', 'text', ()),
    )

    def _attachComposition(self):
        raw = self.controls['interfaceComposition']
        row = self.form.getWidgetPosition(raw)[0] + 1
        self._icHeadings = []
        self._icControls = ({}, {})
        for side, title in enumerate(('Interface composition in the first phase',
                                      'Interface composition in the second phase')):
            heading = QLabel(self.tr(title), self)
            heading.setObjectName(f'pcIc{side}Heading')
            self.form.insertRow(row, heading)
            row += 1
            self._icHeadings.append(heading)
            for key, label, default, kind, choices in PhaseChangeEditor._IC_ROWS:
                spec = FieldSpec(key, label, default, kind, choices,
                                 f'pcIc{side}{key[0].upper()}{key[1:]}')
                control = self._make_control(spec)
                self._set_default(control, spec)
                self._icControls[side][key] = control
                caption = QLabel(self.tr(label), self)
                caption.setWordWrap(True)
                self.form.insertRow(row, caption, control)
                row += 1
                if kind == 'combo':
                    control.currentIndexChanged.connect(self.refresh_composition)
        self.controls['mechanism'].currentIndexChanged.connect(self.refresh_composition)
        self.load_composition()

    @staticmethod
    def _compositionSides(names, text):
        """{side: entry} for YAML the structured rows can show, else None."""
        import yaml
        try:
            comps = yaml.safe_load(text) if text.strip() else []
        except yaml.YAMLError:
            return None
        if not isinstance(comps, list):
            return None
        sides = {}
        for comp in comps:
            if (not isinstance(comp, dict) or comp.get('type', 'saturated')
                    not in ('saturated', 'Henry') or comp.get('frame') not in names):
                return None
            side = names.index(comp['frame'])
            psat = comp.get('pSat', 'ArdenBuck')
            if side in sides or not (isinstance(psat, (str, int, float)) or (
                    isinstance(psat, dict) and psat.get('type') in ('constant', 'Antoine'))):
                return None
            sides[side] = comp
        return sides

    @staticmethod
    def _isNumber(text):
        try:
            float(text)
            return True
        except (TypeError, ValueError):
            return False

    def _phaseNames(self):
        words = self.controls['phases'].text().replace('(', ' ').replace(')', ' ').split()
        return words if len(words) == 2 else []

    def load_composition(self):
        text = self.controls['interfaceComposition'].text()
        sides = PhaseChangeEditor._compositionSides(PhaseChangeEditor._phaseNames(self), text)
        self._icRaw = sides is None
        for side, controls in enumerate(self._icControls):
            for key, label, default, kind, choices in PhaseChangeEditor._IC_ROWS:
                self._set_default(controls[key], FieldSpec(key, label, default, kind, choices))
            comp = (sides or {}).get(side)
            if comp is None:
                continue
            controls['type'].setCurrentIndex(
                controls['type'].findData(comp.get('type', 'saturated')))
            controls['species'].setText(' '.join(str(v) for v in comp.get('species') or []))
            controls['Le'].setText(str(comp.get('Le', '1.0')))
            controls['k'].setText(' '.join(str(v) for v in comp.get('k') or []))
            psat = comp.get('pSat', 'ArdenBuck')
            if isinstance(psat, dict):
                controls['pSat'].setCurrentIndex(controls['pSat'].findData(psat['type']))
                controls['pSatValue'].setText(str(psat.get('value', '')))
                for c in 'ABC':
                    controls[c].setText(str(psat.get(c, '')))
            elif isinstance(psat, str) and not PhaseChangeEditor._isNumber(psat):
                index = controls['pSat'].findData(psat)
                if index < 0:
                    controls['pSat'].addItem(psat, psat)
                    index = controls['pSat'].findData(psat)
                controls['pSat'].setCurrentIndex(index)
            else:
                controls['pSat'].setCurrentIndex(controls['pSat'].findData('constant'))
                controls['pSatValue'].setText(str(psat))
        self._icSynced = text
        self.refresh_composition()

    def refresh_composition(self, *_):
        if getattr(self, '_icControls', None) is None:
            return
        mdl = self.controls['mechanism'].currentData() == 'massDiffusionLimitedPhaseChange'
        structured = mdl and not getattr(self, '_icRaw', False)
        self.form.setRowVisible(self.controls['interfaceComposition'],
                                bool(getattr(self, '_icRaw', False)))
        for heading, controls in zip(self._icHeadings, self._icControls):
            self.form.setRowVisible(heading, structured)
            model = controls['type'].currentData() or ''
            psat = controls['pSat'].currentData()
            visible = {'type': True, 'species': bool(model), 'Le': bool(model),
                       'pSat': model == 'saturated',
                       'pSatValue': model == 'saturated' and psat == 'constant',
                       'A': model == 'saturated' and psat == 'Antoine',
                       'B': model == 'saturated' and psat == 'Antoine',
                       'C': model == 'saturated' and psat == 'Antoine',
                       'k': model == 'Henry'}
            for key, control in controls.items():
                self.form.setRowVisible(control, structured and visible[key])

    def composition_problem(self):
        """'' when the structured interface composition can be written, else why not."""
        if getattr(self, '_icRaw', False):
            return ''
        from foamflow.commands.models import fvmodel_editors as cmd
        return cmd.composition_problem(PhaseChangeEditor._phaseNames(self),
                                       PhaseChangeEditor._compositionRows(self))

    def store_composition(self, db=None):
        """Write the structured rows into the YAML leaf's text (the save sends
        the rows to models.fvmodels.save, which composes the same text)."""
        raw = self.controls['interfaceComposition']
        if raw.text() != getattr(self, '_icSynced', raw.text()):
            self.load_composition()   # the raw text was edited: it wins
            return
        if getattr(self, '_icRaw', False):
            return
        from foamflow.commands.models.fvmodel_editors import composition_text
        PhaseChangeEditor._syncComposition(self, composition_text(
            PhaseChangeEditor._phaseNames(self), PhaseChangeEditor._compositionRows(self)))


class WallBoilingEditor(FvModelEditor):
    """GAP-V05-10/12..22: the structured wallBoiling / phaseSurfaceBoiling group.

    Only the coefficient rows the chosen sub-models read are shown, and a save
    that lacks a keyword v13 reads with a plain lookup (no default) is refused
    with the reason: alphaCrit (Lavieville.C:78), alphaLiquid0/1 (cosine.C:86-87,
    linear.C:79-80), phi (KocamustafaogullariIshiiDepartureDiameter.C:90) and the
    solid phase of phaseSurfaceBoiling (phaseSurfaceBoiling.C:261). Like
    PhaseChangeEditor, it is bound onto a plain FvModelEditor by `adopt`, so the
    harvest tools still find the literal construction call.
    """
    _ROWS = {
        'phase': ('model', ('phaseSurfaceBoiling',)),
        'alphaCrit': ('partitioningModel', ('Lavieville',)),
        'alphaLiquid0': ('partitioningModel', ('cosine', 'linear')),
        'alphaLiquid1': ('partitioningModel', ('cosine', 'linear')),
        'Cn': ('nucleationSiteModel', ('LemmertChawla', 'KocamustafaogullariIshii')),
        'NRef': ('nucleationSiteModel', ('LemmertChawla',)),
        'deltaTRef': ('nucleationSiteModel', ('LemmertChawla',)),
        'dRef': ('departureDiameterModel', ('TolubinskiKostanchuk',)),
        'dMax': ('departureDiameterModel', ('TolubinskiKostanchuk',)),
        'dMin': ('departureDiameterModel', ('TolubinskiKostanchuk',)),
        'phi': ('departureDiameterModel', ('KocamustafaogullariIshii',)),
        'Cf': ('departureFrequencyModel', ('KocamustafaogullariIshii',)),
        # RV-X4-1: read by wallBoiling.C:285-293 only, not by phaseSurfaceBoiling.
        'tolerance': ('model', ('wallBoiling',)),
        'useLiquidTemperatureWallFunction': ('model', ('wallBoiling',)),
        'Prt': ('model', ('wallBoiling',)),
        'bubbleWaitingTimeRatio': ('model', ('wallBoiling',)),
    }
    _REQUIRED = {'alphaCrit': 'Lavieville.C:78', 'alphaLiquid0': 'cosine.C:86 / linear.C:79',
                 'alphaLiquid1': 'cosine.C:87 / linear.C:80',
                 'phi': 'KocamustafaogullariIshiiDepartureDiameter.C:90',
                 'phase': 'phaseSurfaceBoiling.C:261'}
    _SATURATION_ROWS = {
        'constant': ('saturationTemperature/value',),
        'Antoine': ('saturationTemperature/A', 'saturationTemperature/B',
                    'saturationTemperature/C'),
        'polynomial': ('saturationTemperature/coefficients',),
        'function1': ('saturationTemperature/values',),
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        WallBoilingEditor._attach(self)

    @classmethod
    def adopt(cls, editor):
        """Bind this behaviour onto a constructed FvModelEditor (its type stays
        FvModelEditor; see PhaseChangeEditor.adopt for why)."""
        import types
        for name in ('_attach', 'load', 'refresh_rows', 'shown', 'problem', 'save'):
            setattr(editor, name, types.MethodType(getattr(cls, name), editor))
        editor._attach()
        return editor

    def _attach(self):
        for key in ('model', 'partitioningModel', 'nucleationSiteModel',
                    'departureDiameterModel', 'departureFrequencyModel',
                    'saturationTemperature/type'):
            self.controls[key].currentIndexChanged.connect(self.refresh_rows)
        self.refresh_rows()

    def load(self):
        FvModelEditor.load(self)
        if hasattr(self, 'refresh_rows'):
            self.refresh_rows()

    def shown(self, key):
        owner, choices = WallBoilingEditor._ROWS[key]
        return self.controls[owner].currentData() in choices

    def refresh_rows(self, *_):
        for key in WallBoilingEditor._ROWS:
            self.form.setRowVisible(self.controls[key], self.shown(key))
        model = self.controls['saturationTemperature/type'].currentData() or 'constant'
        for kind, keys in WallBoilingEditor._SATURATION_ROWS.items():
            for key in keys:
                self.form.setRowVisible(self.controls[key], kind == model)

    def problem(self):
        """'' when the group can be written, else why not (with the v13 line)."""
        from foamflow.commands.models.fvmodel_editors import wall_boiling_problem
        return wall_boiling_problem(editor_values(self))

    def save(self, db=None):
        # S1-5: models.fvmodels.save with the wall boiling rules
        return _fvmodel_save(self, db, apply_rules=True)['written']


def _pending_state(availability, feature, configured=None, active=None):
    """FvModelEditor.refresh_state's answer. `active` lets a host dialog answer
    the predicate for a choice it has not saved yet (GG-240: the OU group
    follows the model picked in the Turbulence dialog); None keeps the
    saved-state answer."""
    if active is None:
        return availability.state(feature, configured=configured)
    if active:
        return ApplicabilityState.ACTIVE
    if availability.configured(feature) if configured is None else configured:
        return ApplicabilityState.INACTIVE_CONFIGURED
    return ApplicabilityState.HIDDEN_DEFAULT


def ou_force_active_for(model) -> bool:
    """GG-240: FeatureAvailability.supports_ou_force for a turbulence model
    picked in the Turbulence dialog but not saved yet: transient AND
    laminar / inviscid / LES / DES."""
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.coredb.turbulence_model_db import TurbulenceModel
    return GeneralDB.isTimeTransient() and model in (
        TurbulenceModel.LAMINAR, TurbulenceModel.INVISCID,
        TurbulenceModel.LES, TurbulenceModel.DES)


# FA-RP3-11: optional per-model combustion keys kept by the Phase Combustion JSON
# (singleStepCombustion.C:155, infinitelyFastChemistry.C:64, diffusion.C:60-61, EDC.C:63-75).
COMBUSTION_KEYS = ('semiImplicit', 'C', 'oxidant', 'version', 'C1', 'C2', 'Cgamma', 'Ctau', 'exp1', 'exp2',
                   'zones', 'childModel')  # RV-MESH-2: zoneCombustion.C:139 zones, child model


def _keyText(value):
    """RV-MESH-2: a JSON list (zoneCombustion zones) is stored space-separated."""
    return ' '.join(str(v) for v in value) if isinstance(value, (list, tuple)) else str(value)


class EulerFvModelEditor(FvModelEditor):
    """GAP-V05-5/7/8/9/11: the structured multiphaseEuler fvModel groups.

    Only the pSat / solubility inputs of the chosen form are shown, and a save
    with a keyword OpenFOAM 13 reads with a plain lookup left blank, or a
    coefficient that is not a number, is refused with the reason. Bound with
    `adopt` like PhaseChangeEditor (the dialog keeps the literal construction call).
    """
    _REQUIRED = {
        'reactionDrivenPhaseChange': ('phases', 'species'),
        'homogeneousCondensation': ('phases', 'specie'),
        'homogeneousLiquidPhaseSeparation': ('phases', 'specie'),
        'KochFriedlanderSintering': ('populationBalance', 'Cs', 'n', 'm', 'Ta'),
        'interfaceTurbulenceDamping': ('phase', 'delta'),
    }
    _NUMBERS = ('pSatValue', 'A', 'B', 'C', 'solubilityValue', 'Cs', 'n', 'm', 'Ta',
                'dpMin', 'delta', 'C2', 'betaStar', 'beta')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._attach()

    @classmethod
    def adopt(cls, editor):
        import types
        for name in ('_attach', 'load', 'shown', 'refresh_rows', 'problem', 'save'):
            setattr(editor, name, types.MethodType(getattr(cls, name), editor))
        editor._attach()
        return editor

    def _attach(self):
        for key in ('pSatType', 'solubilityType'):
            if key in self.controls:
                self.controls[key].currentIndexChanged.connect(self.refresh_rows)
        self._attached = True
        self.refresh_rows()

    def load(self):
        FvModelEditor.load(self)
        if getattr(self, '_attached', False):
            self.refresh_rows()

    def shown(self, key):
        c = self.controls
        if key == 'pSatValue':
            return c['pSatType'].currentData() == 'constant'
        if key in ('A', 'B', 'C') and 'pSatType' in c:
            return c['pSatType'].currentData() == 'Antoine'
        if key == 'solubilityValue':
            return c['solubilityType'].currentData() == 'constant'
        if key == 'solubilityValues':
            return c['solubilityType'].currentData() == 'table'
        return True

    def refresh_rows(self, *_):
        for key, control in self.controls.items():
            self.form.setRowVisible(control, EulerFvModelEditor.shown(self, key))

    def problem(self):
        """'' when the group can be written, else why not."""
        from foamflow.commands.models.fvmodel_editors import euler_problem
        return euler_problem(self.model_key, self.title(), editor_values(self))

    def save(self, db=None):
        # S1-5: models.fvmodels.save with the Euler group's keyword rules
        return _fvmodel_save(self, db, apply_rules=True)['written']


def editor_values(editor) -> dict:
    """An FvModelEditor's controls as the plain dict the models commands take
    (foamflow/commands/models/fvmodels.py save_group): enabled, then one entry
    per leaf -- text, bool, combo data, or [x, y, z] texts for a vector."""
    values = {'enabled': editor.enable.isChecked()}
    for spec in editor.field_specs:
        control = editor.controls[spec.key]
        if spec.kind == 'vector':
            values[spec.key] = [e.text() for e in control.edits]
        elif spec.kind == 'combo':
            values[spec.key] = control.currentData()
        elif spec.kind in ('bool', 'bool_yes'):
            values[spec.key] = control.isChecked()
        else:
            values[spec.key] = control.text()
    return values


def _call_or_cause(op_id, params):
    """session().call, raising what the store raised (a refusal keeps its own
    exception type and sentence, as the hosts' error boxes show it)."""
    from foamflow.commands import CommandError, session
    try:
        return session().call(op_id, params)
    except CommandError as err:
        if err.cause is not None:
            raise err.cause
        raise


def _fvmodel_save(editor, db=None, *, apply_rules, composition=None) -> dict:
    """An FvModelEditor's save through models.fvmodels.save (S1-5).

    A group of the window's catalogue goes through the session (inside the
    host's open transaction when there is one). An editor built on another
    spec table (a test, or a group outside the catalogue) is saved by the same
    command function on ``db``."""
    from foamflow.commands.models import fvmodel_editors as cmd
    values = editor_values(editor)
    group = cmd.GROUPS.get(editor.model_key)
    if (group is not None and group[1] == editor.feature
            and [s.key for s in editor.field_specs] == [s.key for s in cmd._specs(editor.model_key)]):
        params = {'model_key': editor.model_key, 'values': values, 'title': editor.title(),
                  'apply_rules': apply_rules}
        if composition is not None:
            params['composition'] = composition
        return _call_or_cause('models.fvmodels.save', params)
    return cmd.save_editor(db or coredb.CoreDB(), editor.feature, editor.model_key, editor.field_specs, values,
                           title=editor.title(), apply_rules=apply_rules, composition=composition)


# S1-1: a host that saves several editors in its own command (the Multiphase
# dialog's models.multiphase.save) takes each editor's call from here and runs
# it inside that command's transaction; editor_saved / editor_failed do what the
# editor's own save does after the call.
def _rules_class(editor):
    """The rule-carrying editor class an editor is, or has been adopted as
    (adopt binds the class's save onto a plain FvModelEditor), or None."""
    for cls in (PhaseChangeEditor, WallBoilingEditor, EulerFvModelEditor):
        if isinstance(editor, cls) or getattr(getattr(editor, 'save', None), '__func__', None) is cls.save:
            return cls
    return None


def editor_call(editor):
    """The {op, params} an editor's save sends, or None for an editor outside
    the command catalogue (its save writes through the command functions)."""
    from foamflow.commands.models import fvmodel_editors as cmd
    if isinstance(editor, RawFvModelsEditor):
        leaf = editor.path.rsplit('/', 1)[1]
        if cmd.RAW_LEAVES.get(leaf) != editor.feature:
            return None
        return {'op': 'models.fvmodels.raw.save', 'params': {'leaf': leaf, 'text': editor.edit.text()}}
    if isinstance(editor, PerPhaseSourcesEditor):
        return {'op': 'models.fvmodels.per_phase_sources.save', 'params': {
            'phase_combustion': editor.phase_combustion.text(),
            'phase_chemistry': editor.phase_chemistry.text(),
            'field_sources': editor.field_sources.text(),
            'table_edited': bool(editor._fsTableEdited)}}
    if not isinstance(editor, FvModelEditor):
        return None
    group = cmd.GROUPS.get(editor.model_key)
    if (group is None or group[1] != editor.feature
            or [s.key for s in editor.field_specs] != [s.key for s in cmd._specs(editor.model_key)]):
        return None
    params = {'model_key': editor.model_key, 'values': editor_values(editor), 'title': editor.title(),
              'apply_rules': _rules_class(editor) is not None}
    if _rules_class(editor) is PhaseChangeEditor and getattr(editor, '_icControls', None) is not None:
        raw = editor.controls['interfaceComposition']
        if raw.text() != getattr(editor, '_icSynced', raw.text()):
            editor.load_composition()   # the raw text was edited: it wins
        elif not getattr(editor, '_icRaw', False):
            params['composition'] = PhaseChangeEditor._compositionRows(editor)
        params['values'] = editor_values(editor)
    return {'op': 'models.fvmodels.save', 'params': params}


def editor_saved(editor, call, result):
    """After the call: the composed interface composition back in its raw box."""
    if _rules_class(editor) is PhaseChangeEditor and isinstance(result, dict) \
            and result.get('interface_composition') is not None:
        PhaseChangeEditor._syncComposition(editor, result['interface_composition'])


def editor_failed(editor, call, exc):
    """After a refused save: the composition the call put in the leaf, shown."""
    rows = (call.get('params') or {}).get('composition')
    if _rules_class(editor) is PhaseChangeEditor and rows is not None and not getattr(exc, 'fvmodel_rule', False):
        from foamflow.commands.models.fvmodel_editors import composition_text
        PhaseChangeEditor._syncComposition(editor, composition_text(PhaseChangeEditor._phaseNames(editor), rows))


# FF-0462 (one code path, 2026-11-20): a raw fvModels editor stores its text only through
# models.fvmodels.raw.save. The former save wrote the store itself for a leaf outside the command
# catalogue (RAW_LEAVES); no such editor is built (the Multiphase dialog's wallBoilingModels is the
# only one), so that branch now refuses with the reason instead of writing past the operation.
# Kept as RawFvModelsEditor.saveLocal. Appended so no register-cited line moves (FF-H712).
def _rawFvModelsSaveRouted(self, db=None):
    from foamflow.commands.models import fvmodel_editors as cmd
    leaf = self.path.rsplit('/', 1)[1]
    if cmd.RAW_LEAVES.get(leaf) != self.feature:
        raise ValueError(
            f'{leaf} ({self.feature}) is not a raw fvModels leaf models.fvmodels.raw.save stores; '
            f'the raw leaves are {sorted(cmd.RAW_LEAVES)}: enter the text in that editor')
    return _call_or_cause('models.fvmodels.raw.save', {'leaf': leaf, 'text': self.edit.text()})['written']


RawFvModelsEditor.saveLocal = RawFvModelsEditor.save
_rawFvModelsSaveRouted.__wrapped__ = RawFvModelsEditor.saveLocal
RawFvModelsEditor.save = _rawFvModelsSaveRouted


# FF-0790 (appended so no cited line moves, FF-H712): coefficientPhaseChange reads the optional
# `specie` / `species` (v13 src/fvModels/general/phaseChange/coefficientPhaseChange.C:110,
# phaseChange.C:95-118), and phaseChange::setSpecies (phaseChange.C:179-217) needs it when a phase
# is multicomponent. Blank = not written (two pure phases).
PC_SPECIES_SPEC = FieldSpec('species', 'Species (coefficient phase change; blank for pure phases)', '',
                            object_name='pcSpecies', omit_blank=True)
_editor_specs_before_ff0790 = editor_specs


def editor_specs():  # noqa: F811
    specs = _editor_specs_before_ff0790()
    specs['phase_change'] = tuple(specs['phase_change']) + (PC_SPECIES_SPEC,)
    return specs


_refreshSaturationBeforeSpecies = PhaseChangeEditor.refresh_saturation


def _refreshSaturationShowingSpecies(self, *args):
    """FF-0790: the Species row shows for coefficientPhaseChange only (the one mechanism that reads it)."""
    _refreshSaturationBeforeSpecies(self, *args)
    if 'species' in self.controls:
        self.form.setRowVisible(self.controls['species'],
                                self.controls['mechanism'].currentData() == 'coefficientPhaseChange')


PhaseChangeEditor.refresh_saturation = _refreshSaturationShowingSpecies


def inactive_badge_text(widget, availability, feature) -> str:
    """FF-0801: the INACTIVE_CONFIGURED badge names what makes the model active
    (the FEATURE_RULES requirement text)."""
    text = widget.tr('Configured but inactive for the current solver family')
    try:
        needs = availability.requirement(feature)
    except KeyError:
        return text
    return text + widget.tr('; it needs {0}.').format(needs)
