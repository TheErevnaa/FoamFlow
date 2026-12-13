# -*- coding: utf-8 -*-
"""Wave conditions (work package S1-4): the Wave Conditions dialog
(foamflow/view/setup/models/wave_conditions_dialog.py) as commands.

``models.wave_conditions.get``  -- what the dialog opens with.
``models.wave_conditions.save`` -- the dialog's OK in one transaction.
``models.wave_conditions.check`` -- the save's checks without writing.

``waves`` is the dialog's table: a list of rows
``{model, length, amplitude, depth, phase, angle, offset, irregular}`` (texts;
a blank text is not written). ``irregular`` is the irregular wave's spectrum
``{spectrum, n, span, level, <spectrum coefficients>}`` and is read only for
an ``irregular`` row; null means the defaults. The rows are assembled into
the stored ``waves`` body exactly as the dialog assembled them.

Checks, in the dialog's order (``validation_failed`` with ``details.reason``):
``irregular_n``, ``irregular_span``, ``irregular_angle`` (``row``),
``atm_vector`` / ``atm_number`` (``key``), ``vector`` (``field`` origin or
direction), ``u_mean``, ``scale``, ``cross_scale``.
"""
from __future__ import annotations

import re

from ..errors import FieldError, ValidationFailed
from ..operations import Operation, Param

XPATH = '/regions/region/multiphase/waveConditions'  # MRMP: per region (RegionDB.waveConditionsXPath)
WAVE_MODELS = ('Airy', 'Stokes2', 'Stokes5', 'solitary', 'irregular')  # FA-RE-002; GAP-V05-35 (irregular.C:79-86)
PARAM_KEYS = ('length', 'amplitude', 'depth', 'phase', 'angle', 'offset')  # solitary.C:104
ATM_KEYS = ('UGasRef', 'hRef', 'hWaveMin', 'hWaveMax')
IRREGULAR_UNUSED = ('length', 'amplitude', 'phase')
# spectrum -> ((key, label, default, required), ...)
IRREGULAR_SPECTRA = {
    # PiersonMoskowitz.C:65-67
    'PiersonMoskowitz': (('U19_5', 'Air speed 19.5 m above the surface [m/s]', '15', True),
                         ('alpha', 'alpha [-]', '', False),
                         ('beta', 'beta [-]', '', False)),
    # JONSWAP.C:65-67
    'JONSWAP': (('U10', 'Air speed 10 m above the surface [m/s]', '10', True),
                ('F', 'Fetch [m]', '200e3', True),
                ('gamma', 'Peakedness gamma [-]', '', False)),
    # GodaJONSWAP.C:65-67
    'GodaJONSWAP': (('Hs', 'Significant wave height [m]', '2', True),
                    ('Ts', 'Significant wave period [s]', '6', True),
                    ('gamma', 'Peakedness gamma [-]', '', False)),
}
IRREGULAR_DEFAULTS = {'spectrum': 'PiersonMoskowitz', 'n': '16', 'span': '(0.01 0.99)'}

_NUM = r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?'
_VEC = re.compile(r'^\(\s*%s\s+%s\s+%s\s*\)$' % (_NUM, _NUM, _NUM))


def irregular_of(vals) -> dict:
    """The irregular dict a new table row starts with (the dialog's _initIrregularRow)."""
    d = dict(IRREGULAR_DEFAULTS)
    d.update({k: str(v) for k, v in (vals or {}).items() if k not in PARAM_KEYS})
    return d


def parse_waves(text) -> list:
    """The stored waves body as table rows (the dialog's _parseWaves)."""
    from foamflow.openfoam.constant.wave_properties import v13Waves
    rows = []
    for m in re.finditer(r'(\w+)\s*\{([^}]*)\}', v13Waves(text or '')):  # FA-RE-002
        vals = {km.group(1): km.group(2).strip() for km in re.finditer(r'(\w+)\s+([^;]+);', m.group(2))}
        model = m.group(1) if m.group(1) in WAVE_MODELS else WAVE_MODELS[0]
        row = {'model': model, **{k: vals.get(k, '') for k in PARAM_KEYS}, 'irregular': irregular_of(vals)}
        rows.append(row)
    return rows


def irregular_lines(d) -> list:
    d = d or dict(IRREGULAR_DEFAULTS)
    if not any(k in d for k, *_ in IRREGULAR_SPECTRA.get(d.get('spectrum'), ())):
        # a new row: the required coefficients start at the v13 Usage example
        d = dict(d)
        d.update({k: df for k, _l, df, req in IRREGULAR_SPECTRA.get(d.get('spectrum'), ()) if req})
    lines = []
    for k in ('spectrum', 'n', 'span', 'level'):
        if str(d.get(k, '')).strip():
            lines.append(f'    {k}      {d[k]};')
    for k, _l, _df, _r in IRREGULAR_SPECTRA.get(d.get('spectrum'), ()):
        if str(d.get(k, '')).strip():
            lines.append(f'    {k}      {d[k]};')
    return lines


def assemble_waves(rows) -> str:
    blocks = []
    for row in rows:
        model = row['model']
        lines = [model, '{']
        for k in PARAM_KEYS:
            v = str(row.get(k) or '').strip()
            if v and not (model == 'irregular' and k in IRREGULAR_UNUSED):
                lines.append(f'    {k}      {v};')
        if model == 'irregular':  # GAP-V05-35..38
            lines.extend(irregular_lines(row.get('irregular')))
        lines.append('}')
        blocks.append('\n'.join(lines))
    return '\n'.join(blocks)


def _refuse(reason, message, **details):
    return ValidationFailed(message, reason=reason, errors=[_field_error(reason, message, details)], **details)


def problem(v) -> ValidationFailed | None:
    """The dialog's checks, in its order; the first refusal or None."""
    for i, row in enumerate(v['waves']):
        if row['model'] != 'irregular':
            continue
        d = row.get('irregular') or dict(IRREGULAR_DEFAULTS)  # null: a new row's defaults
        try:
            if int(d.get('n', '')) < 1:
                raise ValueError
        except ValueError:
            return _refuse('irregular_n', 'Irregular wave: n must be a positive whole number.', row=i)
        try:
            lo, hi = (float(x) for x in d.get('span', '').strip('() ').split())
            if not 0 <= lo < hi <= 1:
                raise ValueError
        except ValueError:
            return _refuse('irregular_span',
                           'Irregular wave: the sampled fraction must be two numbers 0 <= from < to <= 1.', row=i)
        if not str(row.get('angle') or '').strip():
            return _refuse('irregular_angle',
                           'Irregular wave: Angle is required (waveSuperposition reads it per wave).', row=i)
    atm = v['atm_boundary_layer']
    if atm is not None:
        if not re.match(r'^\(\s*%s\s+%s\s+%s\s*\)$' % (_NUM, _NUM, _NUM), atm.get('UGasRef', '')):
            return _refuse('atm_vector', 'UGasRef must be a vector such as (10 0 0).', key='UGasRef')
        for key in ('hRef', 'hWaveMin', 'hWaveMax'):
            if not re.match(r'^%s$' % _NUM, atm.get(key, '')):
                return _refuse('atm_number', f'{key} must be a number.', key=key)
    # FA-A02-10: origin and direction are vectors (waveSuperposition.C:184-185)
    for field, label in (('origin', 'Origin'), ('direction', 'Direction')):
        text = v[field].strip()
        if text and not _VEC.match(text):
            return _refuse('vector', f'{label} must be a vector such as (0 0 0).', field=field)
    # RV-X3-3: UMean is a Function1<vector> (waveSuperposition.C:188-196)
    u_mean = v['u_mean'].strip()
    if u_mean and not _VEC.match(u_mean) and not is_function1_entry('UMean', u_mean):
        return _refuse('u_mean', 'Mean Velocity (UMean) must be a vector such as (0 0 0) or an OpenFOAM '
                                 'Function1, such as table ((0 (0 0 0)) (10 (1 0 0))).')
    return _scale_problem(v)


def is_function1_entry(key, text):
    """RV-X3-3: True when ``<key> <text>;`` reads as a Function1 entry
    (Function1New.C:39-75)."""
    from foamflow.openfoam.function_objects.custom import CustomFunctionObjectError, parseEntries
    try:
        entries = parseEntries(f'{key} {text};')
    except CustomFunctionObjectError:
        return False
    if list(entries) != [key]:
        return False
    value = entries[key]
    if isinstance(value, dict):
        return 'type' in value
    if isinstance(value, str):
        return bool(re.fullmatch(r'[A-Za-z_]\w*', value))
    if isinstance(value, list) and value:
        return isinstance(value[0], str) and bool(re.fullmatch(r'[A-Za-z_]\w*', value[0]))
    return False


def get() -> dict:
    """The dialog's _load (the widgets' own defaults where nothing is stored)."""
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    out = {'enabled': False, 'origin': '(0 0 0)', 'direction': '(1 0 0)', 'u_mean': '(0 0 0)', 'scale': '',
           'waves': [], 'atm_boundary_layer': None, 'set_waves': False, 'set_waves_alpha': ''}
    if not db.exists(XPATH):
        return out
    out['enabled'] = db.getAttribute(XPATH, 'disabled') != 'true'
    out['origin'] = db.getValue(XPATH + '/origin')
    out['direction'] = db.getValue(XPATH + '/direction')
    out['u_mean'] = db.getValue(XPATH + '/UMean')
    if db.exists(XPATH + '/scale'):
        out['scale'] = db.getValue(XPATH + '/scale') or ''
    if db.exists(XPATH + '/waves'):
        out['waves'] = parse_waves(db.getValue(XPATH + '/waves'))
    stored = {k: db.getValue(XPATH + '/' + k) for k in ATM_KEYS if db.exists(XPATH + '/' + k)}  # GAP-V05-39
    if stored:
        out['atm_boundary_layer'] = {k: (stored.get(k) or '').strip() for k in ATM_KEYS}
    if db.exists(XPATH + '/setWavesAlpha'):  # GG-319/337/802
        out['set_waves'] = True
        out['set_waves_alpha'] = db.getValue(XPATH + '/setWavesAlpha') or ''
    return out


def _check_shape(values):
    errors = []
    rows = values.get('waves')
    if rows is not None:
        for i, row in enumerate(rows):
            if not isinstance(row, dict):
                errors.append(FieldError(f'waves[{i}]', 'wrong_type', 'an object is expected'))
                continue
            for k in row:
                if k not in ('model', 'irregular', *PARAM_KEYS):
                    errors.append(FieldError(f'waves[{i}].{k}', 'unknown_field', f'a wave row has no {k!r}'))
            if row.get('model') not in WAVE_MODELS:
                errors.append(FieldError(f'waves[{i}].model', 'not_a_choice',
                                         f'{row.get("model")!r} is not one of {", ".join(WAVE_MODELS)}'))
            if row.get('irregular') is not None and not isinstance(row['irregular'], dict):
                errors.append(FieldError(f'waves[{i}].irregular', 'wrong_type', 'an object or null is expected'))
    atm = values.get('atm_boundary_layer')
    if atm is not None:
        for k in atm:
            if k not in ATM_KEYS:
                errors.append(FieldError(f'atm_boundary_layer.{k}', 'unknown_field', f'no leaf {k!r}'))
    if errors:
        raise ValidationFailed(errors=errors)


def _merged(values) -> dict:
    """The stored values with the given ones over them (a key left out keeps its value)."""
    _check_shape(values)
    v = get()
    v.update(values)
    if v['atm_boundary_layer'] is not None:
        v['atm_boundary_layer'] = {k: str(v['atm_boundary_layer'].get(k, '')).strip() for k in ATM_KEYS}
    return v


def check(**values) -> dict:
    """``{ok, reason, message, details}``: the first check save would refuse with."""
    refused = problem(_merged(values))
    if refused is None:
        return {'ok': True, 'reason': '', 'message': '', 'details': {}}
    details = {k: x for k, x in refused.details.items() if k not in ('reason', 'errors')}
    return {'ok': False, 'reason': refused.details.get('reason', ''), 'message': refused.message,
            'details': details}


def save(**values) -> dict:
    from foamflow.coredb import coredb
    from foamflow.openfoam.constant.wave_properties import (defaultSetWavesAlpha, setAtmBoundaryLayer,
                                                            setSetWavesAlpha)
    v = _merged(values)
    refused = problem(v)
    if refused is not None:
        raise refused
    db = coredb.CoreDB()
    if not db.exists(XPATH):
        # waveConditions is the last child of multiphaseModels, so an
        # append-at-end insertion is schema-valid.
        db.addElementFromString(
            XPATH.rsplit('/', 1)[0],
            '<waveConditions xmlns="https://foamflow.org" disabled="true">'
            '<origin>(0 0 0)</origin><direction>(1 0 0)</direction>'
            '<waves></waves><UMean>(0 0 0)</UMean>'
            '<scale></scale></waveConditions>')
    db.setAttribute(XPATH, 'disabled', 'false' if v['enabled'] else 'true')
    db.setValue(XPATH + '/origin', v['origin'].strip() or '(0 0 0)')
    db.setValue(XPATH + '/direction', v['direction'].strip() or '(1 0 0)')
    db.setValue(XPATH + '/UMean', v['u_mean'].strip() or '(0 0 0)')
    db.setValue(XPATH + '/waves', assemble_waves(v['waves']))
    if db.exists(XPATH + '/scale'):
        db.setValue(XPATH + '/scale', v['scale'].strip())
    setAtmBoundaryLayer(db, v['atm_boundary_layer'])  # GAP-V05-39
    # GG-319/337/802: off removes it; a blank name falls back to the default alpha field.
    setSetWavesAlpha(db, (v['set_waves_alpha'].strip() or defaultSetWavesAlpha(db)) if v['set_waves'] else None)
    return {'waves': assemble_waves(v['waves'])}


def operations() -> list:
    src = 'foamflow/view/setup/models/wave_conditions_dialog.py WaveConditionsDialog'
    params = (
        Param('enabled', 'boolean', required=False, description='wave boundary conditions on'),
        Param('origin', 'string', required=False, description="vector text '(x y z)'; blank = (0 0 0)"),
        Param('direction', 'string', required=False, description="vector text '(x y z)'; blank = (1 0 0)"),
        Param('u_mean', 'string', required=False,
              description="mean velocity: vector text or an OpenFOAM Function1; blank = (0 0 0)"),
        Param('scale', 'string', required=False, description='scale along the direction: a number or Function1 text; blank = none'), _CROSS_SCALE_PARAM,
        Param('waves', 'array', required=False,
              description='rows {model: ' + '|'.join(WAVE_MODELS) + ', ' + ', '.join(PARAM_KEYS)
                          + ' (texts), irregular: {spectrum, n, span, level, coefficients} or null}'),
        Param('atm_boundary_layer', 'object', required=False, nullable=True,
              description='{' + ', '.join(ATM_KEYS) + '} texts, or null to remove the layer'),
        Param('set_waves', 'boolean', required=False, description='initialise the fields with setWaves'),
        Param('set_waves_alpha', 'string', required=False,
              description='setWaves alpha field; blank = the default for the case'),
    )
    return [
        Operation('models.wave_conditions.get', 'models', get, (), result='object', errors=('no_case',),
                  description='the wave conditions as the dialog opens with them (the keys of '
                              'models.wave_conditions.save)', source=src + '._load'),
        Operation('models.wave_conditions.save', 'models', save, params, result='object',
                  errors=('validation_failed', 'no_case', 'persistence_failed'),
                  description='{waves}: the wave conditions in one transaction; a key left out keeps its value',
                  writes=True, transaction='command', source=src + '._accept'),
        Operation('models.wave_conditions.check', 'models', check, params, result='object',
                  errors=('validation_failed', 'no_case'),
                  description='{ok, reason, message, details}: the checks of models.wave_conditions.save '
                              'without writing (reasons irregular_n, irregular_span, irregular_angle, '
                              'atm_vector, atm_number, vector, u_mean, scale, cross_scale)',
                  source=src + '._irregularError/_atmError'),
    ]


# ----------------------------------------------------------------------------- API_CONVENTIONS.md 4.2
# a refusal of the dialog -> (field code, the field under the row / key it names)
_FIELD_CODE = {'irregular_n': ('not_an_integer', 'irregular.n'), 'irregular_span': ('out_of_range', 'irregular.span'),
               'irregular_angle': ('empty', 'angle'), 'atm_vector': ('schema_refused', ''),
               'atm_number': ('not_a_number', ''), 'vector': ('schema_refused', ''), 'u_mean': ('schema_refused', '')}


def _field_error(reason, message, details) -> dict:
    """The field error of a refusal: the wave row's cell, the atmospheric-layer leaf, or the box."""
    code, leaf = _FIELD_CODE.get(reason, ('schema_refused', ''))
    if 'row' in details:
        field = f"waves[{details['row']}].{leaf}"
    elif 'key' in details:
        field = f"atm_boundary_layer.{details['key']}"
    else:
        field = details.get('field') or reason
    return FieldError(field, code, message, reason=reason)


# local API review G-S1: the refusal of reason ``vector`` keeps its field in ``details`` (the
# ``field`` keyword went to the error's top-level field only, so models.wave_conditions.check
# answered details {} and the save's details did not say which vector).
_refuse_field_on_top_only = _refuse


def _refuse(reason, message, **details):  # noqa: F811
    out = _refuse_field_on_top_only(reason, message, **details)
    if 'field' in details:
        out.details.setdefault('field', details['field'])
    return out


_refuse.__wrapped__ = _refuse_field_on_top_only


# ---- MRMP / FF-0841 (lane C): the wave conditions are stored per region --------------------------------
# constant/<region>/waveProperties is read by the region's own module (foamMultiRun builds each region from
# regionSolvers, OpenFOAM-13 regionSolvers.C:122-158), so the wave conditions live in the region's
# multiphase element (RegionDB.waveConditionsXPath). get / save / check take ``region``: required in a
# multi-region case (missing / required), unknown = not_found; a single-region case keeps its one region.
# A solid or film region has no free surface: enabling waves there is refused (region / not_applicable).
# The atmospheric-layer and setWaves leaves are written here against the region's element (the writer-side
# helpers in openfoam/constant/wave_properties.py are lane A's). Appended so no cited line moves.
def _wave_region(db, region=None) -> str:
    from foamflow.commands.models.multiphase import _region
    return _region(db, region)


def _region_xpath(rname) -> str:
    from foamflow.coredb.region_db import RegionDB
    return RegionDB.waveConditionsXPath(rname)


def _get_at(db, xp) -> dict:
    out = {'enabled': False, 'origin': '(0 0 0)', 'direction': '(1 0 0)', 'u_mean': '(0 0 0)', 'scale': '', 'cross_scale': '',
           'waves': [], 'atm_boundary_layer': None, 'set_waves': False, 'set_waves_alpha': ''}
    if not db.exists(xp):
        return out
    out['enabled'] = db.getAttribute(xp, 'disabled') != 'true'
    out['origin'] = db.getValue(xp + '/origin')
    out['direction'] = db.getValue(xp + '/direction')
    out['u_mean'] = db.getValue(xp + '/UMean')
    if db.exists(xp + '/scale'):
        out['scale'] = db.getValue(xp + '/scale') or ''
    if db.exists(xp + '/waves'):
        out['waves'] = parse_waves(db.getValue(xp + '/waves'))
    stored = {k: db.getValue(xp + '/' + k) for k in ATM_KEYS if db.exists(xp + '/' + k)}
    if stored:
        out['atm_boundary_layer'] = {k: (stored.get(k) or '').strip() for k in ATM_KEYS}
    if db.exists(xp + '/setWavesAlpha'):
        out['set_waves'] = True
        out['set_waves_alpha'] = db.getValue(xp + '/setWavesAlpha') or ''
    out['cross_scale'] = (db.getValue(xp + '/crossScale') or '') if db.exists(xp + '/crossScale') else ''; return out  # noqa: E702


_get_before_region = get


def get(region: str = None) -> dict:  # noqa: F811
    """The dialog's _load for ``region`` (the widgets' own defaults where nothing is stored)."""
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    out = _get_at(db, _region_xpath(_wave_region(db, region)))
    return out


get.__wrapped__ = _get_before_region


def _merged_at(db, rname, values) -> dict:
    _check_shape(values)
    v = _get_at(db, _region_xpath(rname))
    v.update(values)
    if v['atm_boundary_layer'] is not None:
        v['atm_boundary_layer'] = {k: str(v['atm_boundary_layer'].get(k, '')).strip() for k in ATM_KEYS}
    return v


def _solid_region_refusal(db, rname, v):
    if not v.get('enabled') or len(db.getRegions()) < 2:
        return None
    from foamflow.coredb.region_solver_rule import ROLE_FLUID, region_role
    role = region_role(rname, db)
    if role == ROLE_FLUID:
        return None
    message = (f'region {rname!r} is a {role} region: it has no free surface, so it takes no wave '
               f'conditions; choose a fluid region, or leave the waves off here.')
    return ValidationFailed(message, errors=[FieldError('region', 'not_applicable', message,
                                                        reason='not_applicable')])


def _default_alpha(db, rname) -> str:
    """defaultSetWavesAlpha for ``rname``: alpha in a single-phase region (waveSubSurface), else
    alpha.<the region's first liquid phase> (else its first phase) as setWaves.C:89 looks it up."""
    from foamflow.base.material.material import Phase
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    if not RegionDB.isMultiphaseRegion(rname, db):
        return 'alpha'
    mids = [m for m in [RegionDB.getMaterial(rname)] + list(RegionDB.getSecondaryMaterials(rname)) if m]
    if not mids:
        return 'alpha.water'
    liquids = [m for m in mids if MaterialDB.getPhase(m) == Phase.LIQUID]
    return 'alpha.' + MaterialDB.getOpenfoamName((liquids or mids)[0])


def _set_leaf(db, xp, name, text):
    leaf = f'{xp}/{name}'
    if not text:
        if db.exists(leaf):
            db.removeElement(leaf)
        return
    if not db.exists(leaf):
        db.addElementFromString(xp, f'<{name} xmlns="https://foamflow.org"/>')
    db.setValue(leaf, text)


def check(region: str = None, **values) -> dict:  # noqa: F811
    """``{ok, reason, message, details}``: the first check save would refuse with."""
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    rname = _wave_region(db, region)
    v = _merged_at(db, rname, values)
    refused = _solid_region_refusal(db, rname, v) or problem(v)
    if refused is None:
        return {'ok': True, 'reason': '', 'message': '', 'details': {}}
    details = {k: x for k, x in refused.details.items() if k not in ('reason', 'errors')}
    return {'ok': False, 'reason': refused.details.get('reason', ''), 'message': refused.message,
            'details': details}


def save(region: str = None, **values) -> dict:  # noqa: F811
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    rname = _wave_region(db, region)
    v = _merged_at(db, rname, values)
    refused = _solid_region_refusal(db, rname, v) or problem(v)
    if refused is not None:
        raise refused
    xp = _region_xpath(rname)
    if not db.exists(xp):
        # waveConditions is the last child of the region's multiphase element: an append is schema-ordered.
        db.addElementFromString(
            xp.rsplit('/', 1)[0],
            '<waveConditions xmlns="https://foamflow.org" disabled="true">'
            '<origin>(0 0 0)</origin><direction>(1 0 0)</direction>'
            '<waves></waves><UMean>(0 0 0)</UMean>'
            '<scale></scale></waveConditions>')
    db.setAttribute(xp, 'disabled', 'false' if v['enabled'] else 'true')
    db.setValue(xp + '/origin', v['origin'].strip() or '(0 0 0)')
    db.setValue(xp + '/direction', v['direction'].strip() or '(1 0 0)')
    db.setValue(xp + '/UMean', v['u_mean'].strip() or '(0 0 0)')
    db.setValue(xp + '/waves', assemble_waves(v['waves']))
    if v['scale'].strip() or db.exists(xp + '/scale'):  # GW.7 PF-33: a missing leaf is added
        _set_leaf(db, xp, 'scale', 'x') if not db.exists(xp + '/scale') else None; db.setValue(xp + '/scale', v['scale'].strip())  # noqa: E702
    # GG-319/337/802: off removes it; a blank name falls back to the region's default alpha field.
    alpha = (v['set_waves_alpha'].strip() or _default_alpha(db, rname)) if v['set_waves'] else ''
    _set_leaf(db, xp, 'setWavesAlpha', alpha); _set_leaf(db, xp, 'crossScale', v['cross_scale'].strip())  # noqa: E702
    for name in ATM_KEYS:  # GAP-V05-39: after setWavesAlpha, the schema's order
        _set_leaf(db, xp, name, ((v['atm_boundary_layer'] or {}).get(name) or '').strip())
    return {'waves': assemble_waves(v['waves']), 'region': rname}


_operations_before_region = operations
_REGION_PARAM = Param('region', 'string', required=False,
                      description="the region whose wave conditions these are; required in a multi-region case "
                                  "(a fluid region); '' in a single-region case")


def operations() -> list:  # noqa: F811
    import dataclasses
    fns = {'models.wave_conditions.get': get, 'models.wave_conditions.save': save,
           'models.wave_conditions.check': check}
    out = []
    for op in _operations_before_region():
        errors = tuple(op.errors) + tuple(e for e in ('validation_failed', 'not_found') if e not in op.errors)
        out.append(dataclasses.replace(op, fn=fns[op.id], params=(*op.params, _REGION_PARAM), errors=errors))
    return out


operations.__wrapped__ = _operations_before_region


# OWNERQ5 E (owner decision 2026-12-04): the Wave Conditions dialog greys out Enable on a film or solid
# region. It asks this rule, which returns the very refusal save and check raise there
# (_solid_region_refusal), so the dialog never copies the text. Appended so no cited line moves.
def enable_refusal(region: str = None) -> str:
    """'' or why waves cannot be enabled on ``region`` (a film or solid region has no free surface)."""
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    refused = _solid_region_refusal(db, _wave_region(db, region), {'enabled': True})
    return refused.message if refused is not None else ''


# GW.7 PF-33: crossScale, the scale perpendicular to the wave direction (v13 waveSuperposition.C:209-221). It and
# ``scale`` (:197-208) are optional scalar Function1s: a number, or a Function1 entry (Function1New.C:39-75).
_CROSS_SCALE_PARAM = Param('cross_scale', 'string', required=False,
                           description='scale perpendicular to the direction: a number or Function1 text; blank = none')


def _scale_problem(v) -> ValidationFailed | None:
    for key, name, label in (('scale', 'scale', 'Scale'), ('cross_scale', 'crossScale', 'Cross scale')):
        text = v[key].strip()
        if text and not re.match(r'^%s$' % _NUM, text) and not is_function1_entry(name, text):
            return _refuse(key, f'{label} must be a number or an OpenFOAM Function1, such as '
                                'table ((4 1) (12 0)).')
    return None


def _blank_leaf(db, xp, name, _text):
    """Blank a stored leaf; one that is not stored stays absent."""
    if db.exists(f'{xp}/{name}'):
        db.setValue(f'{xp}/{name}', '')
