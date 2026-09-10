# -*- coding: utf-8 -*-
"""Reusable, solver-family-aware editors for relocated fvModels groups."""
from __future__ import annotations

from dataclasses import dataclass
import json
import logging
from xml.sax.saxutils import escape

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from foamflow.coredb import coredb
from foamflow.openfoam.feature_availability import (
    ApplicabilityState, FeatureAvailability,
)
from foamflow.view.theming import status_colors


FV_MODELS_XPATH = '/models/fvModels'
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class FieldSpec:
    key: str
    label: str
    default: object = ''
    kind: str = 'text'              # text | bool | bool_yes | vector | combo
    choices: tuple[tuple[str, str], ...] = ()
    object_name: str = ''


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
        self.badge.setStyleSheet(
            f'color: {status_colors.warning()}; font-style: italic;')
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
            self.form.addRow(self.tr(field.label), control)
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

    @staticmethod
    def _ensure(db, parent, tag, inner=''):
        path = f'{parent}/{tag}'
        if not db.exists(path):
            db.addElementFromString(
                parent, f'<{tag} xmlns="https://foamflow.org">{inner}</{tag}>')

    def load(self):
        db = coredb.CoreDB()
        enabled = self._enabled_in_db(db)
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

    def refresh_state(self, configured=None):
        availability = FeatureAvailability.from_db()
        self.state = availability.state(self.feature, configured=configured)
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
            self.badge.setText(self.tr(
                'Configured but inactive for the current solver family'))
            self.badge.show()
            self.deactivate_button.show()
        else:
            self.hide()
        return self.state

    def deactivate(self):
        with coredb.CoreDB() as db:
            if db.exists(self.xpath):
                db.setAttribute(self.xpath, 'disabled', 'true')
        self.enable.setChecked(False)
        self.refresh_state()

    def save(self, db=None):
        db = db or coredb.CoreDB()
        state = FeatureAvailability.from_db(db).state(self.feature)
        if state is not ApplicabilityState.ACTIVE:
            return False
        if not db.exists(self.xpath):
            self._ensure(db, FV_MODELS_XPATH, self.model_key)
        db.setAttribute(
            self.xpath, 'disabled', 'false' if self.enable.isChecked() else 'true')
        for spec in self.field_specs:
            control = self.controls[spec.key]
            parent = self.xpath
            for tag in spec.key.split('/'):
                path = f'{parent}/{tag}'
                if not db.exists(path):
                    self._ensure(db, parent, tag)
                parent = path
            if spec.kind == 'vector':
                for axis, edit in zip(('x', 'y', 'z'), control.edits):
                    axis_path = f'{path}/{axis}'
                    if not db.exists(axis_path):
                        self._ensure(db, path, axis)
                    db.setValue(axis_path, edit.text(), axis)
            elif spec.kind == 'combo':
                db.setValue(path, control.currentData(), spec.label)
            elif spec.kind == 'bool_yes':
                db.setValue(path, 'yes' if control.isChecked() else 'no', spec.label)
            elif spec.kind == 'bool':
                db.setValue(path, 'true' if control.isChecked() else 'false', spec.label)
            else:
                db.setValue(path, control.text(), spec.label)
        return True


class RawFvModelsEditor(QGroupBox):
    """Applicability-aware owner for a raw YAML/string fvModels field."""

    def __init__(self, title, feature, leaf, label, parent=None):
        super().__init__(title, parent)
        self.feature = feature
        self.path = f'{FV_MODELS_XPATH}/{leaf}'
        self.state = ApplicabilityState.HIDDEN_DEFAULT
        layout = QVBoxLayout(self)
        status = QHBoxLayout()
        self.badge = QLabel(self)
        self.badge.setWordWrap(True)
        self.badge.setStyleSheet(
            f'color: {status_colors.warning()}; font-style: italic;')
        self.deactivate_button = QPushButton(self.tr('Deactivate setting'), self)
        self.deactivate_button.setObjectName(f'deactivate_{leaf}')
        self.deactivate_button.clicked.connect(self.deactivate)
        status.addWidget(self.badge, 1)
        status.addWidget(self.deactivate_button)
        layout.addLayout(status)
        form = QFormLayout()
        self.edit = QLineEdit(self)
        self.edit.setObjectName('edit')
        form.addRow(self.tr(label), self.edit)
        layout.addLayout(form)
        self.load()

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
            self.badge.setText(self.tr(
                'Configured but inactive for the current solver family'))
            self.badge.show()
            self.deactivate_button.show()
        else:
            self.hide()

    def deactivate(self):
        # This legacy raw field has no disabled attribute in the schema.  Clear
        # only this field; all other stored multiphase values remain untouched.
        with coredb.CoreDB() as db:
            if db.exists(self.path):
                db.setValue(self.path, '')
        self.edit.clear()
        self.load()

    def save(self, db=None):
        db = db or coredb.CoreDB()
        if not FeatureAvailability.from_db(db).predicate(self.feature):
            return False
        parent, tag = self.path.rsplit('/', 1)
        if not db.exists(self.path):
            FvModelEditor._ensure(db, parent, tag)
        db.setValue(self.path, self.edit.text())
        return True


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
        self.load()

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
                        'Cmix': element.findtext('{https://foamflow.org}Cmix') or '1.0',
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
            return data if isinstance(data, list) else [data]
        except Exception:
            return []

    def save(self, db=None):
        db = db or coredb.CoreDB()
        # phaseCombustion/phaseChemistry are genuinely Euler-only, but field
        # sources are not: v13 attaches a `sources` trailer to a 0/ field for
        # ANY solver family (multicomponentFluid/filter). Gating the whole
        # method on the Euler predicate silently discarded field sources on
        # every other family.
        euler = FeatureAvailability.from_db(db).supports_per_phase_sources()
        base = self._base(db)
        if not base:
            return False
        if not db.exists(base):
            # interactionModels is xs:any/processContents=skip, so the container
            # can be created on a non-Euler case where it is not pre-built.
            from foamflow.coredb.region_db import RegionDB
            regions = db.getRegions()
            root = RegionDB.getXPath(regions[0]) + '/phaseInteractions'
            try:
                if not db.exists(root + '/interactionModels'):
                    db.addElementFromString(
                        root, '<interactionModels xmlns="https://foamflow.org"/>')
                if not db.exists(base):
                    db.addElementFromString(
                        root + '/interactionModels',
                        '<eulerEuler xmlns="https://foamflow.org"/>')
            except Exception:
                log.debug('could not create the per-phase source container',
                          exc_info=True)
                return False
        for spec in (self._parse(self.phase_combustion) if euler else []):
            phase = spec.get('phase')
            if not phase:
                continue
            path = base + f'/phaseCombustion[@phase="{phase}"]'
            while db.exists(path):
                db.removeElement(path)
            db.addElementFromString(
                base, '<phaseCombustion xmlns="https://foamflow.org" '
                f'phase="{escape(phase)}"><model>{escape(str(spec.get("model", "PaSR")))}</model>'
                f'<Cmix>{escape(str(spec.get("Cmix", "1.0")))}</Cmix></phaseCombustion>')
        for spec in (self._parse(self.phase_chemistry) if euler else []):
            phase = spec.get('phase')
            if not phase:
                continue
            path = base + f'/phaseChemistry[@phase="{phase}"]'
            while db.exists(path):
                db.removeElement(path)
            body = ''.join(
                f'<{key}>{escape(str(value))}</{key}>'
                for key, value in spec.items() if key != 'phase')
            db.addElementFromString(
                base, '<phaseChemistry xmlns="https://foamflow.org" '
                f'phase="{escape(phase)}">{body}</phaseChemistry>')
        for spec in self._parse(self.field_sources):
            field = spec.get('field')
            if not field:
                continue
            path = base + f'/rawFieldSources[@field="{field}"]'
            if db.exists(path):
                db.removeElement(path)
            db.addElementFromString(
                base, '<rawFieldSources xmlns="https://foamflow.org" '
                f'field="{escape(field)}">{escape(str(spec.get("body", "")))}</rawFieldSources>')
        return True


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
            FieldSpec('alphaInversion', 'Alpha Inversion', '0.1', object_name='ptsAlphaInversion'),),
        'phase_change': (
            FieldSpec('mechanism', 'Mechanism', 'heatTransferLimitedPhaseChange', 'combo', (
                ('Heat-transfer limited', 'heatTransferLimitedPhaseChange'),
                ('Mass-diffusion limited', 'massDiffusionLimitedPhaseChange')),
                'pcMechanism'),
            FieldSpec('phases', 'Phases', '', object_name='pcPhases'),
            FieldSpec('saturationTemperature/type', 'Saturation Type', 'constant', object_name='pcSatType'),
            FieldSpec('saturationTemperature/value', 'Saturation Value', '372.76', object_name='pcSatValue'),
            FieldSpec('energySemiImplicit', 'Energy semi-implicit', True, 'bool', object_name='pcEnergySemiImplicit'),
            FieldSpec('pressureImplicit', 'Pressure implicit', False, 'bool', object_name='pcPressureImplicit'),
            FieldSpec('interfaceComposition', 'Interface Composition (YAML)', '', object_name='pcInterfaceComposition'),
            FieldSpec('diffusiveBlending', 'Diffusive Blending', 'heatAndDiffusiveMassTransfer', object_name='pcDiffusiveBlending'),
            FieldSpec('diffusiveCorrelation', 'Diffusive Correlation', 'Frossling', object_name='pcDiffusiveCorrelation'),
            FieldSpec('diffusiveLe', 'Diffusive Le', '1.0', object_name='pcDiffusiveLe'),
        ),
        'isotropic_damping': (
            FieldSpec('origin', 'Origin', (0, 0, 0), 'vector', object_name='isoOrigin'),
            FieldSpec('direction', 'Direction', (-1, 0, 0), 'vector', object_name='isoDirection'),
            FieldSpec('scaleStart', 'Scale Start', '0', object_name='isoScaleStart'),
            FieldSpec('scaleDuration', 'Scale Duration', '600', object_name='isoScaleDuration'),
            FieldSpec('lambda', 'Lambda', '0.5', object_name='isoLambda'),
            FieldSpec('value', 'Value', (0, 0, 0), 'vector', object_name='isoValue'),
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
        ),
        'ou_force': (
            FieldSpec('sigma', 'Sigma', '0.090295', object_name='ouSigma'),
            FieldSpec('alpha', 'Alpha', '0.81532', object_name='ouAlpha'),
            FieldSpec('kUpper', 'kUpper', '10', object_name='ouKUpper'),
            FieldSpec('kLower', 'kLower', '7', object_name='ouKLower'),
        ),
        'zero_d': (
            FieldSpec('pressure', 'Pressure', '101325', object_name='zeroDPressure'),),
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
            FieldSpec('xiCorr/type', 'XiCorr Type', 'spherical', object_name='xiCorrType'),
            FieldSpec('xiCorr/cellZone', 'XiCorr Cell Zone', 'all', object_name='xiCorrCellZone'),
            FieldSpec('xiCorr/thickness', 'XiCorr Thickness [m]', '0.001', object_name='xiCorrThickness'),
            FieldSpec('xiCorr/cylinderFraction', 'XiCorr Cylinder Fraction', '0.25', object_name='xiCorrCylinderFraction'),
        ),
        'inter_region_heat': (
            FieldSpec('nbrRegion', 'Neighbour Region', '', object_name='irhtNbr'),
            FieldSpec('master', 'Master', False, 'bool', object_name='irhtMaster'),
            FieldSpec('interpolationMethod', 'Interpolation Method', 'intersection', object_name='irhtInterp'),
            FieldSpec('semiImplicit', 'Semi-implicit', False, 'bool', object_name='irhtSemi'),
        ),
        'inter_region_porosity': (
            FieldSpec('nbrRegion', 'Neighbour Region', '', object_name='irpfNbr'),
            FieldSpec('interpolationMethod', 'Interpolation Method', 'intersection', object_name='irpfInterp'),
            FieldSpec('d', 'd', (0, 0, 0), 'vector', object_name='irpfD'),
            FieldSpec('f', 'f', (0, 0, 0), 'vector', object_name='irpfF'),
            FieldSpec('origin', 'Origin', (0, 0, 0), 'vector', object_name='irpfOrigin'),
            FieldSpec('e1', 'e1', (0, 1, 0), 'vector', object_name='irpfE1'),
            FieldSpec('e2', 'e2', (0, 0, 1), 'vector', object_name='irpfE2'),
        ),
    }
