# -*- coding: utf-8 -*-
"""Table ``pressureOutlet`` of ``boundary.fields`` (pressure_outlet_dialog.py):
the pressure (total or static), the non-reflecting switch, Calculate
Backflow and its temperature, the outlet pressure form with its
coefficients, the special outlet forms, the outflow field treatments and the
non-reflecting far field.

The dialog's checks in its order: the backflow velocity, the far field and
the form coefficients, then (after its groups' batch writer) the four
numbers; the total pressure table is parsed while the optional leaves are
written. The refusal texts are the dialog's.

The window saves as before in two transactions:

1. ``steps`` -- the ``pressureOutlet`` element replaced by its eight base
   leaves (``PressureOutletPatch.applyToDB``: every optional leaf goes), the
   turbulence data, the batch writer, the configuration count;
2. ``extras_steps`` -- the element again with the optional leaves the form
   gives, in the schema's order (the eight treatment leaves always, the
   others only when given), then the per-phase temperature treatment.

The command writes the element whole in one transaction; its turbulence,
volume fractions, scalars, species and per-phase temperature stay
``boundary.turbulence``'s and the ``inputs`` routes'.
"""
from __future__ import annotations

from typing import Optional
from xml.sax.saxutils import escape

from . import _bsteps
from .fields import Field, Table

NS = 'https://foamflow.org'
BASE = ('pressureSpecification', 'totalPressure', 'staticPressure', 'nonReflective', 'calculatedBackflow',
        'backflowTemperatureSpecification', 'backflowTotalTemperature', 'backflowStaticTemperature')
# pressureOutletType is an xs:sequence: the optional leaves in their declared order
ORDER = BASE + (
    'prghForm', 'prghEntrainmentP0', 'outletFormCoeffs',
    'backflowTurbulence', 'fixedInletValues', 'totalPressureProfile',
    'totalPressureTemporal', 'fixedMeanValue', 'entrainmentP0',
    'backflowVelocity', 'backflowVelocityValue', 'backflowTemperature',
    'backflowVolumeFraction', 'velocitySeed', 'backflowNut',
    'fieldInf', 'lInf', 'waveGammaAutomatic', 'waveGamma', 'tangentialVelocity', 'phaseTemperatureTreatment',
)
# the outlet pressure forms: form -> the coefficient rows it reads (p.py _constructStepEOutletForm)
FORM_ROWS = {
    'uniformDensityHydrostatic': ('rhoRef', 'pRef', 'pRefPoint'),
    'alphaFixedPressure': (),
    'transonicEntrainment': ('gamma', 'Mb'),
    'rotatingTotal': ('origin', 'axis', 'omegaRpm'),
    'fixedMeanOutletInlet': (),
    'outletInlet': (),
}
COEFF_DEFAULTS = {'rhoRef': '1000', 'pRef': '1e5', 'pRefPoint': '', 'gamma': '1.4', 'Mb': '0.5',
                  'origin': '0 0 0', 'axis': '0 0 1', 'omegaRpm': '0'}
VECTOR_COEFFS = ('pRefPoint', 'origin', 'axis')
PRESSURE_SPECS = ('totalPressure', 'staticPressure')
TEMPERATURE_SPECS = ('totalTemperature', 'staticTemperature', 'totalTemperatureImposed')
PRGH_FORMS = ('', 'total', 'totalHydrostatic', 'entrainment') + tuple(FORM_ROWS)
TREATMENTS = {
    'backflowVelocity': ('', 'zeroGradient', 'inletOutlet', 'fluxCorrected'),
    'backflowNut': ('', 'calculated', 'zeroGradient', 'inletOutlet'),
    'backflowTurbulence': ('', 'true', 'false'),
    'backflowTemperature': ('', 'true', 'false', 'fixedValueInletOutlet'),
    'backflowVolumeFraction': ('', 'true', 'false', 'variableHeightFlowRate'),
}
PROFILES = ('', 'temporalDistribution')
# store leaf -> the table's field (a refusal names the field)
_FIELD_OF = {'prghForm': 'prgh_form', 'prghEntrainmentP0': 'prgh_entrainment_p0', 'backflowTurbulence': 'backflow_turbulence',
             'backflowVelocity': 'backflow_velocity', 'backflowTemperature': 'backflow_temperature',
             'backflowVolumeFraction': 'backflow_volume_fraction', 'velocitySeed': 'velocity_seed',
             'backflowNut': 'backflow_nut', 'fixedInletValues': 'fixed_inlet_values',
             'totalPressureProfile': 'total_pressure_profile', 'fixedMeanValue': 'fixed_mean_value',
             'entrainmentP0': 'entrainment_p0', 'backflowVelocityValue': 'backflow_velocity_value',
             'fieldInf': 'field_inf', 'lInf': 'l_inf', 'tangentialVelocity': 'tangential_velocity'}
P0_DEFAULT = '1e5'

TEXTS = {
    'total_pressure': 'Total Pressure', 'static_pressure': 'Static Pressure',
    'backflow_total_temperature': 'Backflow Total Temperature',
    'backflow_static_temperature': 'Backflow Static Temperature',
    'far_field': 'Far-field pressure', 'relaxation': 'Relaxation length',
    'relaxation_negative': 'Relaxation length must not be negative.',
    'relaxation_alone': 'The relaxation length needs a far-field pressure.',
    'backflow_velocity': 'Backflow Velocity',
    'backflow_velocity_three': 'Backflow Velocity needs three components (x y z).',
    'coeff_vector': '{0}: three numbers are needed.', 'axis_zero': 'The rotation axis must be non-zero.',
    'coeff_number': '{0}: a number is needed.', 'coeff_positive': '{0} must be positive.',
    'gamma_one': 'gamma must be greater than 1.',
    'temporal': 'Total pressure table: use time:pressure pairs separated by ";"',
}


def _pfloat(text, label):
    from ._params import pfloat as PFloat       # FF-0285: the one $name resolver
    return PFloat('' if text is None else str(text), label)


# ------------------------------------------------------------ the dialog's checks
def backflow_velocity_text(text, texts: Optional[dict] = None) -> str:
    """GG-440: three components (stored space-separated), or empty for (0 0 0)."""
    t = {**TEXTS, **(texts or {})}
    text = (text or '').strip().strip('()').strip()
    if not text:
        return ''
    parts = text.replace(',', ' ').split()
    if len(parts) != 3:
        raise ValueError(t['backflow_velocity_three'])
    for p in parts:
        float(_pfloat(p, t['backflow_velocity']))
    return ' '.join(parts)


def far_field_texts(field_inf, l_inf, texts: Optional[dict] = None) -> tuple:
    """GG-012: (fieldInf, lInf) as typed; lInf not negative and only with fieldInf."""
    t = {**TEXTS, **(texts or {})}
    fi, li = (field_inf or '').strip(), (l_inf or '').strip()
    if fi:
        float(_pfloat(fi, t['far_field']))
    if li:
        if float(_pfloat(li, t['relaxation'])) < 0:
            raise ValueError(t['relaxation_negative'])
        if not fi:
            raise ValueError(t['relaxation_alone'])
    return fi, li


def form_coeff_values(form, coeffs: dict, texts: Optional[dict] = None) -> dict:
    """{leaf: text} of the chosen form's coefficients; ValueError naming what v13 refuses."""
    t = {**TEXTS, **(texts or {})}
    out = {}
    for leaf in FORM_ROWS.get(form or '', ()):
        text = (coeffs.get(leaf) or '').strip()
        if leaf in VECTOR_COEFFS:
            parts = text.split()
            if not (leaf == 'pRefPoint' and not parts):
                try:
                    vec = [float(c) for c in parts]
                except ValueError:
                    vec = []
                if len(vec) != 3:
                    raise ValueError(t['coeff_vector'].format(leaf))
                if leaf == 'axis' and not any(vec):
                    raise ValueError(t['axis_zero'])
        else:
            try:
                v = float(text)
            except ValueError:
                raise ValueError(t['coeff_number'].format(leaf))
            if leaf in ('rhoRef', 'gamma') and v <= 0:
                raise ValueError(t['coeff_positive'].format(leaf))
            if leaf == 'gamma' and v <= 1:
                raise ValueError(t['gamma_one'])
        out[leaf] = text
    return out


def number_values(texts_in: dict, texts: Optional[dict] = None) -> dict:
    """The four numbers as stored (PFloat: stripped), in the dialog's order."""
    t = {**TEXTS, **(texts or {})}
    return {name: str(_pfloat(texts_in.get(name), t[name]))
            for name in ('total_pressure', 'static_pressure', 'backflow_total_temperature',
                         'backflow_static_temperature')}


def temporal_rows(text, texts: Optional[dict] = None) -> tuple:
    """'0:0; 1:100' -> (['0', '1'], ['0', '100']) (uniformTotalPressure p0 table)."""
    t = {**TEXTS, **(texts or {})}
    times, values = [], []
    for part in (text or '').strip().split(';'):
        if not part.strip():
            continue
        try:
            a, b = part.split(':')
            times.append(f'{float(a):g}')
            values.append(f'{float(b):g}')
        except ValueError:
            raise ValueError(t['temporal'])
    return times, values


def tangential_stored(text) -> str:
    """``$internalField`` is stored as the bare word (a leading ``$`` is a parameter reference)."""
    text = (text or '').strip()
    return 'internalField' if text.lstrip('$') == 'internalField' else text


# ------------------------------------------------------------------- the steps
def _leaf(tag, text) -> str:
    return f'<{tag}>{escape(text)}</{tag}>' if text != '' else f'<{tag}/>'


def _bool(v) -> str:
    return 'true' if v else 'false'


def base_xml(values: dict) -> str:
    """``PressureOutlet.toElement``: the eight base leaves."""
    return _element(values, {})


def optional_leaves(values: dict, texts: Optional[dict] = None) -> list:
    """[(tag, text, inner xml)] of the optional leaves the form gives, in the order the dialog's second
    transaction writes them on an element holding only its base leaves: the eight treatment leaves always,
    the others only when given. A plain leaf (text not None) is created empty and then set (the store's
    checks of its value apply); a group leaf comes whole (inner xml)."""
    out = [('prghForm', values.get('prgh_form') or ''),
           ('prghEntrainmentP0', (values.get('prgh_entrainment_p0') or '').strip() or P0_DEFAULT)]
    for tag, key in (('backflowTurbulence', 'backflow_turbulence'), ('backflowVelocity', 'backflow_velocity'),
                     ('backflowTemperature', 'backflow_temperature'),
                     ('backflowVolumeFraction', 'backflow_volume_fraction')):
        out.append((tag, values.get(key) or ''))
    out += [('velocitySeed', (values.get('velocity_seed') or '').strip()), ('backflowNut', values.get('backflow_nut') or '')]
    out += [(tag, text) for tag, text in (
        ('fixedInletValues', 'true' if values.get('fixed_inlet_values') else ''),
        ('totalPressureProfile', values.get('total_pressure_profile') or ''),
        ('fixedMeanValue', (values.get('fixed_mean_value') or '').strip()),
        ('entrainmentP0', (values.get('entrainment_p0') or '').strip())) if text]
    out = [(tag, text, '') for tag, text in out]
    times, vals = temporal_rows(values.get('total_pressure_temporal'), texts)
    if times:
        out.append(('totalPressureTemporal', None, f'<t>{" ".join(times)}</t><v>{" ".join(vals)}</v>'))
    bvv = backflow_velocity_text(values.get('backflow_velocity_value'), texts)
    if bvv:
        out.append(('backflowVelocityValue', bvv, ''))
    fi, li = far_field_texts(values.get('field_inf'), values.get('l_inf'), texts)
    out += [(tag, text, '') for tag, text in (('fieldInf', fi), ('lInf', li),
                                              ('tangentialVelocity',
                                               tangential_stored(values.get('tangential_velocity')))) if text]
    out += _gamma_leaves(values, texts); coeffs = form_coeff_values(values.get('prgh_form'), _coeffs(values), texts)  # FF-1119l
    if coeffs:
        out.append(('outletFormCoeffs', None, ''.join(f'<{k}>{escape(v)}</{k}>' for k, v in coeffs.items() if v)))
    return out


def optional_steps(bxpath: str, values: dict, texts: Optional[dict] = None) -> list:
    """The element with the optional leaves (plain ones empty), then each plain leaf set."""
    po = bxpath + '/pressureOutlet'
    leaves = optional_leaves(values, texts)
    out = [_kept(_bsteps.place(po, _element(values, {tag: inner for tag, _t, inner in leaves}), 'pressure_outlet'))]
    return out + [_bsteps.setNoted(f'{po}/{tag}', text, _FIELD_OF.get(tag, tag), None)
                  for tag, text, _i in leaves if text is not None]


def _element(values, optional) -> str:
    base = {'pressureSpecification': values['pressure_specification'], 'totalPressure': values['total_pressure'],
            'staticPressure': values['static_pressure'], 'nonReflective': _bool(values.get('non_reflective')),
            'calculatedBackflow': _bool(values.get('calculated_backflow')),
            'backflowTemperatureSpecification': values['backflow_temperature_specification'],
            'backflowTotalTemperature': values['backflow_total_temperature'],
            'backflowStaticTemperature': values['backflow_static_temperature']}
    body = ''.join(_leaf(tag, base[tag]) for tag in BASE)
    body += ''.join(f'<{tag}>{optional[tag]}</{tag}>' if optional[tag] != '' else f'<{tag}/>'
                    for tag in ORDER if tag in optional)
    return f'<pressureOutlet xmlns="{NS}">{body}</pressureOutlet>'


class _Call:
    """A batch-writer stand-in running ``fn(db)`` in the steps' transaction (the dialog's turbulence data and
    per-phase temperature widget, which write through their own rules)."""

    def __init__(self, fn):
        self._fn = fn

    def updateInDB(self, db):
        self._fn(db)


def call(fn) -> dict:
    """A dialog-only step: ``fn(db)`` in the steps' transaction."""
    return _bsteps.writer(_Call(fn))


def turbulence_step(turbulence, bcid):
    """The dialog's turbulence data (``BoundaryTurbulencePatch.applyToDB``) as a step; None without one."""
    return None if turbulence is None else call(lambda db: turbulence.applyToDB(db, bcid))


def steps(bxpath: str, values: dict, writer=None, turbulence=None) -> list:
    """The first transaction: the base element (every optional leaf goes), the turbulence data, the batch
    writer, the configuration count."""
    out = [_kept(_bsteps.place(bxpath + '/pressureOutlet', base_xml(values), 'pressure_outlet'))]  # FF-0307
    if turbulence is not None:
        out.append(turbulence)
    if writer is not None:
        out.append(_bsteps.writer(writer))
    return out + [_bsteps.validate()]


def extras_steps(bxpath: str, values: dict, texts: Optional[dict] = None, phase=None) -> list:
    """The second transaction: the element with the form's optional leaves (ValueError on a bad total
    pressure table), then the per-phase temperature step."""
    return optional_steps(bxpath, values, texts) + ([phase] if phase is not None else [])


# ----------------------------------------------------------------- the table
def _coeffs(values) -> dict:
    return {leaf: values.get(f'outlet_form_{leaf}') for leaf in COEFF_DEFAULTS}


def _non_reflective_blocked() -> bool:
    from foamflow.openfoam.v13.bc_admissibility import waveTransmissiveBlocker
    return bool(waveTransmissiveBlocker())


def _read(db, ctx):
    po = ctx['xpath'] + '/pressureOutlet'

    def has(tag):
        return db.exists(f'{po}/{tag}')

    def get(tag, default=''):
        return (db.getValue(f'{po}/{tag}') or '') if has(tag) else default

    def pick(value, offered, default):
        return value if value in offered else default
    out = {'pressure_specification': pick(get('pressureSpecification'), PRESSURE_SPECS, 'totalPressure'),
           'total_pressure': get('totalPressure'), 'static_pressure': get('staticPressure'),
           'non_reflective': get('nonReflective') == 'true', 'calculated_backflow': get('calculatedBackflow') == 'true',
           'backflow_temperature_specification': pick(get('backflowTemperatureSpecification'), TEMPERATURE_SPECS,
                                                      'totalTemperature'),
           'backflow_total_temperature': get('backflowTotalTemperature'),
           'backflow_static_temperature': get('backflowStaticTemperature'),
           'prgh_form': pick(get('prghForm'), PRGH_FORMS, ''),
           'prgh_entrainment_p0': get('prghEntrainmentP0', P0_DEFAULT),
           'fixed_inlet_values': get('fixedInletValues') == 'true',
           'total_pressure_profile': pick(get('totalPressureProfile'), PROFILES, ''),
           'total_pressure_temporal': '',
           'fixed_mean_value': get('fixedMeanValue'), 'entrainment_p0': get('entrainmentP0'),
           'velocity_seed': get('velocitySeed'), 'backflow_velocity_value': get('backflowVelocityValue'),
           'field_inf': get('fieldInf'), 'l_inf': get('lInf'), 'tangential_velocity': get('tangentialVelocity')}
    if has('totalPressureTemporal/t'):
        tt, tv = get('totalPressureTemporal/t').split(), get('totalPressureTemporal/v').split()
        out['total_pressure_temporal'] = '; '.join(f'{a}:{b}' for a, b in zip(tt, tv))
    if out['tangential_velocity'] == 'internalField':
        out['tangential_velocity'] = '$internalField'
    for tag, key in (('backflowVelocity', 'backflow_velocity'), ('backflowNut', 'backflow_nut'),
                     ('backflowTurbulence', 'backflow_turbulence'), ('backflowTemperature', 'backflow_temperature'),
                     ('backflowVolumeFraction', 'backflow_volume_fraction')):
        out[key] = pick(get(tag), TREATMENTS[tag], '')
    for leaf, default in COEFF_DEFAULTS.items():
        out[f'outlet_form_{leaf}'] = get(f'outletFormCoeffs/{leaf}', default)
    # the window's gates: a form or switch v13 cannot run here is reset when it opens
    if _non_reflective_blocked():
        out['non_reflective'] = False
    if out['prgh_form'] in form_blockers():
        out['prgh_form'] = ''
    return out


def form_blockers() -> dict:
    """prghForm -> why v13 cannot run it on this case (the window removes or disables those choices)."""
    from foamflow.openfoam.v13.bc_admissibility import PSI_MODULES, _solverModule, totalHydrostaticBlocker
    try:
        module = _solverModule()
    except Exception:                                    # noqa: BLE001 - as the window
        module = ''
    try:
        from foamflow.openfoam.v13.adapters.base import gravity_enabled
        gravity = gravity_enabled()
    except Exception:                                    # noqa: BLE001 - as the window
        gravity = False
    why = {}
    hydro = totalHydrostaticBlocker()
    if hydro:
        why['totalHydrostatic'] = hydro
    if not gravity:
        why['uniformDensityHydrostatic'] = 'Uniform-density hydrostatic pressure reads g; gravity is off.'
    if module not in ('incompressibleVoF', 'compressibleVoF', 'incompressibleDriftFlux'):
        why['alphaFixedPressure'] = ('alphaFixedPressure is in the two-phase VoF / drift-flux '
                                     'library only (src/twoPhaseModels).')
    if module not in PSI_MODULES or gravity:
        why['transonicEntrainment'] = ('transonicEntrainmentPressure is a p condition of a '
                                       'compressible (psi) case without p_rgh.')
    if gravity:
        why['rotatingTotal'] = 'rotatingTotalPressure is a p condition; this case solves p_rgh.'
        why['fixedMeanOutletInlet'] = ('The fixed mean is the stated p; this case solves p_rgh, '
                                       'whose mean is not the outlet pressure.')
        why['outletInlet'] = 'outletInlet fixes the stated p; this case solves p_rgh.'
    return why


def _check(values, env=None):
    t = TEXTS
    try:
        backflow_velocity_text(values.get('backflow_velocity_value'))
    except ValueError as e:
        return 'backflow_velocity_value', _code(e, t['backflow_velocity_three']), str(e)
    try:
        far_field_texts(values.get('field_inf'), values.get('l_inf'))
    except ValueError as e:
        msg = str(e)
        if msg == t['relaxation_negative']:
            return 'l_inf', 'out_of_range', msg
        if msg == t['relaxation_alone']:
            return 'l_inf', 'cross_field', msg, {'rule': 'relaxation_alone', 'fields': ['l_inf', 'field_inf']}
        return ('field_inf' if msg.startswith(t['far_field']) else 'l_inf'), 'not_a_number', msg
    try:
        form_coeff_values(values.get('prgh_form'), _coeffs(values))
    except ValueError as e:
        msg = str(e)
        leaf = next((k for k in COEFF_DEFAULTS if msg.startswith(k)), 'axis')
        code = 'not_a_number' if msg.endswith(('a number is needed.', 'three numbers are needed.')) else 'out_of_range'
        return f'outlet_form_{leaf}', code, msg
    try:
        number_values(values)
    except ValueError as e:
        msg = str(e)
        name = next(k for k in ('backflow_total_temperature', 'backflow_static_temperature', 'total_pressure',
                                'static_pressure') if msg.startswith(t[k]))
        return name, 'not_a_number', msg
    try:
        temporal_rows(values.get('total_pressure_temporal'))
    except ValueError as e:
        return 'total_pressure_temporal', 'schema_refused', str(e)
    return None


def _code(exc, three) -> str:
    return 'wrong_type' if str(exc) == three else 'not_a_number'


def _write(db, ctx, values, labels, env):
    stored = {**values, **number_values(values)}
    if _non_reflective_blocked():
        stored['non_reflective'] = False
    return optional_steps(ctx['xpath'], stored) + [_bsteps.validate()]


def _choices(db, ctx):
    blocked = form_blockers()
    return {'prgh_form': [f for f in PRGH_FORMS if f not in blocked]}


def _uses_prgh(values, env=None):
    from foamflow.openfoam.solver import usePrgh
    return usePrgh()


def _non_reflective_offered(values, env=None):
    return not _non_reflective_blocked()


def _multiphase(values, env=None):
    from foamflow.coredb.models_db import ModelsDB
    return ModelsDB.anyMultiphaseRegion()


def _form_reads(leaf):
    return lambda values, env=None: leaf in FORM_ROWS.get(values.get('prgh_form') or '', ())


def _tables():
    def num(name, label, desc='a number or a $ parameter'):
        return Field(name, '', 'number', label, leaf=False, description=desc)

    def text(name, label, desc, when=None, when_text=''):
        return Field(name, '', 'text', label, leaf=False, description=desc, when=when, when_text=when_text)

    def choice(name, label, choices, when=None, when_text=''):
        return Field(name, '', 'choice', label, choices=choices, leaf=False, when=when, when_text=when_text)
    fields = (
        choice('pressure_specification', 'Pressure Specification', PRESSURE_SPECS),
        num('total_pressure', 'Total Pressure', 'Pa; written while the element is saved'),
        num('static_pressure', 'Static Pressure', 'Pa'),
        Field('non_reflective', '', 'bool', 'Non-Reflecting Boundary', leaf=False, when=_non_reflective_offered,
              when_text='the case can run waveTransmissive (a single-phase compressible case)'),
        Field('calculated_backflow', '', 'bool', 'Calculate Backflow', leaf=False),
        choice('backflow_temperature_specification', 'Backflow Temperature Specification', TEMPERATURE_SPECS),
        num('backflow_total_temperature', 'Backflow Total Temperature', 'K'),
        num('backflow_static_temperature', 'Backflow Static Temperature', 'K'),
        Field('prgh_form', '', 'choice', 'Outlet Pressure Form', leaf=False,
              description="'' = automatic; the forms v13 cannot run on this case are not offered"),
        text('prgh_entrainment_p0', 'Entrainment p0 [Pa]', "p0 of prghEntrainmentPressure; empty writes 1e5",
             _uses_prgh, 'the case solves p_rgh'),
    ) + tuple(text(f'outlet_form_{leaf}', leaf, 'three numbers' if leaf in VECTOR_COEFFS else 'a number',
                   _form_reads(leaf), f"prgh_form reads {leaf}") for leaf in COEFF_DEFAULTS) + (
        choice('backflow_turbulence', 'Backflow Turbulence', TREATMENTS['backflowTurbulence']),
        Field('fixed_inlet_values', '', 'bool', 'Fixed inflow values', leaf=False),
        choice('total_pressure_profile', 'Total pressure profile', PROFILES),
        text('total_pressure_temporal', 'Total pressure table', 'time:pressure pairs separated by ";", '
             'e.g. "0:0; 1:100"; empty writes none'),
        text('fixed_mean_value', 'Fixed mean pressure', 'empty = off'),
        text('entrainment_p0', 'Entrainment outlet p0', 'empty = off'),
        choice('backflow_velocity', 'Outflow Velocity', TREATMENTS['backflowVelocity']),
        text('backflow_velocity_value', 'Backflow Velocity (x y z)', 'three components; empty = (0 0 0)'),
        text('tangential_velocity', 'Tangential Velocity', 'a Function1 (three components, $internalField, ...); '
             'empty = none'),
        text('velocity_seed', 'Initial Velocity (x y z)', 'empty = the region initial velocity'),
        choice('backflow_nut', 'Outflow Turbulent Viscosity', TREATMENTS['backflowNut']),
        choice('backflow_temperature', 'Outflow Temperature', TREATMENTS['backflowTemperature']),
        choice('backflow_volume_fraction', 'Outflow Volume Fraction', TREATMENTS['backflowVolumeFraction'],
               _multiphase, 'the multiphase model is on'),
        text('field_inf', 'Far-field pressure (fieldInf)', 'a number; empty = none'),
        text('l_inf', 'Relaxation length (lInf) [m]', 'not negative, needs field_inf; empty = off'),
    )
    return [Table(key='pressureOutlet', types=('pressureOutlet',), what='the pressure outlet', fields=fields,
                  read=_read, check=_check, write=_write, choices=_choices)]


TABLES = _tables()


__all__ = ['BASE', 'ORDER', 'FORM_ROWS', 'COEFF_DEFAULTS', 'VECTOR_COEFFS', 'PRGH_FORMS', 'TREATMENTS', 'TEXTS',
           'backflow_velocity_text', 'far_field_texts', 'form_coeff_values', 'number_values', 'temporal_rows',
           'tangential_stored', 'optional_leaves', 'optional_steps', 'form_blockers', 'call', 'turbulence_step', 'steps', 'extras_steps', 'TABLES']


# FF-0307: the element rebuilt here never carries the per-phase temperature
# treatment (it is the inputs route's, written after the element by the
# dialog's per-phase widget when that widget is on). The place steps keep a
# stored block, so boundary.fields.set and the window with the widget off no
# longer drop it; the widget, when on, then sets each phase as the user chose.
KEPT = ('phaseTemperatureTreatment',)       # the last leaves of pressureOutletType, in its order


def _kept(step: dict) -> dict:
    return dict(step, keep=list(KEPT))


# FF-0498: the Entrainment p0 leaf is set with its label as the person sees it
# (the dialog's text, or the table's label), so a refused value names the
# field, not the project file path. Appended at the tail (cited lines stay).
P0_LABEL = 'Entrainment p0 [Pa]'
_optional_steps_unlabelled = optional_steps


def optional_steps(bxpath: str, values: dict, texts: Optional[dict] = None) -> list:
    out = _optional_steps_unlabelled(bxpath, values, texts)
    for s in out:
        if s.get('op') == 'set' and s['xpath'].endswith('/prghEntrainmentP0') and s.get('note') is None:
            s['note'] = (texts or {}).get('prgh_entrainment_p0') or P0_LABEL
    return out


optional_steps.__wrapped__ = _optional_steps_unlabelled

# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The v13 value rule (commands/boundary/v13_values.py) for the outlet pressure forms and the
# prgh entrainment p0. An entry v13 reads with no default starts blank and a Save leaving it blank
# is refused with the v13 line; v13's own defaults are offered (Mb 0.5, pRefPoint Zero); a value v13
# stops on is refused, a value it runs with whose physics breaks is accepted with a warning.
from . import v13_values as _v13      # noqa: E402

_UDH = f'{_v13.FFP}/uniformDensityHydrostaticPressure/uniformDensityHydrostaticPressureFvPatchScalarField.C'
_TEP = f'{_v13.FFP}/transonicEntrainmentPressure/transonicEntrainmentPressureFvPatchScalarField.C'
_RTP = f'{_v13.FFP}/rotatingTotalPressure/rotatingTotalPressureFvPatchScalarField.C'
_OMEGA = 'src/OpenFOAM/primitives/functions/Function1/omega1/omega1.C:47-51'
_DYN = f'{_v13.FFP}/dynamicPressure/dynamicPressureFvPatchScalarField.C:124'
# leaf -> (the v13 entry, where v13 reads it with no default)
COEFF_REQUIRED = {'rhoRef': ('rhoRef', f'{_UDH}:44'), 'pRef': ('pRef', f'{_UDH}:45'),
                  'gamma': ('gamma', f'{_TEP}:44'), 'origin': ('origin', f'{_RTP}:43'),
                  'axis': ('axis', f'{_RTP}:44'), 'omegaRpm': ('omega or rpm', _OMEGA)}
# old -> new (v13): rhoRef 1000, pRef 1e5, gamma 1.4, origin (0 0 0), axis (0 0 1), omegaRpm 0 -> blank;
# Mb 0.5 is v13's default (transonicEntrainmentPressure...C:45); pRefPoint blank is v13's Zero (UDH C:47)
COEFF_DEFAULTS.update({leaf: '' for leaf in COEFF_REQUIRED})
P0_DEFAULT = ''            # was 1e5; prghEntrainmentPressure's p0 has no default (dynamicPressure...C:124)
P0_REQUIRED = ('p0', _DYN)


def form_coeff_values(form, coeffs: dict, texts: Optional[dict] = None) -> dict:      # noqa: F811
    """{leaf: text} of the chosen form's coefficients; ValueError naming the leaf, why and what to
    enter: blank where v13 has no default, not a number, or a value v13 stops on."""
    from .numbers import not_a_number_text
    t = {**TEXTS, **(texts or {})}
    out = {}
    for leaf in FORM_ROWS.get(form or '', ()):
        text = (coeffs.get(leaf) or '').strip()
        if not text:
            if leaf in COEFF_REQUIRED:
                entry, ref = COEFF_REQUIRED[leaf]
                raise ValueError(_v13.required_text(leaf, entry, ref, 'three numbers (x y z)'
                                                    if leaf in VECTOR_COEFFS else 'a number'))
            out[leaf] = text                     # pRefPoint (Zero), Mb (0.5): v13's default
            continue
        if leaf in VECTOR_COEFFS:
            try:
                vec = [float(c) for c in text.split()]
            except ValueError:
                vec = []
            if len(vec) != 3:
                raise ValueError(t['coeff_vector'].format(leaf))
            if leaf == 'axis' and not any(vec):
                raise ValueError(_v13.stop_text(leaf, 'the rotation divides by the magnitude of the axis',
                                                f'{_RTP}:96', 'a non-zero axis'))
        else:
            try:
                v = float(text)
            except ValueError:
                raise ValueError(not_a_number_text(leaf, text))
            if leaf == 'gamma' and v <= 1:
                raise ValueError(_v13.stop_text(
                    leaf, 'gamma = 0 and gamma = 1 divide by zero in (gamma - 1)/gamma and its inverse; below 1 '
                          'the power takes a negative base', f'{_TEP}:163-170', 'a ratio of specific heats above 1'))
            if leaf == 'Mb' and v == 1:
                raise ValueError(_v13.stop_text(leaf, 'the blend divides by 1 - Mb', f'{_TEP}:173',
                                                'a Mach number other than 1 (v13 default 0.5)'))
        out[leaf] = text
    return out


def outlet_v13_warnings(values: dict, env=None) -> list:
    """The pressure-outlet values v13 runs with but whose physics breaks: [(field, message)]."""
    out = []
    form = values.get('prgh_form') or ''
    rows = FORM_ROWS.get(form, ())
    if 'rhoRef' in rows:
        v = _v13.number_of(values.get('outlet_form_rhoRef'))
        if v is not None and v <= 0:
            out.append(('outlet_form_rhoRef', _v13.warning_text(
                'rhoRef', 'a reference density at or below 0 makes the hydrostatic pressure rhoRef*g*h zero or '
                          'reversed', f'{_UDH}:44')))
    if 'Mb' in rows:
        v = _v13.number_of(values.get('outlet_form_Mb'))
        if v is not None and v > 1:
            out.append(('outlet_form_Mb', _v13.warning_text(
                'Mb', 'above 1 the blend between fixed value and zero gradient runs reversed', f'{_TEP}:173')))
    return out


_check_before_v13 = _check


def _check_v13(values, env=None):
    if (values.get('prgh_form') or '') == 'entrainment' and _v13.blank(values.get('prgh_entrainment_p0')):
        try:
            from foamflow.openfoam.solver import usePrgh
            prgh = usePrgh()
        except Exception:                                # noqa: BLE001 - as the window
            prgh = True
        if prgh:
            return 'prgh_entrainment_p0', 'missing', _v13.required_text(P0_LABEL, *P0_REQUIRED)
    p0 = values.get('prgh_entrainment_p0')
    if not _v13.blank(p0):                              # given (the operation drops it where not offered)
        try:
            _pfloat(p0, P0_LABEL)
        except ValueError:
            from .numbers import not_a_number_text
            return 'prgh_entrainment_p0', 'not_a_number', not_a_number_text(P0_LABEL, p0)
    try:
        form_coeff_values(values.get('prgh_form'), _coeffs(values))
    except ValueError as e:
        msg = str(e)
        leaf = next((k for k in COEFF_DEFAULTS if msg.startswith(k + ':')), 'axis')
        code = ('missing' if 'has no default' in msg else
                'not_a_number' if msg.endswith(('is not a number; enter a number.', 'three numbers are needed.'))
                else 'out_of_range')
        return f'outlet_form_{leaf}', code, msg
    return _check_before_v13(values, env)


def _v13_tables():
    import dataclasses
    out = []
    for t in TABLES:
        if t.key == 'pressureOutlet':
            fields = tuple(dataclasses.replace(f, description="p0 of prghEntrainmentPressure (no v13 default); "
                                                              "required when prgh_form is entrainment")
                           if f.name == 'prgh_entrainment_p0' else f for f in t.fields)
            t = dataclasses.replace(t, check=_check_v13, fields=fields)
        out.append(t)
    return out


TABLES = _v13_tables()
_v13.WARNERS['pressureOutlet'] = outlet_v13_warnings

__all__ = __all__ + ['COEFF_REQUIRED', 'P0_REQUIRED', 'outlet_v13_warnings']


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The far-field relaxation (advective) refusals name the v13 line: v13 stops on lInf < 0
# (advectiveFvPatchField.C:69-76) and, when lInf is given, reads fieldInf with no default (C:78).
_ADV = f'{_v13.FFP}/advective/advectiveFvPatchField.C'
TEXTS.update({
    'relaxation_negative': _v13.stop_text('Relaxation length (lInf)', 'OpenFOAM 13 stops on lInf < 0',
                                          f'{_ADV}:69-76', 'a length of 0 or more, or leave it empty'),
    'relaxation_alone': _v13.required_text('Far-field pressure (fieldInf)', 'fieldInf when lInf is given',
                                           f'{_ADV}:78', 'a far-field pressure, or leave lInf empty')})


# ------------------------------------------------------- FF-H1361 (OD-x2, 2026-11-27; module tail)
# The potential free surface is an explicit Outlet Pressure Form, 'freeSurface' (owner answer Q2): a plain
# isothermalFluid pressure outlet with gravity writes prghPressure with the stated pressure (p.py), and only
# this form writes waveSurfacePressure / pressureInletOutletParSlipVelocity. Where v13 cannot run it the
# window greys it with the reason (form_blockers), and the operation refuses it with that reason
# (v13/bc_admissibility.freeSurfaceBlocker: module, gravity, ddt scheme, liquid). The form reads no pressure:
# p_rgh = -rho*g.zeta (waveSurfacePressureFvPatchScalarField.C:205).
import dataclasses as _dc  # noqa: E402

PRGH_FORMS = PRGH_FORMS + ('freeSurface',)
_form_blockers_before_free_surface = form_blockers


def _free_surface_blocker(rname=''):
    from foamflow.openfoam.v13.bc_admissibility import freeSurfaceBlocker
    try:
        return freeSurfaceBlocker(rname)
    except Exception as exc:                            # noqa: BLE001 - a probe that cannot answer
        return f'The free-surface outlet cannot be judged on this case ({exc}).'


def form_blockers() -> dict:  # noqa: F811 -- OD-x2 end-of-file override
    why = _form_blockers_before_free_surface()
    blocked = _free_surface_blocker()
    if blocked:
        why['freeSurface'] = blocked
    return why


def _choices_free_surface(db, ctx):
    out = _choices(db, ctx)
    forms = list(out.get('prgh_form') or [])
    if 'freeSurface' not in forms:      # always a choice: the check refuses it with the reason
        forms.append('freeSurface')
    out['prgh_form'] = forms
    return out


def _check_free_surface(check):
    def _check_with_free_surface(values, env=None):
        if (values.get('prgh_form') or '') == 'freeSurface':
            why = _free_surface_blocker()
            if why:
                return 'prgh_form', 'not_applicable', why
        return check(values, env)
    return _check_with_free_surface


TABLES = [_dc.replace(t, check=_check_free_surface(t.check), choices=_choices_free_surface)
          if t.key == 'pressureOutlet' else t for t in TABLES]


# ------------------------------------------------------- FF-1119l (R11.18 g1, owner YES 2026-12-16; module tail)
# gamma of the non-reflecting outlet (waveTransmissive), Automatic or typed (v13/wave_gamma.py). Two optional
# leaves after lInf: waveGammaAutomatic (stored only when 'false'; absent = Automatic, so old projects open
# ticked) and waveGamma (the typed text, kept while Automatic is ticked). A typed value <= 1 is refused with
# the reason. Appended at the tail so the lines the register cites above stay where they are.
_FIELD_OF.update({'waveGammaAutomatic': 'wave_gamma_automatic', 'waveGamma': 'wave_gamma'})


def wave_gamma_text(automatic, text, texts: Optional[dict] = None) -> str:
    """The typed gamma as stored; checked (> 1) only when Automatic is clear (ValueError naming the reason
    and what is accepted)."""
    from foamflow.openfoam.v13 import wave_gamma
    t = {k[len('wave_gamma_'):]: v for k, v in (texts or {}).items() if k.startswith('wave_gamma_')}
    return wave_gamma.typed_text(text, bool(automatic), t)


def _wave_gamma_automatic(values) -> bool:
    return values.get('wave_gamma_automatic', True) is not False


def _gamma_leaves(values: dict, texts: Optional[dict] = None) -> list:
    """The two gamma leaves optional_leaves appends after lInf / tangentialVelocity (only when given)."""
    auto = _wave_gamma_automatic(values)
    typed = wave_gamma_text(auto, values.get('wave_gamma'), texts)
    return [(tag, text, '') for tag, text in (('waveGammaAutomatic', '' if auto else 'false'),
                                              ('waveGamma', typed)) if text]


def _read_with_gamma(read):
    def _read_gamma(db, ctx):
        out = read(db, ctx)
        po = ctx['xpath'] + '/pressureOutlet'
        from foamflow.openfoam.v13 import wave_gamma
        auto, typed = wave_gamma.stored(db, po)
        out.update(wave_gamma_automatic=auto, wave_gamma=typed)
        return out
    return _read_gamma


def _check_with_gamma(check):
    def _check_gamma(values, env=None):
        try:
            wave_gamma_text(_wave_gamma_automatic(values), values.get('wave_gamma'))
        except ValueError as e:
            msg = str(e)
            return 'wave_gamma', ('not_a_number' if 'a number is needed' in msg else 'out_of_range'), msg
        return check(values, env)
    return _check_gamma


_GAMMA_FIELDS = (
    Field('wave_gamma_automatic', '', 'bool', 'gamma Automatic', leaf=False,
          description='true (default): the waveTransmissive gamma is Cp/Cv of the region gas; '
                      'false: wave_gamma is written'),
    Field('wave_gamma', '', 'text', 'Ratio of specific heats gamma (Cp/Cv)', leaf=False,
          description='a number > 1, written when wave_gamma_automatic is false (FF-1119l)'))
TABLES = [_dc.replace(t, read=_read_with_gamma(t.read), check=_check_with_gamma(t.check),
                      fields=tuple(t.fields) + _GAMMA_FIELDS)
          if t.key == 'pressureOutlet' else t for t in TABLES]
__all__ = __all__ + ['wave_gamma_text']
