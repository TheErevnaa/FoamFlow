# -*- coding: utf-8 -*-
"""Radiation and solar load (work package S1-3): the save of the Radiation
dialog (foamflow/view/setup/models/radiation_dialog.py) as one command.

Solar load and the radiation settings are the owner's own features; their
rules are taken as they are.

``models.radiation.get``   -- the values the dialog opens with, as a plain dict.
``models.radiation.save``  -- every setting of the dialog in one transaction.
                              A key left out keeps its stored value; the
                              three per-boundary tables merge by bcid.
``models.radiation.preview`` -- the radiationProperties text the case writer
                              renders for a model and region (written in a
                              store snapshot that is thrown away).

The checks run in the order the dialog ran them, so the first refusal is the
same one the dialog showed:

1. every number parses and is finite and in its bounds
   (``validation_failed``, ``details.reason == 'invalid_number'``, the message
   is the parse error the dialog showed after its own sentence);
2. an Expert (raw dictionary) choice has a dictionary
   (``precondition_failed``, reason ``expert_raw_empty``, ``part``);
3. radiation needs the energy model (reason ``energy_off``);
4. radiation is refused with a multiphase model (reason ``multiphase``);
5. what the writers could not carry out (reason ``unwritable``,
   ``problems``: ``binary_needs_cloud``, ``solar_needs_energy`` or
   ``solar_setup`` with the writer's message);
6. the store's own refusal of a value (``validation_failed`` with the store's
   text; the exception is kept in ``cause``).
"""
from __future__ import annotations

import logging
from typing import Optional

from ..errors import FieldError, NotFound, PreconditionFailed, ValidationFailed
from ..operations import Operation, Param

logger = logging.getLogger(__name__)

MODELS = ('off', 'p1', 'fvdom', 'viewfactor', 'opaqueSolid')
ABSORPTION_MODELS = ('none', 'constant', 'greyMean', 'greyMeanCombustion', 'wideBand',
                     'wideBandCombustion', 'binary', 'cloud', 'expertRaw')
SCATTER_MODELS = ('none', 'constant', 'cloud', 'expertRaw')
SOOT_MODELS = ('none', 'mixtureFraction')
SUN_MODES = ('constantVector', 'dateTimeLocation')
SHADOWING_METHODS = ('off', 'fastProjected')
TARGET_MODES = ('auto', 'viewFactor', 'P1')
HEAT_ROUTES = ('wallHeatSource', 'viewFactor')
DICT_MODES = ('auto', 'manual')

# (key, JSON type, choices, description)
KEYS = (
    ('model', 'string', MODELS, 'radiation model'),
    ('absorption_model', 'string', ABSORPTION_MODELS, 'absorption / emission model'),
    ('absorptivity', 'string', (), 'constant absorptivity [1/m], a number >= 0 as text'),
    ('emissivity', 'string', (), 'constant emissivity [1/m], a number >= 0 as text'),
    ('constant_e', 'string', (), 'constant E coefficient, text'),
    ('grey_mean_lookup_table', 'string', (), 'greyMean look-up table file name'),
    ('grey_mean_raw_coeffs', 'string', (), 'greyMean raw species coefficients'),
    ('grey_mean_ehrr_coeff', 'string', (), 'greyMeanCombustion EhrrCoeff'),
    ('wide_band_raw_coeffs', 'string', (), 'wideBand raw band coefficients'),
    ('absorption_expert_raw', 'string', (), 'absorption / emission raw dictionary'),
    ('scatter_model', 'string', SCATTER_MODELS, 'scatter model'),
    ('scatter_sigma', 'string', (), 'scatter sigma, a number >= 0 as text ("" is 0.0)'),
    ('scatter_c', 'string', (), 'scatter anisotropy C in [-1, 1] as text ("" is 0.0)'),
    ('scatter_expert_raw', 'string', (), 'scatter raw dictionary'),
    ('soot_model', 'string', SOOT_MODELS, 'soot model'),
    ('soot_nu_soot', 'string', (), 'mixtureFraction nuSoot >= 0, text'),
    ('soot_w_soot', 'string', (), 'mixtureFraction Wsoot > 0 [kg/kmol], text'),
    ('n_phi', 'string', (), 'fvDOM nPhi, an integer as text (>= 1 on a 2D or 3D mesh; checked only for fvDOM)'),
    ('n_theta', 'string', (), 'fvDOM nTheta, an integer as text (>= 1 on a 3D mesh; checked only for fvDOM)'),
    ('max_iter', 'string', (), 'fvDOM maxIter, an integer as text'),
    ('tolerance', 'string', (), 'fvDOM tolerance >= 0, text'),
    ('solver_freq', 'string', (), 'radiation solver frequency, an integer >= 1 as text ("" is 1)'),
    ('solar_enabled', 'boolean', (), 'solar load on'),
    ('solar_sun_mode', 'string', SUN_MODES, 'how the sun direction is given'),
    ('solar_latitude', 'string', (), 'latitude [deg], text'),
    ('solar_longitude', 'string', (), 'longitude [deg], text'),
    ('solar_timezone', 'string', (), 'time zone [h], text'),
    ('solar_date', 'string', (), 'date YYYY-MM-DD'),
    ('solar_time', 'string', (), 'clock time hh:mm:ss'),
    ('solar_sun_vector', 'string', (), 'sun vector "(x y z)"'),
    ('solar_north_vector', 'string', (), 'north vector "(x y z)"'),
    ('solar_up_vector', 'string', (), 'up vector "(x y z)"'),
    ('solar_dni', 'string', (), 'direct normal irradiance [W/m2], text'),
    ('solar_dhi', 'string', (), 'diffuse horizontal irradiance [W/m2], text'),
    ('solar_albedo', 'string', (), 'ground albedo, text'),
    ('solar_self_shadowing', 'boolean', (), 'self shadowing'),
    ('solar_shadowing_method', 'string', SHADOWING_METHODS, 'shadowing method'),
    ('solar_target_mode', 'string', TARGET_MODES, 'how the lit walls are chosen'),
    ('solar_target_patches', 'string', (), 'target walls, space separated'),
    ('solar_occluder_patches', 'string', (), 'occluder walls, space separated'),
    ('solar_fluid_side_patches', 'string', (), 'plain walls lit from the fluid side, space separated '
                                               '(coupled walls are dropped)'),
    ('solar_heat_route', 'string', HEAT_ROUTES, 'where the solar heat goes'),
    ('solar_follow_sun', 'boolean', (), 'update the sun position over a transient run'),
    ('solar_sun_update_interval', 'string', (), 'sun update interval [s] >= 1, text'),
    ('solar_absorptivity', 'object', (), '{bcid: solar absorptivity in [0, 1] as text}, per wall'),
    ('solar_transmissivity', 'object', (), '{bcid: solar transmissivity in [0, 1] as text}, per wall; '
                                           'absorptivity + transmissivity <= 1'),
    ('wall_emissivity', 'object', (), '{bcid: wall emissivity as text}, walls and coupled walls only'),
    ('view_factor_enabled_patches', 'string', (), 'view factor participating patches'),
    ('view_factor_smoothing', 'boolean', (), 'view factor smoothing'),
    ('view_factor_constant_emissivity', 'boolean', (), 'view factor constant emissivity'),
    ('view_factor_dict_mode', 'string', DICT_MODES, 'agglomeration dictionary mode'),
    ('view_factor_run_face_agglomerate', 'boolean', (), 'run faceAgglomerate'),
    ('view_factor_run_view_factors_gen', 'boolean', (), 'run viewFactorsGen'),
    ('view_factor_reuse_existing', 'boolean', (), 'reuse existing view factors'),
)
KEY_NAMES = tuple(k for k, *_ in KEYS)
TABLES = ('solar_absorptivity', 'solar_transmissivity', 'wall_emissivity')


def _rad():
    from foamflow.coredb.models_db import ModelsDB
    return ModelsDB.RADIATION_MODELS_XPATH


def _get(db, xpath, default=''):
    try:
        return db.getValue(xpath) or default
    except LookupError:
        return default


def writes_emissivity(db, bcid, ptype) -> bool:
    """True where the G/qr/IDefault writers read /wall/radiation/wallEmissivity (RV-RAD-2):
    a wall, a coupled wall, and an interface in regionInterface mode."""
    from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
    if ptype in ('wall', 'thermoCoupledWall'):
        return True
    if ptype != BoundaryType.INTERFACE.value:
        return False
    try:
        return db.getValue(BoundaryDB.getXPath(bcid) + '/interface/mode') == 'regionInterface'
    except LookupError:
        return False


def emissivity_rows(db) -> list:
    """[(bcid, name, ptype, writes emissivity)] in the order the dialog's table lists them."""
    from foamflow.coredb.boundary_db import BoundaryType
    hidden = (BoundaryType.EMPTY.value, BoundaryType.SYMMETRY.value, BoundaryType.WEDGE.value,
              BoundaryType.INTERFACE.value)
    rows = []
    for rname in db.getRegions():
        for bcid, name, ptype in db.getBoundaryConditions(rname):
            emissive = writes_emissivity(db, bcid, ptype)
            if ptype in hidden and not emissive:
                continue
            rows.append((str(bcid), name, ptype, emissive))
    return rows


def solar_rows(db) -> list:
    """[(bcid, wall name, region)] of the solar table, in its order."""
    from foamflow.services.solar_load_service import SolarLoadService
    try:
        walls = SolarLoadService.solar_walls(db)
    except LookupError:
        walls = {}
    return [(str(bcid), name, rname) for name in sorted(walls) for rname, bcid, _ in walls[name]]


def plain_solar_walls(text) -> str:
    """SOLAR-D7: the fluid-side choice keeps plain walls only; a coupled wall name is
    dropped without a message, unknown names stay."""
    from foamflow.services.solar_load_service import SolarLoadService
    try:
        coupled = SolarLoadService.coupled_only_walls()
    except LookupError:
        coupled = set()
    return ' '.join(n for n in str(text or '').split() if n not in coupled)


def state(db) -> dict:
    """The values the dialog shows when it opens, as text (numbers) and booleans."""
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.coredb.models_db import ModelsDB, RadiationModel
    RAD = _rad()
    model = ModelsDB.getRadiationModel()
    fvdom = ModelsDB.getFvDOMParams()
    absorption = ModelsDB.getAbsorptionParams()
    solar = ModelsDB.getSolarLoadParams()
    vf = ModelsDB.getViewFactorParams()

    def choice(value, choices, default):
        return value if value in choices else default

    out = {
        'model': model.value if isinstance(model, RadiationModel) else 'off',
        'absorption_model': choice(absorption.get('model', 'constant'), ABSORPTION_MODELS, 'none'),
        'absorptivity': str(absorption.get('absorptivity', 0.5)),
        'emissivity': str(absorption.get('emissivity', 0.5)),
        'constant_e': _get(db, f'{RAD}/absorptionEmission/constant/E', '0'),
        'grey_mean_lookup_table': _get(db, f'{RAD}/absorptionEmission/greyMean/lookUpTableFileName'),
        'grey_mean_raw_coeffs': _get(db, f'{RAD}/absorptionEmission/greyMean/rawCoeffs'),
        'grey_mean_ehrr_coeff': _get(db, f'{RAD}/absorptionEmission/greyMean/EhrrCoeff', '0.5'),
        'wide_band_raw_coeffs': _get(db, f'{RAD}/absorptionEmission/wideBand/rawCoeffs'),
        'absorption_expert_raw': _get(db, f'{RAD}/absorptionEmission/expertRaw'),
        'scatter_model': choice(_get(db, f'{RAD}/scatter/model', 'none'), SCATTER_MODELS, 'none'),
        'scatter_sigma': _get(db, f'{RAD}/scatter/constant/sigma', '0.0'),
        'scatter_c': _get(db, f'{RAD}/scatter/constant/C', '0.0'),
        'scatter_expert_raw': _get(db, f'{RAD}/scatter/expertRaw'),
        'soot_model': choice(_get(db, f'{RAD}/soot/model', 'none'), SOOT_MODELS, 'none'),
        'soot_nu_soot': _get(db, f'{RAD}/soot/mixtureFraction/nuSoot', '0.055'),
        'soot_w_soot': _get(db, f'{RAD}/soot/mixtureFraction/Wsoot', '12'),
        'n_phi': str(fvdom.get('nPhi', 2)),
        'n_theta': str(fvdom.get('nTheta', 2)),
        'max_iter': str(fvdom.get('maxIter', 50)),
        'tolerance': str(fvdom.get('tolerance', 0)),
        'solver_freq': _get(db, f'{RAD}/solverFreq', '1'),
        'solar_enabled': bool(ModelsDB.getSolarLoadEnabled()),
        'solar_sun_mode': choice(solar.get('sunMode', 'constantVector'), SUN_MODES, 'constantVector'),
        'solar_latitude': str(solar.get('latitude', 0.0)),
        'solar_longitude': str(solar.get('longitude', 0.0)),
        'solar_timezone': str(solar.get('timezone', 0.0)),
        'solar_date': solar.get('date', '2026-06-01'),
        'solar_time': solar.get('time', '12:00:00'),
        'solar_sun_vector': solar.get('sunVector', '(0 0 -1)'),
        'solar_north_vector': solar.get('northVector', '(0 1 0)'),
        'solar_up_vector': solar.get('upVector', '(0 0 1)'),
        'solar_dni': str(solar.get('DNI', 800.0)),
        'solar_dhi': str(solar.get('DHI', 100.0)),
        'solar_albedo': str(solar.get('albedo', 0.2)),
        'solar_self_shadowing': bool(solar.get('selfShadowing', False)),
        'solar_shadowing_method': choice(solar.get('shadowingMethod', 'fastProjected'), SHADOWING_METHODS,
                                         'off'),
        'solar_target_mode': choice(_get(db, f'{RAD}/solarLoad/targetMode', 'auto'), TARGET_MODES, 'auto'),
        'solar_target_patches': _get(db, f'{RAD}/solarLoad/targetPatches'),
        'solar_occluder_patches': _get(db, f'{RAD}/solarLoad/occluderPatches'),
        'solar_fluid_side_patches': solar.get('fluidSidePatches', ''),
        'solar_follow_sun': bool(solar.get('followSun', False)),
        'solar_sun_update_interval': f"{float(solar.get('sunUpdateInterval', 900.0)):g}",
        'view_factor_enabled_patches': vf.get('enabledPatches', ''),
        'view_factor_smoothing': bool(vf.get('smoothing', False)),
        'view_factor_constant_emissivity': bool(vf.get('constantEmissivity', True)),
        'view_factor_dict_mode': choice(vf.get('dictMode', 'auto'), DICT_MODES, 'auto'),
        'view_factor_run_face_agglomerate': bool(vf.get('runFaceAgglomerate', False)),
        'view_factor_run_view_factors_gen': bool(vf.get('runViewFactorsGen', False)),
        'view_factor_reuse_existing': bool(vf.get('reuseExisting', False)),
    }
    # The heat route: viewFactor is offered with the viewFactor model only.
    route = solar.get('heatRoute', 'wallHeatSource')
    out['solar_heat_route'] = route if route == 'wallHeatSource' or out['model'] == 'viewfactor' \
        else 'wallHeatSource'
    # Follow the sun only with a date/time sun and the wall heat source route.
    if not (out['solar_sun_mode'] == 'dateTimeLocation' and out['solar_heat_route'] == 'wallHeatSource'):
        out['solar_follow_sun'] = False
    absorptivity, transmissivity = {}, {}
    for bcid, _name, _region in solar_rows(db):
        base = BoundaryDB.getXPath(bcid) + '/wall/radiation/'
        absorptivity[bcid] = _get(db, base + 'solarAbsorptivity', '0.7') \
            if db.exists(base + 'solarAbsorptivity') else '0.7'
        transmissivity[bcid] = _get(db, base + 'solarTransmissivity', '0') \
            if db.exists(base + 'solarTransmissivity') else '0'
    out['solar_absorptivity'] = absorptivity
    out['solar_transmissivity'] = transmissivity
    emissivity = {}
    for bcid, _name, _ptype, emissive in emissivity_rows(db):
        if emissive:
            emissivity[bcid] = str(_get(db, BoundaryDB.getXPath(bcid) + '/wall/radiation/wallEmissivity', '1'))
    out['wall_emissivity'] = emissivity
    return out


# ---------------------------------------------------------------------------- rules

def finite(value, name='', low=None, high=None, lowInclusive=True):
    """``value`` (a float), refusing NaN, +/-inf and a bound it breaks with ValueError."""
    if value != value or value in (float('inf'), float('-inf')):
        raise ValueError(f'{name}: {value!r} is not a finite number')
    if low is not None and (value < low or (value == low and not lowInclusive)):
        raise ValueError(f'{name}: {value!r} must be {">=" if lowInclusive else ">"} {low}')
    if high is not None and value > high:
        raise ValueError(f'{name}: {value!r} must be <= {high}')
    return value


def at_least_one(value):
    """Bound a value the schema declares xs:positiveInteger (FF-0118)."""
    if value < 1:
        raise ValueError(f'{value} is below the minimum of 1')
    return value


def in_range(text, name, low=None, high=None, lowInclusive=True):
    """``text`` unchanged, or the store's OUT_OF_RANGE refusal if it is a number
    outside the bounds (FF-H1039); text that does not parse is left for the store."""
    from foamflow.coredb import coredb, libdb
    try:
        value = float(text)
    except (TypeError, ValueError):
        return text
    try:
        finite(value, name, low, high, lowInclusive)
    except ValueError as ex:
        raise coredb.ValueException(libdb.DBError.OUT_OF_RANGE, None, f'{name} = {text}') from ex
    return text


def solar_params(v: dict) -> dict:
    """The solar dict the writers' checks take (texts as entered)."""
    return {
        'sunMode': v['solar_sun_mode'], 'latitude': v['solar_latitude'],
        'longitude': v['solar_longitude'], 'timezone': v['solar_timezone'],
        'date': v['solar_date'], 'time': v['solar_time'], 'sunVector': v['solar_sun_vector'],
        'northVector': v['solar_north_vector'], 'upVector': v['solar_up_vector'],
        'DNI': v['solar_dni'], 'DHI': v['solar_dhi'], 'albedo': v['solar_albedo'],
        'selfShadowing': v['solar_self_shadowing'], 'shadowingMethod': v['solar_shadowing_method'],
        'targetMode': v['solar_target_mode'], 'targetPatches': v['solar_target_patches'],
        'occluderPatches': v['solar_occluder_patches'],
        'fluidSidePatches': plain_solar_walls(v['solar_fluid_side_patches']),
        'heatRoute': v['solar_heat_route'] or 'wallHeatSource',
        'followSun': v['solar_follow_sun'], 'sunUpdateInterval': v['solar_sun_update_interval'],
    }


def glazing_names(v: dict, names: dict) -> set:
    """Walls marked as glazing (transmissivity above 0); unparsable cells skipped."""
    out = set()
    for bcid, text in v['solar_transmissivity'].items():
        try:
            if float(text or 0.0) > 0.0:
                out.add(names.get(bcid, bcid))
        except ValueError:
            pass
    return out


def solar_problems(v: dict, model: str, names: dict, energy_on: bool) -> list:
    """FA-A75: an enabled solar load checked with the rules the writers apply.
    [{'code': 'solar_needs_energy'} | {'code': 'solar_setup', 'message': text}]."""
    if not v['solar_enabled']:
        return []
    from foamflow.services.solar_load_service import SolarLoadService
    problems = [] if energy_on else [{'code': 'solar_needs_energy'}]
    return problems + [{'code': 'solar_setup', 'message': m} for m in SolarLoadService.solar_setup_errors(
        solar_params(v), model, glazing=glazing_names(v, names))]


def parse_numbers(v: dict, names: dict) -> dict:
    """The numbers of the save, parsed in the dialog's order; ValueError/TypeError
    on the first one that is refused."""
    from foamflow.services.radiation_validation_service import fvdom_ray_divisions
    out = {}
    out['n_phi'], out['n_theta'] = fvdom_ray_divisions(v['n_phi'], v['n_theta'])  # FA-A78-17
    out['max_iter'] = int(v['max_iter'])
    out['tolerance'] = finite(float(v['tolerance']), 'fvDOM tolerance', low=0.0)
    out['absorptivity'] = finite(float(v['absorptivity']), 'Absorptivity', low=0.0)
    out['emissivity'] = finite(float(v['emissivity']), 'Emissivity', low=0.0)
    out['latitude'] = finite(float(v['solar_latitude']))
    out['longitude'] = finite(float(v['solar_longitude']))
    out['timezone'] = finite(float(v['solar_timezone']))
    out['dni'] = finite(float(v['solar_dni']))
    out['dhi'] = finite(float(v['solar_dhi']))
    out['albedo'] = finite(float(v['solar_albedo']))
    out['sun_interval'] = finite(float(v['solar_sun_update_interval']), 'Sun update interval', low=1.0)
    absorbed = {}
    for bcid, text in v['solar_absorptivity'].items():
        absorbed[bcid] = finite(float(text), f'Solar absorptivity of {names.get(bcid, bcid)}', low=0.0, high=1.0)
    out['solar_absorptivity'] = absorbed
    tau_out = {}
    for bcid, text in v['solar_transmissivity'].items():
        name = names.get(bcid, bcid)
        tau = finite(float(text or 0.0), f'Solar transmissivity of {name}', low=0.0, high=1.0)
        a = absorbed.get(bcid, _stored_absorptivity(bcid))
        if a + tau > 1.0:
            raise ValueError(f'Solar absorptivity + transmissivity of {name} is '
                             f'{a + tau:g}; it must be at most 1.')
        tau_out[bcid] = tau
    out['solar_transmissivity'] = tau_out
    out['solver_freq'] = at_least_one(int(v['solver_freq'] or 1))
    finite(float(v['scatter_sigma'] or 0.0), 'Scatter sigma', low=0.0)
    finite(float(v['scatter_c'] or 0.0), 'Scatter C', low=-1.0, high=1.0)
    return out


def _stored_absorptivity(bcid) -> float:
    from foamflow.coredb import coredb
    from foamflow.coredb.boundary_db import BoundaryDB
    try:
        return float(_get(coredb.CoreDB(), BoundaryDB.getXPath(bcid) + '/wall/radiation/solarAbsorptivity', '0.7'))
    except ValueError:
        return 0.7


def binary_needs_cloud(v: dict, db) -> bool:
    """P1-05: Binary absorption/emission whose cloud sub-model has no active DPM cloud."""
    if v['model'] == 'opaqueSolid' or v['absorption_model'] != 'binary':
        return False
    from foamflow.openfoam.constant.radiation_properties import RadiationProperties
    binary = _rad() + '/absorptionEmission/binary'
    subModels = (_get(db, binary + '/model1', 'constant'), _get(db, binary + '/model2', 'cloud'))
    return 'cloud' in subModels and not RadiationProperties._activeCloudNames()


def refusal(v: dict, db, names: dict) -> Optional[PreconditionFailed]:
    """Steps 2 to 5 of the save checks, on the plain dict ``v`` (None when it may be saved)."""
    from foamflow.coredb.models_db import ModelsDB
    for key, raw, part in (('absorption_model', 'absorption_expert_raw', 'absorption'),
                           ('scatter_model', 'scatter_expert_raw', 'scatter')):
        if v[key] == 'expertRaw' and not str(v[raw]).strip():
            return _empty_raw(f'{part} is set to Expert (raw dictionary) but the raw dictionary is empty',
                              part, raw)   # a required value: validation_failed / empty (API_CONVENTIONS.md 4.2)
    energy_on = ModelsDB.isEnergyModelOn()
    model = v['model']
    if model != 'off' and not energy_on:
        return PreconditionFailed('radiation needs the energy model', reason='energy_off')
    if model != 'off':
        try:
            multiphase = ModelsDB.anyMultiphaseRegion()
        except (LookupError, ValueError):
            multiphase = False
        if multiphase:
            return PreconditionFailed('radiation is not available with a multiphase model', reason='multiphase')
    problems = []
    if model != 'off' and binary_needs_cloud(v, db):
        problems.append({'code': 'binary_needs_cloud'})
    problems += solar_problems(v, model, names, energy_on)
    if problems:
        return PreconditionFailed('the case writers could not carry out these settings', reason='unwritable',
                                  problems=problems)
    return None


def merged(db, values: dict) -> dict:
    """The stored values (``state``) with ``values`` laid over them; tables merge by bcid."""
    v = state(db)
    for key, value in values.items():
        if key in TABLES:
            table = dict(v[key])
            table.update({str(k): val for k, val in value.items()})
            v[key] = table
        else:
            v[key] = value
    return v


def _check_tables(values: dict, db) -> None:
    errors = []
    solar = {bcid for bcid, _n, _r in solar_rows(db)}
    emissive = {bcid for bcid, _n, _p, e in emissivity_rows(db) if e}
    for key, allowed in (('solar_absorptivity', solar), ('solar_transmissivity', solar),
                         ('wall_emissivity', emissive)):
        for bcid, text in (values.get(key) or {}).items():
            if str(bcid) not in allowed:
                errors.append(FieldError(f'{key}.{bcid}', 'not_applicable',
                                         f'boundary {bcid} has no {key.replace("_", " ")}'))
            elif not isinstance(text, str):
                errors.append(FieldError(f'{key}.{bcid}', 'wrong_type', f'{key}.{bcid}: expected text'))
    if errors:
        raise ValidationFailed(errors=errors)


def save(**values) -> dict:
    from foamflow.coredb import coredb
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.coredb.models_db import ModelsDB, RadiationModel
    db = coredb.CoreDB()
    _check_tables(values, db)
    v = merged(db, values)
    names = {bcid: name for bcid, name, _r in solar_rows(db)}
    try:
        n = parse_numbers(v, names)
    except (ValueError, TypeError) as ex:
        raise _not_a_number(ex) from ex
    refused = refusal(v, db, names)
    if refused is not None:
        raise refused
    model = RadiationModel(v['model'])

    ModelsDB.setRadiationModel(model, db=db)
    if model != RadiationModel.OFF:
        ModelsDB.setAbsorptionParams(model=v['absorption_model'], absorptivity=n['absorptivity'],
                                     emissivity=n['emissivity'], db=db)
    if model == RadiationModel.FVDOM:
        ModelsDB.setFvDOMParams(nPhi=n['n_phi'], nTheta=n['n_theta'], maxIter=n['max_iter'],
                                tolerance=_storedIfSame(db, 'tolerance', n['tolerance']), db=db)  # FF-0312
    # Solar Load
    ModelsDB.setSolarLoadEnabled(v['solar_enabled'], db=db)
    _setSolarLoadParams({  # FF-0312: an absent optional leaf at its shown value stays absent
        'sunMode': v['solar_sun_mode'], 'latitude': n['latitude'], 'longitude': n['longitude'],
        'timezone': n['timezone'], 'date': v['solar_date'], 'time': v['solar_time'],
        'sunVector': v['solar_sun_vector'], 'DNI': n['dni'], 'DHI': n['dhi'], 'albedo': n['albedo'],
        'selfShadowing': v['solar_self_shadowing'], 'shadowingMethod': v['solar_shadowing_method'],
        'heatRoute': v['solar_heat_route'] or 'wallHeatSource',
        'northVector': v['solar_north_vector'], 'upVector': v['solar_up_vector'],
        'fluidSidePatches': plain_solar_walls(v['solar_fluid_side_patches']),  # SOLAR-D7
        'followSun': v['solar_follow_sun'], 'sunUpdateInterval': n['sun_interval'],
    }, db=db)
    for bcid, value in n['solar_absorptivity'].items():  # FA-A75-6
        rxp = BoundaryDB.getXPath(bcid) + '/wall/radiation'
        if not db.exists(rxp + '/solarAbsorptivity'):
            if value == _ABSENT_ABSORPTIVITY:  # FF-0312: absent reads as 0.7, so nothing to write
                continue
            db.addElementFromString(rxp, '<solarAbsorptivity xmlns="https://foamflow.org"/>')
        db.setValue(rxp + '/solarAbsorptivity', str(value))
    for bcid, value in n['solar_transmissivity'].items():  # FA-A75-8: opaque walls store nothing
        rxp = BoundaryDB.getXPath(bcid) + '/wall/radiation'
        if not db.exists(rxp + '/solarTransmissivity'):
            if value == 0.0:
                continue
            db.addElementFromString(rxp, '<solarTransmissivity xmlns="https://foamflow.org"/>')
        db.setValue(rxp + '/solarTransmissivity', str(value))

    RAD = _rad()

    def _dbSet(xpath, value):
        try:
            db.setValue(xpath, str(value))
        except LookupError:
            logger.warning('xpath missing in project config, skipped: %s', xpath)

    _dbSet(f'{RAD}/solverFreq', n['solver_freq'])
    _dbSet(f'{RAD}/absorptionEmission/greyMean/lookUpTableFileName', v['grey_mean_lookup_table'])
    _dbSet(f'{RAD}/absorptionEmission/greyMean/rawCoeffs', v['grey_mean_raw_coeffs'])
    _dbSet(f'{RAD}/absorptionEmission/greyMean/EhrrCoeff', v['grey_mean_ehrr_coeff'])
    _dbSet(f'{RAD}/absorptionEmission/constant/E', v['constant_e'])
    _dbSet(f'{RAD}/absorptionEmission/wideBand/rawCoeffs', v['wide_band_raw_coeffs'])
    _dbSet(f'{RAD}/absorptionEmission/expertRaw', v['absorption_expert_raw'])
    _dbSet(f'{RAD}/scatter/model', v['scatter_model'])
    _dbSet(f'{RAD}/scatter/constant/sigma', v['scatter_sigma'] or '0.0')
    _dbSet(f'{RAD}/scatter/constant/C', v['scatter_c'] or '0.0')
    _dbSet(f'{RAD}/scatter/expertRaw', v['scatter_expert_raw'])
    _dbSet(f'{RAD}/soot/model', v['soot_model'])
    _dbSet(f'{RAD}/soot/mixtureFraction/nuSoot', in_range(v['soot_nu_soot'], 'Soot nuSoot', low=0.0))
    _dbSet(f'{RAD}/soot/mixtureFraction/Wsoot', in_range(v['soot_w_soot'], 'Soot Wsoot', low=0.0,
                                                         lowInclusive=False))
    _dbSet(f'{RAD}/solarLoad/targetMode', v['solar_target_mode'])
    _dbSet(f'{RAD}/solarLoad/targetPatches', v['solar_target_patches'])
    _dbSet(f'{RAD}/solarLoad/occluderPatches', v['solar_occluder_patches'])

    ModelsDB.setViewFactorParams({
        'enabledPatches': v['view_factor_enabled_patches'],
        'smoothing': v['view_factor_smoothing'],
        'constantEmissivity': v['view_factor_constant_emissivity'],
        'dictMode': v['view_factor_dict_mode'],
        'runFaceAgglomerate': v['view_factor_run_face_agglomerate'],
        'runViewFactorsGen': v['view_factor_run_view_factors_gen'],
        'reuseExisting': v['view_factor_reuse_existing'],
    }, db=db)

    # Emissivity only where a writer reads it (FA-RA-8, RV-RAD-2)
    ptypes = {bcid: ptype for bcid, _n, ptype, _e in emissivity_rows(db)}
    for bcid, emiss in v['wall_emissivity'].items():
        if not writes_emissivity(db, bcid, ptypes.get(bcid, '')):
            continue
        xpath = BoundaryDB.getXPath(bcid)
        if not db.exists(f'{xpath}/wall/radiation'):
            db.addElementFromString(f'{xpath}/wall', '<radiation xmlns="https://foamflow.org"/>')
        if not db.exists(f'{xpath}/wall/radiation/wallEmissivity'):
            db.addElementFromString(f'{xpath}/wall/radiation', '<wallEmissivity xmlns="https://foamflow.org"/>')
        db.setValue(f'{xpath}/wall/radiation/wallEmissivity', emiss)
    return {'model': v['model'], 'solar_enabled': v['solar_enabled']}


def check(**values) -> dict:
    """The save's checks without the save: {ok, error} (error as the wire form)."""
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    try:
        _check_tables(values, db)
        v = merged(db, values)
        names = {bcid: name for bcid, name, _r in solar_rows(db)}
        try:
            parse_numbers(v, names)
        except (ValueError, TypeError) as ex:
            raise _not_a_number(ex) from ex
        refused = refusal(v, db, names)
        if refused is not None:
            raise refused
    except (ValidationFailed, PreconditionFailed) as ex:
        return {'ok': False, 'error': ex.to_json()}
    return {'ok': True, 'error': None}


def get() -> dict:
    from foamflow.coredb import coredb
    return state(coredb.CoreDB())


def preview(model: str, region: str = '') -> dict:
    """The radiationProperties text of ``region`` with ``model`` chosen; nothing is kept."""
    from foamflow.coredb import coredb
    from foamflow.coredb.models_db import ModelsDB, RadiationModel
    db = coredb.CoreDB()
    if region and region not in (db.getRegions() or []):
        raise NotFound(f'no region {region!r}', field='region', reason='unknown_region')
    from PyFoam.Basics.FoamFileGenerator import FoamFileGenerator
    from foamflow.openfoam.constant.radiation_properties import RadiationProperties
    with coredb.temp_snapshot():
        with coredb.CoreDB() as wdb:
            ModelsDB.setRadiationModel(RadiationModel(model), db=wdb)
        writer = RadiationProperties(region)
        writer.build()
        text = str(FoamFileGenerator(writer._data, header=writer._header))
    return {'model': model, 'region': region, 'text': text}


def operations() -> list:
    params = tuple(Param(name, typ, required=False, choices=choices, description=words)
                   for name, typ, choices, words in KEYS)
    return [
        Operation('models.radiation.get', 'models', get, (), result='object',
                  errors=('no_case',), description='the radiation and solar load settings as the dialog opens '
                                                   'with them (the keys of models.radiation.save)',
                  source='foamflow/view/setup/models/radiation_dialog.py RadiationDialog._load'),
        Operation('models.radiation.save', 'models', save, params, result='object',
                  errors=('validation_failed', 'precondition_failed', 'no_case', 'persistence_failed'),
                  description='save the radiation model, its sub-models, numerics, view factor settings, '
                              'solar load and per-wall emissivity / solar values in one transaction; '
                              'a key left out keeps its stored value',
                  writes=True, transaction='command',
                  source='foamflow/view/setup/models/radiation_dialog.py RadiationDialog.accept'),
        Operation('models.radiation.check', 'models', check, params, result='object',
                  errors=('validation_failed', 'no_case'),
                  description='{ok, error}: the checks of models.radiation.save without saving (the first '
                              'refusal, as models.radiation.save would return it)',
                  source='foamflow/view/setup/models/radiation_dialog.py RadiationDialog._updateValidation'),
        Operation('models.radiation.preview', 'models', preview,
                  (Param('model', 'string', choices=MODELS, description='radiation model to preview'),
                   Param('region', 'string', required=False, default='',
                         description='region name ("" for a single-region case)')),
                  result='object', errors=('not_found', 'no_case'),
                  description='{model, region, text}: the constant/<region>/radiationProperties text the '
                              'writer renders (in a throw-away snapshot)',
                  source='foamflow/view/setup/models/radiation_dialog.py RadiationDialog._updatePreview'),
    ]


# --------------------------------------------------------------------------- vocabulary (API_CONVENTIONS.md 4.2)
def _empty_raw(message: str, part: str, raw: str):
    """An Expert (raw dictionary) part saved empty: ``validation_failed`` with
    field code ``empty`` on the raw key; ``reason`` and ``part`` stay in the
    details (the dialog words the refusal by them)."""
    return ValidationFailed(message, errors=[FieldError(raw, 'empty', message)], reason='expert_raw_empty',
                            part=part)


def _not_a_number(ex: BaseException):
    """A number of the save that does not parse: field code ``not_a_number``;
    ``reason`` invalid_number stays (the dialog words the refusal by it)."""
    return ValidationFailed(str(ex), errors=[FieldError('values', 'not_a_number', str(ex))],
                            reason='invalid_number', exception=str(ex))


# --------------------------------------------------------------------------- R-RES C2 (owner yes 2026-11-19)
# models.radiation.check lists every refusal the save would make (``errors``)
# and the view-factor warnings (``warnings``), each {field, code, message};
# ``ok`` and ``error`` (the first refusal) stay as they were. The number checks
# are one list of steps: the save runs them and stops at the first, the check
# runs them all, so the two cannot drift apart. The Diagnostics tab lists
# exactly this output (radiation_dialog.py tail).
#
# The v13 rule under each check the tab showed (the OpenFOAM-13 source, tag 20260212):
# * a number is a number token: ISstream.C:280-310 reads [-+.0-9eE] only, so
#   'nan' / 'inf' arrive as a word and lookup<scalar> refuses them;
# * nPhi, nTheta >= 1 and 4*nPhi*nTheta fits a label: fvDOM.C:76-79 and
#   113-115 (nRay = 4*nPhi*nTheta; deltaPhi = pi/(2*nPhi), deltaTheta =
#   pi/nTheta), fvDOM.C:290-291 (lookup<label>);
# * energy on: src/radiationModels/fvModels/radiation/radiation.C:64, 74-77,
#   88-93 (lookupObject<basicThermo>; the source goes into thermo.he());
# * view-factor warnings: faceAgglomerate.C:83-104 agglomerates only the
#   patches named in viewFactorsDict; viewFactorsGen.C:371-384 and
#   viewFactor.C:56-66 exchange only among the selected (fixedValue qr)
#   patches; viewFactor.C:136-145 reads constant/F MUST_READ;
#   viewFactorsGen.C:318-330 and viewFactor.C:242-249 read
#   constant/finalAgglom MUST_READ.
# R-RES W5 (owner yes 2026-11-19): five values v13 reads with no bound are
# saved and warned (number_warnings at the tail): fvDOM tolerance < 0,
# constant absorptivity / emissivity < 0, constantScatter sigma < 0, C off
# [-1, 1]. solverFreq < 1 stays refused (radiationModel.C:71 uses 1).
# Solar load is the owner's own feature; its rules are taken as they are.

_RANGE_WORDS = ('must be', 'below the minimum', 'at least', 'above the OpenFOAM label', 'at most')


def _number_code(ex: BaseException, integer: bool) -> str:
    text = str(ex)
    if any(w in text for w in _RANGE_WORDS):
        return 'out_of_range'
    return 'not_an_integer' if integer else 'not_a_number'


def _number_steps(v: dict, names: dict) -> list:
    """[(field, integer, step)]: the number checks of the save in its order; a
    step reads ``v`` and fills ``out``, raising ValueError/TypeError."""
    from foamflow.services.radiation_validation_service import fvdom_ray_divisions

    def put(key, fn):
        def step(out):
            out[key] = fn()
        return step

    def rays(out):
        out['n_phi'], out['n_theta'] = fvdom_ray_divisions(v['n_phi'], v['n_theta'])   # FA-A78-17

    def ray_field():
        try:
            return 'n_theta' if int(v['n_phi']) >= 1 and int(v['n_theta']) < 1 else 'n_phi'
        except (TypeError, ValueError):
            return 'n_phi'

    steps = [
        ('n_phi', True, lambda out: int(v['n_phi'])),
        ('n_theta', True, lambda out: int(v['n_theta'])),
        ('rays:' + ray_field(), True, rays),
        ('max_iter', True, put('max_iter', lambda: int(v['max_iter']))),
        ('tolerance', False, put('tolerance', lambda: finite(float(v['tolerance']), 'fvDOM tolerance'))),
        ('absorptivity', False, put('absorptivity', lambda: finite(float(v['absorptivity']), 'Absorptivity'
                                                                   ))),
        ('emissivity', False, put('emissivity', lambda: finite(float(v['emissivity']), 'Emissivity'))),
    ]
    steps += [
        ('solar_latitude', False, put('latitude', lambda: finite(float(v['solar_latitude'])))),
        ('solar_longitude', False, put('longitude', lambda: finite(float(v['solar_longitude'])))),
        ('solar_timezone', False, put('timezone', lambda: finite(float(v['solar_timezone'])))),
        ('solar_dni', False, put('dni', lambda: finite(float(v['solar_dni'])))),
        ('solar_dhi', False, put('dhi', lambda: finite(float(v['solar_dhi'])))),
        ('solar_albedo', False, put('albedo', lambda: finite(float(v['solar_albedo'])))),
    ]
    steps.append(('solar_sun_update_interval', False,
                  put('sun_interval', lambda: finite(float(v['solar_sun_update_interval']),
                                                     'Sun update interval', low=1.0))))

    def absorbed(bcid, text):
        def step(out):
            out['solar_absorptivity'][bcid] = finite(
                float(text), f'Solar absorptivity of {names.get(bcid, bcid)}', low=0.0, high=1.0)
        return step

    def transmitted(bcid, text):
        def step(out):
            name = names.get(bcid, bcid)
            tau = finite(float(text or 0.0), f'Solar transmissivity of {name}', low=0.0, high=1.0)
            a = out['solar_absorptivity'].get(bcid, _stored_absorptivity(bcid))
            if a + tau > 1.0:
                raise ValueError(f'Solar absorptivity + transmissivity of {name} is '
                                 f'{a + tau:g}; it must be at most 1.')
            out['solar_transmissivity'][bcid] = tau
        return step

    steps += [(f'solar_absorptivity.{bcid}', False, absorbed(bcid, text))
              for bcid, text in v['solar_absorptivity'].items()]
    steps += [(f'solar_transmissivity.{bcid}', False, transmitted(bcid, text))
              for bcid, text in v['solar_transmissivity'].items()]
    steps += [
        ('solver_freq', True, put('solver_freq', lambda: _solver_freq(int(v['solver_freq'] or 1)))),
        ('scatter_sigma', False, lambda out: finite(float(v['scatter_sigma'] or 0.0), 'Scatter sigma')),
        ('scatter_c', False, lambda out: finite(float(v['scatter_c'] or 0.0), 'Scatter C')),
    ]
    return steps


def parse_numbers(v: dict, names: dict) -> dict:  # noqa: F811 - R-RES C2: the steps, first refusal raised
    """The numbers of the save, parsed in the dialog's order; ValueError/TypeError
    on the first one that is refused."""
    out = {'solar_absorptivity': {}, 'solar_transmissivity': {}}
    for _field, _integer, step in _number_steps(v, names):
        step(out)
    return out


def number_errors(v: dict, names: dict) -> list:
    """Every refused number of the save, as FieldErrors (the check's list)."""
    out, errors, failed = {'solar_absorptivity': {}, 'solar_transmissivity': {}}, [], set()
    for field, integer, step in _number_steps(v, names):
        if field.startswith('rays:'):
            if failed & {'n_phi', 'n_theta'}:
                continue        # a division that did not parse is reported once
            field = field[len('rays:'):]
        try:
            step(out)
        except (ValueError, TypeError) as ex:
            failed.add(field)
            errors.append(FieldError(field, _number_code(ex, integer), str(ex)))
    return errors


_ENERGY_OFF_TEXT = ('Radiation is solved from the temperature field, so the Energy Model must be included. '
                    'With energy off the case runs on a solver that carries no thermodynamics and OpenFOAM '
                    'aborts while constructing the radiation model. Include the Energy Model first, or set '
                    'Radiation to Off.')
_MULTIPHASE_TEXT = ('Radiation is not available with a multiphase model. OpenFOAM v13 builds the radiation '
                    'model from a single mixture thermophysical model, and the multiphase solvers (VoF, drift '
                    'flux, Euler) carry one per phase or none, so the case would abort when the solver starts. '
                    'Set Radiation to Off, or set the Multiphase Model to Off first.')
_PROBLEM_TEXT = {
    'binary_needs_cloud': ('Binary (Constant + Cloud) needs an active Lagrangian (DPM) cloud: without one the '
                           'cloud list is empty and the cloud contributes nothing. Enable a DPM cloud, or choose '
                           'another absorption/emission model.'),
    'solar_needs_energy': ('Solar load heats the walls through the energy equation; include the Energy Model '
                           'first.'),
}
_PROBLEM_FIELD = {'binary_needs_cloud': 'absorption_model', 'solar_needs_energy': 'solar_enabled',
                  'solar_setup': 'solar_enabled'}


def _refusal_items(v: dict, db, names: dict) -> list:
    """Steps 2 to 5 of the save checks, every one that applies, in the save's order:
    [{'kind', 'error': FieldError, ...}]."""
    from foamflow.coredb.models_db import ModelsDB
    items = []
    for key, raw, part in (('absorption_model', 'absorption_expert_raw', 'absorption'),
                           ('scatter_model', 'scatter_expert_raw', 'scatter')):
        if v[key] == 'expertRaw' and not str(v[raw]).strip():
            what = 'Absorption / Emission' if part == 'absorption' else 'Scatter'
            items.append({'kind': 'expert', 'part': part, 'raw': raw,
                          'short': f'{part} is set to Expert (raw dictionary) but the raw dictionary is empty',
                          'error': FieldError(raw, 'empty', f'{what} is set to Expert (raw dictionary) but the '
                                                            f'raw dictionary is empty. Enter the dictionary, or '
                                                            f'choose a different model.')})
    energy_on = ModelsDB.isEnergyModelOn()
    model = v['model']
    if model != 'off' and not energy_on:
        items.append({'kind': 'energy_off',
                      'error': FieldError('model', 'cross_field', _ENERGY_OFF_TEXT, rule='energy_off')})
    if model != 'off':
        try:
            multiphase = ModelsDB.anyMultiphaseRegion()
        except (LookupError, ValueError):
            multiphase = False
        if multiphase:
            items.append({'kind': 'multiphase',
                          'error': FieldError('model', 'cross_field', _MULTIPHASE_TEXT, rule='multiphase')})
    problems = []
    if model != 'off' and binary_needs_cloud(v, db):
        problems.append({'code': 'binary_needs_cloud'})
    problems += solar_problems(v, model, names, energy_on)
    for p in problems:
        items.append({'kind': 'problem', 'problem': p,
                      'error': FieldError(_PROBLEM_FIELD[p['code']], 'cross_field',
                                          p.get('message') or _PROBLEM_TEXT[p['code']], rule=p['code'])})
    return items


def refusal(v: dict, db, names: dict) -> Optional[PreconditionFailed]:  # noqa: F811 - R-RES C2: from the items
    """Steps 2 to 5 of the save checks, on the plain dict ``v`` (None when it may be saved)."""
    items = _refusal_items(v, db, names)
    if not items:
        return None
    first = items[0]
    if first['kind'] == 'expert':
        return _empty_raw(first['short'], first['part'], first['raw'])
    if first['kind'] == 'energy_off':
        return PreconditionFailed('radiation needs the energy model', reason='energy_off')
    if first['kind'] == 'multiphase':
        return PreconditionFailed('radiation is not available with a multiphase model', reason='multiphase')
    return PreconditionFailed('the case writers could not carry out these settings', reason='unwritable',
                              problems=[i['problem'] for i in items if i['kind'] == 'problem'])


def viewfactor_warnings(v: dict) -> list:
    """The view-factor preprocessing warnings (v13 rules in the block comment above),
    as FieldErrors; radiation_preprocessing.validate_viewfactor_settings words them."""
    out = []
    patches = [p for p in str(v.get('view_factor_enabled_patches', '') or '').replace(',', ' ').split() if p]
    run_gen = bool(v.get('view_factor_run_view_factors_gen'))
    reuse = bool(v.get('view_factor_reuse_existing'))
    if not patches:
        out.append(FieldError('view_factor_enabled_patches', 'empty',
                              'Select at least one participating wall patch for view-factor exchange.'))
    if not run_gen and not reuse:
        out.append(FieldError('view_factor_run_view_factors_gen', 'cross_field',
                              'viewFactorsGen must run (or reuse existing constant/F) before the solver.',
                              rule='view_factors_missing'))
    if run_gen and not v.get('view_factor_run_face_agglomerate') and not reuse:
        out.append(FieldError('view_factor_run_face_agglomerate', 'cross_field',
                              'viewFactorsGen needs constant/finalAgglom: run faceAgglomerate or reuse existing.',
                              rule='final_agglom_missing'))
    return out


def check(**values) -> dict:  # noqa: F811 - R-RES C2: every refusal and the warnings
    """The save's checks without the save: {ok, error, errors, warnings}."""
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    first = None
    errors, warnings = [], []
    try:
        _check_tables(values, db)
    except ValidationFailed as ex:
        first = ex
        errors += ex.errors
        refused = {e['field'] for e in ex.errors}
        values = {k: ({b: t for b, t in val.items() if f'{k}.{b}' not in refused}
                      if k in TABLES and isinstance(val, dict) else val)
                  for k, val in values.items()}
    v = merged(db, values)
    names = {bcid: name for bcid, name, _r in solar_rows(db)}
    numbers = number_errors(v, names)
    if numbers and first is None:
        first = _not_a_number(ValueError(numbers[0]['message']))
    errors += numbers
    items = _refusal_items(v, db, names)
    if items and first is None:
        first = refusal(v, db, names)
    errors += [i['error'] for i in items]
    warnings += number_warnings(v, db) + (viewfactor_warnings(v) if v['model'] == 'viewfactor' else [])
    # R-RES W5: the saved-but-warned numbers first, then the view-factor warnings.
    return {'ok': first is None, 'error': first.to_json() if first is not None else None,
            'errors': [dict(e) for e in errors], 'warnings': [dict(w) for w in warnings]}


_operations_before_c2 = operations


def operations() -> list:  # noqa: F811 - R-RES C2: the check's result names the lists
    import dataclasses
    return [dataclasses.replace(
        op, fn=check,
        description='{ok, error, errors, warnings}: the checks of models.radiation.save without saving; error '
                    'is the first refusal as models.radiation.save would return it, errors every refusal the '
                    'save would make and warnings the view-factor preprocessing warnings, each '
                    '{field, code, message}') if op.id == 'models.radiation.check' else op
        for op in _operations_before_c2()]


# --------------------------------------------------------------------------- R-RES W5 (owner yes 2026-11-19)
def _solver_freq(n: int) -> int:
    """solverFreq: refused below 1, because v13 would silently run 1 instead."""
    if n < 1:
        raise ValueError(f'Radiation solver frequency {n} is below 1: OpenFOAM v13 would use 1 instead '
                         f'(radiationModel.C:71, solverFreq = max(1, solverFreq)), so the case would not run '
                         f'the value entered. It must be at least 1.')
    return n


def _finite_or_none(text, default=None):
    """The number in ``text`` (``default`` when empty), or None when it does not
    parse or is not finite (the save refuses those; no warning on top)."""
    import math
    try:
        value = float(text if text not in ('', None) else default)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _constant_absorption_read(v: dict, db) -> bool:
    """The constant absorptivity / emissivity are read: absorption model
    constant, or binary with a constant sub-model (model1 / model2)."""
    if v['absorption_model'] == 'constant':
        return True
    if v['absorption_model'] != 'binary':
        return False
    binary = _rad() + '/absorptionEmission/binary'
    return 'constant' in (_get(db, binary + '/model1', 'constant'), _get(db, binary + '/model2', 'cloud'))


_P1_NEGATIVE = ('the P1 diffusion coefficient 1/(3a + sigma(3 - C) + a0) can turn negative (P1.C:231, '
                'sigmaEff = sigma(3 - C) at constantScatter.C:78)')


def number_warnings(v: dict, db) -> list:
    """The five values v13 reads with no bound: saved, and warned when the model
    that reads them is selected (owner yes 2026-11-19); each warning names its
    consequence and the v13 line."""
    out = []
    if v['model'] == 'off':
        return out
    if v['model'] == 'fvdom':
        t = _finite_or_none(v['tolerance'])
        if t is not None and t < 0:
            out.append(FieldError('tolerance', 'out_of_range', (
                f'fvDOM tolerance {t:g} is below 0: v13 only compares it with the ray residual '
                f'(fvDOM.C:297-305, :458, :465), so the ray solve never stops early and always runs '
                f'maxIter ({v["max_iter"]}) sweeps. Enter a positive tolerance to let it stop when converged.'),
                rule='never_converges'))
    if _constant_absorption_read(v, db):
        a = _finite_or_none(v['absorptivity'])
        if a is not None and a < 0:
            out.append(FieldError('absorptivity', 'out_of_range', (
                f'Absorptivity {a:g} 1/m is below 0: v13 reads it with no bound '
                f'(constantAbsorptionEmission.C:59), but a negative absorption coefficient is unphysical: '
                f'the medium gains radiant energy instead of absorbing it. Enter 0 or more.'),
                rule='unphysical'))
        e = _finite_or_none(v['emissivity'])
        if e is not None and e < 0:
            out.append(FieldError('emissivity', 'out_of_range', (
                f'Emissivity {e:g} 1/m is below 0: v13 reads it with no bound '
                f'(constantAbsorptionEmission.C:60), but a negative emission coefficient is unphysical: '
                f'the emission term changes sign. Enter 0 or more.'),
                rule='unphysical'))
    if v['scatter_model'] == 'constant':
        sigma = _finite_or_none(v['scatter_sigma'], 0.0)
        if sigma is not None and sigma < 0:
            out.append(FieldError('scatter_sigma', 'out_of_range', (
                f'Scatter sigma {sigma:g} 1/m is below 0: v13 reads it with no bound (constantScatter.C:59), '
                f'but a negative scatter coefficient is unphysical, and {_P1_NEGATIVE}. Enter 0 or more.'),
                rule='unphysical'))
        c = _finite_or_none(v['scatter_c'], 0.0)
        if c is not None and not -1.0 <= c <= 1.0:
            out.append(FieldError('scatter_c', 'out_of_range', (
                f'Scatter C {c:g} is outside [-1, 1]: v13 reads it with no bound (constantScatter.C:60), but '
                f'it is not a valid linear-anisotropic phase-function coefficient, and {_P1_NEGATIVE}. '
                f'Enter a value from -1 to 1.'),
                rule='unphysical'))
    return out


_W5_WORDS = {
    'tolerance': 'fvDOM tolerance, a number as text (below 0 is saved with a warning: the ray solve then '
                 'always runs maxIter sweeps)',
    'absorptivity': 'constant absorptivity [1/m], a number as text (below 0 is saved with a warning: unphysical)',
    'emissivity': 'constant emissivity [1/m], a number as text (below 0 is saved with a warning: unphysical)',
    'scatter_sigma': 'scatter sigma [1/m], a number as text ("" is 0.0; below 0 is saved with a warning)',
    'scatter_c': 'scatter anisotropy C, a number as text ("" is 0.0; outside [-1, 1] is saved with a warning)',
    'solver_freq': 'radiation solver frequency, an integer >= 1 as text ("" is 1; below 1 is refused: v13 '
                   'would use 1)',
}
_operations_before_w5 = operations


def operations() -> list:  # noqa: F811 - R-RES W5: the check lists the warnings; the words follow them
    import dataclasses
    out = []
    for op in _operations_before_w5():
        if op.id in ('models.radiation.save', 'models.radiation.check'):
            params = getattr(op, 'params', None)
            if params:
                op = dataclasses.replace(op, params=type(params)(
                    _w5_param(p) for p in params))
            if op.id == 'models.radiation.check':
                op = dataclasses.replace(op, description=op.description.replace(
                    'warnings the view-factor preprocessing warnings',
                    'warnings the values saved but unphysical or never converging (negative fvDOM tolerance, '
                    'absorptivity, emissivity or scatter sigma, scatter C outside [-1, 1]) and the '
                    'view-factor preprocessing warnings'))
        out.append(op)
    return out


def _w5_param(p):
    import dataclasses
    name = getattr(p, 'name', None)
    if name in _W5_WORDS and dataclasses.is_dataclass(p) and hasattr(p, 'description'):
        return dataclasses.replace(p, description=_W5_WORDS[name])
    return p


# ---------------------------------------------------------------------------- FF-0312
# An unchanged OK writes nothing. A solar wall with no solarAbsorptivity reads as
# 0.7 (state above; solar_load_service.py: `else 0.7`), so the shown 0.7 is not
# added; the optional solarLoad leaves (models_db._SOLAR_OPTIONAL_LEAVES) absent and
# at the value ModelsDB.getSolarLoadParams reads for them stay absent; a stored
# fvDOM tolerance equal in value to the one saved keeps its stored text (1e-3).
# heatRoute is the exception: its absence marks a pre-wave project, and a save from
# the dialog writes it (SOLAR-D1, the owner's decision of 2026-11-15;
# tests/test_postmerge_solar_d1_old_projects.py).
_ABSENT_ABSORPTIVITY = 0.7
_WRITTEN_ON_SAVE = ('heatRoute',)


def _same_value(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b) if isinstance(a, bool) and isinstance(b, bool) else str(a) == str(b)
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return ' '.join(str(a or '').split()) == ' '.join(str(b or '').split())


def _storedIfSame(db, leaf, value):
    from foamflow.coredb.models_db import ModelsDB
    xpath = ModelsDB.RADIATION_MODELS_XPATH + '/fvDOM/' + leaf
    try:
        stored = db.getValue(xpath) if db.exists(xpath) else None
    except LookupError:
        stored = None
    return stored if stored not in (None, '') and _same_value(stored, value) else value


def _setSolarLoadParams(params, db=None):
    from foamflow.coredb.models_db import ModelsDB, _SOLAR_OPTIONAL_LEAVES
    xp = ModelsDB.RADIATION_MODELS_XPATH + '/solarLoad/'
    absent = [k for k in _SOLAR_OPTIONAL_LEAVES
              if k in params and k not in _WRITTEN_ON_SAVE and not db.exists(xp + k)]
    if absent:
        read = ModelsDB.getSolarLoadParams(db=db)
        params = {k: v for k, v in params.items() if not (k in absent and _same_value(v, read.get(k)))}
    ModelsDB.setSolarLoadParams(params, db=db)


# ---------------------------------------------------------------------------- FF-0313
# The dialog greys out "Cloud (Lagrangian)" absorption/emission and scatter when no
# DPM cloud is active; the command refused only Binary. v13 cloudAbsorptionEmission
# and cloudScatter read `cloudNames` and sum over the named parcel clouds
# (cloudAbsorptionEmission.C:60,85-88; cloudScatter.C:60,85-88): with no active cloud
# the list the writer derives is empty, so cloud absorption contributes nothing, and
# cloud scatter is refused by the writer (radiation_properties.py, FA-RA-7). The save
# now refuses both with the reason, the same way as Binary.
_PROBLEM_TEXT.update({
    'absorption_cloud_needs_cloud': (
        'Cloud (Lagrangian) absorption/emission needs an active Lagrangian (DPM) cloud: without one the '
        'cloud list is empty and the cloud contributes nothing. Enable a DPM cloud, or choose another '
        'absorption/emission model.'),
    'scatter_cloud_needs_cloud': (
        'Cloud (Lagrangian) scatter needs an active Lagrangian (DPM) cloud: without one the cloud list is '
        'empty and the case cannot be written. Enable a DPM cloud, or choose another scatter model.'),
})
_PROBLEM_FIELD.update({'absorption_cloud_needs_cloud': 'absorption_model',
                       'scatter_cloud_needs_cloud': 'scatter_model'})


def cloud_needs_cloud(v: dict) -> list:
    """The problem codes of a Cloud (Lagrangian) choice with no active DPM cloud."""
    if v['model'] in ('off', 'opaqueSolid'):
        return []
    wanted = [code for key, code in (('absorption_model', 'absorption_cloud_needs_cloud'),
                                     ('scatter_model', 'scatter_cloud_needs_cloud')) if v.get(key) == 'cloud']
    if not wanted:
        return []
    from foamflow.openfoam.constant.radiation_properties import RadiationProperties
    return [] if RadiationProperties._activeCloudNames() else wanted


_refusal_items_without_cloud = _refusal_items


def _refusal_items(v: dict, db, names: dict) -> list:  # noqa: F811
    items = _refusal_items_without_cloud(v, db, names)
    if any(i['kind'] in ('energy_off', 'multiphase') for i in items):
        return items
    for code in cloud_needs_cloud(v):
        items.append({'kind': 'problem', 'problem': {'code': code, 'message': _PROBLEM_TEXT[code]},
                      'error': FieldError(_PROBLEM_FIELD[code], 'cross_field', _PROBLEM_TEXT[code], rule=code)})
    return items


_refusal_items.__wrapped__ = _refusal_items_without_cloud


# T8-S2 / P-1: opaqueSolid on a case with a fluid region is refused with its
# reason (OpenFOAM 13 opaqueSolid.C: Rp = 0, Ru = 0 -- no radiative source; the
# v13 tutorials select it only in solid regions, multiRegion/CHT/reverseBurner/
# constant/solid/radiationProperties). The same words as the generation refusal
# (services/setup_api/rules.OPAQUE_SOLID_FLUID_MESSAGE). End-of-file override.
def _opaque_solid_text() -> str:
    from foamflow.services.setup_api.rules import OPAQUE_SOLID_FLUID_MESSAGE
    return 'Radiation opaqueSolid: ' + OPAQUE_SOLID_FLUID_MESSAGE


_PROBLEM_TEXT['opaque_solid_on_fluid'] = _opaque_solid_text()
_PROBLEM_FIELD['opaque_solid_on_fluid'] = 'model'
_refusal_items_before_opaque_solid = _refusal_items


def _refusal_items(v: dict, db, names: dict) -> list:  # noqa: F811
    items = _refusal_items_before_opaque_solid(v, db, names)
    if v.get('model') == 'opaqueSolid':
        from foamflow.services.setup_api.rules import _fluid_regions
        if _fluid_regions(db):
            text = _PROBLEM_TEXT['opaque_solid_on_fluid']
            items.append({'kind': 'problem', 'problem': {'code': 'opaque_solid_on_fluid', 'message': text},
                          'error': FieldError('model', 'cross_field', text, rule='opaque_solid_on_fluid')})
    return items


_refusal_items.__wrapped__ = _refusal_items_before_opaque_solid


# T8-S2 RX1-007: when the only writer problems are opaqueSolid on fluid regions,
# the refusal's headline is that reason and what makes it accepted (owner rule:
# a conditional refusal states both), not the generic "could not carry out".
_refusal_before_opaque_solid_headline = refusal


def refusal(v: dict, db, names: dict) -> Optional[PreconditionFailed]:  # noqa: F811
    refused = _refusal_before_opaque_solid_headline(v, db, names)
    problems = (getattr(refused, 'details', None) or {}).get('problems') if refused is not None else None
    if (refused is not None and getattr(refused, 'reason', '') == 'unwritable' and problems
            and all(isinstance(p, dict) and p.get('code') == 'opaque_solid_on_fluid' for p in problems)):
        return PreconditionFailed(_PROBLEM_TEXT['opaque_solid_on_fluid'], reason='unwritable', problems=problems)
    return refused


# ---------------------------------------------------------------------------- FF-0733 (owner decision 2026-11-24)
# greyMeanCombustion / wideBandCombustion with the combustion model off are accepted (OpenFOAM 13 builds
# noCombustion, combustionModelNew.C:51, whose Qdot is zero, noCombustion.C:89-97) with a note that they then
# behave like plain greyMean / wideBand (services/radiation_validation_service.py combustion_radiation_note,
# the one rule). The save returns the note as ``warnings`` and the check lists it with the other warnings.
# The wrappers keep their own names (the module's save / check stay the defs above) and only the operations
# run them: a tool that reads the operation's function by name (derive_verify_xpath.operation_hop_addresses)
# still reaches the writes of save.
def combustion_off_warnings(v: dict) -> list:
    """The FF-0733 note for the absorption model of ``v`` as FieldErrors ([] when it does not apply)."""
    if v.get('model') in ('off', 'opaqueSolid'):
        return []
    from foamflow.services.radiation_validation_service import combustion_radiation_note
    text = combustion_radiation_note(v.get('absorption_model', ''))
    return [FieldError('absorption_model', 'cross_field', text, rule='combustion_off')] if text else []


_save_before_ff0733 = save


def save_with_combustion_note(**values) -> dict:  # FF-0733: the note of a combustion sub-model with combustion off
    from foamflow.coredb import coredb
    out = _save_before_ff0733(**values)
    v = merged(coredb.CoreDB(), {k: val for k, val in values.items() if k not in TABLES})
    return {**out, 'warnings': [dict(w) for w in combustion_off_warnings(v)]}


save_with_combustion_note.__wrapped__ = _save_before_ff0733
_check_before_ff0733 = check


def check_with_combustion_note(**values) -> dict:  # FF-0733: the note listed with the warnings
    from foamflow.coredb import coredb
    out = _check_before_ff0733(**values)
    try:
        v = merged(coredb.CoreDB(), {k: val for k, val in values.items() if k not in TABLES})
    except Exception:                                    # noqa: BLE001 - the check already reported it
        return out
    out['warnings'] = list(out.get('warnings') or []) + [dict(w) for w in combustion_off_warnings(v)]
    return out


check_with_combustion_note.__wrapped__ = _check_before_ff0733
_operations_before_ff0733 = operations


def operations() -> list:  # noqa: F811 - FF-0733: the save and the check name the note
    import dataclasses
    note = (' With the combustion model off, greyMeanCombustion and wideBandCombustion are accepted and '
            'behave like plain greyMean / wideBand (Qdot is zero); the note is returned in warnings.')
    out = []
    for op in _operations_before_ff0733():
        if op.id == 'models.radiation.save':
            op = dataclasses.replace(op, fn=save_with_combustion_note, description=op.description + note)
        elif op.id == 'models.radiation.check':
            op = dataclasses.replace(op, fn=check_with_combustion_note, description=op.description + note)
        out.append(op)
    return out


# T9-O2 (step O): models.radiation.save refuses at save what the writers of radiationProperties and the temperature field refuse at generate
# (foamflow/commands/writer_save_rules.py), with the writer's own text; the store keeps nothing.
from ..save_rules import carries as _carries  # noqa: E402

save = _carries('models.radiation.save', 'U-O2-RADIATION-RAW', 'U-O2-QR-FIELD')(save)
# The FF-0733 save above (the operation's function) calls the save it wrapped at import, so it carries the
# same rules itself.
save_with_combustion_note = _carries('models.radiation.save', 'U-O2-RADIATION-RAW', 'U-O2-QR-FIELD')(
    save_with_combustion_note)


# --------------------------------------------------------------------------- NEW-L9-2 (AB1.C2-FIX L12)
# The fvDOM ray divisions are checked only when fvDOM is the chosen model (no other model reads fvDOMCoeffs,
# and the save stores them only for fvDOM), and only by the rule of the mesh's solution dimensions: nTheta >= 1
# on a 3D mesh, nPhi >= 1 on a 2D or 3D mesh, both integers always (v13 rules and lines:
# services/radiation_validation_service.py, NEW-L9-2 block). A stale fvDOM value never blocks switching the
# model off or to P1 / viewFactor / opaqueSolid; nTheta 0 on a 2D mesh (smallPoolFire2D) is accepted.
_number_steps_before_dimensions = _number_steps
_RAY_FIELDS = ('n_phi', 'n_theta')


def _number_steps(v: dict, names: dict) -> list:  # noqa: F811
    steps = [s for s in _number_steps_before_dimensions(v, names)
             if s[0] not in _RAY_FIELDS and not s[0].startswith('rays:')]
    if v.get('model') != 'fvdom':
        return steps
    from foamflow.services.radiation_validation_service import fvdom_ray_divisions_for, fvdom_solution_dimensions
    dims = fvdom_solution_dimensions()

    def ray_field():
        try:
            return 'n_theta' if int(v['n_phi']) >= 1 and dims >= 3 and int(v['n_theta']) < 1 else 'n_phi'
        except (TypeError, ValueError):
            return 'n_phi'

    def rays(out):
        out['n_phi'], out['n_theta'] = fvdom_ray_divisions_for(v['n_phi'], v['n_theta'], dims)

    return [('n_phi', True, lambda out: int(v['n_phi'])),
            ('n_theta', True, lambda out: int(v['n_theta'])),
            ('rays:' + ray_field(), True, rays)] + steps


_number_steps.__wrapped__ = _number_steps_before_dimensions
