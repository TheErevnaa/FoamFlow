# -*- coding: utf-8 -*-
"""The inlet type dialogs of ``boundary.fields`` (S2-2 part 2), and the groups
they embed that no other table held:

* ``openChannelInlet``: ``volume_flow_rate`` (``PFloat``: "<label> -
  <reason>"), then the configuration count. Its turbulence values are
  ``boundary.turbulence``'s;
* ``ablInlet``: the case-wide atmospheric boundary layer
  (``/general/atmosphericBoundaryLayer``, shared by every ABL inlet): the flow
  direction (``direct`` with three components, or ``surfaceNormal``), the
  ground normal, the reference speed and height, the roughness length, the
  minimum z, and the five optional profile constants (a leaf not yet stored
  is created only when its value is a number other than the v13 default).
  Refused: a component or value that is no number, in the dialog's order, and
  a k-omega turbulence model (v13 has no ABL inlet for omega);
* ``intakeFan``: ``total_pressure`` and a newly edited ``fan_curve`` (put in
  the project's file DB under a new name that ``fanCurveName`` takes);
  refused: "Edit Fan Curve" (no curve edited, none stored), a curve the
  editor refuses;
* ``pressureInlet``: ``total_pressure`` (``PFloat``), the optional
  ``pressure_specification`` (created when missing), the optional velocity
  treatment and its coefficients (refused: "<leaf>: enter a number / three
  numbers.", "<leaf> must be non-zero.", before the pressure is checked);
* ``flowRateInlet``: the specification and the flow rate it names
  (``PFloat``), the profile (created when missing unless uniform; swirl not
  with a mean velocity), the optional ramp (start, duration > 0, shape,
  reverse: removed when off), the swirl coefficients (profile swirl), the
  species total flux (a single-phase mixture only). Its Function1 hosts are
  ``boundary.flow_rate_functions`` (inlet_functions.py), its pressure
  treatment and per-phase rates groups ``inlet_pressure`` / ``phase_inlets``;
* group ``temperature`` of the intake fan, pressure inlet and flow-rate inlet
  (the temperature widget they embed): a constant as typed with its labels,
  any other profile the widget's distribution (``temperature.data_steps``);
  the pressure inlet offers the constant and spatial profiles only;
* group ``velocity_seed`` (patch_velocity_seed_widget.py, hosted by the
  flow-rate inlet and the wall dialog): the optional initial patch velocity
  (blank leaves a missing leaf missing).
"""
from __future__ import annotations

from typing import Optional

from . import _bsteps
from .fields import Field, Table
from .outlets import number_refusal, number_text

NS = 'https://foamflow.org'


def _esc(text) -> str:
    from xml.sax.saxutils import escape
    return escape(str(text))


def _leaf_xml(leaf, text) -> str:
    return f'<{leaf} xmlns="{NS}">{_esc(text)}</{leaf}>'


def set_or_add(db, parent: str, leaf: str, text: str, label: str, parent_new: bool = False) -> dict:
    """The optional leaf set when stored, else created carrying its text."""
    if not parent_new and db.exists(f'{parent}/{leaf}'):
        return _bsteps.setNoted(f'{parent}/{leaf}', text, label, None)
    return _bsteps.add(parent, _leaf_xml(leaf, text), label)


def _validate(db, ctx, values, env):
    return [_bsteps.validate()]


# --------------------------------------------------------------- open-channel inlet
def open_channel_inlet_steps(xpath: str, volume_flow_rate, label='Volume Flow Rate', writer=None) -> list:
    """``OpenChannelInletPatch`` with the dialog's check (ValueError "<label> -
    <reason>"); ``writer``: the dialog's batch writer (turbulence, scalars,
    species), applied after the flow rate."""
    steps = [_bsteps.setNoted(xpath + '/openChannelInlet/volumeFlowRate', number_text(volume_flow_rate, label),
                              'volume_flow_rate', None)]
    if writer is not None:
        steps.append(_bsteps.writer(writer))
    return steps + [_bsteps.validate()]


def _oci_check(values, env=None):
    msg = number_refusal(values.get('volume_flow_rate'), 'Volume Flow Rate')
    return ('volume_flow_rate', 'not_a_number', msg) if msg else None


def _oci_write(db, ctx, values, labels, env):
    return open_channel_inlet_steps(ctx['xpath'], values.get('volume_flow_rate'))


# --------------------------------------------------------------- ABL inlet
ABL = '/general/atmosphericBoundaryLayer'
DIRECT, SURFACE_NORMAL = 'direct', 'surfaceNormal'
FLOW_METHODS = (DIRECT, SURFACE_NORMAL)
XYZ = 'xyz'
ABL_FLOW_LABELS = tuple(f'Flow Direction {a}-Component' for a in 'XYZ')
GROUND_LABELS = tuple(f'Ground-Normal Direction {a}-Component' for a in 'XYZ')
# (field, leaf, label) in the order of the form
ABL_LEAVES = (('reference_flow_speed', 'referenceFlowSpeed', 'Reference Flow Speed'),
              ('reference_height', 'referenceHeight', 'Reference Height'),
              ('surface_roughness_length', 'surfaceRoughnessLength', 'Surface Roughness Length'),
              ('minimum_z_coordinate', 'minimumZCoordinate', 'Minimum z-coordinate'))
# (leaf = field, shown default, v13 default): atmBoundaryLayer.C:115-130
PROFILE_CONSTANTS = (('kappa', '0.41', 0.41), ('Cmu', '0.09', 0.09), ('Ulower', '0', 0.0), ('kLower', '0', 0.0),
                     ('epsilonLower', '0', 0.0))
K_OMEGA_REFUSAL = ('OpenFOAM v13 has no atmospheric boundary-layer inlet for omega (only Velocity, K and '
                   'Epsilon), so the ABL inlet cannot be used with a k-omega turbulence model. '
                   'Select a k-epsilon model.')


def k_omega_on() -> bool:
    """The RAS model is k-omega SST or transition SST (no ABL omega inlet in v13)."""
    from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
    return TurbulenceModelsDB.getRASModel() in (TurbulenceModel.K_OMEGA, TurbulenceModel.TRANSITION_SST)


def abl_refusal(values: dict, labels: Optional[dict] = None, k_omega: Optional[bool] = None,
                k_omega_text: str = K_OMEGA_REFUSAL) -> Optional[tuple]:
    """The dialog's checks in its order: the flow direction (direct), the
    turbulence model, the ground normal, the four values, the profile
    constants. ``(field, code, message)``; ``labels`` by field."""
    labels = labels or {}

    def number(name, label):
        msg = number_refusal(values.get(name), labels.get(name, label))
        return (name, 'not_a_number', msg) if msg else None
    if values.get('flow_direction_method') == DIRECT:
        for a, label in zip(XYZ, ABL_FLOW_LABELS):
            refused = number(f'flow_direction_{a}', label)
            if refused:
                return refused
    if k_omega_on() if k_omega is None else k_omega:
        return 'flow_direction_method', 'not_applicable', k_omega_text
    for a, label in zip(XYZ, GROUND_LABELS):
        refused = number(f'ground_normal_{a}', label)
        if refused:
            return refused
    for name, _leaf, label in ABL_LEAVES:
        refused = number(name, label)
        if refused:
            return refused
    for name, _shown, _default in PROFILE_CONSTANTS:
        refused = number(name, name)
        if refused:
            return refused
    return None


def _vector_xml(tag, texts) -> str:
    return f'<{tag} xmlns="{NS}">' + ''.join(f'<{a}>{_esc(t)}</{a}>' for a, t in zip(XYZ, texts)) + f'</{tag}>'


def abl_steps(db, values: dict) -> list:
    """``AtmosphericBoundaryLayer.applyToDB``: the method, the direction
    (direct), the ground normal (replaced whole), the four values, the profile
    constants (a missing leaf created only for a number other than its
    default), then the configuration count. The values are the checked texts
    (stripped by ``PFloat``)."""
    method = values['flow_direction_method']
    steps = [_bsteps.setNoted(ABL + '/flowDirection/specMethod', method, 'flow_direction_method', None)]
    if method == DIRECT:
        steps.append(_bsteps.replace(ABL + '/flowDirection/value',
                                     _vector_xml('value', [number_text(values[f'flow_direction_{a}'], '')
                                                           for a in XYZ]), 'flow_direction', bare=True))
    steps.append(_bsteps.replace(ABL + '/groundNormalDirection',
                                 _vector_xml('groundNormalDirection', [number_text(values[f'ground_normal_{a}'], '')
                                                                       for a in XYZ]), 'ground_normal', bare=True))
    for name, leaf, _label in ABL_LEAVES:
        steps.append(_bsteps.setNoted(f'{ABL}/{leaf}', number_text(values[name], ''), name, None))
    for name, _shown, default in PROFILE_CONSTANTS:
        if name not in values:
            continue
        text = number_text(values[name], name)
        if db.exists(f'{ABL}/{name}'):
            steps.append(_bsteps.setNoted(f'{ABL}/{name}', text, name, None))
        elif text.startswith('$'):
            # SH-018: a $name reference is written, never dropped: the leaf is created with its default
            # number, then set to the reference (the store keeps it as its batchParameter attribute)
            steps.append(_bsteps.add(ABL, _leaf_xml(name, repr(default)), name))
            steps.append(_bsteps.setNoted(f'{ABL}/{name}', text, name, None))
        elif float(text) != default:
            steps.append(_bsteps.add(ABL, _leaf_xml(name, text), name))
    return steps + [_bsteps.validate()]


def _abl_read(db, ctx):
    def leaf(rel):
        return db.getValue(f'{ABL}/{rel}') if db.exists(f'{ABL}/{rel}') else ''
    out = {'flow_direction_method': leaf('flowDirection/specMethod')}
    out.update({f'flow_direction_{a}': leaf(f'flowDirection/value/{a}') for a in XYZ})
    out.update({f'ground_normal_{a}': leaf(f'groundNormalDirection/{a}') for a in XYZ})
    out.update({name: leaf(lf) for name, lf, _l in ABL_LEAVES})
    out.update({name: (leaf(name) if db.exists(f'{ABL}/{name}') else shown) for name, shown, _d in PROFILE_CONSTANTS})
    return out


def _abl_check(values, env=None):
    return abl_refusal(values)


def _abl_write(db, ctx, values, labels, env):
    return abl_steps(db, values) + [_bsteps.validate()]


def _direct(values, env=None):
    return values.get('flow_direction_method') == DIRECT


# --------------------------------------------------------------- intake fan
def intake_fan_steps(xpath: str, bcid, total_pressure, curve=None, note='Total Pressure', writer=None) -> list:
    """``IntakeFanPatch``: a newly edited curve put under a new name, the total
    pressure (noted; the store refuses a text that is no number), the
    dialog's writer, then the configuration count."""
    from .fan import curve_step
    steps = [curve_step(bcid, curve)] if curve is not None else []
    steps.append(_bsteps.setNoted(xpath + '/pressure', '' if total_pressure is None else str(total_pressure),
                                  'total_pressure', note))
    if writer is not None:
        steps.append(_bsteps.writer(writer))
    return steps + [_bsteps.validate()]


def _fan_write(db, ctx, values, labels, env):
    return intake_fan_steps(ctx['xpath'], ctx['bcid'], values.get('total_pressure'), values.get('fan_curve'))


# --------------------------------------------------------------- pressure inlet
PRESSURE_SPECS = ('totalPressure', 'staticPressure')
VELOCITY_TREATMENTS = ('', 'pressureInletUniformVelocity', 'pressureDirectedInletVelocity',
                       'pressureDirectedInletOutletVelocity', 'pressureNormalInletOutletVelocity',
                       'rotatingPressureInletOutletVelocity')
# treatment -> the coefficients it shows (form order)
VELOCITY_ROWS = {'': (), 'pressureInletUniformVelocity': (),
                 'pressureDirectedInletVelocity': ('inletDirection',),
                 'pressureDirectedInletOutletVelocity': ('inletDirection',),
                 'pressureNormalInletOutletVelocity': (),
                 'rotatingPressureInletOutletVelocity': ('origin', 'axis', 'omegaRpm')}
VELOCITY_DEFAULTS = {'inletDirection': '1 0 0', 'origin': '0 0 0', 'axis': '0 0 1', 'omegaRpm': '0'}
VELOCITY_FIELDS = {'inletDirection': 'inlet_direction', 'origin': 'origin', 'axis': 'axis', 'omegaRpm': 'omega_rpm'}
VELOCITY_TEXTS = {'enter': '{0}: enter {1}.', 'a_number': 'a number', 'three_numbers': 'three numbers',
                  'non_zero': '{0} must be non-zero.'}


def velocity_values(treatment: str, texts: dict, refusals: Optional[dict] = None) -> dict:
    """The shown coefficients of ``treatment`` by leaf, spaces collapsed;
    ValueError with the dialog's text ("<leaf>: enter a number.", ...)."""
    t = {**VELOCITY_TEXTS, **(refusals or {})}
    out = {}
    for leaf in VELOCITY_ROWS.get(treatment or '', ()):
        text = ' '.join(str(texts.get(leaf) or '').split())
        try:
            nums = [float(x) for x in text.split()]
        except ValueError:
            nums = []
        if len(nums) != (1 if leaf == 'omegaRpm' else 3):
            raise ValueError(t['enter'].format(leaf, t['a_number'] if leaf == 'omegaRpm' else t['three_numbers']))
        if leaf in ('inletDirection', 'axis') and not any(nums):
            raise ValueError(t['non_zero'].format(leaf))
        out[leaf] = text
    return out


def pressure_inlet_steps(xpath: str, total_pressure, label='Total Pressure', writer=None) -> list:
    """The first transaction of the dialog: the pressure (``PFloat``), the writer, the count."""
    steps = [_bsteps.setNoted(xpath + '/pressureInlet/pressure', number_text(total_pressure, label),
                              'total_pressure', None)]
    if writer is not None:
        steps.append(_bsteps.writer(writer))
    return steps + [_bsteps.validate()]


def pressure_inlet_extra_steps(db, xpath: str, specification, treatment, values: dict) -> list:
    """The second: the specification (created when missing; empty is total),
    the treatment (set when stored, created when not empty), the shown
    coefficients (their block and leaves created when missing)."""
    return (pressure_spec_steps(db, xpath, specification)
            + velocity_treatment_steps(db, xpath, treatment, values))


def pressure_spec_steps(db, xpath: str, specification) -> list:
    """The optional specification: created when missing, else set (empty is total)."""
    return [set_or_add(db, xpath + '/pressureInlet', 'pressureSpecification', specification or 'totalPressure',
                       'pressure_specification')]


def velocity_treatment_steps(db, xpath: str, treatment, values: dict) -> list:
    """The treatment (set when stored, created when not empty), then the shown
    coefficients ``values`` (``velocity_values``; block and leaves created when missing)."""
    base = xpath + '/pressureInlet'
    steps = []
    treatment = treatment or ''
    if db.exists(base + '/velocityTreatment'):
        steps.append(_bsteps.setNoted(base + '/velocityTreatment', treatment, 'velocity_treatment', None))
    elif treatment:
        steps.append(_bsteps.add(base, _leaf_xml('velocityTreatment', treatment), 'velocity_treatment'))
    if not values:
        return steps
    new = not db.exists(base + '/velocityCoeffs')
    if new:
        steps.append(_bsteps.add(base, f'<velocityCoeffs xmlns="{NS}"/>', 'velocity_coeffs'))
    for leaf, text in values.items():
        steps.append(set_or_add(db, base + '/velocityCoeffs', leaf, text, VELOCITY_FIELDS[leaf], new))
    return steps


def _pin_texts(values):
    return {leaf: values.get(name) for leaf, name in VELOCITY_FIELDS.items()}


def _pin_read(db, ctx):
    base = ctx['xpath'] + '/pressureInlet'

    def leaf(rel):
        return db.getValue(f'{base}/{rel}') if db.exists(f'{base}/{rel}') else None
    spec = leaf('pressureSpecification')
    treatment = leaf('velocityTreatment') or ''
    out = {'total_pressure': leaf('pressure') or '',
           'pressure_specification': spec if spec in PRESSURE_SPECS else 'totalPressure',
           'velocity_treatment': treatment if treatment in VELOCITY_TREATMENTS else ''}
    out.update({name: (leaf(f'velocityCoeffs/{lf}') or VELOCITY_DEFAULTS[lf]) for lf, name in VELOCITY_FIELDS.items()})
    return out


def _pin_check(values, env=None):
    treatment = values.get('velocity_treatment') or ''
    try:
        velocity_values(treatment, _pin_texts(values))
    except ValueError as e:
        leaf = next((lf for lf in VELOCITY_ROWS.get(treatment, ()) if str(e).startswith(lf)), 'velocity_treatment')
        code = 'out_of_range' if str(e).endswith('must be non-zero.') else 'not_a_number'
        return VELOCITY_FIELDS.get(leaf, leaf), code, str(e)
    msg = number_refusal(values.get('total_pressure'), 'Total Pressure')
    return ('total_pressure', 'not_a_number', msg) if msg else None


def _pin_write(db, ctx, values, labels, env):
    treatment = values.get('velocity_treatment') or ''
    return (pressure_inlet_steps(ctx['xpath'], values.get('total_pressure'))
            + pressure_inlet_extra_steps(db, ctx['xpath'], values.get('pressure_specification'), treatment,
                                         velocity_values(treatment, _pin_texts(values))))


def _treatment_shows(leaf):
    def when(values, env=None):
        return leaf in VELOCITY_ROWS.get(values.get('velocity_treatment') or '', ())
    return when


# --------------------------------------------------------------- flow-rate inlet
FLOW_SPECS = ('volumeFlowRate', 'massFlowRate', 'meanVelocity')
FLOW_LABELS = {'volumeFlowRate': 'Volume Flow Rate', 'massFlowRate': 'Mass Flow Rate', 'meanVelocity': 'Mean Velocity'}
FLOW_FIELDS = {'volumeFlowRate': 'volume_flow_rate', 'massFlowRate': 'mass_flow_rate', 'meanVelocity': 'mean_velocity'}
FLOW_PROFILES = ('constant', 'laminarBL', 'turbulentBL', 'swirl')
RAMP_SHAPES = ('linearRamp', 'quadraticRamp', 'halfCosineRamp', 'quarterCosineRamp', 'quarterSineRamp',
               'exponentialSqrRamp', 'squarePulse')
SWIRL_LEAVES = ('rpm', 'radialVelocity', 'origin', 'axis')
SWIRL_FIELDS = {'rpm': 'swirl_rpm', 'radialVelocity': 'swirl_radial_velocity', 'origin': 'swirl_origin',
                'axis': 'swirl_axis'}
SWIRL_DEFAULTS = {'rpm': '0', 'radialVelocity': '0', 'origin': '', 'axis': ''}
FLOW_TEXTS = {'swirl_vector': 'Swirl {0}: three numbers (a non-zero axis), or empty.',
              'swirl_number': 'Swirl {0}: a number is needed.',
              'swirl_mean': 'Swirl takes a volume or mass flow rate.',
              'ramp_start': 'Ramp Start Time', 'ramp_duration': 'Ramp Duration',
              'ramp_positive': 'Ramp Duration must be greater than 0.'}
FLOW_RATE = '/flowRateInlet/flowRate'


def flow_rate_offered_specs() -> tuple:
    """Superseded by FF-0772 (the binding just below); these lines stay while the register cites them."""
    from foamflow.coredb.general_db import GeneralDB
    return FLOW_SPECS if not GeneralDB.isCompressible() else FLOW_SPECS[1:]


def _flow_rate_specs_in_every_case() -> tuple:
    """Every specification in every case (the dialog's list). FF-0772: v13
    flowRateInletVelocity reads volumetricFlowRate with no compressibility condition
    (flowRateInletVelocityFvPatchVectorField.C:96 needs no density when volumetric, :169-171)."""
    return FLOW_SPECS


flow_rate_offered_specs = _flow_rate_specs_in_every_case  # noqa: F811 FF-0772


def swirl_values(profile, texts: dict, refusals: Optional[dict] = None) -> Optional[dict]:
    """The swirl coefficients by leaf (spaces collapsed), None unless the
    profile is swirl; ValueError with the dialog's text."""
    if profile != 'swirl':
        return None
    t = {**FLOW_TEXTS, **(refusals or {})}
    out = {}
    for leaf in SWIRL_LEAVES:
        text = ' '.join(str(texts.get(leaf) or '').split())
        if leaf in ('origin', 'axis'):
            if text:
                try:
                    vec = [float(c) for c in text.split()]
                except ValueError:
                    vec = []
                if len(vec) != 3 or (leaf == 'axis' and not any(vec)):
                    raise ValueError(t['swirl_vector'].format(leaf))
        else:
            try:
                float(text)
            except ValueError:
                raise ValueError(t['swirl_number'].format(leaf))
        out[leaf] = text
    return out


def ramp_refusal(on: bool, start, duration, texts: Optional[dict] = None) -> Optional[str]:
    """FA-A79-13/14: the start and duration numbers, the duration > 0 (Ramp.H:126)."""
    if not on:
        return None
    t = {**FLOW_TEXTS, **(texts or {})}
    from ._params import pfloat as PFloat       # FF-0285: the one $name resolver
    try:
        PFloat(start, t['ramp_start'])
        if float(PFloat(duration, t['ramp_duration'])) <= 0:
            return t['ramp_positive']
    except ValueError as e:
        return str(e)
    return None


def flow_rate_steps(db, xpath: str, spec: str, text, profile, label: Optional[str] = None, writer=None) -> list:
    """``FlowRateInletPatch``: the specification and its value (``PFloat``,
    "<label> - <reason>"), the profile (set when stored, else created unless
    uniform), the writer, the configuration count."""
    path = xpath + FLOW_RATE
    steps = [_bsteps.setNoted(path + '/specification', spec, 'specification', None),
             _bsteps.setNoted(f'{path}/{spec}', number_text(text, label or FLOW_LABELS[spec]), FLOW_FIELDS[spec],
                              None)]
    if profile is not None:
        if db.exists(path + '/profile'):
            steps.append(_bsteps.setNoted(path + '/profile', profile, 'profile', None))
        elif profile not in ('constant', ''):
            steps.append(_bsteps.add(path, _leaf_xml('profile', profile), 'profile'))
    if writer is not None:
        steps.append(_bsteps.writer(writer))
    return steps + [_bsteps.validate()]


def ramp_steps(db, xpath: str, on: bool, start=None, duration=None, labels: Optional[dict] = None) -> list:
    """The ramp start and duration: removed when off, else set or created (``PFloat`` texts)."""
    t = {**FLOW_TEXTS, **(labels or {})}
    base = xpath + FLOW_RATE
    steps = []
    for leaf, text, label in (('rampStart', start, t['ramp_start']), ('rampDuration', duration, t['ramp_duration'])):
        if not on:
            if db.exists(f'{base}/{leaf}'):
                steps.append(_bsteps.remove(f'{base}/{leaf}'))
            continue
        steps.append(set_or_add(db, base, leaf, number_text(text, label), 'ramp_start' if leaf == 'rampStart'
                                else 'ramp_duration'))
    return steps


def ramp_shape_steps(db, xpath: str, on: bool, shape=None, reverse: bool = False) -> list:
    base = xpath + FLOW_RATE
    steps = []
    for leaf, text, name in (('rampShape', shape, 'ramp_shape'),
                             ('rampReverse', 'true' if reverse else 'false', 'ramp_reverse')):
        if not on:
            if db.exists(f'{base}/{leaf}'):
                steps.append(_bsteps.remove(f'{base}/{leaf}'))
        else:
            steps.append(set_or_add(db, base, leaf, '' if text is None else str(text), name))
    return steps


def swirl_steps(db, xpath: str, values: Optional[dict]) -> list:
    """The swirl block created when missing, each coefficient set or created."""
    if values is None:
        return []
    base = xpath + FLOW_RATE
    new = not db.exists(base + '/swirlCoeffs')
    steps = [_bsteps.add(base, f'<swirlCoeffs xmlns="{NS}"/>', 'swirl')] if new else []
    for leaf, text in values.items():
        steps.append(set_or_add(db, base + '/swirlCoeffs', leaf, text, SWIRL_FIELDS[leaf], new))
    return steps


def species_total_offered(db, bcid) -> bool:
    """D9 GAP-V03-51: the region's material is a mixture and no multiphase model is on."""
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.base.material.material import MaterialType
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.region_db import RegionDB
    try:
        mid = RegionDB.getMaterial(BoundaryDB.getBoundaryRegion(str(bcid)))
        return MaterialDB.getType(mid) == MaterialType.MIXTURE and not ModelsDB.anyMultiphaseRegion()
    except LookupError:
        return False


def species_total_steps(db, xpath: str, offered: bool, on: bool) -> list:
    """The flag set when stored, created only when on."""
    if not offered:
        return []
    path = xpath + '/flowRateInlet/speciesTotalFlowRate'
    value = 'true' if on else 'false'
    if db.exists(path):
        return [_bsteps.setNoted(path, value, 'species_total_flow_rate', None)]
    return [_bsteps.add(xpath + '/flowRateInlet', _leaf_xml('speciesTotalFlowRate', value),
                        'species_total_flow_rate')] if on else []


def _fri_read(db, ctx):
    base = ctx['xpath'] + FLOW_RATE

    def leaf(rel):
        return db.getValue(f'{base}/{rel}') if db.exists(f'{base}/{rel}') else None
    profile = leaf('profile') or 'constant'
    ramp = leaf('rampStart') is not None and leaf('rampDuration') is not None
    shape = leaf('rampShape')
    total = ctx['xpath'] + '/flowRateInlet/speciesTotalFlowRate'
    out = {'specification': leaf('specification'),
           **{FLOW_FIELDS[s]: leaf(s) or '' for s in FLOW_SPECS},
           'profile': profile if profile in FLOW_PROFILES else 'constant',
           'ramp': ramp, 'ramp_start': leaf('rampStart') if ramp else '0',
           'ramp_duration': leaf('rampDuration') if ramp else '1',
           'ramp_shape': shape if shape in RAMP_SHAPES else 'linearRamp',
           'ramp_reverse': leaf('rampReverse') == 'true',
           'species_total_flow_rate': db.exists(total) and db.getValue(total) == 'true'}
    out.update({SWIRL_FIELDS[lf]: (leaf(f'swirlCoeffs/{lf}') or '') if leaf(f'swirlCoeffs/{lf}') is not None
                else SWIRL_DEFAULTS[lf] for lf in SWIRL_LEAVES})
    return out


def _swirl_texts(values):
    return {lf: values.get(SWIRL_FIELDS[lf]) for lf in SWIRL_LEAVES}


def _fri_check(values, env=None):
    spec = values.get('specification')
    msg = number_refusal(values.get(FLOW_FIELDS.get(spec, '')), FLOW_LABELS.get(spec, ''))
    if msg:
        return FLOW_FIELDS.get(spec, 'specification'), 'not_a_number', msg
    if values.get('profile') == 'swirl' and spec == 'meanVelocity':
        return 'profile', 'not_applicable', FLOW_TEXTS['swirl_mean']
    try:
        swirl_values(values.get('profile'), _swirl_texts(values))
    except ValueError as e:
        leaf = next((lf for lf in SWIRL_LEAVES if f' {lf}:' in str(e)), 'rpm')
        return SWIRL_FIELDS[leaf], 'not_a_number', str(e)
    msg = ramp_refusal(bool(values.get('ramp')), values.get('ramp_start'), values.get('ramp_duration'))
    if msg:
        code = 'out_of_range' if msg == FLOW_TEXTS['ramp_positive'] else 'not_a_number'
        return ('ramp_duration' if msg.startswith(FLOW_TEXTS['ramp_duration']) else 'ramp_start'), code, msg
    return None


def _fri_write(db, ctx, values, labels, env):
    xpath, on = ctx['xpath'], bool(values.get('ramp'))
    return (flow_rate_steps(db, xpath, values['specification'], values.get(FLOW_FIELDS[values['specification']]),
                            values.get('profile'))
            + ramp_steps(db, xpath, on, values.get('ramp_start'), values.get('ramp_duration'))
            + ramp_shape_steps(db, xpath, on, values.get('ramp_shape'), bool(values.get('ramp_reverse')))
            + swirl_steps(db, xpath, swirl_values(values.get('profile'), _swirl_texts(values)))
            + species_total_steps(db, xpath, species_total_offered(db, ctx['bcid']),
                                  bool(values.get('species_total_flow_rate'))))


def _fri_choices(db, ctx):
    return {'specification': list(flow_rate_offered_specs())}


def _spec_is(spec):
    return lambda values, env=None: values.get('specification') == spec


def _ramp_on(values, env=None):
    return bool(values.get('ramp'))


def _swirl_on(values, env=None):
    return values.get('profile') == 'swirl'


def _species_total(values, env=None):
    return bool(env) and species_total_offered(env['db'], env['ctx']['bcid'])


# --------------------------------------------------------------- group temperature
# host type -> the profiles its dialog offers (the pressure inlet: offerProfiles constant, spatial)
TEMPERATURE_PROFILES = {'intakeFan': ('constant', 'spatialDistribution', 'temporalDistribution',
                                      'outletMappedUniformInlet'),
                        'flowRateInlet': ('constant', 'spatialDistribution', 'temporalDistribution',
                                          'outletMappedUniformInlet'),
                        'pressureInlet': ('constant', 'spatialDistribution')}


def temperature_steps(db, txpath: str, profile: str, constant=None, spec=None, spatial=None, piecewise=None,
                      polynomial=None, outlet_patch='', labels: Optional[dict] = None, raw: bool = False) -> list:
    """The widget's save on these hosts: a constant as typed with its labels
    ("Temperature Profile", "Temperature"); any other profile noted, then the
    distribution (``temperature.data_steps``; the outlet-mapped constant
    stripped by its number check)."""
    from . import temperature as _t
    labels = {'profile': 'Temperature Profile', 'constant': 'Temperature', **(labels or {})}
    if profile == _t.CONSTANT:
        return _t.steps(txpath, profile, constant, labels=labels)
    if profile == _t.OUTLET_MAPPED:
        constant = _t.constant_text(constant, labels['constant'])
    return ([_bsteps.setNoted(txpath + '/profile', profile, 'profile', labels['profile'])]
            + _t.data_steps(db, txpath, profile, constant, spec, spatial, piecewise, polynomial, outlet_patch or '',
                            raw=raw))


def _t_check(values, env=None):
    from . import temperature as _t
    if values.get('profile') == _t.OUTLET_MAPPED:
        try:
            _t.constant_text(values.get('constant'))
        except ValueError as e:
            return 'constant', 'not_a_number', str(e)
        if not values.get('outlet_patch'):
            return 'outlet_patch', 'missing', _t.TEXTS['outlet_patch']

    def pick(name):
        return values.get(name) if values.get(name) is not None else values.get(name + '_stored')
    return _t.refusal(values.get('profile'), values.get('temporal_specification'), pick('spatial_distribution'),
                      pick('piecewise_linear'), pick('polynomial'))


def _t_write(db, ctx, values, labels, env):
    return temperature_steps(db, ctx['xpath'] + '/temperature', values['profile'], values.get('constant'),
                             values.get('temporal_specification'), values.get('spatial_distribution'),
                             values.get('piecewise_linear'), values.get('polynomial'), values.get('outlet_patch'),
                             labels)


def _t_choices(db, ctx):
    from . import temperature as _t
    out = {'profile': list(TEMPERATURE_PROFILES[ctx['type']])}
    if _t.OUTLET_MAPPED in out['profile']:
        out['outlet_patch'] = _t.outlet_patches(db, ctx['bcid'])
    return out


def _temperature_table():
    from . import temperature as _t
    base = _t.TABLES[0]
    fields = tuple(Field(f.name, f.path, f.kind, f.label, f.choices, f.when, f.when_text, f.optional, f.partner,
                         f.default, f.description.replace('the free stream writes it as typed (the store refuses a '
                                                          'non-number), the velocity inlet stripped after its number '
                                                          'check', 'a constant profile writes it as typed (the store '
                                                          'refuses a non-number), outlet-mapped stripped after its '
                                                          'number check'),
                         f.leaf, f.read_only) for f in base.fields)
    return Table(key='temperature_inlets', types=tuple(TEMPERATURE_PROFILES), what='the boundary temperature',
                 group='temperature', fields=fields, offered=base.offered, read=base.read, check=_t_check,
                 write=_t_write, choices=_t_choices)


# --------------------------------------------------------------- group velocity_seed
SEED_RELATIVE = {'flowRateInlet': '/flowRateInlet', 'wall': '/wall'}


def seed_steps(db, bxpath: str, relative: str, text) -> list:
    """The initial patch velocity, stripped: blank leaves a missing leaf
    missing, a text creates it; a stored leaf takes the text (blank too)."""
    text = '' if text is None else str(text).strip()
    path = bxpath + relative + '/velocitySeed'
    if not db.exists(path):
        return [_bsteps.add(bxpath + relative, _leaf_xml('velocitySeed', text), 'velocity_seed')] if text else []
    return [_bsteps.setNoted(path, text, 'velocity_seed', None)]


def _seed_read(db, ctx):
    path = ctx['xpath'] + SEED_RELATIVE[ctx['type']] + '/velocitySeed'
    return {'velocity_seed': (db.getValue(path) or '') if db.exists(path) else ''}


def _seed_write(db, ctx, values, labels, env):
    return seed_steps(db, ctx['xpath'], SEED_RELATIVE[ctx['type']], values.get('velocity_seed'))


# --------------------------------------------------------------- tables
def _tables():
    from .outlets import _exhaust_read, exhaust_check

    def num(name, path, label, description='a number or a $ parameter', **kw):
        return Field(name, path, 'number', label, leaf=False, description=description, **kw)
    abl_note = 'case-wide (/general/atmosphericBoundaryLayer, shared by every ABL inlet)'
    abl_fields = ((Field('flow_direction_method', '', 'choice', 'Flow Direction Specification Method',
                         choices=FLOW_METHODS, leaf=False, description=abl_note),)
                  + tuple(num(f'flow_direction_{a}', '', label, when=_direct, when_text='flow_direction_method is direct')
                          for a, label in zip(XYZ, ABL_FLOW_LABELS))
                  + tuple(num(f'ground_normal_{a}', '', label) for a, label in zip(XYZ, GROUND_LABELS))
                  + tuple(num(name, '', label) for name, _lf, label in ABL_LEAVES)
                  + tuple(num(name, '', name, description=f'optional (v13 default {shown}): a missing leaf is created '
                                                          f'only for a number other than the default')
                          for name, shown, _d in PROFILE_CONSTANTS))
    pin_fields = ((num('total_pressure', '/pressureInlet/pressure', 'Total Pressure'),
                   Field('pressure_specification', '/pressureInlet/pressureSpecification', 'choice',
                         'Pressure Specification', choices=PRESSURE_SPECS, leaf=False,
                         description='optional leaf (missing = totalPressure), created on save'),
                   Field('velocity_treatment', '/pressureInlet/velocityTreatment', 'choice', 'Velocity',
                         choices=VELOCITY_TREATMENTS, leaf=False,
                         description="'' = pressureInletOutletVelocity (the leaf left missing)"))
                  + tuple(Field(name, f'/pressureInlet/velocityCoeffs/{leaf}', 'text', leaf, leaf=False,
                                when=_treatment_shows(leaf), when_text=f'velocity_treatment shows {leaf}',
                                description='one number' if leaf == 'omegaRpm' else 'three numbers "x y z"'
                                + (', not all zero' if leaf in ('inletDirection', 'axis') else ''))
                          for leaf, name in VELOCITY_FIELDS.items()))
    fri_fields = ((Field('specification', FLOW_RATE + '/specification', 'choice', 'Flow Rate Specification Method',
                         choices=FLOW_SPECS, leaf=False, description='any case'),)
                  + tuple(num(FLOW_FIELDS[s], f'{FLOW_RATE}/{s}', FLOW_LABELS[s], when=_spec_is(s),
                              when_text=f'specification is {s}') for s in FLOW_SPECS)
                  + (Field('profile', FLOW_RATE + '/profile', 'choice', 'Profile', choices=FLOW_PROFILES, leaf=False,
                           description='constant = uniform; swirl takes a volume or mass flow rate'),
                     Field('ramp', '', 'bool', 'Ramp up flow rate', leaf=False,
                           description='off removes the ramp leaves'),
                     num('ramp_start', FLOW_RATE + '/rampStart', 'Ramp Start Time', when=_ramp_on,
                         when_text='ramp is on'),
                     num('ramp_duration', FLOW_RATE + '/rampDuration', 'Ramp Duration', 'a number > 0',
                         when=_ramp_on, when_text='ramp is on'),
                     Field('ramp_shape', FLOW_RATE + '/rampShape', 'choice', 'Ramp Shape', choices=RAMP_SHAPES,
                           leaf=False, when=_ramp_on, when_text='ramp is on'),
                     Field('ramp_reverse', FLOW_RATE + '/rampReverse', 'bool', 'Run it backwards (reverseRamp)',
                           leaf=False, when=_ramp_on, when_text='ramp is on'))
                  + tuple(Field(SWIRL_FIELDS[lf], f'{FLOW_RATE}/swirlCoeffs/{lf}', 'text', f'Swirl {lf}', leaf=False,
                                when=_swirl_on, when_text='profile is swirl',
                                description=('three numbers "x y z" or empty (the patch '
                                             + ('centre)' if lf == 'origin' else 'normal; not all zero)'))
                                if lf in ('origin', 'axis') else 'a number')
                          for lf in SWIRL_LEAVES)
                  + (Field('species_total_flow_rate', '/flowRateInlet/speciesTotalFlowRate', 'bool',
                           'Fix the total species flux (advective + diffusive)', leaf=False, when=_species_total,
                           when_text='the region material is a mixture and no multiphase model is on'),))
    return [
        Table(key='openChannelInlet', types=('openChannelInlet',), what='the open-channel inlet', check=_oci_check,
              write=_oci_write,
              fields=(num('volume_flow_rate', '/openChannelInlet/volumeFlowRate', 'Volume Flow Rate',
                          'a number or a $ parameter (m3/s); the turbulence values are boundary.turbulence'),)),
        Table(key='ablInlet', types=('ablInlet',), what='the atmospheric boundary layer inlet', read=_abl_read,
              check=_abl_check, write=_abl_write, fields=abl_fields),
        Table(key='intakeFan', types=('intakeFan',), what='the intake fan', check=exhaust_check, read=_exhaust_read,
              write=_fan_write,
              fields=(Field('total_pressure', '/pressure', 'number', 'Total Pressure', leaf=False),
                      Field('fan_curve', '', 'table', 'Fan Curve', leaf=False,
                            description='rows [Q (m3/s), P (Pa)], first column strictly ascending: a newly '
                                        'edited curve, put under a new name (null keeps the stored one)'),
                      Field('fan_curve_name', '/fanCurveName', 'text', 'Fan Curve Name', leaf=False,
                            read_only=True, description="the stored curve's name in the project's file DB"),
                      Field('fan_curve_stored', '', 'table', 'Fan Curve (stored)', leaf=False, read_only=True,
                            description="the stored curve's rows, null when none"))),
        Table(key='pressureInlet', types=('pressureInlet',), what='the pressure inlet', read=_pin_read,
              check=_pin_check, write=_pin_write, fields=pin_fields),
        Table(key='flowRateInlet', types=('flowRateInlet',), what='the flow-rate inlet', read=_fri_read,
              check=_fri_check, write=_fri_write, choices=_fri_choices, fields=fri_fields),
        _temperature_table(),
        Table(key='velocity_seed', group='velocity_seed', types=tuple(SEED_RELATIVE),
              what='the initial patch velocity', read=_seed_read, write=_seed_write,
              fields=(Field('velocity_seed', '', 'text', 'Velocity (x y z) [m/s]', leaf=False,
                            description='three components, e.g. "0 0 0"; blank = the region initial velocity'),)),
    ]


TABLES = _tables()


__all__ = ['open_channel_inlet_steps', 'ABL', 'FLOW_METHODS', 'PROFILE_CONSTANTS', 'K_OMEGA_REFUSAL', 'k_omega_on',
           'abl_refusal', 'abl_steps', 'intake_fan_steps', 'PRESSURE_SPECS', 'VELOCITY_TREATMENTS', 'VELOCITY_ROWS',
           'VELOCITY_DEFAULTS', 'velocity_values', 'pressure_inlet_steps', 'pressure_inlet_extra_steps',
           'pressure_spec_steps', 'velocity_treatment_steps',
           'FLOW_SPECS', 'FLOW_PROFILES', 'RAMP_SHAPES', 'flow_rate_offered_specs', 'swirl_values', 'ramp_refusal',
           'flow_rate_steps', 'ramp_steps', 'ramp_shape_steps', 'swirl_steps', 'species_total_offered',
           'species_total_steps', 'TEMPERATURE_PROFILES', 'temperature_steps', 'SEED_RELATIVE', 'seed_steps',
           'set_or_add', 'TABLES']

# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The v13 value rule (commands/boundary/v13_values.py) for the pressure-inlet velocity treatments,
# the swirl profile and the flow-rate ramp: an entry v13 reads with no default starts blank and a
# Save leaving it blank is refused with the v13 line and what to enter; a value v13 stops on is
# refused; a value it runs with whose physics breaks is accepted with a warning.
from . import v13_values as _v13      # noqa: E402

_PDI = f'{_v13.FFP}/pressureDirectedInletVelocity/pressureDirectedInletVelocityFvPatchVectorField.C'
_PDIO = f'{_v13.FFP}/pressureDirectedInletOutletVelocity/pressureDirectedInletOutletVelocityFvPatchVectorField.C'
_RPIO = f'{_v13.FFP}/rotatingPressureInletOutletVelocity/rotatingPressureInletOutletVelocityFvPatchVectorField.C'
_SWIRL = f'{_v13.FFP}/swirlFlowRateInletVelocity/swirlFlowRateInletVelocityFvPatchVectorField.C'
_OMEGA = 'src/OpenFOAM/primitives/functions/Function1/omega1/omega1.C:47-51'
_RAMP_C = 'src/OpenFOAM/primitives/functions/Function1/Ramp/Ramp.C:40'
_RAMP_H = 'src/OpenFOAM/primitives/functions/Function1/Ramp/Ramp.H'


def velocity_required(treatment: str, leaf: str) -> tuple:
    """(the v13 entry, where v13 reads it with no default) of a pressure-inlet velocity coefficient."""
    if leaf == 'inletDirection':
        return 'inletDirection', (f'{_PDIO}:45' if treatment == 'pressureDirectedInletOutletVelocity'
                                  else f'{_PDI}:46')
    return {'origin': ('origin', f'{_RPIO}:60'), 'axis': ('axis', f'{_RPIO}:61'),
            'omegaRpm': ('omega or rpm', f'{_RPIO}:62, {_OMEGA}')}[leaf]


# old -> new: inletDirection (1 0 0), origin (0 0 0), axis (0 0 1), omegaRpm 0 -> blank (required)
VELOCITY_DEFAULTS.update({leaf: '' for leaf in VELOCITY_DEFAULTS})
# old -> new: rpm 0, radialVelocity 0 -> blank (required: C:154-174 and C:108-118); origin / axis
# blank are v13's patch centre and normal (C:82-102)
SWIRL_DEFAULTS.update({'rpm': '', 'radialVelocity': ''})
RAMP_DURATION_DEFAULT = ''      # was 1; Ramp reads duration with no default (Ramp.C:40); start 0 is v13's
_velocity_values_before_v13 = velocity_values


def velocity_values(treatment: str, texts: dict, refusals: Optional[dict] = None) -> dict:      # noqa: F811
    for leaf in VELOCITY_ROWS.get(treatment or '', ()):
        if _v13.blank(texts.get(leaf)):
            entry, ref = velocity_required(treatment, leaf)
            raise ValueError(_v13.required_text(leaf, entry, ref, 'a number' if leaf == 'omegaRpm'
                                                else 'three numbers (x y z)'))
    try:
        return _velocity_values_before_v13(treatment, texts, refusals)
    except ValueError as e:
        msg = str(e)
        if msg.endswith('must be non-zero.'):
            leaf = msg.split(' must be non-zero.')[0]
            if leaf == 'axis':
                raise ValueError(_v13.stop_text(leaf, 'the rotation divides by the magnitude of the axis',
                                                f'{_RPIO}:40', 'a non-zero axis')) from None
            if leaf == 'inletDirection':
                ref = f'{_PDIO}:134-145' if treatment == 'pressureDirectedInletOutletVelocity' else f'{_PDI}:125-136'
                raise ValueError(_v13.stop_text(leaf, 'the velocity divides by the direction\'s normal component',
                                                ref, 'a non-zero direction into the domain')) from None
        raise


_swirl_values_before_v13 = swirl_values


def swirl_values(profile, texts: dict, refusals: Optional[dict] = None, functions=()) -> Optional[dict]:  # noqa: F811
    """As before; a blank rpm / radialVelocity is refused with the v13 line unless ``functions``
    names the Function1 / Function2 that stands for it ('rpm', 'radialVelocity')."""
    if profile == 'swirl':
        for leaf, entry, ref in (('rpm', 'omega, rpm or tangentialVelocity', f'{_SWIRL}:154-174'),
                                 ('radialVelocity', 'radialVelocity', f'{_SWIRL}:108-118')):
            if leaf not in functions and _v13.blank(texts.get(leaf)):
                raise ValueError(_v13.required_text(f'Swirl {leaf}', entry, ref))
    return _swirl_values_before_v13(profile, {k: (v if not (k in functions and _v13.blank(v)) else '0')
                                              for k, v in texts.items()}, refusals)


def _ramp_duration_value(duration) -> Optional[float]:
    from ._params import pfloat
    try:
        return float(pfloat(duration, 'Ramp Duration'))
    except (TypeError, ValueError):
        return None


_ramp_refusal_before_v13 = ramp_refusal


def ramp_refusal(on: bool, start, duration, texts: Optional[dict] = None) -> Optional[str]:      # noqa: F811
    """The start and duration numbers; a blank duration is refused (no v13 default, Ramp.C:40),
    0 is refused (the ramp divides by it, Ramp.H:126,133); a negative one runs (a warning)."""
    if not on:
        return None
    t = {**FLOW_TEXTS, **(texts or {})}
    if _v13.blank(duration):
        return _v13.required_text(t['ramp_duration'], 'duration', _RAMP_C)
    msg = _ramp_refusal_before_v13(on, start, duration, texts)
    if msg == t['ramp_positive']:
        v = _ramp_duration_value(duration)
        if v is not None and v < 0:
            return None                                  # v13 runs it: flow_rate_v13_warnings
        return _v13.stop_text(t['ramp_duration'], 'the ramp divides by its duration', f'{_RAMP_H}:126,133',
                              'a non-zero duration')
    return msg


def flow_rate_v13_warnings(values: dict, env=None) -> list:
    if not values.get('ramp'):
        return []
    v = _ramp_duration_value(values.get('ramp_duration'))
    if v is not None and v < 0:
        return [('ramp_duration', _v13.warning_text(
            'Ramp Duration', 'a negative duration gives the full flow rate before the start time and none after it',
            f'{_RAMP_H}:126'))]
    return []


def _swirl_functions(env) -> tuple:
    try:
        db, ctx = env['db'], env['ctx']
    except (TypeError, KeyError):
        return ()
    base = ctx['xpath'] + '/flowRateInlet/flowRate/swirlCoeffs/'
    return tuple(name for name, leaf in (('rpm', 'rpmFunction1'), ('radialVelocity', 'radialVelocityFunction2'))
                 if db.exists(base + leaf))


def _recode(refused):
    if refused and len(refused) >= 3 and isinstance(refused[2], str):
        if 'and has no default (' in refused[2]:
            return (refused[0], 'missing') + tuple(refused[2:])
        if '; enter a non-zero' in refused[2]:
            return (refused[0], 'out_of_range') + tuple(refused[2:])
    return refused


_pin_check_before_v13 = _pin_check
_fri_check_before_v13 = _fri_check
_fri_read_before_v13 = _fri_read


def _pin_check_v13(values, env=None):
    return _recode(_pin_check_before_v13(values, env))


def _fri_check_v13(values, env=None):
    functions = _swirl_functions(env)
    if values.get('profile') == 'swirl' and functions:
        try:
            swirl_values('swirl', _swirl_texts(values), functions=functions)
        except ValueError as e:
            leaf = next((lf for lf in SWIRL_LEAVES if f' {lf}:' in str(e)), 'rpm')
            return _recode((SWIRL_FIELDS[leaf], 'not_a_number', str(e)))
        values = {**values, **{SWIRL_FIELDS[f]: values.get(SWIRL_FIELDS[f]) or '0' for f in functions}}
    return _recode(_fri_check_before_v13(values, env))


def _fri_read_v13(db, ctx):
    out = _fri_read_before_v13(db, ctx)
    if not out.get('ramp'):
        out['ramp_duration'] = RAMP_DURATION_DEFAULT
    return out


def _v13_tables():
    import dataclasses
    out = []
    for t in TABLES:
        if t.key == 'pressureInlet':
            t = dataclasses.replace(t, check=_pin_check_v13)
        elif t.key == 'flowRateInlet':
            t = dataclasses.replace(t, check=_fri_check_v13, read=_fri_read_v13)
        out.append(t)
    return out


TABLES = _v13_tables()
_v13.WARNERS['flowRateInlet'] = flow_rate_v13_warnings

__all__ = __all__ + ['velocity_required', 'RAMP_DURATION_DEFAULT', 'flow_rate_v13_warnings']


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# A swirl rpm / radialVelocity hosted as a function is not needed as a number: the function the same
# call gives (group flow_rate_functions, which follows the type's values) counts as the stored one
# does, and one the call removes (null) no longer counts. The number stays '0' in the store under
# the function, as before. CALL_FUNCTIONS is set by boundary.fields.set for the length of one call.
CALL_FUNCTIONS: dict = {}
_FUNCTION_LEAF = {'rpm': 'rpm', 'radial': 'radialVelocity'}
_swirl_functions_stored = _swirl_functions


def _swirl_functions(env) -> tuple:      # noqa: F811
    given = {_FUNCTION_LEAF[k]: v for k, v in CALL_FUNCTIONS.items() if k in _FUNCTION_LEAF}
    stored = tuple(n for n in _swirl_functions_stored(env) if n not in given)
    return stored + tuple(n for n, v in given.items() if v)


_swirl_functions.__wrapped__ = _swirl_functions_stored


def _fri_write_v13(db, ctx, values, labels, env):
    functions = _swirl_functions(env) if values.get('profile') == 'swirl' else ()
    values = {**values, **{SWIRL_FIELDS[f]: values.get(SWIRL_FIELDS[f]) or '0' for f in functions}}
    return _fri_write(db, ctx, values, labels, env)


def _v13_function_tables():
    import dataclasses
    return [dataclasses.replace(t, write=_fri_write_v13) if t.key == 'flowRateInlet' else t for t in TABLES]


TABLES = _v13_function_tables()
__all__ = __all__ + ['CALL_FUNCTIONS']


# T8-S6 (A4-2): the ABL dialog's OK (boundary.fields ablInlet) refuses Spalart-Allmaras for the
# k-omega rule's reason: v13 has no atmospheric boundary-layer inlet for nuTilda either
# (src/atmosphericModels: atmBoundaryLayerInletVelocity, -K, -Epsilon). The sentence is the
# boundary-type offer rule's (services/setup_api/rules.ABL_TURBULENCE_REFUSAL).
_abl_refusal_before_t8_s6 = abl_refusal


def abl_refusal(values: dict, labels: Optional[dict] = None, k_omega: Optional[bool] = None,
                k_omega_text: str = K_OMEGA_REFUSAL) -> Optional[tuple]:  # noqa: F811 -- T8-S6 override
    from foamflow.services.setup_api import rules
    if k_omega is None and rules._rans_model_now() == 'spalartAllmaras':
        # same place in the dialog's order as the k-omega refusal (after the direction)
        return _abl_refusal_before_t8_s6(
            values, labels, True,
            rules.ABL_TURBULENCE_REFUSAL.format(model='Spalart-Allmaras', field='nuTilda'))
    return _abl_refusal_before_t8_s6(values, labels, k_omega, k_omega_text)
