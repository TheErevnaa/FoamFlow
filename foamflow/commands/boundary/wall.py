# -*- coding: utf-8 -*-
"""Table ``wall`` of ``boundary.fields``: the wall dialog's own values
(wall_dialog.py), saved in the dialog's order:

1. velocity / motion -- ``wall_motion`` (stationary: ``atmospheric_wall``;
   moving: ``moving_motion`` with the translational velocity and its
   ``velocity_condition``, the rotational speed / axis, the prescribed normal
   velocity block (created with the dialog's seed when absent), or the MRF
   frame ``mrf_zone``, written only when its leaf exists), then
   ``shear_condition`` with the step-E vectors (``normal_slip_value``,
   ``shear_stress_tau``; ``shearCoeffs`` created on demand);
2. roughness (written only for a no-slip wall that is not an atmospheric
   stationary wall) and, when the turbulence model is not laminar, the
   turbulence wall functions (``wall_function`` with the non-conformal remnant
   = auto + ``forceZeroGradientTurbulence``, ``thermal_wall_function``, the
   omega rows, kLowRe Ceps2, Cmu / kappa / E, ``slip_turbulence`` with
   ``applyTurbulenceWallFunctionOnSlip``);
3. the rarefied-gas pair maxwellSlip / smoluchowskiJump (a compressible gas
   whose solver has maxwellSlipU; blocks created on demand), the wall
   emissivity (radiation on), the wall pressure treatment (not a structural
   case; created carrying its value);
4. the contact angles (a multiphase region with secondary materials: the
   model, the limit for a two-phase VoF region, and per material pair
   ``"mid1-mid2"`` the maps ``contact_angle``, ``advancing_angle``,
   ``receding_angle``, ``velocity_scale``, ``gravitational_theta``,
   ``temperature_theta0``), the structural constraint (a structural case).

The heat transfer, thermal extras, adsorption, particle interaction and
velocity seed are groups of their own (``group=`` wall_heat_transfer,
adsorption, patch_interaction, ...); the dialog saves them in its one
transaction between these steps (``dialog_steps``).

A part is written when its values are given: the dialog gives only the parts
it shows; ``boundary.fields.set`` merges the stored values, where an absent
optional block reads ``None`` (not written unless a value of it is given).
"""
from __future__ import annotations

from typing import Optional

from . import _bsteps
from .fields import Field, Table
from .patch_interaction import number_refusal

NS = 'https://foamflow.org'
STATIONARY, MOVING = 'stationaryWall', 'movingWall'
TRANSLATIONAL, ROTATIONAL, MESH, MRF, PRESCRIBED = (
    'translationalMotion', 'rotationalMotion', 'meshMotion', 'mrfNoSlip', 'prescribedNormalVelocity')
MOTIONS = (TRANSLATIONAL, ROTATIONAL, MESH, MRF, PRESCRIBED)
SHEARS = ('noSlip', 'slip', 'maxwellSlip', 'fixedNormalSlip', 'fixedShearStress')
REMNANT = 'nonConformalRemnant'
WALL_FUNCTIONS = ('auto', 'spalding', 'logLaw', 'nutk', 'resolved', 'extrapolated', REMNANT)
THERMAL_WALL_FUNCTIONS = ('auto', 'standard', 'jayatilleke', 'boiling')
SLIP_TURBULENCE = ('calculated', 'slip', 'wallFunction')
PRESSURE_TREATMENTS = ('fluxConsistent', 'extrapolated', 'zeroGradient')
PRESSURE_TREATMENT = '/wall/pressureTreatment'
CONTACT_MODELS = ('none', 'constantContactAngle', 'dynamicContactAngle', 'gravitationalContactAngle',
                  'temperatureDependentContactAngle', 'interfaceCompression')
CONTACT_LIMITS = ('none', 'gradient', 'zeroGradient', 'alpha')
STRUCTURAL = ('clamped', 'traction')
VELOCITY_CONDITIONS = ('fixedValue', 'translatingWall')
AFTER_REMNANT_LEAF = ('pressureTreatment', 'velocitySeed')     # XSD wall sequence order
PRESCRIBED_SEED = {'amplitude/x': '0', 'amplitude/y': '0', 'amplitude/z': '0',
                   'frequency': '1', 'rampDuration': '0', 'fixTangentialInflow': 'false'}
PRESCRIBED_SEED_XML = (f'<prescribedNormalVelocity xmlns="{NS}">'
                       '<amplitude><x>0</x><y>0</y><z>0</z></amplitude>'
                       '<frequency>1</frequency><rampDuration>0</rampDuration>'
                       '<fixTangentialInflow>false</fixTangentialInflow>'
                       '</prescribedNormalVelocity>')
RAREFIED_DEFAULTS = {'slip_accommodation_coeff': '0.85', 'slip_thermal_creep': True, 'slip_curvature': True,
                     'jump_accommodation_coeff': '0.85', 'jump_gamma': '1.4'}
# per contact model: (map field, column name of the dialog's refusal, optional default) in column order
CONTACT_COLUMNS = {
    'constantContactAngle': (('contact_angle', 'constant_angle', None),),
    'dynamicContactAngle': (('contact_angle', 'equilibrium', None), ('advancing_angle', 'advancing', None),
                            ('receding_angle', 'receding', None), ('velocity_scale', 'velocity_scale', None)),
    'gravitationalContactAngle': (('contact_angle', 'equilibrium', None), ('advancing_angle', 'advancing', None),
                                  ('receding_angle', 'receding', None),
                                  ('gravitational_theta', 'g_theta', '0.1')),
    'temperatureDependentContactAngle': (('temperature_theta0', 'theta0', 'constant 90'),),
}
CONTACT_LEAVES = {'contact_angle': 'contactAngle', 'advancing_angle': 'advancingContactAngle',
                  'receding_angle': 'recedingContactAngle', 'velocity_scale': 'characteristicVelocityScale',
                  'gravitational_theta': 'gravitationalTheta', 'temperature_theta0': 'temperatureTheta0'}
CONTACT_DEFAULTS = {'gravitational_theta': '0.1', 'temperature_theta0': 'constant 90'}
LABELS = {
    'velocity_x': 'X-Velocity', 'velocity_y': 'Y-Velocity', 'velocity_z': 'Z-Velocity', 'speed': 'Speed',
    'axis_x': 'Rotation-Axis X', 'axis_y': 'Rotation-Axis Y', 'axis_z': 'Rotation-Axis Z',
    'velocity_condition': 'Velocity Condition', 'amplitude': 'Amplitude',
    'pn_frequency': 'Prescribed Normal Velocity: Frequency (Hz)',
    'pn_ramp_duration': 'Prescribed Normal Velocity: Ramp Duration (s)',
    'three_numbers': 'Three numbers are needed: {0}',
    'roughness_height': 'Wall Roughness Height', 'roughness_constant': 'Wall Roughness Constant',
    'low_re': 'A Low-Re / Resolved wall has no roughness. Set the Wall Roughness Height to 0 or choose a '
              'wall function.',
    'constant_angle': 'Constant Angle', 'equilibrium': 'Equilibrium CA', 'advancing': 'Advancing CA',
    'receding': 'Receding CA', 'velocity_scale': 'Characteristic Velocity Scale', 'g_theta': 'gTheta',
    'theta0': 'theta0(T) Function1', 'wall_emissivity': 'Wall Emissivity',
    'cmu': 'Cμ', 'kappa': 'kappa', 'e': 'E', 'thermal_wall_function': 'Thermal Wall Function',
    'slip_turbulence': 'Slip-Wall Turbulence',
}
PART_KEYS = {'motion': 'wall_motion', 'shear': 'shear_condition', 'roughness': 'roughness_height',
             'turbulence': 'wall_function', 'emissivity': 'wall_emissivity', 'pressure': 'pressure_treatment',
             'contact': 'contact_angle_model', 'structural': 'structural_constraint'}


# ----------------------------------------------------------------- the case
def region_of(bcid) -> str:
    from foamflow.coredb.boundary_db import BoundaryDB
    return BoundaryDB.getBoundaryRegion(str(bcid))


def turbulence_on() -> bool:
    from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
    return TurbulenceModelsDB.getModel() != TurbulenceModel.LAMINAR


def omega_rows_on() -> bool:
    from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
    return TurbulenceModelsDB.getRASModel() in (TurbulenceModel.K_OMEGA, TurbulenceModel.TRANSITION_SST)


def rarefied_offered() -> bool:
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.openfoam.v13 import wall_bc_availability
    return bool(GeneralDB.isCompressible() and wall_bc_availability.maxwellSlipAvailable()[0])


def radiation_on() -> bool:
    from foamflow.coredb.models_db import ModelsDB
    return ModelsDB.isRadiationModelOn()


def structural_on() -> bool:
    from foamflow.coredb.structural_db import StructuralDB
    return StructuralDB.isStructuralAnalysis()


def euler(rname=None) -> bool:
    from foamflow.openfoam.v13 import euler_bc_policy
    return bool(euler_bc_policy.is_multiphase_euler(rname=rname))


def secondaries(rname) -> list:
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.region_db import RegionDB
    return list(RegionDB.getSecondaryMaterials(rname)) if ModelsDB.anyMultiphaseRegion() else []


def pairs(rname) -> list:
    """The material pairs of the contact-angle rows, in the dialog's order."""
    from foamflow.coredb.region_db import RegionDB
    sec = secondaries(rname)
    if not sec:
        return []
    mid = RegionDB.getMaterial(rname)
    out = [(mid, s) for s in sec]
    out += [(sec[i], sec[j]) for i in range(len(sec)) for j in range(i + 1, len(sec))]
    return out


def pair_key(mid1, mid2) -> str:
    return f'{mid1}-{mid2}'


def contact_models(rname) -> list:
    """The contact-angle models the dialog offers the region (``_setupContactAngleModelCombo``)."""
    from foamflow.coredb.general_db import GeneralDB
    phases = len(secondaries(rname)) + 1
    vof2 = phases == 2 and not euler(rname)
    out = ['none', 'constantContactAngle', 'dynamicContactAngle']
    if vof2:
        out.append('gravitationalContactAngle')
    if vof2 and GeneralDB.isCompressible():
        out.append('temperatureDependentContactAngle')
    if vof2:
        out.append('interfaceCompression')
    return out


def limit_applies(model, rname) -> bool:
    return (model not in ('none', 'interfaceCompression') and len(secondaries(rname)) + 1 == 2
            and not euler(rname))


def roughness_on(values) -> bool:
    return (not (values.get('wall_motion') == STATIONARY and values.get('atmospheric_wall'))
            and values.get('shear_condition') == 'noSlip')


# ----------------------------------------------------------------- the checks
def _num(values, name, label, **kw) -> Optional[tuple]:
    msg = number_refusal(_t(values.get(name)), label, **kw)
    return (name, 'out_of_range' if 'Out of Range' in msg else 'not_a_number', msg) if msg else None


def _t(v) -> str:
    if isinstance(v, bool):
        return 'true' if v else 'false'
    return '' if v is None else str(v)


def _first(*checks):
    for c in checks:
        got = c()
        if got:
            return got
    return None


def check_motion(values, labels=None) -> Optional[tuple]:
    """The moving wall's numbers (``_accept``'s first checks)."""
    lb = {**LABELS, **(labels or {})}
    if values.get('wall_motion') != MOVING:
        return None
    motion = values.get('moving_motion')
    if motion == TRANSLATIONAL:
        names = (('velocity_x', 'velocity_x'), ('velocity_y', 'velocity_y'), ('velocity_z', 'velocity_z'))
    elif motion == ROTATIONAL:
        names = (('speed', 'speed'), ('origin_x', 'axis_x'), ('origin_y', 'axis_y'), ('origin_z', 'axis_z'),
                 ('direction_x', 'axis_x'), ('direction_y', 'axis_y'), ('direction_z', 'axis_z'))
    else:
        return None
    return _first(*[lambda n=n, lab=lab: _num(values, n, lb[lab]) for n, lab in names])


def check_roughness(values, labels=None) -> Optional[tuple]:
    """Roughness height >= 0, constant in [0.5, 1], and no roughness on a Low-Re wall."""
    lb = {**LABELS, **(labels or {})}
    if 'roughness_height' not in values or not roughness_on(values):
        return None
    got = _first(lambda: _num(values, 'roughness_height', lb['roughness_height'], low=0),
                 lambda: _num(values, 'roughness_constant', lb['roughness_constant'], low=0.5, high=1))
    if got:
        return got
    if 'wall_function' in values and values.get('wall_function') in ('resolved', 'lowRe'):
        try:
            rough = float(_t(values.get('roughness_height')) or 0) > 0
        except ValueError as e:
            return 'roughness_height', 'not_a_number', str(e)
        if rough:
            return 'roughness_height', 'not_applicable', lb['low_re']
    return None


def shear_vector(text, labels=None) -> str:
    """The step-E vector as stored (single spaces); ValueError unless three numbers."""
    lb = {**LABELS, **(labels or {})}
    text = _t(text)
    try:
        vec = [float(c) for c in text.split()]
    except ValueError:
        vec = []
    if len(vec) != 3:
        raise ValueError(lb['three_numbers'].format(text))
    return ' '.join(text.split())


def check_shear(values, labels=None) -> Optional[tuple]:
    name = {'fixedNormalSlip': 'normal_slip_value', 'fixedShearStress': 'shear_stress_tau'}.get(
        values.get('shear_condition'))
    if name is None:
        return None
    try:
        shear_vector(values.get(name), labels)
    except ValueError as e:
        return name, 'wrong_type', str(e)
    return None


def check_contact(values, labels=None) -> Optional[tuple]:
    """``ContactAnglesWidget.validate`` of the chosen model: per row, per column."""
    lb = {**LABELS, **(labels or {})}
    cols = CONTACT_COLUMNS.get(values.get('contact_angle_model')) if 'contact_angle_model' in values else None
    if not cols:
        return None
    keys = list((values.get(cols[0][0]) or {}).keys())
    for key in keys:
        for field, col, _d in cols:
            text = _t((values.get(field) or {}).get(key))
            if field == 'temperature_theta0':
                if not text.strip():
                    return f'{field}.{key}', 'missing', f'{lb[col]} must not be empty'
                continue
            msg = number_refusal(text, lb[col])
            if msg:
                return f'{field}.{key}', 'not_a_number', msg
    return None


def check_emissivity(values, labels=None) -> Optional[tuple]:
    lb = {**LABELS, **(labels or {})}
    if 'wall_emissivity' not in values or not radiation_on():
        return None
    return _num(values, 'wall_emissivity', lb['wall_emissivity'], low=0, high=1)


def check_turbulence(values, labels=None) -> Optional[tuple]:
    lb = {**LABELS, **(labels or {})}
    if 'wall_function' not in values:
        return None
    return _first(lambda: _num(values, 'cmu', lb['cmu'], low=0.0), lambda: _num(values, 'kappa', lb['kappa'], low=0.0),
                  lambda: _num(values, 'e', lb['e'], low=0.0), lambda: check_klowre(values))


def check_klowre(values) -> Optional[tuple]:
    """SH-017 (D-S2b-3): kLowRe Ceps2 is a number; an empty text is refused (it was stored empty)."""
    if 'klowre_ceps2' not in values or not turbulence_on():
        return None
    if not _t(values.get('klowre_ceps2')).strip():
        return 'klowre_ceps2', 'empty', 'kLowRe Ceps2 must not be empty'
    return _num(values, 'klowre_ceps2', 'kLowRe Ceps2')


def check_structural(values, labels=None) -> Optional[tuple]:
    """SH-017 (D-S2b-4): a traction constraint's traction is three numbers and its pressure a number;
    a blank text keeps the dialog's meaning (written as 0 0 0 / 0)."""
    if values.get('structural_constraint') != 'traction' or not structural_on():
        return None
    traction = _t(values.get('structural_traction'))
    if traction.strip():
        try:
            shear_vector(traction, labels)
        except ValueError as e:
            return 'structural_traction', 'wrong_type', str(e)
    pressure = _t(values.get('structural_pressure'))
    if pressure.strip():
        msg = number_refusal(pressure, 'Pressure')
        if msg:
            return 'structural_pressure', 'not_a_number', msg
    return None


def prescribed_texts(values, labels=None) -> dict:
    """The prescribed normal velocity's stored texts; ValueError as the dialog's save raised it."""
    from ._params import pfloat as PFloat       # FF-0285: the one $name resolver
    lb = {**LABELS, **(labels or {})}
    out = {}
    for axis in 'xyz':
        out['amplitude/' + axis] = str(PFloat(_t(values.get('pn_amplitude_' + axis)), lb['amplitude']))
    for name, leaf in (('pn_frequency', 'frequency'), ('pn_ramp_duration', 'rampDuration')):
        msg = number_refusal(_t(values.get(name)), lb[name])
        if msg:
            raise ValueError(msg)
        out[leaf] = _t(values.get(name))
    out['fixTangentialInflow'] = 'true' if values.get('pn_fix_tangential') else 'false'
    return out


def check_prescribed(values, labels=None) -> Optional[tuple]:
    if values.get('wall_motion') != MOVING or values.get('moving_motion') != PRESCRIBED:
        return None
    try:
        prescribed_texts(values, labels)
    except ValueError as e:
        return 'pn_amplitude', 'not_a_number', str(e)
    return None


def check(values, env=None, labels=None) -> Optional[tuple]:
    """The dialog's own refusals in its order (the embedded groups' checks are their own)."""
    return _first(lambda: check_motion(values, labels), lambda: check_roughness(values, labels),
                  lambda: check_shear(values, labels), lambda: check_contact(values, labels),
                  lambda: check_emissivity(values, labels), lambda: check_turbulence(values, labels),
                  lambda: check_prescribed(values, labels), lambda: check_structural(values, labels))


# ----------------------------------------------------------------- the steps
def _set(xpath, value, name, note=None):
    return _bsteps.setNoted(xpath, _t(value), name, note)


def optional_leaf_steps(db, xpath, value, default, name, note=None, skip=('',)) -> list:
    """An optional leaf: set when present, else created only for a value other than the default."""
    if db.exists(xpath):
        return [_set(xpath, value, name, note)]
    if value != default and value not in skip:
        parent, tag = xpath.rsplit('/', 1)
        return [_bsteps.add(parent, f'<{tag} xmlns="{NS}">{value}</{tag}>', name)]
    return []


def motion_steps(db, wx, values, labels=None) -> list:
    lb = {**LABELS, **(labels or {})}
    v = wx + '/velocity'
    motion = values.get('wall_motion')
    out = [_set(v + '/wallMotion/type', motion, 'wall_motion')]
    if motion == STATIONARY:
        return out + [_set(v + '/wallMotion/stationaryWall/atmosphericWall', bool(values.get('atmospheric_wall')),
                           'atmospheric_wall')]
    kind = values.get('moving_motion')
    out.append(_set(v + '/wallMotion/movingWall/motion', kind, 'moving_motion'))
    if kind == TRANSLATIONAL:
        out += [_set(f'{v}/translationalMovingWall/velocity/{a}', values.get('velocity_' + a), 'velocity_' + a)
                for a in 'xyz']
        out += optional_leaf_steps(db, v + '/translationalMovingWall/velocityCondition',
                         values.get('velocity_condition') or 'fixedValue', 'fixedValue', 'velocity_condition',
                         lb['velocity_condition'], skip=())
    elif kind == ROTATIONAL:
        out.append(_set(v + '/rotationalMovingWall/speed', values.get('speed'), 'speed'))
        out += [_set(f'{v}/rotationalMovingWall/rotationAxisOrigin/{a}', values.get('origin_' + a), 'origin_' + a)
                for a in 'xyz']
        out += [_set(f'{v}/rotationalMovingWall/rotationAxisDirection/{a}', values.get('direction_' + a),
                     'direction_' + a) for a in 'xyz']
    elif kind == PRESCRIBED:
        pnx = v + '/prescribedNormalVelocity'
        if not db.exists(pnx):
            out.append(_bsteps.add(v, PRESCRIBED_SEED_XML, 'prescribed_normal_velocity'))
        for leaf, text in prescribed_texts(values, labels).items():
            out.append(_set(pnx + '/' + leaf, text, 'pn_' + leaf.replace('/', '_')))
    if kind == MRF and db.exists(v + '/wallMotion/movingWall/mrfZone'):
        out.append(_set(v + '/wallMotion/movingWall/mrfZone', values.get('mrf_zone') or '', 'mrf_zone'))
    return out


def shear_coeff_steps(db, wx, values, labels=None) -> list:
    """The step-E vector of a fixedNormalSlip / fixedShearStress wall (``shearCoeffs`` created on demand)."""
    leaf, name = {'fixedNormalSlip': ('normalSlipValue', 'normal_slip_value'),
                  'fixedShearStress': ('tau', 'shear_stress_tau')}.get(values.get('shear_condition'), (None, None))
    if leaf is None:
        return []
    v = wx + '/velocity'
    base = v + '/shearCoeffs'
    out = []
    if not db.exists(base):
        out.append(_bsteps.add(v, f'<shearCoeffs xmlns="{NS}"/>', 'shear_coeffs'))
    text = shear_vector(values.get(name), labels)
    if db.exists(base + '/' + leaf):
        out.append(_set(base + '/' + leaf, text, name))
    else:
        out.append(_bsteps.add(base, f'<{leaf} xmlns="{NS}">{text}</{leaf}>', name))
    return out


def shear_steps(db, wx, values, labels=None) -> list:
    return ([_set(wx + '/velocity/shearCondition', values.get('shear_condition'), 'shear_condition')]
            + shear_coeff_steps(db, wx, values, labels))


def roughness_steps(wx, values) -> list:
    if not roughness_on(values):
        return []
    r = wx + '/velocity/wallRoughness'
    return [_set(r + '/height', values.get('roughness_height'), 'roughness_height'),
            _set(r + '/constant', values.get('roughness_constant'), 'roughness_constant')]


def rarefied_given(values) -> bool:
    return any(values.get(k) is not None for k in RAREFIED_DEFAULTS)


def rarefied_steps(db, wx, values) -> list:
    vals = {k: (RAREFIED_DEFAULTS[k] if values.get(k) is None else values[k]) for k in RAREFIED_DEFAULTS}
    m, s = wx + '/velocity/maxwellSlip', wx + '/heatTransfer/smoluchowskiJump'
    out = []
    if not db.exists(m):
        out.append(_bsteps.add(wx + '/velocity', f'<maxwellSlip xmlns="{NS}">'
                                                 '<accommodationCoeff/><thermalCreep/><curvature/></maxwellSlip>',
                               'maxwell_slip'))
    out += [_set(m + '/accommodationCoeff', vals['slip_accommodation_coeff'], 'slip_accommodation_coeff'),
            _set(m + '/thermalCreep', bool(vals['slip_thermal_creep']), 'slip_thermal_creep'),
            _set(m + '/curvature', bool(vals['slip_curvature']), 'slip_curvature')]
    if not db.exists(s):
        out.append(_bsteps.add(wx + '/heatTransfer', f'<smoluchowskiJump xmlns="{NS}">'
                                                     '<accommodationCoeff/><gamma/></smoluchowskiJump>',
                               'smoluchowski_jump'))
    out += [_set(s + '/accommodationCoeff', vals['jump_accommodation_coeff'], 'jump_accommodation_coeff'),
            _set(s + '/gamma', vals['jump_gamma'], 'jump_gamma')]
    return out


def contact_steps(db, wx, values, rname) -> list:
    model = values.get('contact_angle_model')
    out = [_set(wx + '/wallAdhesions/model', model, 'contact_angle_model')]
    if 'contact_angle_limit' in values and limit_applies(model, rname):
        out.append(_set(wx + '/wallAdhesions/limit', values.get('contact_angle_limit'), 'contact_angle_limit'))
    for mid1, mid2 in pairs(rname):
        key = pair_key(mid1, mid2)
        ca = f'{wx}/wallAdhesions/wallAdhesion[mid="{mid1}"][mid="{mid2}"]'
        for field, _col, default in CONTACT_COLUMNS.get(model, ()):
            got = (values.get(field) or {})
            if key not in got:
                continue
            text = _t(got[key])
            if default is None:
                out.append(_set(ca + '/' + CONTACT_LEAVES[field], text, f'{field}.{key}'))
            else:
                text = text.strip() if field == 'temperature_theta0' else text
                out += optional_leaf_steps(db, ca + '/' + CONTACT_LEAVES[field], text, default, f'{field}.{key}', skip=())
    return out


def wall_function_steps(db, wx, value) -> list:
    """The wall function; the remnant is auto + ``forceZeroGradientTurbulence``, the leaf
    created before the XSD's later wall leaves (pressureTreatment, velocitySeed): those
    stored are taken out and put back after it, the document ending as the dialog's
    ``_saveWallFunction`` left it."""
    remnant = value == REMNANT
    out = [_set(wx + '/turbulence/wallFunction', 'auto' if remnant else value, 'wall_function')]
    leaf = wx + '/forceZeroGradientTurbulence'
    if db.exists(leaf):
        return out + [_set(leaf, remnant, 'wall_function')]
    if not remnant:
        return out
    later = [(tag, db.getValue(f'{wx}/{tag}') or '') for tag in AFTER_REMNANT_LEAF if db.exists(f'{wx}/{tag}')]
    out += [_bsteps.remove(f'{wx}/{tag}') for tag, _text in later]
    out.append(_bsteps.add(wx, f'<forceZeroGradientTurbulence xmlns="{NS}">true</forceZeroGradientTurbulence>',
                           'wall_function'))
    return out + [_bsteps.add(wx, f'<{tag} xmlns="{NS}">{_esc(text)}</{tag}>', 'wall_function')
                  for tag, text in later]


def _esc(text) -> str:
    return str(text).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def turbulence_steps(db, wx, values, labels=None) -> list:
    lb = {**LABELS, **(labels or {})}
    t = wx + '/turbulence'
    out = wall_function_steps(db, wx, values.get('wall_function'))
    out += optional_leaf_steps(db, t + '/thermalWallFunction', values.get('thermal_wall_function') or 'auto', 'auto',
                     'thermal_wall_function', lb['thermal_wall_function'], skip=())
    for name, leaf, value, default in (
            ('omega_blended', 'omegaBlended', 'true' if values.get('omega_blended') else 'false', 'false'),
            ('omega_beta1', 'omegaBeta1', _t(values.get('omega_beta1')), '0.075'),
            ('klowre_ceps2', 'kLowReCeps2', _t(values.get('klowre_ceps2')), '1.9')):
        out += optional_leaf_steps(db, t + '/' + leaf, value, default, name)
    out += [_set(t + '/Cmu', values.get('cmu'), 'cmu'), _set(t + '/kappa', values.get('kappa'), 'kappa'),
            _set(t + '/E', values.get('e'), 'e')]
    st = values.get('slip_turbulence') or 'calculated'
    on_slip = st == 'wallFunction'
    out += optional_leaf_steps(db, wx + '/velocity/slipTurbulence', 'calculated' if on_slip else st, 'calculated',
                     'slip_turbulence', lb['slip_turbulence'], skip=())
    out += optional_leaf_steps(db, wx + '/applyTurbulenceWallFunctionOnSlip', 'true' if on_slip else 'false', 'false',
                     'slip_turbulence')
    return out


def structural_steps(db, bx, values) -> list:
    sx = bx + '/structural'
    out = []
    if not db.exists(sx):
        out.append(_bsteps.add(bx, f'<structural xmlns="{NS}"><constraint>clamped</constraint>'
                                   '<traction>0 0 0</traction><pressure>0</pressure></structural>', 'structural'))
    constraint = values.get('structural_constraint')
    out.append(_set(sx + '/constraint', constraint, 'structural_constraint'))
    if constraint == 'traction':
        out += [_set(sx + '/traction', _t(values.get('structural_traction')).strip() or '0 0 0',
                     'structural_traction'),
                _set(sx + '/pressure', _t(values.get('structural_pressure')).strip() or '0', 'structural_pressure')]
    return out


def pressure_steps(db, bx, values) -> list:
    treatment = values.get('pressure_treatment') or 'fluxConsistent'
    wx = bx + PRESSURE_TREATMENT
    if not db.exists(wx):
        # created carrying its value: addElementFromString validates, and an empty
        # element fails the enumeration facet
        return [_bsteps.add(bx + '/wall', f'<pressureTreatment xmlns="{NS}">{treatment}</pressureTreatment>',
                            'pressure_treatment')]
    return [_set(wx, treatment, 'pressure_treatment')]


def head_steps(db, bx, values, labels=None) -> list:
    """Parts written before the embedded groups: motion, shear, roughness, rarefied gas."""
    wx = bx + '/wall'
    out = []
    if 'wall_motion' in values:
        out += motion_steps(db, wx, values, labels)
    if 'shear_condition' in values:
        out += shear_steps(db, wx, values, labels)
    if 'roughness_height' in values:
        out += roughness_steps(wx, values)
    if rarefied_given(values) and rarefied_offered():
        out += rarefied_steps(db, wx, values)
    return out


def tail_steps(db, bx, bcid, values, labels=None) -> list:
    """Parts written after the embedded groups: contact angles, emissivity, turbulence, structural."""
    wx = bx + '/wall'
    out = []
    rname = region_of(bcid)
    if values.get('contact_angle_model') is not None and pairs(rname):
        out += contact_steps(db, wx, values, rname)
    if 'wall_emissivity' in values and radiation_on():
        out.append(_set(wx + '/radiation/wallEmissivity', values.get('wall_emissivity'), 'wall_emissivity'))
    if 'wall_function' in values and turbulence_on():
        out += turbulence_steps(db, wx, values, labels)
    if values.get('structural_constraint') is not None and structural_on():
        out += structural_steps(db, bx, values)
    return out


def last_steps(db, bx, values) -> list:
    """The part written after the velocity seed: the wall pressure treatment."""
    if values.get('pressure_treatment') is not None and not structural_on():
        return pressure_steps(db, bx, values)
    return []


def dialog_steps(db, bcid, values, labels=None, middle=(), seed=(), after=()) -> list:
    """The dialog's whole save in its order: ``middle`` (the embedded groups' steps: heat transfer,
    thermal extras, adsorption), ``seed`` (the velocity seed) and ``after`` (the particle
    interaction) put between this table's parts."""
    from foamflow.coredb.boundary_db import BoundaryDB
    bx = BoundaryDB.getXPath(str(bcid))
    out = head_steps(db, bx, values, labels) + list(middle)
    out += tail_steps(db, bx, bcid, values, labels)
    out += list(seed)
    out += last_steps(db, bx, values)
    return out + list(after)


# ----------------------------------------------------------------- the table
def _read(db, ctx) -> dict:
    x = ctx['xpath']
    w = x + '/wall'
    v = w + '/velocity'

    def get(path, default=None):
        return db.getValue(path) if db.exists(path) else default

    def flag(path):
        return db.exists(path) and db.getBool(path)
    out = {'wall_motion': get(v + '/wallMotion/type'),
           'atmospheric_wall': flag(v + '/wallMotion/stationaryWall/atmosphericWall'),
           'moving_motion': get(v + '/wallMotion/movingWall/motion'),
           'mrf_zone': get(v + '/wallMotion/movingWall/mrfZone', '') or '',
           'velocity_condition': get(v + '/translationalMovingWall/velocityCondition', 'fixedValue') or 'fixedValue',
           'shear_condition': get(v + '/shearCondition'),
           'normal_slip_value': get(v + '/shearCoeffs/normalSlipValue', '0 0 0') or '0 0 0',
           'shear_stress_tau': get(v + '/shearCoeffs/tau', '0 0 0') or '0 0 0',
           'roughness_height': get(v + '/wallRoughness/height'),
           'roughness_constant': get(v + '/wallRoughness/constant')}
    for a in 'xyz':
        out['velocity_' + a] = get(f'{v}/translationalMovingWall/velocity/{a}')
        out['origin_' + a] = get(f'{v}/rotationalMovingWall/rotationAxisOrigin/{a}')
        out['direction_' + a] = get(f'{v}/rotationalMovingWall/rotationAxisDirection/{a}')
    out['speed'] = get(v + '/rotationalMovingWall/speed')
    pnx = v + '/prescribedNormalVelocity'
    stored = db.exists(pnx)
    for a in 'xyz':
        out['pn_amplitude_' + a] = get(f'{pnx}/amplitude/{a}') if stored else PRESCRIBED_SEED['amplitude/' + a]
    out['pn_frequency'] = get(pnx + '/frequency') if stored else PRESCRIBED_SEED['frequency']
    out['pn_ramp_duration'] = get(pnx + '/rampDuration') if stored else PRESCRIBED_SEED['rampDuration']
    out['pn_fix_tangential'] = flag(pnx + '/fixTangentialInflow')
    # turbulence
    t = w + '/turbulence'
    out['wall_function'] = REMNANT if flag(w + '/forceZeroGradientTurbulence') else get(t + '/wallFunction', 'auto')
    out['thermal_wall_function'] = get(t + '/thermalWallFunction', 'auto') or 'auto'
    out['omega_blended'] = (get(t + '/omegaBlended', 'false') or 'false') == 'true'
    out['omega_beta1'] = get(t + '/omegaBeta1', '0.075') or '0.075'
    out['klowre_ceps2'] = get(t + '/kLowReCeps2', '1.9') or '1.9'
    out['cmu'], out['kappa'], out['e'] = get(t + '/Cmu', '0.09'), get(t + '/kappa', '0.41'), get(t + '/E', '9.8')
    st = get(v + '/slipTurbulence', 'calculated') or 'calculated'
    out['slip_turbulence'] = 'wallFunction' if flag(w + '/applyTurbulenceWallFunctionOnSlip') else st
    # rarefied gas: an absent block reads None
    m, s = v + '/maxwellSlip', w + '/heatTransfer/smoluchowskiJump'
    mx, sx = db.exists(m), db.exists(s)
    out.update({'slip_accommodation_coeff': get(m + '/accommodationCoeff') if mx else None,
                'slip_thermal_creep': flag(m + '/thermalCreep') if mx else None,
                'slip_curvature': flag(m + '/curvature') if mx else None,
                'jump_accommodation_coeff': get(s + '/accommodationCoeff') if sx else None,
                'jump_gamma': get(s + '/gamma') if sx else None})
    out['wall_emissivity'] = get(w + '/radiation/wallEmissivity')
    treatment = get(w + '/pressureTreatment')
    if not treatment and flag(w + '/fixedFluxExtrapolatedPressure'):
        treatment = 'extrapolated'
    out['pressure_treatment'] = treatment or None
    # contact angles
    rname = region_of(ctx['bcid'])
    out['contact_angle_model'] = get(w + '/wallAdhesions/model') if pairs(rname) else None
    out['contact_angle_limit'] = get(w + '/wallAdhesions/limit')
    for field in CONTACT_LEAVES:
        out[field] = {}
    for mid1, mid2 in pairs(rname):
        ca = f'{w}/wallAdhesions/wallAdhesion[mid="{mid1}"][mid="{mid2}"]'
        for field, leaf in CONTACT_LEAVES.items():
            out[field][pair_key(mid1, mid2)] = get(ca + '/' + leaf, CONTACT_DEFAULTS.get(field))
    sxp = x + '/structural'
    out['structural_constraint'] = get(sxp + '/constraint')
    out['structural_traction'] = get(sxp + '/traction')
    out['structural_pressure'] = get(sxp + '/pressure')
    return out


def _write(db, ctx, values, labels, env) -> list:
    return dialog_steps(db, ctx['bcid'], values, labels)


def _check(values, env=None):
    return check(values, env)


def _choices(db, ctx) -> dict:
    from foamflow.openfoam.v13.wall_bc_availability import cellZoneNames, maxwellSlipAvailable
    rname = region_of(ctx['bcid'])
    shears = [s for s in SHEARS if s != 'maxwellSlip' or maxwellSlipAvailable()[0]]
    thermal = [t for t in THERMAL_WALL_FUNCTIONS if t != 'boiling' or euler(rname)]
    keys = [pair_key(*p) for p in pairs(rname)]
    out = {'shear_condition': shears, 'thermal_wall_function': thermal, 'contact_angle_model': contact_models(rname)}
    for field in CONTACT_LEAVES:
        out[field] = keys
    zones = cellZoneNames(rname)
    if zones:
        out['mrf_zone'] = list(zones) + ['']
    return out


def _is(name, *wanted):
    def when(values, env=None):
        return values.get(name) in wanted
    return when


def _moving(*motions):
    def when(values, env=None):
        return values.get('wall_motion') == MOVING and values.get('moving_motion') in motions
    return when


def _model(fn):
    def when(values, env=None):
        return fn()
    return when


def _contact(values, env=None):
    return env is None or bool(pairs(region_of(env['ctx']['bcid'])))


def _limit(values, env=None):
    return env is None or (_contact(values, env) and limit_applies(values.get('contact_angle_model'),
                                                                     region_of(env['ctx']['bcid'])))


def _contact_columns(field):
    models = tuple(m for m, cols in CONTACT_COLUMNS.items() if any(c[0] == field for c in cols))

    def when(values, env=None):
        return _contact(values, env) and values.get('contact_angle_model') in models
    return when, 'the contact-angle model is ' + ' or '.join(models)


def _roughness(values, env=None):
    return roughness_on(values)


def _turb_slip(values, env=None):
    return turbulence_on() and values.get('shear_condition') == 'slip'


def _fields() -> tuple:
    T = 'the wall is moving with '
    num, text, ch, b = 'number', 'text', 'choice', 'bool'
    out = [Field('wall_motion', '/wall/velocity/wallMotion/type', ch, 'Wall Motion', (STATIONARY, MOVING), leaf=False),
           Field('atmospheric_wall', '', b, 'Atmospheric Wall', when=_is('wall_motion', STATIONARY),
                 when_text='the wall is stationary', leaf=False),
           Field('moving_motion', '', ch, 'Motion', MOTIONS, when=_is('wall_motion', MOVING),
                 when_text='the wall is moving', leaf=False)]
    for a in 'xyz':
        out.append(Field('velocity_' + a, '', num, f'{a.upper()}-Velocity', when=_moving(TRANSLATIONAL),
                         when_text=T + TRANSLATIONAL, leaf=False))
    out.append(Field('velocity_condition', '', ch, 'Velocity Condition', VELOCITY_CONDITIONS,
                     when=_moving(TRANSLATIONAL), when_text=T + TRANSLATIONAL, leaf=False))
    out.append(Field('speed', '', num, 'Speed', when=_moving(ROTATIONAL), when_text=T + ROTATIONAL, leaf=False,
                     description='rpm'))
    for kind in ('origin', 'direction'):
        for a in 'xyz':
            out.append(Field(f'{kind}_{a}', '', num, f'Rotation-Axis {kind} {a.upper()}', when=_moving(ROTATIONAL),
                             when_text=T + ROTATIONAL, leaf=False))
    for a in 'xyz':
        out.append(Field('pn_amplitude_' + a, '', num, f'Amplitude {a} (m/s)', when=_moving(PRESCRIBED),
                         when_text=T + PRESCRIBED, leaf=False))
    out += [Field('pn_frequency', '', num, 'Frequency (Hz)', when=_moving(PRESCRIBED), when_text=T + PRESCRIBED,
                  leaf=False),
            Field('pn_ramp_duration', '', num, 'Ramp Duration (s)', when=_moving(PRESCRIBED), when_text=T + PRESCRIBED,
                  leaf=False),
            Field('pn_fix_tangential', '', b, 'Fix tangential inflow velocity', when=_moving(PRESCRIBED),
                  when_text=T + PRESCRIBED, leaf=False),
            Field('mrf_zone', '', text, 'MRF Cell Zone', when=_moving(MRF), when_text=T + MRF, leaf=False,
                  description='written only when the wall holds the leaf'),
            Field('shear_condition', '', ch, 'Shear Condition', SHEARS, leaf=False),
            Field('normal_slip_value', '', text, 'Normal velocity vector (x y z) [m/s]',
                  when=_is('shear_condition', 'fixedNormalSlip'), when_text='the shear is fixedNormalSlip',
                  leaf=False),
            Field('shear_stress_tau', '', text, 'Kinematic shear stress tau (x y z) [m2/s2]',
                  when=_is('shear_condition', 'fixedShearStress'), when_text='the shear is fixedShearStress',
                  leaf=False),
            Field('roughness_height', '', num, 'Wall Roughness Height', when=_roughness,
                  when_text='a no-slip wall that is not an atmospheric stationary wall', leaf=False),
            Field('roughness_constant', '', num, 'Wall Roughness Constant', when=_roughness,
                  when_text='a no-slip wall that is not an atmospheric stationary wall', leaf=False)]
    turb = _model(turbulence_on)
    tt = 'the turbulence model is not laminar'
    out += [Field('wall_function', '', ch, 'Wall Function Option', WALL_FUNCTIONS, when=turb, when_text=tt,
                  leaf=False),
            Field('thermal_wall_function', '', ch, 'Thermal Wall Function', THERMAL_WALL_FUNCTIONS, when=turb,
                  when_text=tt, leaf=False),
            Field('omega_blended', '', b, 'Blended omega wall function', when=_model(omega_rows_on),
                  when_text='the model is k-omega SST or transition SST', leaf=False),
            Field('omega_beta1', '', num, 'omega beta1', when=_model(omega_rows_on),
                  when_text='the model is k-omega SST or transition SST', leaf=False),
            Field('klowre_ceps2', '', num, 'kLowRe Ceps2', when=turb, when_text=tt, leaf=False),
            Field('cmu', '', num, 'Cμ', when=turb, when_text=tt, leaf=False),
            Field('kappa', '', num, 'kappa (Von Karman)', when=turb, when_text=tt, leaf=False),
            Field('e', '', num, 'E (Wall roughness parameter)', when=turb, when_text=tt, leaf=False),
            Field('slip_turbulence', '', ch, 'Slip-Wall Turbulence', SLIP_TURBULENCE, when=_turb_slip,
                  when_text='the turbulence model is not laminar and the shear is slip', leaf=False)]
    rar = _model(rarefied_offered)
    rt = 'a compressible gas whose solver has maxwellSlipU (shockFluid)'
    out += [Field('slip_accommodation_coeff', '', num, 'Accommodation Coefficient', when=rar, when_text=rt,
                  leaf=False, description='null: no maxwellSlip block stored'),
            Field('slip_thermal_creep', '', b, 'Include thermal creep', when=rar, when_text=rt, leaf=False),
            Field('slip_curvature', '', b, 'Include surface curvature', when=rar, when_text=rt, leaf=False),
            Field('jump_accommodation_coeff', '', num, 'Jump Accommodation Coefficient', when=rar, when_text=rt,
                  leaf=False, description='null: no smoluchowskiJump block stored'),
            Field('jump_gamma', '', num, 'gamma (Cp/Cv)', when=rar, when_text=rt, leaf=False),
            Field('wall_emissivity', '', num, 'Wall Emissivity', when=_model(radiation_on),
                  when_text='the radiation model is on', leaf=False),
            Field('pressure_treatment', '', ch, 'Wall Pressure Treatment', PRESSURE_TREATMENTS,
                  when=_model(lambda: not structural_on()), when_text='the case is not a structural analysis',
                  leaf=False, description='null: not stored (fixedFluxPressure)'),
            Field('contact_angle_model', '', ch, 'Contact Angle Model', CONTACT_MODELS, when=_contact,
                  when_text='a multiphase region with secondary materials', leaf=False),
            Field('contact_angle_limit', '', ch, 'Contact Angle Limit', CONTACT_LIMITS, when=_limit,
                  when_text='a two-phase VoF region and a contact-angle model', leaf=False)]
    for field in CONTACT_LEAVES:
        when, wt = _contact_columns(field)
        out.append(Field(field, '', 'map', CONTACT_LEAVES[field], when=when, when_text=wt, leaf=False,
                         description='{"mid1-mid2": value} per material pair'))
    st = _model(structural_on)
    out += [Field('structural_constraint', '', ch, 'Constraint', STRUCTURAL, when=st,
                  when_text='the solid analysis is structural', leaf=False),
            Field('structural_traction', '', text, 'Traction (x y z)', when=st,
                  when_text='the solid analysis is structural', leaf=False),
            Field('structural_pressure', '', text, 'Pressure', when=st, when_text='the solid analysis is structural',
                  leaf=False)]
    return tuple(out)


TABLES = [Table(key='wall', types=('wall',), what='the wall', fields=_fields(), check=_check, read=_read,
                choices=_choices, write=_write)]


__all__ = ['LABELS', 'check', 'check_motion', 'check_roughness', 'check_shear', 'check_contact',
           'check_emissivity', 'check_turbulence', 'check_prescribed', 'shear_vector', 'prescribed_texts',
           'motion_steps', 'shear_steps', 'shear_coeff_steps', 'optional_leaf_steps', 'roughness_steps', 'rarefied_steps', 'contact_steps', 'turbulence_steps',
           'wall_function_steps', 'structural_steps', 'pressure_steps', 'head_steps', 'tail_steps', 'last_steps',
           'dialog_steps', 'pairs', 'pair_key', 'TABLES']


# ------------------------------------------------------- FF-0422 (module tail)
# The rarefied-gas leaves carry their captions as the store's note, so a
# refusal names the field ("Accommodation Coefficient must be a float.") and
# not its address. Installed at the tail so no cited line moves (FF-H712).
RAREFIED_CAPTIONS = {'slip_accommodation_coeff': 'Accommodation Coefficient',
                     'slip_thermal_creep': 'Include thermal creep',
                     'slip_curvature': 'Include surface curvature',
                     'jump_accommodation_coeff': 'Jump Accommodation Coefficient',
                     'jump_gamma': 'gamma (Cp/Cv)'}
_rarefied_steps_naming_addresses = rarefied_steps


def _rarefied_steps_named(db, wx, values) -> list:
    out = _rarefied_steps_naming_addresses(db, wx, values)
    for s in out:
        if s.get('op') == 'set' and s.get('note') is None and s.get('label') in RAREFIED_CAPTIONS:
            s['note'] = RAREFIED_CAPTIONS[s['label']]
    return out


_rarefied_steps_named.__wrapped__ = _rarefied_steps_naming_addresses
rarefied_steps = _rarefied_steps_named

# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The v13 value rule (commands/boundary/v13_values.py) for the rarefied-gas wall, the prescribed
# normal velocity and the contact angles: an entry v13 reads with no default starts blank and a Save
# leaving it blank is refused with the v13 line and what to enter; v13's own defaults stay offered
# (thermalCreep / curvature true, the jump gamma 1.4, the sine start 0); a value v13 stops on is
# refused, a value it runs with whose physics breaks is accepted with a warning.
from . import v13_values as _v13      # noqa: E402

_MAXWELL = 'applications/modules/shockFluid/derivedFvPatchFields/U/maxwellSlipUFvPatchVectorField.C'
_SMOL = 'applications/modules/shockFluid/derivedFvPatchFields/T/smoluchowskiJumpTFvPatchScalarField.C'
_SINE = 'src/OpenFOAM/primitives/functions/Function1/Sine/Sine.C'
_CA = 'src/twoPhaseModels/interfaceProperties/contactAngleModels'
_ALPHA_CA = 'src/multiphaseModels/multiphaseProperties/alphaContactAngle/alphaContactAngleFvPatchScalarField.C'
# (model, field) -> (the v13 entry, where v13 reads it with no default)
CONTACT_REQUIRED = {
    ('constantContactAngle', 'contact_angle'): ('theta0', f'{_CA}/constant/constantContactAngle.C:45; {_ALPHA_CA}:118'),
    ('dynamicContactAngle', 'contact_angle'): ('theta0', f'{_CA}/dynamic/dynamicContactAngle.C:45; {_ALPHA_CA}:118'),
    ('dynamicContactAngle', 'velocity_scale'): ('uTheta', f'{_CA}/dynamic/dynamicContactAngle.C:46; {_ALPHA_CA}:120'),
    ('dynamicContactAngle', 'advancing_angle'): ('thetaAdv', f'{_CA}/dynamic/dynamicContactAngle.C:47; {_ALPHA_CA}:121'),
    ('dynamicContactAngle', 'receding_angle'): ('thetaRec', f'{_CA}/dynamic/dynamicContactAngle.C:48; {_ALPHA_CA}:122'),
    ('gravitationalContactAngle', 'contact_angle'): ('theta0', f'{_CA}/gravitational/gravitationalContactAngle.C:46'),
    ('gravitationalContactAngle', 'gravitational_theta'): ('gTheta',
                                                           f'{_CA}/gravitational/gravitationalContactAngle.C:47'),
    ('gravitationalContactAngle', 'advancing_angle'): ('thetaAdv',
                                                       f'{_CA}/gravitational/gravitationalContactAngle.C:48'),
    ('gravitationalContactAngle', 'receding_angle'): ('thetaRec',
                                                      f'{_CA}/gravitational/gravitationalContactAngle.C:49'),
    ('temperatureDependentContactAngle', 'temperature_theta0'): (
        'theta0 (a Function1 of T)', f'{_CA}/temperatureDependent/temperatureDependentContactAngle.C:55'),
}
# old -> new: the accommodation coefficients 0.85 -> blank (maxwellSlipU C:47, smoluchowskiJumpT C:47)
RAREFIED_DEFAULTS.update({'slip_accommodation_coeff': '', 'jump_accommodation_coeff': ''})
# old -> new: amplitude (0 0 0), frequency 1 -> blank (Sine.C:39,41); rampDuration 0 stays: it is
# FoamFlow's "no ramp" (the writer then leaves the scale wrapper out), not a value v13 reads
PRESCRIBED_SEED.update({'amplitude/x': '', 'amplitude/y': '', 'amplitude/z': '', 'frequency': ''})
PRESCRIBED_SEED_XML = (f'<prescribedNormalVelocity xmlns="{NS}">'
                       '<amplitude><x></x><y></y><z></z></amplitude>'
                       '<frequency></frequency><rampDuration>0</rampDuration>'
                       '<fixTangentialInflow>false</fixTangentialInflow>'
                       '</prescribedNormalVelocity>')
# old -> new: gTheta 0.1 and the temperature-dependent theta0 'constant 90' -> blank
CONTACT_DEFAULTS.update({'gravitational_theta': '', 'temperature_theta0': ''})
# gTheta / the theta0 Function1 stay optional leaves (an older project may lack them), created by a
# Save whatever its value: their default is a text no value equals (was 0.1 / constant 90)
NO_DEFAULT = '<no v13 default>'
CONTACT_COLUMNS.update({m: tuple((f, c, (NO_DEFAULT if d is not None else None)) for f, c, d in cols)
                        for m, cols in CONTACT_COLUMNS.items()})


def check_rarefied_v13(values, labels=None) -> Optional[tuple]:
    """Blank accommodation coefficients (no v13 default) and |coefficient| below small or above 2
    (v13 stops: maxwellSlipU C:52-57, smoluchowskiJumpT C:51-56) are refused, when the rarefied
    blocks are written (any of their values given)."""
    if not rarefied_given(values):
        return None
    lb = {**RAREFIED_CAPTIONS, **(labels or {})}
    for field, ref, stop in (('slip_accommodation_coeff', f'{_MAXWELL}:47', f'{_MAXWELL}:52-57'),
                             ('jump_accommodation_coeff', f'{_SMOL}:47', f'{_SMOL}:51-56')):
        text = values.get(field)
        if _v13.blank(text):
            return field, 'missing', _v13.required_text(lb[field], 'accommodationCoeff', ref,
                                                        'a number with 0 < |value| <= 2')
        v = _v13.number_of(text)
        if v is None and not str(text).strip().startswith('$'):       # a $parameter: the old check
            from .numbers import not_a_number_text
            return field, 'not_a_number', not_a_number_text(lb[field], text)
        if v is not None and (abs(v) < 1e-15 or abs(v) > 2):
            return field, 'out_of_range', _v13.stop_text(lb[field], 'OpenFOAM 13 stops on an accommodation '
                                                         'coefficient whose magnitude is below small or above 2',
                                                         stop, 'a number with 0 < |value| <= 2')
    return None


def check_prescribed_v13(values, labels=None) -> Optional[tuple]:
    if values.get('wall_motion') != MOVING or values.get('moving_motion') != PRESCRIBED:
        return None
    lb = {**LABELS, **(labels or {})}
    for field, entry, ref in (('pn_amplitude_x', 'amplitude', f'{_SINE}:39'),
                              ('pn_amplitude_y', 'amplitude', f'{_SINE}:39'),
                              ('pn_amplitude_z', 'amplitude', f'{_SINE}:39'),
                              ('pn_frequency', 'frequency', f'{_SINE}:41')):
        if _v13.blank(values.get(field)):
            label = lb['amplitude'] if field.startswith('pn_amplitude') else lb['pn_frequency']
            return ('pn_amplitude' if field.startswith('pn_amplitude') else field), 'missing', \
                _v13.required_text(label, entry, ref, 'three numbers' if entry == 'amplitude' else 'a number')
    return None


def check_contact_v13(values, labels=None) -> Optional[tuple]:
    lb = {**LABELS, **(labels or {})}
    model = values.get('contact_angle_model') if 'contact_angle_model' in values else None
    cols = CONTACT_COLUMNS.get(model)
    if not cols:
        return None
    keys = list((values.get(cols[0][0]) or {}).keys())
    for key in keys:
        for field, col, _d in cols:
            if _v13.blank((values.get(field) or {}).get(key)) and (model, field) in CONTACT_REQUIRED:
                entry, ref = CONTACT_REQUIRED[(model, field)]
                return f'{field}.{key}', 'missing', _v13.required_text(
                    lb[col], entry, ref, 'a Function1 of T, e.g. constant 90' if field == 'temperature_theta0'
                    else 'a number')
    return None


def wall_v13_warnings(values: dict, env=None) -> list:
    out = []
    if rarefied_given(values):
        for field, ref in (('slip_accommodation_coeff', f'{_MAXWELL}:52'), ('jump_accommodation_coeff', f'{_SMOL}:51')):
            v = _v13.number_of(values.get(field))
            if v is not None and v < 0:
                out.append((field, _v13.warning_text(RAREFIED_CAPTIONS[field], 'v13 checks only the magnitude, so a '
                                                     'negative coefficient reverses the slip / jump', ref)))
    model = values.get('contact_angle_model')
    for field in ('contact_angle', 'advancing_angle', 'receding_angle'):
        for key, text in (values.get(field) or {}).items() if model in CONTACT_COLUMNS else ():
            v = _v13.number_of(text)
            if v is not None and not 0 <= v <= 180:
                ref = CONTACT_REQUIRED.get((model, field), ('', _ALPHA_CA))[1]
                out.append((f'{field}.{key}', _v13.warning_text(
                    f'{LABELS.get(dict((f, c) for f, c, _d in CONTACT_COLUMNS[model]).get(field, field), field)} '
                    f'({key})', 'an angle outside 0..180 degrees is not checked and bends the interface normal '
                                'past the wall', ref)))
    return out


# The window runs check_contact and check_prescribed itself before the operation: the v13 parts go
# first inside them, so the window and the API refuse with the same text, in the dialog's order.
_check_contact_before_v13 = check_contact
_check_prescribed_before_v13 = check_prescribed
_check_before_v13 = check


def check_contact(values, labels=None) -> Optional[tuple]:      # noqa: F811
    return check_contact_v13(values, labels) or _check_contact_before_v13(values, labels)


def check_prescribed(values, labels=None) -> Optional[tuple]:      # noqa: F811
    return check_prescribed_v13(values, labels) or _check_prescribed_before_v13(values, labels)


def check(values, env=None, labels=None) -> Optional[tuple]:      # noqa: F811
    return _first(lambda: _check_before_v13(values, env, labels), lambda: check_rarefied_v13(values, labels))


check_contact.__wrapped__ = _check_contact_before_v13
check_prescribed.__wrapped__ = _check_prescribed_before_v13
check.__wrapped__ = _check_before_v13
_v13.WARNERS['wall'] = wall_v13_warnings

__all__ = __all__ + ['NO_DEFAULT', 'CONTACT_REQUIRED', 'check_rarefied_v13', 'check_prescribed_v13', 'check_contact_v13',
                     'wall_v13_warnings']


# ------------------------------------------------- T8-S6 RX1-003 (module tail)
# A blank accommodation coefficient and the shown defaults (thermal creep, curvature, gamma 1.4)
# are what fields.get returns for a wall with no rarefied block, so a whole-wall API set merged them
# back and the rarefied check saw the group as given on every wall. Only a value that differs from
# what an absent block shows counts as given.
_rarefied_given_before_t8_s6 = rarefied_given


def _rarefied_value_given(field, value) -> bool:
    if value is None:
        return False
    if field in ('slip_accommodation_coeff', 'jump_accommodation_coeff'):
        return not _v13.blank(value)
    default = RAREFIED_DEFAULTS.get(field)
    if isinstance(default, bool):
        return bool(value) != default if isinstance(value, bool) else str(value).strip().lower() != str(default).lower()
    return str(value).strip() != str(default)


def rarefied_given(values) -> bool:      # noqa: F811
    return any(_rarefied_value_given(k, values.get(k)) for k in RAREFIED_DEFAULTS)


rarefied_given.__wrapped__ = _rarefied_given_before_t8_s6


# ---- FF-0769: the structural constraint asks the wall's region -----------------------------------------------
# In a multi-region case a solid region may run solidDisplacement (regionSolvers.C:118,155); its walls carry the
# structural constraint and its D writer reads it (d_displacement.py, plain wall default clamped at :41). The group
# is offered on a wall whose region is structural; in a single-region case the case analysis decides (unchanged).
# 'free' is the zero-traction tractionDisplacement the writer already writes (tractionDisplacementFvPatchVectorField.C
# :56-66, tutorials/solidDisplacement/plateHole/0/D). The wall pressure treatment is not offered on a structural
# region's wall (no p there). Appended so no register-cited line moves.
import re as _re

STRUCTURAL = ('clamped', 'traction', 'free')
_REGION_IN_XPATH = _re.compile(r'region\[name="([^"]*)"\]')
_structural_on_case = structural_on


def structural_on(rname=None) -> bool:  # noqa: F811 - FF-0769: the region form
    """The wall's region runs solidDisplacement: rname None or a single-region case = the case analysis."""
    from foamflow.coredb.region_db import RegionDB
    if rname is None or not RegionDB.isMultiRegion():
        return _structural_on_case()
    from foamflow.coredb.structural_db import StructuralDB
    return bool(StructuralDB.isStructuralRegion(rname))


structural_on.__wrapped__ = _structural_on_case


def _any_structural() -> bool:
    if _structural_on_case():
        return True
    from foamflow.coredb.structural_db import StructuralDB
    try:
        return bool(StructuralDB.structuralRegions())
    except Exception:  # noqa: BLE001 - no store: nothing is structural
        return False


_BCID_IN_XPATH = _re.compile(r'@bcid="(\d+)"')


def _region_of_xpath(bx):
    m = _REGION_IN_XPATH.search(bx or '')
    if m:
        return m.group(1)
    m = _BCID_IN_XPATH.search(bx or '')
    try:
        return region_of(m.group(1)) if m else None
    except Exception:  # noqa: BLE001 - an unknown boundary: the case answer
        return None


_check_structural_before_ff0769 = check_structural


def check_structural(values, labels=None) -> Optional[tuple]:  # noqa: F811 - FF-0769: any structural region
    if values.get('structural_constraint') != 'traction' or not _any_structural():
        return None
    return _check_structural_before_ff0769(values, labels) if _structural_on_case() else _traction_texts(values,
                                                                                                         labels)


def _traction_texts(values, labels=None) -> Optional[tuple]:
    traction = _t(values.get('structural_traction'))
    if traction.strip():
        try:
            shear_vector(traction, labels)
        except ValueError as e:
            return 'structural_traction', 'wrong_type', str(e)
    pressure = _t(values.get('structural_pressure'))
    if pressure.strip():
        msg = number_refusal(pressure, 'Pressure')
        if msg:
            return 'structural_pressure', 'not_a_number', msg
    return None


check_structural.__wrapped__ = _check_structural_before_ff0769


def tail_steps(db, bx, bcid, values, labels=None) -> list:  # noqa: F811 - FF-0769: the wall's region decides
    wx = bx + '/wall'
    out = []
    rname = region_of(bcid)
    if values.get('contact_angle_model') is not None and pairs(rname):
        out += contact_steps(db, wx, values, rname)
    if 'wall_emissivity' in values and radiation_on():
        out.append(_set(wx + '/radiation/wallEmissivity', values.get('wall_emissivity'), 'wall_emissivity'))
    if 'wall_function' in values and turbulence_on():
        out += turbulence_steps(db, wx, values, labels)
    if values.get('structural_constraint') is not None and structural_on(rname):
        out += structural_steps(db, bx, values)
    return out


def last_steps(db, bx, values) -> list:  # noqa: F811 - FF-0769: the wall's region decides
    if values.get('pressure_treatment') is not None and not structural_on(_region_of_xpath(bx)):
        return pressure_steps(db, bx, values)
    return []


def _wall_region(env):
    try:
        return region_of(env['ctx']['bcid'])
    except (KeyError, TypeError):
        return None


def _structural_when(values, env=None):
    if env is None:
        return _any_structural()
    return structural_on(_wall_region(env))


def _pressure_treatment_when(values, env=None):
    if env is None:
        return not _structural_on_case()
    return not structural_on(_wall_region(env))


def _ff0769_fields(fields) -> tuple:
    import dataclasses
    out = []
    for f in fields:
        if f.name == 'structural_constraint':
            f = dataclasses.replace(f, choices=STRUCTURAL, when=_structural_when,
                                    when_text="the wall's region runs solidDisplacement (structural)")
        elif f.name in ('structural_traction', 'structural_pressure'):
            f = dataclasses.replace(f, when=_structural_when,
                                    when_text="the wall's region runs solidDisplacement (structural)")
        elif f.name == 'pressure_treatment':
            f = dataclasses.replace(f, when=_pressure_treatment_when,
                                    when_text="the wall's region is not a structural analysis")
        out.append(f)
    return tuple(out)


TABLES[0] = __import__('dataclasses').replace(TABLES[0], fields=_ff0769_fields(TABLES[0].fields))


# ---- FF-0769 (amendment 6, restored): hydrostaticDisplacement ---------------------------------------------------
# hydrostaticDisplacement (applications/modules/solidDisplacement/derivedFvPatchFields/hydrostaticDisplacement) is a
# tractionDisplacement whose pressure is the liquid head: it reads rhoLiquid, liquidSurfacePressure and
# liquidSurfacePoint with lookup and no default (hydrostaticDisplacementFvPatchVectorField.C:41-46) and looks up g
# (:89-90), which the case gravity supplies (StructuralDB.hydrostaticGravity; A1 writes constant/<region>/g and the
# buoyancyForce fvModel that registers it). A constraint of a plain wall (boundary.wall.set structural_*, leaf
# structural/constraint) or of a coupled boundary (boundary.structural.set, leaf structural/coupledConstraint).
# Appended so no register-cited line moves.
STRUCTURAL = ('clamped', 'traction', 'free', 'hydrostatic')
HYDROSTATIC_LEAVES = (('rho_liquid', 'rhoLiquid', 'rhoLiquid [kg/m3]'),
                      ('liquid_surface_pressure', 'liquidSurfacePressure', 'liquidSurfacePressure [Pa]'),
                      ('liquid_surface_point', 'liquidSurfacePoint', 'liquidSurfacePoint [m]'))
HYDROSTATIC_CITE = ('hydrostaticDisplacement reads rhoLiquid, liquidSurfacePressure and liquidSurfacePoint with '
                    'lookup and no default (hydrostaticDisplacementFvPatchVectorField.C:41-46).')
# the schema order of the structural element's leaves (foamflow.cfg.xsd, the BC structural line)
STRUCTURAL_LEAVES = ('constraint', 'traction', 'pressure', 'coupledConstraint', 'rhoLiquid', 'liquidSurfacePressure',
                     'liquidSurfacePoint')


def gravity_text(bname, rname=None) -> str:
    """The generation refusal's text (case_generator.structuralHydrostaticError), for one boundary."""
    where = f'"{bname}" of region "{rname}"' if rname else f'"{bname}"'
    return (f'The hydrostatic displacement constraint on {where} reads the gravity vector g '
            f'(hydrostaticDisplacementFvPatchVectorField.C:89-90), and gravity is off or not set (0 0 0) in Operating '
            f'Conditions. Set the gravity vector, or choose another constraint.')


def gravity_on(db=None) -> bool:
    """The case gravity is on and not (0 0 0) (StructuralDB.hydrostaticGravity)."""
    from foamflow.coredb.structural_db import StructuralDB
    return StructuralDB.hydrostaticGravity(db) is not None


def point_text(value) -> str:
    """'x y z' of a liquid surface point given as three numbers (a list or a text); ValueError otherwise."""
    parts = [str(v).strip() for v in value] if isinstance(value, (list, tuple)) else str(value or '').split()
    if len(parts) != 3:
        raise ValueError('three numbers (x y z)')
    for p in parts:
        float(p)
    return ' '.join(parts)


def hydrostatic_errors(values: dict, prefix: str = '', db=None, bname=None, rname=None) -> list:
    """FieldErrors of a hydrostatic constraint's values {rho_liquid, liquid_surface_pressure, liquid_surface_point}:
    each is required (no default in v13), then the case gravity must give g."""
    from ..errors import FieldError
    errors = []
    for key, _leaf, label in HYDROSTATIC_LEAVES:
        value = values.get(key)
        field = prefix + key
        if value is None or (not isinstance(value, (list, tuple)) and not str(value).strip()):
            errors.append(FieldError(field, 'missing', f'{field}: {HYDROSTATIC_CITE}', reason='required'))
            continue
        try:
            if key == 'liquid_surface_point':
                point_text(value)
            else:
                float(str(value).strip())
        except (TypeError, ValueError):
            errors.append(FieldError(field, 'not_a_number', f'{label} must be '
                                     + ('three numbers (x y z).' if key == 'liquid_surface_point' else 'a number.')))
    if not errors and not gravity_on(db):
        text = gravity_text(bname or 'this boundary', rname)
        errors.append(FieldError(prefix + 'constraint', 'cross_field', text, reason='gravity_off'))
    return errors


def hydrostatic_stored(db, sx) -> dict:
    """{rho_liquid, liquid_surface_pressure, liquid_surface_point} stored under the structural element (None when
    missing)."""
    out = {}
    for key, leaf, _label in HYDROSTATIC_LEAVES:
        out[key] = db.getValue(f'{sx}/{leaf}') if db.exists(f'{sx}/{leaf}') else None
    return out


def structural_xml(db, sx, leaves: dict) -> str:
    """The whole structural element: the stored leaves kept, ``leaves`` {leaf: text} replacing them, schema order.
    ``constraint`` is always present (the BC template seeds it; absent reads clamped on a plain wall)."""
    stored = {k: db.getValue(f'{sx}/{k}') for k in STRUCTURAL_LEAVES if db.exists(f'{sx}/{k}')}
    stored.setdefault('constraint', 'clamped')
    stored.setdefault('traction', '0 0 0')
    stored.setdefault('pressure', '0')
    stored.update({k: v for k, v in leaves.items() if v is not None})
    body = ''.join(f'<{k}>{stored[k]}</{k}>' for k in STRUCTURAL_LEAVES if str(stored.get(k, '')).strip())
    return f'<structural xmlns="{NS}">{body}</structural>'


def hydrostatic_leaves(values: dict) -> dict:
    """{leaf: text} of the three hydrostatic values (validated before)."""
    return {'rhoLiquid': str(values['rho_liquid']).strip(),
            'liquidSurfacePressure': str(values['liquid_surface_pressure']).strip(),
            'liquidSurfacePoint': point_text(values['liquid_surface_point'])}


def _hydro_values(values) -> dict:
    return {key: values.get('structural_' + key) for key, _l, _t in HYDROSTATIC_LEAVES}


_check_structural_before_hydrostatic = check_structural


# the boundary a whole-wall check runs for (boundary.wall.set sets it, commands/boundary/__init__.py), so the
# gravity refusal names the boundary as the generation refusal does
WALL_CTX = __import__('contextvars').ContextVar('ff0769_wall_ctx', default=None)


def check_structural(values, labels=None, env=None) -> Optional[tuple]:  # noqa: F811 - FF-0769: hydrostatic
    if values.get('structural_constraint') == 'hydrostatic' and _any_structural():
        ctx = (env or {}).get('ctx') or WALL_CTX.get() or {}
        bname = ctx.get('name')
        rname = region_of(ctx['bcid']) if ctx.get('bcid') is not None else None
        errors = hydrostatic_errors(_hydro_values(values), 'structural_', bname=bname, rname=rname)
        if errors:
            return errors[0]['field'], errors[0]['code'], errors[0]['message']
        return None
    return _check_structural_before_hydrostatic(values, labels)


check_structural.__wrapped__ = _check_structural_before_hydrostatic
_table_check_before_hydrostatic = TABLES[0].check


def _check_hydrostatic(values, env=None):
    if values.get('structural_constraint') == 'hydrostatic':
        got = _table_check_before_hydrostatic(dict(values, structural_constraint='free'), env)
        return got if got is not None else check_structural(values, env=env)
    return _table_check_before_hydrostatic(values, env)


_structural_steps_before_hydrostatic = structural_steps


def structural_steps(db, bx, values) -> list:  # noqa: F811 - FF-0769: the hydrostatic leaves
    if values.get('structural_constraint') != 'hydrostatic':
        return _structural_steps_before_hydrostatic(db, bx, values)
    sx = bx + '/structural'
    xml = structural_xml(db, sx, dict(hydrostatic_leaves(_hydro_values(values)), constraint='hydrostatic'))
    return [_bsteps.replace(sx, xml, 'structural_constraint') if db.exists(sx) else _bsteps.add(bx, xml, 'structural')]


structural_steps.__wrapped__ = _structural_steps_before_hydrostatic
_read_before_hydrostatic = _read


def _read_hydrostatic(db, ctx):
    out = _read_before_hydrostatic(db, ctx)
    for key, value in hydrostatic_stored(db, ctx['xpath'] + '/structural').items():
        out['structural_' + key] = value
    return out


_read = _read_hydrostatic  # noqa: F811 - boundary.wall.get reads wall._read
_read.__wrapped__ = _read_before_hydrostatic


def _hydrostatic_when(values, env=None):
    return _structural_when(values, env) and values.get('structural_constraint') == 'hydrostatic'


def _ff0769_hydrostatic_table(table):
    import dataclasses
    fields = []
    for f in table.fields:
        if f.name == 'structural_constraint':
            f = dataclasses.replace(f, choices=STRUCTURAL)
        fields.append(f)
        if f.name == 'structural_pressure':
            for key, _leaf, label in HYDROSTATIC_LEAVES:
                fields.append(Field('structural_' + key, '', 'text', label, when=_hydrostatic_when,
                                    when_text='the constraint is hydrostatic (hydrostaticDisplacement)', leaf=False,
                                    description=('x y z' if key == 'liquid_surface_point' else 'a number')
                                    + '; required, no default (hydrostaticDisplacementFvPatchVectorField.C:41-46)'))
    return dataclasses.replace(table, fields=tuple(fields), read=_read_hydrostatic, check=_check_hydrostatic)


TABLES[0] = _ff0769_hydrostatic_table(TABLES[0])
__all__ = __all__ + ['HYDROSTATIC_LEAVES', 'HYDROSTATIC_CITE', 'STRUCTURAL_LEAVES', 'gravity_text', 'gravity_on',
                     'point_text', 'hydrostatic_errors', 'hydrostatic_stored', 'structural_xml', 'hydrostatic_leaves']
