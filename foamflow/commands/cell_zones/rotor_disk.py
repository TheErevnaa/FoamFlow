# -*- coding: utf-8 -*-
"""The global Rotor Disk (``/models/fvModels/rotorDisk``): the dialog opened
by "Rotor Disk" on the Cell Zone Conditions page
(``foamflow.view.setup.cell_zone_conditions.rotor_disk_dialog.RotorDiskDialog``).

* ``cell_zones.rotor_disk.get`` -- the settings as the dialog shows them;
* ``cell_zones.rotor_disk.set`` -- one OK of the dialog;
* ``cell_zones.rotor_disk.deactivate`` -- its "Deactivate setting" button.

The fields are the dialog's fvModel fields (``SPECS``), keyed by their
leaf below the rotorDisk element (``targetCoeffTrim/thrust`` is a leaf of the
``targetCoeffTrim`` child). A save writes them in that order with the rule
of the fvModel editor the dialog uses: a missing element is created holding
its value (a vector with its components), a blank optional number removes
its leaf, and nothing is written while the rotor disk does not apply to the
case (the dialog then closes without writing).
"""
from __future__ import annotations

import json
from xml.sax.saxutils import escape

from ..errors import FieldError, ValidationFailed, field_refusal
from ..operations import Operation, Param

FAMILY = 'cell_zones'
DIALOG = 'foamflow.view.setup.cell_zone_conditions.rotor_disk_dialog.RotorDiskDialog'
FEATURE = 'rotor_disk'
FV_MODELS = '/models/fvModels'
XPATH = FV_MODELS + '/rotorDisk'
ALL = 'All'
CANNOT_BE_SAVED = 'rotor_disk_cannot_be_saved'
ZONE_REFUSED = 'Select a cell zone of the mesh or All.'

# (key, label, default, kind, choices (values), omit_blank) -- the dialog's FieldSpec list, in order
SPECS = (
    ('cellZone', 'Cell Zone', '', 'zone', (), False),
    ('nBlades', 'Number of Blades', '3', 'text', (), False),
    ('tipEffect', 'Tip Effect', '0.96', 'text', (), False),
    ('inletFlowType', 'Inlet Flow Type', 'local', 'combo', ('fixed', 'surfaceNormal', 'local'), False),
    ('inletVelocity', 'Inlet Velocity', (0, 0, 0), 'vector', (), False),
    ('origin', 'Origin', (0, 0, 0), 'vector', (), False),
    ('axis', 'Axis', (0, 1, 0), 'vector', (), False),
    ('refDirection', 'Reference Direction', (0, 0, 1), 'vector', (), False),
    ('omega', 'Omega', '1000 [rpm]', 'text', (), False),
    ('trimModel', 'Trim Model', 'fixedTrim', 'combo', ('fixedTrim', 'targetCoeffTrim'), False),
    ('theta0', 'Collective Pitch theta0 [deg]', '0', 'text', (), False),
    ('theta1c', 'Cyclic Pitch theta1c [deg]', '0', 'text', (), False),
    ('theta1s', 'Cyclic Pitch theta1s [deg]', '0', 'text', (), False),
    ('beta0', 'Coning Angle beta0 [deg]', '0', 'text', (), False),
    ('beta1c', 'Lateral Flapping beta1c [deg]', '0', 'text', (), False),
    ('beta2s', 'Longitudinal Flapping beta2s [deg]', '0', 'text', (), False),
    ('rhoRef', 'rhoRef', '', 'text', (), False),
    ('geometryMode', 'Geometry Mode', 'specified', 'combo', ('specified', 'auto'), False),
    ('pointAbove', 'Point Above (auto mode)', '', 'text', (), False),
    ('targetCoeffTrim/useCoeffs', 'Target Trim: targets are coefficients (useCoeffs)', True, 'bool', (), False),
    ('targetCoeffTrim/thrust', 'Target Trim: thrust (coefficient, or [N])', '0', 'text', (), False),
    ('targetCoeffTrim/pitch', 'Target Trim: pitch moment (coefficient, or [N m])', '0', 'text', (), False),
    ('targetCoeffTrim/roll', 'Target Trim: roll moment (coefficient, or [N m])', '0', 'text', (), False),
    ('targetCoeffTrim/theta0Ini', 'Target Trim: initial collective pitch theta0Ini [deg]', '0', 'text', (), False),
    ('targetCoeffTrim/theta1cIni', 'Target Trim: initial cyclic pitch theta1cIni [deg]', '0', 'text', (), False),
    ('targetCoeffTrim/theta1sIni', 'Target Trim: initial cyclic pitch theta1sIni [deg]', '0', 'text', (), False),
    ('targetCoeffTrim/calcFrequency', 'Target Trim: calculation frequency [time steps]', '1', 'text', (), False),
    ('targetCoeffTrim/alpha', 'Target Trim: coefficient conversion alpha', '1', 'text', (), False),
    ('targetCoeffTrim/nIter', 'Target Trim: max iterations nIter (blank = 50)', '', 'text', (), True),
    ('targetCoeffTrim/tol', 'Target Trim: tolerance tol (blank = 1e-8)', '', 'text', (), True),
    ('targetCoeffTrim/relax', 'Target Trim: relaxation relax (blank = 1)', '', 'text', (), True),
    ('targetCoeffTrim/dTheta', 'Target Trim: pitch perturbation dTheta [deg] (blank = 0.1)', '', 'text', (), True),
    ('targetTrim', 'targetCoeffTrim body (YAML, replaces the Target Trim fields)', '', 'text', (), False),
    ('inletNormalVelocity', 'Inlet Normal Velocity (surfaceNormal)', '', 'text', (), False),
    ('UName', 'Velocity Field Name (blank = U)', '', 'text', (), False),
)
KEYS = {spec[0]: spec for spec in SPECS}
OTHER_KEYS = ('enabled', 'blade', 'profiles')
READ_ONLY = ('state', 'cell_zones')


# ------------------------------------------------------------------ reading

def zone_values(db) -> list:
    """The cell zones the dialog offers (every region's zones, then All)."""
    out = [name for region in db.getRegions() for _czid, name in db.getCellZones(region)]
    return out + [ALL]


def _stored(db, key, kind, default):
    path = f'{XPATH}/{key}'
    try:
        if kind == 'vector':
            return [str(c) for c in db.getVector(path)]
        value = db.getValue(path)
        if kind == 'bool':
            return str(value).lower() in ('true', 'yes', 'on', '1')
        if kind in ('combo', 'zone'):
            return value if value not in (None, '') else _default(kind, default)
        return str(value if value is not None else default)
    except Exception:                                  # noqa: BLE001 - the dialog shows the default
        return _default(kind, default)


def _default(kind, default):
    if kind == 'vector':
        return [str(c) for c in default]
    if kind == 'bool':
        return bool(default)
    return default


def _json(text, default):
    try:
        return json.loads(text) if text else default
    except (TypeError, ValueError):
        return default


def read(db) -> dict:
    from foamflow.openfoam.feature_availability import FeatureAvailability
    zones = zone_values(db)
    out = {'enabled': _enabled(db)}
    for key, _label, default, kind, choices, _omit in SPECS:
        out[key] = _stored(db, key, kind, default)
    if out['cellZone'] not in zones:
        # FA-A34-4: a stored zone the mesh does not hold is not offered; the first real zone is shown
        out['cellZone'] = zones[0]
    try:
        out['blade'] = _json(db.getValue(XPATH + '/blade'), [])
        out['profiles'] = _json(db.getValue(XPATH + '/profiles'), {})
    except LookupError:
        out['blade'], out['profiles'] = [], {}
    out['state'] = FeatureAvailability.from_db(db).state(FEATURE).value
    out['cell_zones'] = zones
    return out


def _enabled(db) -> bool:
    try:
        return db.getAttribute(XPATH, 'disabled') == 'false'
    except Exception:                                  # noqa: BLE001 - absent: not enabled
        return False


# ------------------------------------------------------------------ checking

def _text(value):
    if isinstance(value, bool) or value is None or isinstance(value, (list, dict)):
        raise TypeError(value)
    return value if isinstance(value, str) else repr(value) if isinstance(value, float) else str(value)


def _number(value) -> float:
    if isinstance(value, bool):
        raise TypeError(value)
    return float(value)


def _blade(value) -> list:
    if not isinstance(value, list):
        raise TypeError(value)
    out = []
    for row in value:
        if not isinstance(row, (list, tuple)) or len(row) != 2 or not isinstance(row[0], str) \
                or not isinstance(row[1], (list, tuple)) or len(row[1]) != 3:
            raise TypeError(row)
        out.append([row[0], [_number(v) for v in row[1]]])
    return out


def _profiles(value) -> dict:
    if not isinstance(value, dict):
        raise TypeError(value)
    out = {}
    for name, spec in value.items():
        if not isinstance(spec, dict):
            raise TypeError(spec)
        kind = spec.get('type', 'lookup')
        if kind == 'series':
            out[name] = {'type': 'series', 'CdCoeffs': [_number(v) for v in spec.get('CdCoeffs', [])],
                         'ClCoeffs': [_number(v) for v in spec.get('ClCoeffs', [])]}
        else:
            rows = spec.get('data', [])
            if not isinstance(rows, list) or any(not isinstance(r, (list, tuple)) or len(r) != 3 for r in rows):
                raise TypeError(rows)
            out[name] = {'type': kind, 'data': [[_number(v) for v in r] for r in rows]}
    return out


def shape_refusals(settings: dict, stored: dict) -> list:
    out = []
    for key, value in settings.items():
        if key in READ_ONLY:
            continue
        field = f'settings.{key}'
        if key == 'enabled':
            if not isinstance(value, bool):
                out.append(FieldError(field, 'wrong_type', 'Enable: give true or false'))
            continue
        if key in ('blade', 'profiles'):
            try:
                (_blade if key == 'blade' else _profiles)(value)
            except (TypeError, ValueError):
                shape = '[[profile, [radius, twist, chord]], ...]' if key == 'blade' else \
                    '{name: {type: lookup, data: [[angle, Cd, Cl], ...]} or {type: series, CdCoeffs, ClCoeffs}}'
                out.append(FieldError(field, 'wrong_type', f'{key}: give {shape}'))
            continue
        if key not in KEYS:
            out.append(FieldError(field, 'unknown_field', f'{key!r} is not a Rotor Disk setting'))
            continue
        _key, label, _default, kind, choices, _omit = KEYS[key]
        if kind == 'bool':
            if not isinstance(value, bool):
                out.append(FieldError(field, 'wrong_type', f'{label}: give true or false'))
        elif kind == 'vector':
            if not isinstance(value, (list, tuple)) or len(value) != 3:
                out.append(FieldError(field, 'wrong_type', f'{label}: give [x, y, z]'))
            else:
                for axis, item in zip('xyz', value):
                    try:
                        _text(item)
                    except TypeError:
                        out.append(FieldError(f'{field}.{axis}', 'wrong_type', f'{label} {axis}: give a number'))
        else:
            try:
                _text(value)
            except TypeError:
                out.append(FieldError(field, 'wrong_type', f'{label}: give a text'))
                continue
            # a combo offers its choices and, kept as it is, a stored value outside them
            if kind == 'combo' and value not in choices and value != stored[key]:
                out.append(FieldError(field, 'not_a_choice', f'{label}: {value!r} is not one of {list(choices)}',
                                      choices=list(choices)))
            elif kind == 'zone' and value not in stored['cell_zones']:
                out.append(FieldError(field, 'not_a_choice', ZONE_REFUSED, choices=stored['cell_zones']))
    return out


def merged(stored: dict, settings: dict) -> dict:
    out = {k: stored[k] for k in list(KEYS) + list(OTHER_KEYS)}
    out.update({k: v for k, v in settings.items() if k in KEYS or k in OTHER_KEYS})
    for key, (_k, _label, _default, kind, _choices, _omit) in KEYS.items():
        if kind == 'vector':
            out[key] = [_text(v) for v in out[key]]
        elif kind != 'bool':
            out[key] = _text(out[key])
    out['blade'] = _blade(out['blade'])
    out['profiles'] = _profiles(out['profiles'])
    return out


def save_refusals(s: dict, zones: list) -> list:
    """AUD-108/120: an enabled rotor disk without usable blade and profile
    tables, or on a zone the mesh does not hold, is refused before anything is
    written (the dialog's "Rotor Disk cannot be saved")."""
    from foamflow.base.fv_models.fv_model import rotor_disk_table_errors
    if not s['enabled']:
        return []
    out = []
    if s['cellZone'] not in zones:
        out.append(FieldError('settings.cellZone', 'not_a_choice', ZONE_REFUSED, choices=zones))
    for message in rotor_disk_table_errors(s['blade'], s['profiles']):
        field = 'settings.blade' if message.startswith(('The blade', 'Blade row')) else 'settings.profiles'
        out.append(FieldError(field, 'schema_refused', message))
    return out


# ------------------------------------------------------------------ writing

def _ensure(db, parent, tag, inner=''):
    from foamflow.coredb import coredb
    if not db.exists(f'{parent}/{tag}'):
        db.addElementFromString(parent, coredb.required_element_xml(parent, tag, inner))


def _write(db, s: dict, at: list) -> None:
    """The fvModel editor's save on the given values."""
    at[0] = 'settings.enabled'
    if not db.exists(XPATH):
        _ensure(db, FV_MODELS, 'rotorDisk')
    db.setAttribute(XPATH, 'disabled', 'false' if s['enabled'] else 'true')
    for key, label, _default, kind, _choices, omit_blank in SPECS:
        at[0] = f'settings.{key}'
        value = s[key]
        if omit_blank and not value.strip():
            if db.exists(f'{XPATH}/{key}'):
                db.removeElement(f'{XPATH}/{key}')
            continue
        parent = XPATH
        tags = key.split('/')
        path = parent
        for i, tag in enumerate(tags):
            path = f'{parent}/{tag}'
            if not db.exists(path):
                inner = ''
                if kind == 'vector' and path == f'{XPATH}/{key}':
                    # GAP-V05-34: a new vector leaf is seeded with its components
                    inner = ''.join(f'<{a}>{c.strip() or 0}</{a}>' for a, c in zip('xyz', value))
                elif i == len(tags) - 1 and kind not in ('vector', 'combo', 'zone', 'bool'):
                    # FA-A02-8: a new leaf is created holding its value
                    inner = escape(value)
                _ensure(db, parent, tag, inner)
            parent = path
        if kind == 'vector':
            for axis, component in zip('xyz', value):
                at[0] = f'settings.{key}.{axis}'
                axis_path = f'{path}/{axis}'
                if not db.exists(axis_path):
                    _ensure(db, path, axis)
                db.setValue(axis_path, component, axis)
        elif kind == 'bool':
            db.setValue(path, 'true' if value else 'false', label)
        else:
            db.setValue(path, value, label)


def get() -> dict:
    from foamflow.coredb import coredb
    return read(coredb.CoreDB())


def set_(settings: dict = None) -> dict:
    from foamflow.coredb import coredb
    from foamflow.coredb.libdb import DocumentInvalid, ValueException
    from foamflow.openfoam.feature_availability import ApplicabilityState, FeatureAvailability
    settings = dict(settings or {})
    db = coredb.CoreDB()
    stored = read(db)
    errors = shape_refusals(settings, stored)
    if errors:
        raise ValidationFailed(errors=errors)
    s = merged(stored, settings)
    errors = save_refusals(s, stored['cell_zones'])
    if errors:
        raise ValidationFailed(errors=errors, reason=CANNOT_BE_SAVED)
    if FeatureAvailability.from_db(db).state(FEATURE) is not ApplicabilityState.ACTIVE:
        return {'written': False, 'settings': {k: s[k] for k in list(KEYS) + list(OTHER_KEYS)}}
    at = ['']
    try:
        _write(db, s, at)
        if s['enabled']:
            for tag in ('blade', 'profiles'):
                at[0] = f'settings.{tag}'
                path = f'{XPATH}/{tag}'
                if not db.exists(path):
                    db.addElementFromString(XPATH, f'<{tag} xmlns="https://foamflow.org"/>')
                db.setValue(path, json.dumps(s[tag]))
    except (ValueException, DocumentInvalid) as exc:
        raise ValidationFailed(errors=[field_refusal(at[0], exc)]) from exc
    return {'written': True, 'settings': {k: s[k] for k in list(KEYS) + list(OTHER_KEYS)}}


def deactivate() -> dict:
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    if db.exists(XPATH):
        db.setAttribute(XPATH, 'disabled', 'true')
    return {'enabled': False}


def _settings_schema() -> dict:
    props = {'enabled': {'type': 'boolean', 'description': 'Enable (the rotorDisk fvModel is written when true)'},
             'blade': {'type': 'array', 'description': '[[profile name, [radius, twist, chord]], ...]'},
             'profiles': {'type': 'object', 'description': '{name: {type: lookup, data: [[angle, Cd, Cl], ...]} '
                                                           'or {type: series, CdCoeffs: [...], ClCoeffs: [...]}}'},
             'state': {'type': 'string', 'description': 'read only (the answer of get); ignored'},
             'cell_zones': {'type': 'array', 'description': 'read only (the answer of get); ignored'}}
    for key, label, _default, kind, choices, omit_blank in SPECS:
        if kind == 'vector':
            props[key] = {'type': 'array', 'minItems': 3, 'maxItems': 3, 'items': {'type': ['number', 'string']},
                          'description': label}
        elif kind == 'bool':
            props[key] = {'type': 'boolean', 'description': label}
        elif kind == 'combo':
            props[key] = {'type': 'string', 'description': f'{label}: one of {list(choices)}'}
        elif kind == 'zone':
            props[key] = {'type': 'string', 'description': f'{label}: a cell zone of the mesh or {ALL}'}
        else:
            props[key] = {'type': ['number', 'string'] if key != 'targetTrim' else 'string',
                          'description': label + (' (blank removes it)' if omit_blank else '')}
    return {'type': 'object', 'additionalProperties': False, 'properties': props}


def operations() -> list:
    return [
        Operation('cell_zones.rotor_disk.get', FAMILY, get, (), result='object', errors=('no_case', 'validation_failed'),
                  description='the global Rotor Disk as the dialog shows it: enabled, its fields, blade and '
                              'profiles, plus state (active, inactive_configured, hidden_default) and '
                              'cell_zones (the zones it can be put on)',
                  source=DIALOG + '.__init__'),
        Operation('cell_zones.rotor_disk.set', FAMILY, set_,
                  (Param('settings', 'object', required=False, default={}, schema=_settings_schema(),
                         description='the Rotor Disk settings; keys left out keep their stored value'),),
                  result='object', errors=('validation_failed', 'persistence_failed', 'no_case'), writes=True,
                  transaction='command',
                  description='one OK of the Rotor Disk dialog, in one transaction. Enabled, it is refused '
                              '(reason rotor_disk_cannot_be_saved) without a blade and profile table v13 '
                              'accepts or on a zone the mesh does not hold; then every field is written in '
                              'order (the store refuses the first value it does not take, nothing kept), and '
                              'the tables when enabled. Nothing is written while the rotor disk does not '
                              'apply to the case: {written: false}',
                  source=DIALOG + '._accept'),
        Operation('cell_zones.rotor_disk.deactivate', FAMILY, deactivate, (), result='object',
                  errors=('persistence_failed', 'no_case', 'validation_failed'), writes=True, transaction='command',
                  description='the "Deactivate setting" button: mark the stored rotor disk disabled',
                  source='foamflow.view.setup.models.fvmodel_editor.FvModelEditor.deactivate'),
    ]


# FF-0351: v13 takes `cellZone all` as the whole mesh (generatedCellZone.C:100-105)
# and the writer maps the value All to it, so a mesh cell zone named All is the
# same value as the fixed All item: the list carries one All, not two.
_zone_values_with_mesh_all = zone_values


def zone_values(db) -> list:
    """The cell zones the dialog offers (every region's zones, then All once)."""
    return [name for name in _zone_values_with_mesh_all(db)[:-1] if name != ALL] + [ALL]


zone_values.__wrapped__ = _zone_values_with_mesh_all


# FF-0345: an OK that changes nothing writes nothing. The values are compared
# after the same checks and merge the save runs; the stored zone is compared as
# stored (read() shows the first zone for one the mesh no longer holds).
_set_always_writes = set_


def _unchanged(db, stored: dict, s: dict) -> bool:
    if any(s[k] != stored[k] for k in list(KEYS) + list(OTHER_KEYS)):
        return False
    if not db.exists(XPATH):
        return not s['enabled']
    try:
        return db.getValue(f'{XPATH}/cellZone') == s['cellZone']
    except LookupError:
        return False


def set_(settings: dict = None) -> dict:
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    stored = read(db)
    given = dict(settings or {})
    if not shape_refusals(given, stored):
        s = merged(stored, given)
        if not save_refusals(s, stored['cell_zones']) and _unchanged(db, stored, s):
            return {'written': False, 'unchanged': True,
                    'settings': {k: s[k] for k in list(KEYS) + list(OTHER_KEYS)}}
    return _set_always_writes(settings)


set_.__wrapped__ = _set_always_writes


# local API review G-S3: the combo settings carry their v13 names as an enum, not only in the
# description: inletFlowType rotorDisk.C:64-69 (fixed, surfaceNormal, local);
# trimModel fixedTrim.H:65, targetCoeffTrim.H:150; geometryMode rotorDisk.C:296-381
# (specified, auto).
_settings_schema_without_enum = _settings_schema


def _settings_schema() -> dict:
    schema = _settings_schema_without_enum()
    for key, _label, _default, kind, choices, _omit in SPECS:
        if kind == 'combo':
            schema['properties'][key]['enum'] = list(choices)
    return schema


_settings_schema.__wrapped__ = _settings_schema_without_enum


# GW.6 lane A, DF-19 (owner yes 2026-12-07): rhoRef starts empty and is written only when filled (v13 rotorDisk.C:
# 107-111 reads it only if present). An enabled rotor disk with an empty rhoRef on an incompressibleFluid case is
# refused here, with the reason (rotorDisk.C:556-560) and what to enter; a compressible case is never refused.
_save_refusals_without_rho_ref = save_refusals


def save_refusals(s: dict, zones: list) -> list:
    out = _save_refusals_without_rho_ref(s, zones)
    if s.get('enabled') and not str(s.get('rhoRef') or '').strip():
        from foamflow.base.fv_models.fv_model import RHO_REF_REQUIRED, rotorDiskNeedsRhoRef
        if rotorDiskNeedsRhoRef():
            out.append(FieldError('settings.rhoRef', 'missing', RHO_REF_REQUIRED, reason='required'))
    return out


save_refusals.__wrapped__ = _save_refusals_without_rho_ref
