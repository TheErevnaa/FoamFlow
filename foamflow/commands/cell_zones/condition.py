# -*- coding: utf-8 -*-
"""The Cell Zone / Region Condition dialog's rule (S3-3 part b with S3-4):
``foamflow/view/setup/cell_zone_conditions/cell_zone_condition_dialog.py``
with its zone type widgets (MRF, porous zone, actuator disk), its source,
fixed value and advanced fvModels rows, the region zone's materials, surface
tensions and solid transport; the dialog's preview; the Copy dialog.

* ``cell_zones.condition.get`` -- the settings as the dialog shows them, plus
  a read-only ``zone``;
* ``cell_zones.condition.set`` -- one OK, in one transaction: the given keys
  over what the dialog shows, then every write of the dialog in its order;
  a value the window refuses is ``validation_failed`` (reason ``refused``)
  whose message is the window's message box text, and nothing is kept;
* ``cell_zones.condition.preview`` -- the fvModels, fvConstraints and
  MRFProperties text of a region (the "Preview v13 Dictionaries" button);
* ``cell_zones.condition.copy_plan`` / ``cell_zones.condition.copy`` -- the
  Copy dialog (one target per call: the window copies each target in its
  own transaction);
* ``cell_zones.list`` -- the page's region / cell zone list.
"""
from __future__ import annotations

import copy as _copy
import math
from xml.sax.saxutils import escape, quoteattr

from ..errors import FieldError, NotFound, ValidationFailed, field_refusal
from ..operations import Operation, Param

FAMILY = 'cell_zones'
DIALOG = 'foamflow.view.setup.cell_zone_conditions.cell_zone_condition_dialog.CellZoneConditionDialog'
COPY_DIALOG = 'foamflow.view.setup.cell_zone_conditions.copy_dialog.CopyDialog'
PAGE = 'foamflow.view.setup.cell_zone_conditions.cell_zone_conditions_page.CellZoneConditionsPage'
REFUSED = 'refused'
NS = 'xmlns="https://foamflow.org"'

UNITS = ('valuePerUnitVolume', 'valueForEntireCellZone')
PROFILES = ('constant', 'piecewiseLinear', 'polynomial')
POROUS_MODELS = ('darcyForchheimer', 'fixedCoeff', 'powerLaw', 'solidification')
AXES_ORDERS = ('e1e2', 'e2e3', 'e3e1')
DISK_MODELS = ('actuationDisk', 'radialActuationDisk')
RATE_TYPES = ('constant', 'square', 'scale')
SELECTION_MODES = ('named', 'containsPoints')
RAMPS = ('constant', 'halfCosineRamp', 'linearRamp', 'quadraticRamp', 'quarterCosineRamp', 'quarterSineRamp')
SOURCE_TYPES = ('uniformInletOutlet', 'uniformFixedValue',
                'turbulentIntensityKineticEnergy', 'turbulentMixingLengthDissipationRate')
SOLID_MODELS = ('', 'isotropic', 'anisotropic')
ROTATION_TYPES = ('axes', 'cylindrical')
POWER_LAW = (('C0', '0'), ('C1', '0'), ('rho', 'rho'))
SOLIDIFICATION = (('D', '0'), ('T', 'T'), ('alpha', 'none'), ('rho', 'rho'))
XYZ = ('x', 'y', 'z')


class _Refused(Exception):
    """A value the window refuses with a message box (the box text)."""

    def __init__(self, field, code, message):
        super().__init__(message)
        self.field, self.code, self.message = field, code, message


# ------------------------------------------------------------------ reading
def _text(db, path, default=''):
    try:
        value = db.getValue(path)
    except (LookupError, ValueError, TypeError):
        return default
    return default if value is None else value


def _optional(db, path):
    try:
        return db.getValue(path) or ''
    except (LookupError, ValueError, TypeError):
        return ''


def _vec(db, path):
    return [db.getValue(f'{path}/{a}') for a in XYZ]


def _context(db, czid) -> dict:
    from foamflow.coredb.cell_zone_db import CellZoneDB
    xpath = CellZoneDB.getXPath(czid)
    if not db.exists(xpath):
        raise NotFound(f'no cell zone {czid}', field='czid')
    name = db.getValue(xpath + '/name')
    rname = db.getValue(xpath + '/../../name') or ''
    return {'czid': int(czid), 'xpath': xpath, 'name': name, 'region': rname, 'is_region': CellZoneDB.isRegion(name)}


def _models():
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.coredb.models_db import ModelsDB
    try:
        compressible = GeneralDB.isCompressible()
    except Exception:                                  # noqa: BLE001 - unreadable: the historical offer
        compressible = None
    multiphase, species = ModelsDB.anyMultiphaseRegion(), ModelsDB.isSpeciesModelOn()
    return {'multiphase': multiphase, 'species': species, 'energy': ModelsDB.isEnergyModelOn(),
            'transient': GeneralDB.isTimeTransient(),
            'mass': not multiphase and not species and compressible is not False}


def _turbulence_fields():
    from .policy import turbulence_fields as getTurbulenceFields      # the view's table (no view import)
    return getTurbulenceFields()


def _read_variable(db, xpath, transient) -> dict:
    if not db.exists(xpath):
        return {'enabled': False, 'unit': 'valueForEntireCellZone', 'specification': 'constant', 'constant': '0',
                'implicit': '', 'piecewise_linear': None, 'polynomial': None}
    try:
        implicit = db.getValue(xpath + '/implicit') or ''
    except LookupError:
        implicit = ''
    return {'enabled': db.getAttribute(xpath, 'disabled') == 'false', 'unit': db.getValue(xpath + '/unit'),
            'specification': db.getValue(xpath + '/specification') if transient else 'constant',
            'constant': db.getValue(xpath + '/constant'), 'implicit': implicit,
            'piecewise_linear': None, 'polynomial': None}


def _read_fixed(db, xpath) -> dict:
    if db.exists(xpath):
        return {'enabled': db.getAttribute(xpath, 'disabled') == 'false', 'value': db.getValue(xpath)}
    return {'enabled': False, 'value': '0'}


def _read_constant_source(db, xpath) -> dict:
    return {'enabled': db.getAttribute(xpath, 'disabled') == 'false', 'unit': db.getValue(xpath + '/unit'),
            'value': db.getValue(xpath + '/constant')}


def _read_momentum(db, xpath) -> dict:
    if not db.exists(xpath):
        return {'enabled': False, 'unit': UNITS[0], 'value': ['', '', '']}
    unit = db.getValue(xpath + '/unit')
    return {'enabled': db.getAttribute(xpath, 'disabled') == 'false', 'unit': unit if unit in UNITS else UNITS[0],
            'value': _vec(db, xpath + '/constant')}


def _read_mrf(db, xp) -> dict:
    from foamflow.base.base import Function1Scalar
    xp += '/mrf'
    fn = {'enabled': False, 'type': 'constant', 'constant': '', 'table': []}
    if db.exists(xp + '/rotatingSpeedFunction'):
        data = Function1Scalar.fromElement(db.getElement(xp + '/rotatingSpeedFunction'))
        fn = {'enabled': True, 'type': data.type.value,          # as stored (SHP3, API_CONVENTIONS 4.4)
              'constant': data.constant.text if data.constant is not None else '',
              'table': [[row.t, row.v] for row in data.table or []]}
    return {'rotating_speed': db.getValue(xp + '/rotatingSpeed'), 'origin': _vec(db, xp + '/rotationAxisOrigin'),
            'direction': _vec(db, xp + '/rotationAxisDirection'), 'speed_function': fn}


def _read_porous(db, xp) -> dict:
    xp += '/porous'
    d, f = xp + '/darcyForchheimer', xp + '/fixedCoeff'
    order = _optional(db, xp + '/axesOrder') or 'e1e2'

    def block(name, fields):
        return {tag: (_optional(db, f'{xp}/{name}/{tag}') or default) for tag, default in fields}
    return {'entry_name': _text(db, xp + '/entryName'), 'field_names': _optional(db, xp + '/fieldNames'),
            'coordinate_system_name': _optional(db, xp + '/coordinateSystemName'),
            'axes_order': order if order in AXES_ORDERS else 'e1e2',
            'direction3': [_optional(db, f'{xp}/direction3Vector/{a}') for a in XYZ],
            'model': db.getValue(xp + '/model'),
            'darcy': {'origin': _vec(db, d + '/origin'), 'direction1': _vec(db, d + '/direction1Vector'),
                      'direction2': _vec(db, d + '/direction2Vector'),
                      'viscous': _vec(db, d + '/viscousResistanceCoefficient'),
                      'inertial': _vec(db, d + '/inertialResistanceCoefficient')},
            'fixed_coeff': {'alpha': _vec(db, f + '/alpha'), 'beta': _vec(db, f + '/beta'),
                            'rho_ref': db.getValue(f + '/rhoRef'), 'origin': _vec(db, f + '/origin'),
                            'direction1': _vec(db, f + '/direction1Vector'),
                            'direction2': _vec(db, f + '/direction2Vector')},
            'power_law': block('powerLaw', POWER_LAW), 'solidification': block('solidification', SOLIDIFICATION)}


def _read_actuator(db, xp) -> dict:
    xp += '/actuatorDisk'
    model = _optional(db, xp + '/diskModel') or 'actuationDisk'
    return {'field_names': _optional(db, xp + '/fieldNames'),
            'disk_model': model if model in DISK_MODELS else 'actuationDisk',
            'radial_coeffs': _optional(db, xp + '/radialCoeffs'), 'direction': _vec(db, xp + '/diskDirection'),
            'power_coefficient': db.getValue(xp + '/powerCoefficient'),
            'thrust_coefficient': db.getValue(xp + '/thrustCoefficient'), 'disk_area': db.getValue(xp + '/diskArea'),
            'upstream_point': _vec(db, xp + '/upstreamPoint')}


def _cell_zone_names(db, rname) -> list:
    try:
        return [name for _czid, name in db.getCellZones(rname) if name and name != 'All']
    except (LookupError, ValueError, TypeError):
        return []


def _read_fv_models(db, czid, rname) -> dict:
    from foamflow.coredb.cell_zone_db import CellZoneDB
    s = CellZoneDB.getConstantFvModels(czid, db)
    blockages = {b['entryName']: b for b in s['volumeBlockages']}
    vol, mass, acc = s['volumeSource'], s['massSource'], s.get('acceleration') or {}
    names = _cell_zone_names(db, rname)
    zone = vol['cellZone']
    if names and not (zone and zone not in names):          # the closed selector (selector_helpers)
        zone = zone if zone in names else names[0]
    rate = mass['massFlowRate']
    components = (str(acc.get('velocity') or '0 0 0').split() + ['0', '0', '0'])[:3]
    ramp = acc.get('rampType') or 'constant'
    return {
        'volume_blockage': {'enabled': 'volumeBlockage' in blockages,
                            'phase': blockages.get('volumeBlockage', {}).get('volumePhase', 'volume'),
                            'fraction': blockages.get('volumeBlockage', {}).get('volumeFraction', '0')},
        'solid_blockage': {'enabled': 'solidBlockage' in blockages,
                           'phase': blockages.get('solidBlockage', {}).get('volumePhase', 'solid'),
                           'fraction': blockages.get('solidBlockage', {}).get('volumeFraction', '0')},
        'solid_thermal_equilibrium': {'enabled': s['solidThermalEquilibrium']['enabled'],
                                      'phase': s['solidThermalEquilibrium']['solidPhase']},
        'volume_source': {'enabled': vol['enabled'], 'cell_zone': zone, 'flow_rate': vol['volumetricFlowRate'],
                          'field_values': [dict(e) for e in vol['fieldSources']],
                          'field_names': vol.get('fieldNames', '')},
        'mass_source': {'enabled': mass['enabled'], 'phase': mass['phase'],
                        'rate': {'type': rate['type'] if rate['type'] in RATE_TYPES else 'constant',
                                 'constant': rate['constant'], 'square': dict(rate['square']),
                                 'scale': dict(rate['scale'])},
                        'selection': {'mode': mass['cellZoneType'] if mass['cellZoneType'] in SELECTION_MODES
                                      else 'named', 'point': [mass['point'][a] for a in XYZ]},
                        'field_names': mass.get('fieldNames', ''),
                        'field_values': [dict(e) for e in mass['fieldSources']]},
        'acceleration': {'enabled': bool(acc.get('enabled')), 'velocity': components,
                         'ramp': ramp, 'ramp_start': acc.get('rampStart') or '0',      # as stored (4.4)
                         'ramp_duration': acc.get('rampDuration') or '0', 'u_name': acc.get('UName') or ''},
    }


def _read_cs(db, xp) -> dict:
    cs = {'origin': ['0', '0', '0'], 'rotation_type': 'axes', 'e3': ['0', '0', '1'], 'e1': ['1', '0', '0']}
    for tag in ('origin', 'e3', 'e1'):
        if db.exists(f'{xp}/{tag}'):
            cs[tag] = _vec(db, f'{xp}/{tag}')
    rotation = db.getValue(xp + '/rotationType') or 'axes'
    cs['rotation_type'] = rotation if rotation in ROTATION_TYPES else 'axes'
    return cs


def _solid_transport_offered(rname) -> bool:
    from foamflow.base.material.material import Phase
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    try:
        return MaterialDB.getPhase(RegionDB.getMaterial(rname)) == Phase.SOLID
    except Exception:                                  # noqa: BLE001 - the dialog hides the group
        return False


def _read_solid_transport(db, rname) -> dict:
    from foamflow.coredb.region_db import RegionDB
    xp = RegionDB.getXPath(rname) + '/solidTransport'
    out = {'model': '', 'boundary_aligned': False, 'coordinate_system': _copy.deepcopy(_DEFAULT_CS), 'zones': []}
    if not db.exists(xp):
        return out
    model = db.getValue(xp + '/model') or 'isotropic'
    out['model'] = model if model in SOLID_MODELS[1:] else 'isotropic'
    out['boundary_aligned'] = db.exists(xp + '/boundaryAligned') and db.getValue(xp + '/boundaryAligned') == 'true'
    if db.exists(xp + '/coordinateSystem'):
        out['coordinate_system'] = _read_cs(db, xp + '/coordinateSystem')
    n = 1
    while db.exists(f'{xp}/zone[{n}]'):
        zx = f'{xp}/zone[{n}]'
        out['zones'].append({'name': db.getValue(zx + '/name') or '',
                             'coordinate_system': _read_cs(db, zx + '/coordinateSystem')})
        n += 1
    return out


def _pairs(primary, secondaries) -> list:
    materials = [primary] + list(secondaries)
    return [(materials[i], materials[j]) for i in range(len(materials)) for j in range(i + 1, len(materials))]


def _read_region(db, rname, m) -> dict:
    from foamflow.coredb.region_db import RegionDB
    primary = db.getValue(RegionDB.getXPath(rname) + '/material')
    out = {'material': primary}
    if m['multiphase']:
        secondaries = list(RegionDB.getSecondaryMaterials(rname))
        stored = {}
        for mid1, mid2, value in db.getSurfaceTensions(rname):
            stored[(mid1, mid2)] = stored[(mid2, mid1)] = value
        out['secondary_materials'] = secondaries
        out['surface_tensions'] = [[a, b, stored.get((a, b), '0')] for a, b in _pairs(primary, secondaries)]
    if _solid_transport_offered(rname):
        out['solid_transport'] = _read_solid_transport(db, rname)
    return out


def _species(primary) -> dict:
    from foamflow.base.material.material import MaterialType
    from foamflow.coredb.material_db import MaterialDB
    if primary and MaterialDB.getType(primary) == MaterialType.MIXTURE:
        return dict(MaterialDB.getSpecies(primary))
    return {}


def _material_sources(db, xp, primary, secondaries, m) -> dict:
    out = {}
    for mid in (secondaries if m['multiphase'] else ()):
        out[mid] = _read_variable(db, f'{xp}/sourceTerms/materials/materialSource[material="{mid}"]',
                                  m['transient'])
    for mid in _species(primary):
        out[mid] = _read_variable(db, f'{xp}/sourceTerms/materials/materialSource[material="{mid}"]',
                                  m['transient'])
    return out


def _species_fixed(db, xp, primary, m) -> dict:
    if not m['species']:
        return {}
    return {mid: _read_fixed(db, f'{xp}/fixedValues/species/mixture[mid="{primary}"]/specie[mid="{mid}"]/value')
            for mid in _species(primary)}


def _materials_of(db, ctx, region) -> tuple:
    from foamflow.coredb.region_db import RegionDB
    rname = ctx['region']
    primary = RegionDB.getMaterial(rname)
    secondaries = list(RegionDB.getSecondaryMaterials(rname))
    if region is not None:
        if region['material'] != primary:
            secondaries = []                            # the single-phase combo emits no secondaries
        primary = region['material']
        secondaries = list(region.get('secondary_materials', secondaries))
    return primary, secondaries


def read(db, czid, region=None) -> dict:
    """What the dialog shows (``region``: the region settings to show the
    material rows of, after a change of materials)."""
    ctx = _context(db, czid)
    m = _models()
    xp, rname = ctx['xpath'], ctx['region']
    out = {'zone': {k: ctx[k] for k in ('czid', 'name', 'region', 'is_region')},
           'zone_type': db.getValue(xp + '/zoneType'), 'mrf': _read_mrf(db, xp)}
    if ctx['is_region']:
        out['region'] = region if region is not None else _read_region(db, rname, m)
    else:
        out['porous'] = _read_porous(db, xp)
        out['actuator_disk'] = _read_actuator(db, xp)
    primary, secondaries = _materials_of(db, ctx, region)
    sources = {}
    if m['mass']:
        sources['mass'] = _read_variable(db, xp + '/sourceTerms/mass', m['transient'])
    sources['momentum'] = _read_momentum(db, xp + '/sourceTerms/momentum')
    if m['energy']:
        sources['energy'] = _read_variable(db, xp + '/sourceTerms/energy', m['transient'])
    sources['materials'] = _material_sources(db, xp, primary, secondaries, m)
    sources['turbulence'] = {f.xpathName: _read_constant_source(db, f'{xp}/sourceTerms/{f.xpathName}')
                             for f in _turbulence_fields()}
    scalars = db.getUserDefinedScalarsInRegion(rname)
    sources['scalars'] = {str(sid): _read_variable(
        db, f'{xp}/sourceTerms/userDefinedScalars/scalarSource[scalarID="{sid}"]', m['transient'])
        for sid, _name in scalars}
    fixed = {'velocity': {'enabled': db.getAttribute(xp + '/fixedValues/velocity', 'disabled') == 'false',
                          'x': db.getValue(xp + '/fixedValues/velocity/velocity/x'),
                          'y': db.getValue(xp + '/fixedValues/velocity/velocity/y'),
                          'z': db.getValue(xp + '/fixedValues/velocity/velocity/z'),
                          'relaxation': db.getValue(xp + '/fixedValues/velocity/relaxation')}}
    if m['energy']:
        fixed['temperature'] = _read_fixed(db, xp + '/fixedValues/temperature')
    fixed['turbulence'] = {f.xpathName: _read_fixed(db, f'{xp}/fixedValues/{f.xpathName}')
                           for f in _turbulence_fields()}
    fixed['scalars'] = {str(sid): _read_fixed(
        db, f'{xp}/fixedValues/userDefinedScalars/scalar[scalarID="{sid}"]/value') for sid, _name in scalars}
    fixed['species'] = _species_fixed(db, xp, primary, m)
    out['sources'], out['fixed_values'] = sources, fixed
    out['fv_models'] = _read_fv_models(db, czid, rname)
    return out


# ------------------------------------------------------------------ choices and shape
def _zone_types(db, ctx) -> tuple:
    from .policy import zone_type_visible                              # the view's policy (no view import)
    stored = _text(db, ctx['xpath'] + '/zoneType', None)
    avail = zone_type_visible(ctx['region'])
    offered = ['none']
    keys = (('mrf', 'mrf'),) if ctx['is_region'] else (('mrf', 'mrf'), ('porous', 'porous'),
                                                        ('actuatorDisk', 'actuatorDisk'))
    for value, key in keys:
        if avail[key] or value == stored:
            offered.append(value)
    return tuple(offered)


def _same_state_materials(rname, materials) -> list:
    """The single-phase material combo's list (materials_widget._sameStateMaterials)."""
    from foamflow.base.material.material import Phase
    from foamflow.coredb.region_db import RegionDB
    try:
        if RegionDB.isMultiRegion():
            return list(materials)
        from foamflow.openfoam.solver import is_structural_solid
        solid = is_structural_solid()
    except Exception:                                  # noqa: BLE001 - the combo lists everything
        return list(materials)
    return [row for row in materials if (row[3] == Phase.SOLID.value) == solid]


def _all_materials() -> set:
    """Every material of the project (a material not in the combo is not offered, not unknown)."""
    from foamflow.coredb.material_db import MaterialDB
    return {row[0] for row in MaterialDB.getMaterials()}


def _material_choices(rname, m, stored) -> set:
    from foamflow.coredb.material_db import MaterialDB
    if m['multiphase']:
        return {row[0] for row in MaterialDB.getMaterials()}
    rows = MaterialDB.getMaterials() if m['species'] else MaterialDB.getMaterials('nonmixture')
    return {row[0] for row in _same_state_materials(rname, rows)} | {stored}


def _str_or_number(value) -> bool:
    return isinstance(value, str) or (isinstance(value, (int, float)) and not isinstance(value, bool))


def _shape(value, template, path, errors):
    """``value`` against ``template`` (the answer of get): unknown keys, types."""
    if isinstance(template, dict):
        if not isinstance(value, dict):
            errors.append(FieldError(path, 'wrong_type', 'an object'))
            return
        for key, item in value.items():
            key = str(key)
            if key not in template:
                hidden = key in _CONDITIONAL_KEYS.get(path, ())
                errors.append(FieldError(f'{path}.{key}', 'not_applicable' if hidden else 'unknown_field',
                                         _CONDITIONAL_REASONS.get(key, 'not shown for this zone') if hidden else 'not a setting of this zone'))  # noqa: E501
            else:
                _shape(item, template[key], f'{path}.{key}', errors)
        return
    leaf = path.rsplit('.', 1)[-1]
    if leaf in ('piecewise_linear',):
        ok = value is None or (isinstance(value, (list, tuple)) and len(value) == 2
                               and all(_str_or_number(v) for v in value))
    elif leaf == 'polynomial':
        ok = value is None or _str_or_number(value)
    elif leaf == 'table':
        ok = isinstance(value, (list, tuple)) and all(
            isinstance(r, (list, tuple)) and len(r) == 2 and all(_str_or_number(v) for v in r) for r in value)
    elif leaf == 'field_values':
        ok = isinstance(value, (list, tuple)) and all(
            isinstance(r, dict) and set(r) <= {'field', 'type', 'value'} and 'field' in r
            and all(isinstance(r.get(k, ''), str) for k in ('field', 'type', 'value')) for r in value)
    elif leaf == 'surface_tensions':
        ok = isinstance(value, (list, tuple)) and all(
            isinstance(r, (list, tuple)) and len(r) == 3 and isinstance(r[0], str) and isinstance(r[1], str)
            and _str_or_number(r[2]) for r in value)
    elif leaf == 'secondary_materials':
        ok = isinstance(value, (list, tuple)) and all(isinstance(v, str) for v in value)
    elif leaf == 'zones':
        ok = isinstance(value, (list, tuple)) and all(
            isinstance(z, dict) and set(z) <= {'name', 'coordinate_system'} and isinstance(z.get('name', ''), str)
            for z in value)
        if ok:
            for i, z in enumerate(value):
                if 'coordinate_system' in z:
                    _shape(z['coordinate_system'], template[0]['coordinate_system'] if template else
                           _CS_TEMPLATE, f'{path}[{i}].coordinate_system', errors)
    elif isinstance(template, bool):
        ok = isinstance(value, bool)
    elif isinstance(template, list):
        ok = isinstance(value, (list, tuple)) and len(value) == len(template)
        if ok:
            for axis, item in zip(XYZ, value):
                if not _str_or_number(item):
                    errors.append(FieldError(f'{path}.{axis}', 'wrong_type', 'a number or text'))
            return
    else:
        ok = _str_or_number(value)
    if not ok:
        errors.append(FieldError(path, 'wrong_type', 'not the shape this setting takes'))


# keys a zone shows only in some cases (read() leaves them out otherwise): not_applicable, not unknown_field
_CONDITIONAL_KEYS = {'settings': ('region', 'porous', 'actuator_disk'), 'settings.sources': ('mass', 'energy'),
                     'settings.fixed_values': ('temperature',), 'settings.region': ('solid_transport',)}  # AB1-A1
ZONE_TYPES = ('none', 'mrf', 'porous', 'actuatorDisk')

_CS_TEMPLATE = {'origin': ['', '', ''], 'rotation_type': '', 'e3': ['', '', ''], 'e1': ['', '', '']}


def _strings(value):
    """Numbers given for text fields are stored as their text."""
    if isinstance(value, dict):
        return {k: _strings(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_strings(v) for v in value]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return value


def _merge(base, over):
    """``over`` on ``base``: objects merge key by key, anything else replaces."""
    if isinstance(base, dict) and isinstance(over, dict):
        out = dict(base)
        for k, v in over.items():
            out[k] = _merge(base.get(k), v) if k in base else v
        return out
    return _copy.deepcopy(over)


def _choice_errors(s, ctx, zone_types, m, materials, stored=None, existing_materials=()) -> list:
    errors = []

    def check(path, value, allowed, exists=()):
        if value not in allowed:
            hidden = value in exists          # a choice that exists but is not offered here (decision 1)
            errors.append(FieldError(path, 'not_applicable' if hidden else 'not_a_choice',
                                     f'not offered here; one of {sorted(allowed)}' if hidden
                                     else f'one of {sorted(allowed)}'))

    def kept(value, stored_value, allowed):
        # API_CONVENTIONS 4.4: the stored value, sent back unchanged, is accepted
        return tuple(allowed) + ((stored_value,) if stored_value is not None and value == stored_value else ())

    stored = stored or {}
    check('settings.zone_type', s['zone_type'], zone_types, ZONE_TYPES)
    check('settings.mrf.speed_function.type', s['mrf']['speed_function']['type'],
          kept(s['mrf']['speed_function']['type'],
               ((stored.get('mrf') or {}).get('speed_function') or {}).get('type'), ('constant', 'table')))
    if not ctx['is_region']:
        p = s['porous']
        check('settings.porous.model', p['model'], POROUS_MODELS)
        check('settings.porous.axes_order', p['axes_order'], AXES_ORDERS)
        check('settings.actuator_disk.disk_model', s['actuator_disk']['disk_model'], DISK_MODELS)
    profiles = PROFILES if m['transient'] else ('constant',)
    src = s['sources']
    variables = [(k, src[k]) for k in ('mass', 'energy') if k in src]
    variables += [(f'materials.{k}', v) for k, v in src['materials'].items()]
    variables += [(f'scalars.{k}', v) for k, v in src['scalars'].items()]
    for key, v in variables:
        check(f'settings.sources.{key}.unit', v['unit'], UNITS)
        check(f'settings.sources.{key}.specification', v['specification'], profiles, PROFILES)
    check('settings.sources.momentum.unit', src['momentum']['unit'], UNITS)
    for key, v in src['turbulence'].items():
        check(f'settings.sources.turbulence.{key}.unit', v['unit'], UNITS)
    fv = s['fv_models']
    check('settings.fv_models.mass_source.rate.type', fv['mass_source']['rate']['type'], RATE_TYPES)
    check('settings.fv_models.mass_source.selection.mode', fv['mass_source']['selection']['mode'], SELECTION_MODES)
    check('settings.fv_models.acceleration.ramp', fv['acceleration']['ramp'],
          kept(fv['acceleration']['ramp'],
               ((stored.get('fv_models') or {}).get('acceleration') or {}).get('ramp'), RAMPS))
    if ctx['is_region']:
        r = s['region']
        check('settings.region.material', r['material'], materials, existing_materials)
        for i, mid in enumerate(r.get('secondary_materials', ())):
            check(f'settings.region.secondary_materials[{i}]', mid, materials, existing_materials)
        st = r.get('solid_transport')
        if st is not None:
            check('settings.region.solid_transport.model', st['model'], SOLID_MODELS)
            for path, cs in [('coordinate_system', st['coordinate_system'])] + [
                    (f'zones[{i}].coordinate_system', z.get('coordinate_system', _DEFAULT_CS))
                    for i, z in enumerate(st['zones'])]:
                check(f'settings.region.solid_transport.{path}.rotation_type', cs['rotation_type'], ROTATION_TYPES)
    return errors


_DEFAULT_CS = {'origin': ['0', '0', '0'], 'rotation_type': 'axes', 'e3': ['0', '0', '1'], 'e1': ['1', '0', '0']}


def _field_value_errors(s, stored) -> list:
    errors = []
    for model in ('volume_source', 'mass_source'):
        allowed = set(SOURCE_TYPES) | {e['type'] for e in stored['fv_models'][model]['field_values']}
        for i, row in enumerate(s['fv_models'][model]['field_values']):
            if row.get('type', SOURCE_TYPES[0]) not in allowed:
                errors.append(FieldError(f'settings.fv_models.{model}.field_values[{i}].type', 'not_a_choice',
                                         f'one of {sorted(allowed)}'))
    return errors


# ------------------------------------------------------------------ writing (the dialog's order)
def _write_optional_leaf(db, parent, tag, text, label):
    text = (text or '').strip()
    path = f'{parent}/{tag}'
    if db.exists(path):
        db.setValue(path, text, label)
    elif text:
        db.addElementFromString(parent, f'<{tag} {NS}>{escape(text)}</{tag}>')


def _batchable(text, name):
    """BatchableFloatEdit.validate: the default of a batch parameter, or None."""
    from foamflow.coredb.batch_parameter_db import BatchParametersDB
    from foamflow_core.validation import validateFloat
    t = text.strip()
    if t.startswith('$'):
        if len(t) < 2:
            raise ValueError(f'{name} - Invalid Batch Parameter')
        try:
            value = BatchParametersDB.defaultValue(t[1:])
            validateFloat(value, name, None, None, True, True)
        except LookupError:
            raise ValueError(f'{name} - Invalid Batch Parameter')
        except ValueError as e:
            raise ValueError(f'Invalid default value has been assigned to the batch parameter.\n({str(e)})')
        return value
    validateFloat(t, name, None, None, True, True)
    return None


def _write_mrf(db, zone, mrf, at):
    from foamflow.base.base import BatchableNumber, Function1Scalar, Function1ScalarRow
    from foamflow.base.constants import Function1Type
    from foamflow.coredb.configurations import ConfigurationException
    xp = zone + '/mrf'
    at[0] = 'settings.mrf.rotating_speed'
    db.setValue(xp + '/rotatingSpeed', mrf['rotating_speed'], 'Rotating Speed')
    for key, tag, label in (('origin', 'rotationAxisOrigin', 'Rotating-Axis Origin'),
                            ('direction', 'rotationAxisDirection', 'Rotating-Axis Direction')):
        for axis, value in zip(XYZ, mrf[key]):
            at[0] = f'settings.mrf.{key}.{axis}'
            db.setValue(f'{xp}/{tag}/{axis}', value, f'{label} {axis.upper()}')
    fn, fn_xpath = mrf['speed_function'], xp + '/rotatingSpeedFunction'
    at[0] = 'settings.mrf.speed_function'
    if fn['enabled'] and fn['type'] not in ('constant', 'table'):
        return              # a stored function the dialog does not offer: kept until the user changes it (4.4)
    if fn['enabled']:
        name = 'Time-varying speed'
        data = Function1Scalar(type=Function1Type(fn['type']))
        try:
            if fn['type'] == 'constant':
                data.constant = BatchableNumber(fn['constant'], _batchable(fn['constant'], name))
            elif not fn['table']:
                raise ValueError(f'{name}: the table needs at least one row (use Show/Edit).')
        except ValueError as e:
            raise ConfigurationException(str(e))
        if fn['type'] == 'table':
            data.table = [Function1ScalarRow(str(t), str(v)) for t, v in fn['table']]
        element = data.toElement('rotatingSpeedFunction')
        if db.exists(fn_xpath):
            db.replaceElement(fn_xpath, element)
        else:
            db.addElement(xp, element)
    elif db.exists(fn_xpath):
        db.removeElement(fn_xpath)


def _refuse_duplicate_entry_name(db, xp, text):
    """AUD-140: two porous zones of one region sharing an entry name."""
    from foamflow.coredb.cell_zone_db import CellZoneDB
    from foamflow.coredb.configurations import ConfigurationException
    for rname in db.getRegions():
        zones = [CellZoneDB.getXPath(czid) + '/porous' for czid, _n in db.getCellZones(rname)]
        if xp not in zones:
            continue
        for other in zones:
            if other == xp or not db.exists(other + '/entryName'):
                continue
            if (db.getValue(other + '/entryName') or '').strip() == text:
                raise ConfigurationException(
                    f'The porosity entry name "{text}" is already used by another zone of this region.')


def _write_porous(db, zone, p, at):
    xp = zone + '/porous'
    at[0] = 'settings.porous.entry_name'
    text = p['entry_name'].strip()
    if not text:
        if db.exists(xp + '/entryName'):
            db.setValue(xp + '/entryName', '')
    else:
        _refuse_duplicate_entry_name(db, xp, text)
        if not db.exists(xp + '/entryName'):
            db.addElementFromString(xp, f'<entryName {NS}>{escape(text)}</entryName>')
        else:
            db.setValue(xp + '/entryName', text)
    at[0] = 'settings.porous.field_names'
    _write_optional_leaf(db, xp, 'fieldNames', p['field_names'], 'Porosity Field Names')

    def put(tag, value, inner=None):
        path = xp + '/' + tag
        if db.exists(path):
            if inner is None:
                db.setValue(path, value)
            return
        db.addElementFromString(xp, f'<{tag} {NS}>{inner if inner is not None else escape(value)}</{tag}>')
    at[0] = 'settings.porous.coordinate_system_name'
    name = p['coordinate_system_name'].strip()
    if name or db.exists(xp + '/coordinateSystemName'):
        put('coordinateSystemName', name)
    at[0] = 'settings.porous.axes_order'
    if p['axes_order'] != 'e1e2' or db.exists(xp + '/axesOrder'):
        put('axesOrder', p['axes_order'])
    at[0] = 'settings.porous.direction3'          # FA-A04-15: a blank direction 3 clears the stored vector
    comps = [c.strip() for c in p['direction3']]
    if not any(comps) and db.exists(xp + '/direction3Vector'):
        db.removeElement(xp + '/direction3Vector')
    if all(comps):
        if db.exists(xp + '/direction3Vector'):
            for axis, v in zip(XYZ, comps):
                db.setValue(f'{xp}/direction3Vector/{axis}', v)
        else:
            put('direction3Vector', '', ''.join(f'<{a}>{escape(v)}</{a}>' for a, v in zip(XYZ, comps)))
    at[0] = 'settings.porous.model'
    model = p['model']
    db.setValue(xp + '/model', model, 'Porous Zone Model')

    def vector(key, suffix, values, label):
        for axis, value in zip(XYZ, values):
            at[0] = f'settings.porous.{key}.{axis}'
            db.setValue(f'{xp}{suffix}/{axis}', value, f'{label} {axis.upper()}')
    if model == 'darcyForchheimer':
        d = p['darcy']
        vector('darcy.origin', '/darcyForchheimer/origin', d['origin'], 'Darcy Origin')
        vector('darcy.direction1', '/darcyForchheimer/direction1Vector', d['direction1'], 'Direction-1 Vector')
        vector('darcy.direction2', '/darcyForchheimer/direction2Vector', d['direction2'], 'Direction-2 Vector')
        vector('darcy.viscous', '/darcyForchheimer/viscousResistanceCoefficient', d['viscous'],
               'Viscous Resistance Coefficient')
        vector('darcy.inertial', '/darcyForchheimer/inertialResistanceCoefficient', d['inertial'],
               'Inertial Resistance Coefficient')
    elif model == 'fixedCoeff':
        f = p['fixed_coeff']
        vector('fixed_coeff.alpha', '/fixedCoeff/alpha', f['alpha'], 'Fixed Coefficient Alpha')
        vector('fixed_coeff.beta', '/fixedCoeff/beta', f['beta'], 'Fixed Coefficient Beta')
        at[0] = 'settings.porous.fixed_coeff.rho_ref'
        db.setValue(xp + '/fixedCoeff/rhoRef', f['rho_ref'], 'Reference Density')
        vector('fixed_coeff.origin', '/fixedCoeff/origin', f['origin'], 'Fixed Coefficient Origin')
        vector('fixed_coeff.direction1', '/fixedCoeff/direction1Vector', f['direction1'],
               'Fixed Coefficient Direction-1')
        vector('fixed_coeff.direction2', '/fixedCoeff/direction2Vector', f['direction2'],
               'Fixed Coefficient Direction-2')
    elif model in ('powerLaw', 'solidification'):
        key, fields = ('power_law', POWER_LAW) if model == 'powerLaw' else ('solidification', SOLIDIFICATION)
        values = _porous_block_values(model, key, fields, p, at)   # FF-H1358: C0 / C1 required (EOF)
        at[0] = f'settings.porous.{key}'
        if not db.exists(f'{xp}/{model}'):
            inner = ''.join(f'<{t}>{escape(v)}</{t}>' for t, v in values.items())
            db.addElementFromString(xp, f'<{model} {NS}>{inner}</{model}>')
            return
        for tag, value in values.items():
            at[0] = f'settings.porous.{key}.{tag}'
            path = f'{xp}/{model}/{tag}'
            if db.exists(path):
                db.setValue(path, value, f'Porosity {model} {tag}')
            else:
                db.addElementFromString(f'{xp}/{model}', f'<{tag} {NS}>{escape(value)}</{tag}>')


def _write_actuator(db, zone, a, at):
    from foamflow.coredb.libdb import RefusedValue
    xp = zone + '/actuatorDisk'
    at[0] = 'settings.actuator_disk.field_names'
    _write_optional_leaf(db, xp, 'fieldNames', a['field_names'], 'Actuator Disk Field Names')
    radial = a['disk_model'] == 'radialActuationDisk'
    at[0] = 'settings.actuator_disk.radial_coeffs'
    if radial and (coeffs := radial_coeffs(a['radial_coeffs'])) is None:  # FF-H1317: FixedList<scalar, 3>
        raise RefusedValue('Radial Coefficients need exactly three numbers (c0 c1 c2).', xp + '/radialCoeffs')
    at[0] = 'settings.actuator_disk.disk_model'
    _write_optional_leaf(db, xp, 'diskModel', 'radialActuationDisk' if radial else '', 'Disk Model')
    at[0] = 'settings.actuator_disk.radial_coeffs'
    _write_optional_leaf(db, xp, 'radialCoeffs', ' '.join(coeffs) if radial else '', 'Radial Coefficients')
    for axis, value in zip(XYZ, a['direction']):
        at[0] = f'settings.actuator_disk.direction.{axis}'
        db.setValue(f'{xp}/diskDirection/{axis}', value, f'Disk Direction {axis.upper()}')
    for key, tag, label in (('power_coefficient', 'powerCoefficient', 'Power Coefficient'),
                            ('thrust_coefficient', 'thrustCoefficient', 'Thrust Coefficient'),
                            ('disk_area', 'diskArea', 'Disk Area')):
        at[0] = f'settings.actuator_disk.{key}'
        db.setValue(f'{xp}/{tag}', a[key], label)
    for axis, value in zip(XYZ, a['upstream_point']):
        at[0] = f'settings.actuator_disk.upstream_point.{axis}'
        db.setValue(f'{xp}/upstreamPoint/{axis}', value, f'Upstream Point {axis.upper()}')


def _write_variable(db, xpath, title, v, field, at):
    """VariableSourceWidget.updateDB."""
    at[0] = field
    if not v['enabled']:
        db.setAttribute(xpath, 'disabled', 'true')
        return
    db.setAttribute(xpath, 'disabled', 'false')
    db.setValue(xpath + '/unit', v['unit'], f'{title} Unit')
    spec = v['specification']
    db.setValue(xpath + '/specification', spec, f'{title} Specification')
    if spec == 'constant':
        at[0] = field + '.constant'
        db.setValue(xpath + '/constant', v['constant'], title)
    elif spec == 'piecewiseLinear':
        at[0] = field + '.piecewise_linear'
        if v['piecewise_linear'] is not None:
            db.setValue(xpath + '/piecewiseLinear/t', v['piecewise_linear'][0], f'{title} Piecewise Linear')
            db.setValue(xpath + '/piecewiseLinear/v', v['piecewise_linear'][1], f'{title} Piecewise Linear')
        else:
            t = (db.getValue(xpath + '/piecewiseLinear/t') or '').strip()
            values = (db.getValue(xpath + '/piecewiseLinear/v') or '').strip()
            if not db.getValue(xpath + '/piecewiseLinear/t') or (t in ('', '0') and values in ('', '0')):  # FA-A04-14
                raise _Refused(field + '.piecewise_linear', 'missing', f'Edit {title} Piecewise Linear Values.')
    elif spec == 'polynomial':
        at[0] = field + '.polynomial'
        if v['polynomial'] is not None:
            db.setValue(xpath + '/polynomial', v['polynomial'], f'{title} Polynomial')
        elif not db.getValue(xpath + '/polynomial'):
            raise _Refused(field + '.polynomial', 'missing', f'Edit {title} Polynomial Values.')
    at[0] = field + '.implicit'
    text = v['implicit'].strip()
    path = xpath + '/implicit'
    if db.exists(path):
        db.setValue(path, text or '0', f'{title} Implicit')
    elif text:
        db.addElementFromString(xpath, f'<implicit {NS}>{escape(text)}</implicit>')


def _write_momentum(db, xpath, v, at):
    """VectorSourceWidget.updateDB."""
    title = 'Momentum'
    at[0] = 'settings.sources.momentum'
    if not v['enabled']:
        db.setAttribute(xpath, 'disabled', 'true')
        texts = [t.strip() for t in v['value']]
        try:
            [float(t) for t in texts]
        except ValueError:
            return
        db.setValue(xpath + '/unit', v['unit'])
        for axis, text in zip(XYZ, texts):
            db.setValue(f'{xpath}/constant/{axis}', text)
        return
    db.setAttribute(xpath, 'disabled', 'false')
    db.setValue(xpath + '/unit', v['unit'], f'{title} Unit')
    for axis, text in zip(XYZ, v['value']):
        at[0] = f'settings.sources.momentum.value.{axis}'
        db.setValue(f'{xpath}/constant/{axis}', text, f'{title} {axis.upper()}')


def _write_constant_source(db, xpath, title, v, field, at):
    """ConstantSourceWidget.updateDB."""
    at[0] = field
    if v['enabled']:
        db.setAttribute(xpath, 'disabled', 'false')
        db.setValue(xpath + '/unit', v['unit'], f'{title} Unit')
        db.setValue(xpath + '/constant', v['value'], title)
    else:
        db.setAttribute(xpath, 'disabled', 'true')


def _write_fixed(db, xpath, title, v, field, at):
    """FixedValueWidget.updateDB."""
    at[0] = field
    if v['enabled']:
        db.setAttribute(xpath, 'disabled', 'false')
        db.setValue(xpath, v['value'], title)
    else:
        db.setAttribute(xpath, 'disabled', 'true')


def _fraction_xml(text) -> str:
    text = (text or '').strip()
    if not text:
        return ''
    return f'<volumeFraction>{float(text)!r}</volumeFraction>'


def _write_field_values(db, base, rows):
    while db.exists(base + '/fieldSource'):
        db.removeElement(base + '/fieldSource')
    for row in rows:
        field = row.get('field', '').strip()
        if field:
            db.addElementFromString(
                base, f'<fieldSource {NS} field={quoteattr(field)} '
                      f'type={quoteattr(row.get("type", SOURCE_TYPES[0]))}>{escape(row.get("value", "").strip())}'
                      f'</fieldSource>')


def _write_fv_models(db, zone, fv, at):
    """CellZoneConditionDialog._writeCellZoneFvModels."""
    import foamflow.coredb.libdb as xml
    from foamflow.coredb.libdb import RefusedValue
    xp = zone + '/fvModels'
    at[0] = 'settings.fv_models.volume_blockage'
    parent = db.getElement(xp + '/volumeBlockages')
    parent.clear()
    for key, entry in (('volume_blockage', 'volumeBlockage'), ('solid_blockage', 'solidBlockage')):
        at[0] = f'settings.fv_models.{key}.fraction'
        b = fv[key]
        if b['enabled']:
            parent.append(xml.createElement(
                f'<volumeBlockage {NS} disabled="false">'
                f'<entryName>{entry}</entryName><volumePhase>{b["phase"]}</volumePhase>'
                f'{_fraction_xml(b["fraction"])}</volumeBlockage>'))
    ste, vol, mass = fv['solid_thermal_equilibrium'], fv['volume_source'], fv['mass_source']
    at[0] = 'settings.fv_models.solid_thermal_equilibrium'
    db.setAttribute(xp + '/solidThermalEquilibrium', 'disabled', 'false' if ste['enabled'] else 'true')
    db.setValue(xp + '/solidThermalEquilibrium/solidPhase', ste['phase'], 'Solid Phase')
    at[0] = 'settings.fv_models.volume_source'
    db.setAttribute(xp + '/volumeSource', 'disabled', 'false' if vol['enabled'] else 'true')
    at[0] = 'settings.fv_models.volume_source.cell_zone'
    db.setValue(xp + '/volumeSource/cellZone', vol['cell_zone'], 'Source Cell Zone')
    at[0] = 'settings.fv_models.volume_source.flow_rate'
    db.setValue(xp + '/volumeSource/volumetricFlowRate', vol['flow_rate'], 'Volumetric Flow Rate')
    at[0] = 'settings.fv_models.volume_source.field_values'
    _write_field_values(db, xp + '/volumeSource', vol['field_values'])
    at[0] = 'settings.fv_models.volume_source.field_names'
    _write_optional_leaf(db, xp + '/volumeSource', 'fieldNames', vol['field_names'], 'Volume Source Field Names')
    at[0] = 'settings.fv_models.mass_source'
    db.setAttribute(xp + '/massSource', 'disabled', 'false' if mass['enabled'] else 'true')
    at[0] = 'settings.fv_models.mass_source.phase'
    db.setValue(xp + '/massSource/phase', mass['phase'], 'Mass Source Phase')
    base, rate = xp + '/massSource/massFlowRate', mass['rate']
    for key, path, value, label in (
            ('type', '/type', rate['type'], 'Mass Flow Rate Type'),
            ('constant', '/constant', rate['constant'], 'Mass Flow Rate'),
            ('square.amplitude', '/square/amplitude', rate['square']['amplitude'], 'Amplitude'),
            ('square.frequency', '/square/frequency', rate['square']['frequency'], 'Frequency'),
            ('square.level', '/square/level', rate['square']['level'], 'Level'),
            ('square.markSpace', '/square/markSpace', rate['square']['markSpace'], 'Mark/Space'),
            ('scale.start', '/scale/start', rate['scale']['start'], 'Start'),
            ('scale.duration', '/scale/duration', rate['scale']['duration'], 'Duration'),
            ('scale.value', '/scale/value', rate['scale']['value'], 'Value')):
        at[0] = f'settings.fv_models.mass_source.rate.{key}'
        db.setValue(base + path, value, label)
    at[0] = 'settings.fv_models.mass_source.field_names'
    _write_optional_leaf(db, xp + '/massSource', 'fieldNames', mass['field_names'], 'Mass Source Field Names')
    sel = mass['selection']
    at[0] = 'settings.fv_models.mass_source.selection.mode'
    db.setValue(xp + '/massSource/cellZoneType', sel['mode'], 'Cell Zone Selection')
    for axis, value in zip(XYZ, sel['point']):
        at[0] = f'settings.fv_models.mass_source.selection.point.{axis}'
        db.setValue(f'{xp}/massSource/point/{axis}', value, f'Point {axis.upper()}')
    at[0] = 'settings.fv_models.mass_source.field_values'
    _write_field_values(db, xp + '/massSource', mass['field_values'])
    # GAP-V04-1: the acceleration fvModel
    acc, path = fv['acceleration'], xp + '/acceleration'
    at[0] = 'settings.fv_models.acceleration'
    if not db.exists(path):
        if not acc['enabled']:
            return
        db.addElementFromString(xp, (
            f'<acceleration {NS} disabled="true"><velocity>0 0 0</velocity>'
            '<rampType>constant</rampType><rampStart>0</rampStart><rampDuration>0</rampDuration></acceleration>'))
    components = [c.strip() for c in acc['velocity']]
    ramp = acc['ramp'] or 'constant'
    start = acc['ramp_start'].strip() or '0'
    duration = acc['ramp_duration'].strip() or '0'
    if acc['enabled']:
        try:
            [float(c) for c in components]
            if ramp != 'constant':
                float(start)
                if float(duration) <= 0:
                    raise ValueError
        except ValueError:
            raise RefusedValue('Acceleration needs a numeric target velocity and, '
                               'with a ramp, a start and a positive duration.', path)
    db.setAttribute(path, 'disabled', 'false' if acc['enabled'] else 'true')
    db.setValue(path + '/velocity', ' '.join(c or '0' for c in components), 'Target Velocity')
    db.setValue(path + '/rampType', ramp, 'Velocity Ramp')
    db.setValue(path + '/rampStart', start, 'Ramp Start')
    db.setValue(path + '/rampDuration', duration, 'Ramp Duration')
    _write_optional_leaf(db, path, 'UName', acc['u_name'], 'Acceleration Velocity Field')


def _cs_xml(cs) -> str:
    def vec(tag, values):
        x, y, z = (v.strip() or '0' for v in values)
        return f'<{tag}><x>{x}</x><y>{y}</y><z>{z}</z></{tag}>'
    out = vec('origin', cs['origin']) + f'<rotationType>{cs["rotation_type"]}</rotationType>'
    if cs['rotation_type'] == 'axes':
        out += vec('e1', cs['e1'])
    return out + vec('e3', cs['e3'])


def _write_solid_transport(db, rname, st):
    """SolidTransportWidget.updateDB."""
    from foamflow.coredb.region_db import RegionDB
    rxpath = RegionDB.getXPath(rname)
    xpath = rxpath + '/solidTransport'
    text = None
    if st['model']:
        text = f'<solidTransport {NS}><model>{st["model"]}</model>'
        if st['model'] == 'anisotropic':
            text += f'<boundaryAligned>{"true" if st["boundary_aligned"] else "false"}</boundaryAligned>'
            text += f'<coordinateSystem>{_cs_xml(st["coordinate_system"])}</coordinateSystem>'
            for z in st['zones']:
                name = z.get('name', '').strip()
                if name:
                    text += (f'<zone><name>{name}</name><coordinateSystem>'
                             f'{_cs_xml(_merge(_DEFAULT_CS, z.get("coordinate_system", {})))}'
                             f'</coordinateSystem></zone>')
        text += '</solidTransport>'
    if db.exists(xpath):
        db.removeElement(xpath)
    if text is not None:
        db.addElementFromString(rxpath, text)


def _write(db, ctx, s, m, at) -> list:
    """CellZoneConditionDialog._accept, in its order; the validator's errors."""
    from foamflow.coredb.cell_zone_db import CellZoneDB
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    from foamflow.coredb.surface_tension_db import SurfaceTensionDB
    from foamflow.openfoam.solid_phase_preflight import zoneSolidPhaseError
    from foamflow.openfoam.validation.cell_zone_conditions_validator import CellZoneConditionsValidator
    xp, rname = ctx['xpath'], ctx['region']
    primary, secondaries = _materials_of(db, ctx, s.get('region'))
    if ctx['is_region']:
        r = s['region']
        at[0] = 'settings.region.material'
        RegionDB.updateMaterials(rname, primary, secondaries)
        if m['multiphase']:
            sf_xpath = RegionDB.getXPath(rname) + '/phaseInteractions/surfaceTensions'
            for mid1, mid2, value in r['surface_tensions']:
                at[0] = 'settings.region.surface_tensions'
                SurfaceTensionDB.ensure(db, rname, mid1, mid2)
                db.setValue(f'{sf_xpath}/surfaceTension[mid="{mid1}"][mid="{mid2}"]/value', value, 'Surface Tension')
        if 'solid_transport' in r:
            at[0] = 'settings.region.solid_transport'
            _write_solid_transport(db, rname, r['solid_transport'])
    at[0] = 'settings.zone_type'
    db.setValue(xp + '/zoneType', s['zone_type'], 'Cell Zone Type')
    if s['zone_type'] == 'mrf':
        _write_mrf(db, xp, s['mrf'], at)
    elif s['zone_type'] == 'porous':
        _write_porous(db, xp, s['porous'], at)
    elif s['zone_type'] == 'actuatorDisk':
        _write_actuator(db, xp, s['actuator_disk'], at)
    src, fixed = s['sources'], s['fixed_values']
    if 'mass' in src:
        _write_variable(db, xp + '/sourceTerms/mass', 'Mass', src['mass'], 'settings.sources.mass', at)
    species = _species(primary)
    material_xpath = xp + '/sourceTerms/materials/materialSource[material="{}"]'
    if m['multiphase']:
        for mid in secondaries:
            _write_variable(db, material_xpath.format(mid), MaterialDB.getName(mid), src['materials'][mid],
                            f'settings.sources.materials.{mid}', at)
    for mid, name in species.items():
        _write_variable(db, material_xpath.format(mid), name, src['materials'][mid],
                        f'settings.sources.materials.{mid}', at)
    _write_momentum(db, xp + '/sourceTerms/momentum', src['momentum'], at)
    if 'energy' in src:
        _write_variable(db, xp + '/sourceTerms/energy', 'Energy', src['energy'], 'settings.sources.energy', at)
    fields = _turbulence_fields()
    for f in fields:
        _write_constant_source(db, f'{xp}/sourceTerms/{f.xpathName}', f'{f.name()}, {f.symbol}',
                               src['turbulence'][f.xpathName], f'settings.sources.turbulence.{f.xpathName}', at)
    scalars = db.getUserDefinedScalarsInRegion(rname)
    for sid, name in scalars:
        _write_variable(db, f'{xp}/sourceTerms/userDefinedScalars/scalarSource[scalarID="{sid}"]', name,
                        src['scalars'][str(sid)], f'settings.sources.scalars.{sid}', at)
    v, path = fixed['velocity'], xp + '/fixedValues/velocity'
    at[0] = 'settings.fixed_values.velocity'
    if v['enabled']:
        db.setAttribute(path, 'disabled', 'false')
        for key, tag, label in (('x', '/velocity/x', 'X-Velocity'), ('y', '/velocity/y', 'Y-Velocity'),
                                ('z', '/velocity/z', 'Z-Velocity'), ('relaxation', '/relaxation', 'relaxation')):
            at[0] = f'settings.fixed_values.velocity.{key}'
            db.setValue(path + tag, v[key], label)
    else:
        db.setAttribute(path, 'disabled', 'true')
    if 'temperature' in fixed:
        _write_fixed(db, xp + '/fixedValues/temperature', 'Temperature', fixed['temperature'],
                     'settings.fixed_values.temperature', at)
    for f in fields:
        _write_fixed(db, f'{xp}/fixedValues/{f.xpathName}', f'{f.name()}, {f.symbol}',
                     fixed['turbulence'][f.xpathName], f'settings.fixed_values.turbulence.{f.xpathName}', at)
    for sid, name in scalars:
        _write_fixed(db, f'{xp}/fixedValues/userDefinedScalars/scalar[scalarID="{sid}"]/value', name,
                     fixed['scalars'][str(sid)], f'settings.fixed_values.scalars.{sid}', at)
    if m['species'] and species:
        mixture = MaterialDB.getName(primary)
        for mid, name in species.items():
            _write_fixed(db, f'{xp}/fixedValues/species/mixture[mid="{primary}"]/specie[mid="{mid}"]/value',
                         f'{mixture}.{name}', fixed['species'][mid], f'settings.fixed_values.species.{mid}', at)
    _write_fv_models(db, xp, s['fv_models'], at)
    at[0] = 'settings'
    ste = s['fv_models']['solid_thermal_equilibrium']
    error = _refuse_unavailable_fv_models(rname, s['fv_models'], at) or zoneSolidPhaseError(ctx['name'], rname, ste['enabled'], ste['phase'])  # noqa: E501 FF-0802
    return CellZoneConditionsValidator.validate_zone(ctx['czid'], db) + ([error] if error else [])


# ------------------------------------------------------------------ operations
def get(czid) -> dict:
    from foamflow.coredb import coredb
    return read(coredb.CoreDB(), czid)


def _seed_speed(s, settings):
    """Ticking "Time-varying speed" on a zone without a stored function
    seeds a blank constant from the rotating speed (rpm -> rad/s)."""
    fn = s['mrf']['speed_function']
    given = ((settings.get('mrf') or {}).get('speed_function') or {})
    if fn['enabled'] and 'constant' not in given and not str(fn['constant']).strip():
        try:
            rad = float(s['mrf']['rotating_speed']) * 2.0 * math.pi / 60.0
        except ValueError:
            rad = 0.0
        fn['constant'] = f'{rad:.10g}'


def set_(czid, settings: dict = None) -> dict:
    from foamflow.coredb import coredb
    from foamflow.coredb.configurations import ConfigurationException
    from foamflow.coredb.libdb import DocumentInvalid, ValueException, dbErrorToMessage
    settings = dict(settings or {})
    settings.pop('zone', None)                          # read only
    db = coredb.CoreDB()
    ctx = _context(db, czid)
    m = _models()
    stored = read(db, czid)
    errors = []
    region = None
    if ctx['is_region'] and isinstance(settings.get('region'), dict):
        _shape(settings['region'], shaped := _region_template(db, ctx['region'], stored['region'], settings['region']), 'settings.region', errors)  # noqa: E501 AB1-A1
        if not errors:
            region = _merge(shaped, _strings(settings['region']))
            if region['material'] != stored['region']['material'] or \
                    region.get('secondary_materials') != stored['region'].get('secondary_materials'):
                region = _regionWithPairs(region, stored['region'], settings['region'])
    template = read(db, czid, region) if region is not None else stored
    rest = {k: v for k, v in settings.items() if k != 'region' or not ctx['is_region']}
    _shape(rest, template, 'settings', errors)
    if errors:
        raise ValidationFailed(errors=errors)
    s = _merge(template, _strings(rest))
    if region is not None:
        s['region'] = region
    _seed_speed(s, settings)
    materials = _material_choices(ctx['region'], m, stored['region']['material']) if ctx['is_region'] else set()
    errors = _choice_errors(s, ctx, _zone_types(db, ctx), m, materials, stored,
                            _all_materials() if ctx['is_region'] else ()) + _field_value_errors(s, stored)
    if errors:
        raise ValidationFailed(errors=errors)
    at = ['settings']
    try:
        problems = _write(db, ctx, s, m, at)
        if problems:
            raise _Refused('settings', 'schema_refused', '\n'.join(problems))
    except _Refused as r:
        raise ValidationFailed(r.message, errors=[FieldError(r.field, r.code, r.message)], reason=REFUSED) from r
    except (ConfigurationException, DocumentInvalid, ValueException, ValueError) as exc:
        if isinstance(exc, ConfigurationException):
            text, code = str(exc), 'schema_refused'
        elif isinstance(exc, (ValueException, DocumentInvalid)):
            text, code = dbErrorToMessage(exc), field_refusal(at[0], exc)['code']
        else:
            text, code = str(exc), 'not_a_number'
        raise ValidationFailed(text, errors=[FieldError(at[0], code, text, cause=exc)], reason=REFUSED,
                               cause=exc) from exc
    return {'czid': ctx['czid'], 'settings': {k: v for k, v in s.items() if k != 'zone'}}


def _regionWithPairs(region, stored, given) -> dict:
    """The surface tension rows of the materials now chosen: a given value,
    else the stored one, else 0 (MaterialsWidget._addSurfaceTensionRows)."""
    if 'secondary_materials' not in region:
        return region
    values = {}
    for mid1, mid2, value in stored.get('surface_tensions', []) + list(given.get('surface_tensions', [])):
        values[(mid1, mid2)] = values[(mid2, mid1)] = str(value)
    region = dict(region)
    region['surface_tensions'] = [[a, b, values.get((a, b), '0')]
                                  for a, b in _pairs(region['material'], region['secondary_materials'])]
    return region


def preview(region: str = '') -> dict:
    from PyFoam.Basics.FoamFileGenerator import FoamFileGenerator
    from foamflow.openfoam.constant.MRF_properties import MRFProperties
    from foamflow.openfoam.constant.fv_models_constant import FvModelsConstant
    from foamflow.openfoam.system.fv_constraints import FvConstraints
    from ..transaction import require_case
    require_case()
    entries = []
    for writer in (FvModelsConstant(region), FvConstraints(region), MRFProperties(region)):
        writer.build()
        data = writer.asDict()
        if not data:
            continue
        header = getattr(writer, '_header', {})
        relpath = '/'.join(str(p) for p in (header.get('location'), header.get('object')) if p)
        entries.append({'path': relpath, 'text': f'// {relpath}\n{FoamFileGenerator(data, header=header)}'})
    return {'region': region, 'entries': entries}


def _copy_ctx(db, source, target):
    src, tgt = _context(db, source), _context(db, target)
    if tgt['czid'] == src['czid'] or tgt['is_region'] != src['is_region']:
        raise ValidationFailed(errors=[FieldError(
            'target', 'not_a_choice', 'a ' + ('region' if src['is_region'] else 'cell zone') + ' other than the source')])
    return src, tgt


def _scoped(ctx) -> str:
    return ctx['region'] if ctx['is_region'] else (f'{ctx["name"]}:{ctx["region"]}' if ctx['region']
                                                   else ctx['name'])


def copy_plan(source, target) -> dict:
    from ..transaction import require_case
    src, tgt = _copy_ctx(require_case(), source, target)
    return {'source': {'czid': src['czid'], 'name': _scoped(src)}, 'target': {'czid': tgt['czid'],
                                                                               'name': _scoped(tgt)},
            'overwrites': 'every condition of the target (its name is kept)' +
                          ('; and its region\'s materials, phase interactions and solid transport'
                           if src['is_region'] else '')}


def copy(source, target) -> dict:
    from foamflow.coredb import coredb
    from foamflow.coredb.cell_zone_db import copyCellZoneConditions
    src, tgt = _copy_ctx(coredb.CoreDB(), source, target)
    copyCellZoneConditions(src['czid'], tgt['czid'])
    return {'source': src['czid'], 'copied': tgt['czid']}


def list_() -> list:
    from ..transaction import require_case
    db = require_case()
    from foamflow.coredb.cell_zone_db import CellZoneDB
    return [{'czid': int(czid), 'name': name, 'region': rname, 'is_region': CellZoneDB.isRegion(name)}
            for rname in db.getRegions() for czid, name in db.getCellZones(rname)]


def operations() -> list:
    czid = Param('czid', 'integer', description='the cell zone (czid); the region zone is named All')
    pair = (Param('source', 'integer', description='the czid to copy from'),
            Param('target', 'integer', description='the czid to copy onto (a region for a region, a cell zone '
                                                   'for a cell zone)'))
    return [
        Operation('cell_zones.list', FAMILY, list_, (), result='array', errors=('no_case', 'validation_failed'),
                  description='every region and cell zone as the page lists them: {czid, name, region, is_region}',
                  source=PAGE + '._load'),
        Operation('cell_zones.condition.get', FAMILY, get, (czid,), result='object',
                  errors=('not_found', 'no_case', 'validation_failed'),
                  description='the cell zone (or region) condition as the dialog shows it: zone_type, mrf, porous '
                              'and actuator_disk (cell zones), region (the region zone: material, secondary '
                              'materials, surface tensions, solid transport), sources, fixed_values, fv_models; '
                              'zone is read only',
                  source=DIALOG + '._load'),
        Operation('cell_zones.condition.set', FAMILY, set_,
                  (czid, Param('settings', 'object', required=False, default={},
                               description='keys of cell_zones.condition.get; keys left out keep what the dialog '
                                           'shows')),
                  result='object', errors=('validation_failed', 'not_found', 'persistence_failed', 'no_case'), writes=True,
                  transaction='command',
                  description="one OK of the Cell Zone Condition dialog, in one transaction: the region's "
                              'materials, the zone type and its widget, every source and fixed value, the '
                              'advanced fvModels, then the zone validator. A value the window refuses is '
                              'validation_failed with reason refused and the message the window shows; nothing '
                              'is kept',
                  source=DIALOG + '._accept'),
        Operation('cell_zones.condition.preview', FAMILY, preview,
                  (Param('region', 'string', required=False, default='', description='the region name'),),
                  result='object', errors=('no_case', 'validation_failed'),
                  description='the fvModels, fvConstraints and MRFProperties entries of the region: '
                              '{region, entries: [{path, text}]}',
                  source=DIALOG + '._previewDictionaries'),
        Operation('cell_zones.condition.copy_plan', FAMILY, copy_plan, pair, result='object',
                  errors=('validation_failed', 'not_found', 'no_case'),
                  description='what cell_zones.condition.copy would overwrite: {source, target, overwrites}',
                  source=COPY_DIALOG + '._copy'),
        Operation('cell_zones.condition.copy', FAMILY, copy, pair, result='object',
                  errors=('validation_failed', 'not_found', 'persistence_failed', 'confirm_required', 'no_case'), writes=True, destructive=True,
                  plan_op='cell_zones.condition.copy_plan', transaction='command',
                  description="copy a cell zone's (or region's) conditions onto one target, in one transaction "
                              '(the target keeps its name; a region also takes the materials, phase interactions '
                              'and solid transport): {source, copied}',
                  source=COPY_DIALOG + '._copy'),
    ]


__all__ = ['read', 'get', 'set_', 'preview', 'copy_plan', 'copy', 'list_', 'operations']


# FF-0346: a cell zone made after a user-defined scalar or a material was added
# (CoreDB.addCellZone does not run the observers that seed the other zones) has
# no scalarSource / materialSource block and no fixed-value scalar for it. The
# load already shows such a block as its defaults (disabled, constant 0); the
# write now first creates it with the content the store gives every other zone
# (cell_zone_db.ScalarObserver.scalarAdded, _addMaterialSourceTerm). Left
# disabled, the absent block stays absent (absent reads as disabled).
import re as _re

_VARIABLE_BLOCK = _re.compile(
    r'(.*/sourceTerms/(?:userDefinedScalars|materials))/(scalarSource|materialSource)'
    r'\[(scalarID|material)="([^"]+)"\]')
_FIXED_SCALAR = _re.compile(r'(.*/fixedValues/userDefinedScalars)/scalar\[scalarID="([^"]+)"\]/value')
_FIXED_SPECIE = _re.compile(r'(.*/fixedValues/species)/mixture\[mid="([^"]+)"\]/specie\[mid="([^"]+)"\]/value')
_write_variable_on_existing_block = _write_variable
_write_fixed_on_existing_block = _write_fixed


def _write_variable(db, xpath, title, v, field, at):
    found = _VARIABLE_BLOCK.fullmatch(xpath)
    if found and not db.exists(xpath):
        if not v['enabled']:
            return
        parent, tag, key, ident = found.groups()
        db.addElementFromString(parent, (
            f'<{tag} {NS} disabled="true"><{key}>{escape(ident)}</{key}>'
            '<unit>valueForEntireCellZone</unit><specification>constant</specification>'
            '<constant>0</constant><piecewiseLinear><t>0</t><v>0</v></piecewiseLinear>'
            f'<polynomial></polynomial></{tag}>'))
    return _write_variable_on_existing_block(db, xpath, title, v, field, at)


def _write_fixed(db, xpath, title, v, field, at):
    scalar, specie = _FIXED_SCALAR.fullmatch(xpath), _FIXED_SPECIE.fullmatch(xpath)
    if (scalar or specie) and not db.exists(xpath):
        if not v['enabled']:
            return
        if scalar:
            parent, sid = scalar.groups()
            db.addElementFromString(parent, f'<scalar {NS}><scalarID>{escape(sid)}</scalarID>'
                                            '<value disabled="true">0</value></scalar>')
        else:   # cell_zone_db.RegionMaterialObserver.materialsUpdating / MaterialObserver.specieAdded
            species, primary, mid = specie.groups()
            mixture = f'{species}/mixture[mid="{primary}"]'
            if not db.exists(mixture):
                db.addElementFromString(species, f'<mixture {NS}><mid>{escape(primary)}</mid></mixture>')
            db.addElementFromString(mixture, f'<specie {NS}><mid>{escape(mid)}</mid>'
                                             '<value disabled="true">0</value></specie>')
    return _write_fixed_on_existing_block(db, xpath, title, v, field, at)


_write_variable.__wrapped__ = _write_variable_on_existing_block
_write_fixed.__wrapped__ = _write_fixed_on_existing_block


# ----------------------------------------------------------------------------- FF-0347
# A polynomial source (Mass, Energy, a material or a user-defined scalar source with the
# Polynomial profile) has no OpenFOAM 13 default: Function1 polynomial needs its
# coefficients (src/OpenFOAM/primitives/functions/Function1/Polynomial1/Polynomial1.C:82
# dict.lookup("coeffs"), no default; :86-89 an empty list is fatal). A new Mass source starts blank (cell_zone.xml), so an
# unedited one is refused with "Edit Mass Polynomial Values." as a blank stored one already
# was; coefficients given blank are refused the same way. A polynomial whose every
# coefficient is 0 runs in v13 but adds nothing: it is kept (a stored 0 included) and the
# set answers a warning saying so (``warnings``, present only when there is one; the dialog
# shows it after OK).
import contextvars as _contextvars

_POLYNOMIAL_WARNINGS = _contextvars.ContextVar('cell_zone_polynomial_warnings', default=None)
_write_variable_without_polynomial_rule = _write_variable


def _all_zero(text) -> bool:
    parts = str(text or '').split()
    if not parts or any(p.startswith('$') for p in parts):
        return False
    try:
        return all(float(p) == 0 for p in parts)
    except ValueError:
        return False


def _write_variable(db, xpath, title, v, field, at):     # noqa: F811
    polynomial = v.get('enabled') and v.get('specification') == 'polynomial'
    if polynomial and v.get('polynomial') is not None and not str(v['polynomial']).strip():
        raise _Refused(field + '.polynomial', 'missing', f'Edit {title} Polynomial Values.')
    out = _write_variable_without_polynomial_rule(db, xpath, title, v, field, at)
    if polynomial:
        text = v['polynomial'] if v.get('polynomial') is not None else db.getValue(xpath + '/polynomial')
        found = _POLYNOMIAL_WARNINGS.get()
        if found is not None and _all_zero(text):
            found.append({'field': field + '.polynomial', 'code': 'no_effect',
                          'message': f'{title} Polynomial: every coefficient is 0, so this source adds nothing '
                                     '(OpenFOAM 13 runs it as a zero source). Enter the coefficients to give it '
                                     'an effect.'})
    return out


_write_variable.__wrapped__ = _write_variable_without_polynomial_rule
_set_without_polynomial_warnings = set_


def set_(czid, settings: dict = None) -> dict:     # noqa: F811
    found = []
    token = _POLYNOMIAL_WARNINGS.set(found)
    try:
        out = _set_without_polynomial_warnings(czid, settings)
    finally:
        _POLYNOMIAL_WARNINGS.reset(token)
    if found:
        out = dict(out, warnings=found)
    return out


set_.__wrapped__ = _set_without_polynomial_warnings


# FF-0347, every source (owner's standing v13 rule 2026-11-20): Energy (cell_zone.xml), the
# material and user-defined-scalar blocks (coredb/cell_zone_db.py, the block built above,
# services/region/remesh_zone_sync.py) start blank too. Each is a Function1
# (src/fvModels/general/semiImplicitSource/semiImplicitSource.C:72-82; heatSource q/Q for Energy)
# whose polynomial has no default (Polynomial1.C:82, :86-89), so the rule above refuses them alike.


# T8-S4 (M1, M3b): the region's secondary materials are a phase count. A third phase on a
# drift-flux region (v13 incompressibleDriftFlux is two-phase), or on a VoF region with a
# cavitation model (v13 VoFCavitation exists only in the two-phase VoF modules), is
# refused with the reason; the rule is multiphase_rules, which models.multiphase.save asks too.
_set_before_multiphase_rules = set_


def set_(czid, settings: dict = None) -> dict:  # noqa: F811
    from foamflow.coredb import coredb
    from ..models import multiphase_rules as rules
    db = coredb.CoreDB()
    before = rules.region_refusals(db) if db.getRegions() else []
    result = _set_before_multiphase_rules(czid, settings)
    rules.refuse_new(before, rules.region_refusals(db) if db.getRegions() else [])
    return result


set_.__wrapped__ = _set_before_multiphase_rules


# T9-O2 (step O): cell_zones.condition.set refuses at save what the writers of MRFProperties refuse at generate
# (foamflow/commands/writer_save_rules.py), with the writer's own text; the store keeps nothing.
from ..save_rules import carries as _carries  # noqa: E402

set_ = _carries('cell_zones.condition.set', 'U-O2-MRF')(set_)


def radial_coeffs(text):
    """FF-H1317: the three radial coefficients as number strings, or None.

    radialActuationDisk.C readCoeffs: ``dict.lookup("coeffs") >> radialCoeffs_``, a
    FixedList<scalar, 3>, so the entry is ``coeffs (c0 c1 c2);``. The field accepts the numbers
    with spaces or commas, optionally in parentheses; anything else is not three numbers."""
    import math
    tokens = str(text or '').replace(',', ' ').replace('(', ' ').replace(')', ' ').split()
    if len(tokens) != 3:
        return None
    try:
        if not all(math.isfinite(float(t)) for t in tokens):
            return None
    except ValueError:
        return None
    return tokens


# FF-H1358 (owner decision 2026-11-27, at the tail, FF-H712): powerLaw C0 and C1 open empty and are required.
# OpenFOAM 13 powerLaw.C:55-56 reads both with coeffDict.lookup<scalar> (no default), so FoamFlow offers none;
# rho keeps its v13 default "rho" (powerLaw.C:57 lookupOrDefault). An empty or non-numeric C0 / C1 is refused
# with the reason; the FF-H1318 refusal (C1 < 1 from rest, services/setup_api/rules.py) still follows.
POWER_LAW = (('C0', ''), ('C1', ''), ('rho', 'rho'))   # noqa: F811 -- FF-H1358 override of the table at the top
POWER_LAW_REQUIRED_REFUSAL = (
    'Power Law {tag} is required: OpenFOAM 13 reads {tag} with no default (powerLaw.C:{line}). '
    'Enter a number for {tag}.')


def _porous_block_values(model, key, fields, p, at):
    """The powerLaw / solidification leaves to store (blank = the default of ``fields``); a powerLaw C0 or C1
    that is blank or not a finite number raises RefusedValue (FF-H1358)."""
    from foamflow.coredb.libdb import RefusedValue
    values = {tag: (str(p[key].get(tag, '') or '').strip() or default) for tag, default in fields}
    if model == 'powerLaw':
        for tag, line in (('C0', 55), ('C1', 56)):
            try:
                ok = math.isfinite(float(values[tag]))
            except ValueError:
                ok = False
            if not ok:
                at[0] = f'settings.porous.{key}.{tag}'
                raise RefusedValue(POWER_LAW_REQUIRED_REFUSAL.format(tag=tag, line=line), f'Power Law {tag}')
    return values


# FF-0802 (owner decision 2026-11-30): the advanced fvModels v13 cannot run with the solver
# module of the zone's region. The dialog does not list them (not even with "Show all OpenFOAM
# models"); the operation refuses an enabled one with the v13 reason and what makes it accepted.
# OpenFOAM-13 (tag 20260212) facts, each a FatalError at construction or at the first solve:
# * massSource adds only to a rho-weighted (mass-conservative) equation, massSourceBase.C:65-69;
#   incompressibleFluid calls fvModels().source(U) (momentumPredictor.C:42) and
#   incompressibleDenseParticleFluid source(alphac, Uc) (momentumPredictor.C:45), with no rho.
# * solidThermalEquilibrium looks up the region's basicThermo (solidThermalEquilibrium.C:134-142);
#   the incompressible modules build none (no thermo in applications/modules/incompressible*).
# * volumeBlockage looks up the flux phi (volumeBlockage.C:98-101), which the solid modules lack.
# * volumeSource adds only to a volume-conservative equation (volumeSource.C:204-208): solid
#   solves source(rho, e) (solid.C:181) and the single-phase rho-based modules source(rho, U)
#   (isothermalFluid/momentumPredictor.C:42, shockFluid/momentumPredictor.C:54).
_NO_RHO_MODULES = ('incompressibleFluid', 'incompressibleDenseParticleFluid')
_NO_THERMO_MODULES = ('incompressibleFluid', 'incompressibleVoF', 'incompressibleDriftFlux',
                      'incompressibleMultiphaseVoF', 'incompressibleDenseParticleFluid')
_SOLID_MODULES = ('solid', 'solidDisplacement')
_RHO_SINGLE_PHASE_MODULES = ('fluid', 'isothermalFluid', 'multicomponentFluid', 'XiFluid', 'shockFluid')
FV_MODEL_KEYS = {'volume_blockage': 'volumeBlockage', 'solid_blockage': 'solidBlockage',
                 'solid_thermal_equilibrium': 'solidThermalEquilibrium', 'volume_source': 'volumeSource',
                 'mass_source': 'massSource', 'acceleration': 'acceleration'}


def region_solver_module(rname):
    """The v13 solver module that runs region ``rname``; None when it cannot be told."""
    try:
        from foamflow.coredb.region_db import RegionDB
        if RegionDB.isMultiRegion():
            from foamflow.coredb.region_solver_rule import region_solver_module as module_of
            return module_of(rname)
        from foamflow.openfoam.solver import findSolver
        return findSolver().solver_module or None
    except Exception:                                  # noqa: BLE001 - unknown solver: refuse nothing
        return None


def fv_model_refusals(rname, module=None) -> dict:
    """{dialog model key: refusal text} for the advanced fvModels v13 cannot run in the region."""
    module = module or region_solver_module(rname)
    if not module:
        return {}
    out = {}
    if module in _NO_RHO_MODULES:
        out['massSource'] = (
            f'Mass Source cannot run with the {module} solver: OpenFOAM-13 massSource adds only to '
            f'mass-conservative (density-weighted) equations and {module} solves its momentum without '
            f'density (massSourceBase.C:65-69). It is accepted when the case runs a density-based solver: '
            f'a compressible material, Energy on, species or a multiphase model. For a mass source on this '
            f'case use the Mass source term under Sources.')
    if module in _NO_THERMO_MODULES:
        out['solidThermalEquilibrium'] = (
            f'Solid Thermal Equilibrium cannot run with the {module} solver: OpenFOAM-13 '
            f'solidThermalEquilibrium needs the region\'s thermo (solidThermalEquilibrium.C:134-142), '
            f'and {module} builds none. It is accepted when Energy is on (Setup > Models), so the region '
            f'runs a solver with a thermo.')
    if module in _SOLID_MODULES:
        for key, label in (('volumeBlockage', 'Volume Blockage'), ('solidBlockage', 'Solid Blockage')):
            out[key] = (
                f'{label} cannot run in a solid region: OpenFOAM-13 volumeBlockage reads the flux phi '
                f'(volumeBlockage.C:98-101), which the {module} solver does not have. It is accepted in a '
                f'fluid region.')
        # Q7 / FF-0802 (owner decision 2026-12-02): acceleration adds only to U
        # (acceleration.C:114-116) and the solid modules solve no U equation, so v13 constructs it and never
        # applies it (fvModels.C:109-133 warns "defined for field U but never used").
        out['acceleration'] = (
            f'Acceleration cannot run in a solid region: it is never applied, the {module} solver has no '
            f'momentum equation (OpenFOAM-13 acceleration adds only to U, acceleration.C:114-116). It is '
            f'accepted in a fluid region.')
    if module in _SOLID_MODULES or module in _RHO_SINGLE_PHASE_MODULES:
        out['volumeSource'] = (
            f'Volume Source cannot run with the {module} solver: OpenFOAM-13 volumeSource adds only to '
            f'volume-conservative equations (volumeSource.C:204-208) and {module} solves density-weighted '
            f'ones. It is accepted with incompressibleFluid (incompressible material, Energy off) or a VoF '
            f'phase. For a density-based case use Mass Source.')
    return out


def stored_fv_model_refusals(db) -> list:
    """Q8 (owner decision 2026-12-02): the stored advanced fvModels v13 cannot run with the region's solver
    module, judged by the same fv_model_refusals the cell-zone save uses, for Generate. A zone saved valid can
    become invalid later (a solver or energy switch, the API, an import). One sentence per model."""
    out = []
    try:
        regions = db.getRegions()
    except (AttributeError, LookupError, ValueError, TypeError):
        return out
    for rname in regions:
        refusals = fv_model_refusals(rname)
        if not refusals:
            continue
        for czid, czname in db.getCellZones(rname):
            fv = _read_fv_models(db, czid, rname)
            where = f'{rname}:{czname}' if rname else czname
            for key, dialog_key in FV_MODEL_KEYS.items():
                if fv[key]['enabled'] and dialog_key in refusals:
                    out.append(f'Cell zone "{where}": {refusals[dialog_key]}')
    return out


def _refuse_unavailable_fv_models(rname, fv, at):
    refusals = fv_model_refusals(rname)
    for key, dialog_key in FV_MODEL_KEYS.items():
        if fv[key]['enabled'] and dialog_key in refusals:
            at[0] = f'settings.fv_models.{key}'
            raise _Refused(at[0], 'not_available', refusals[dialog_key])


# AB1-A1 (2026-12-04): the dialog's FF-0844 gate shows the Solid Transport group as soon as a solid material is
# picked and sends region.solid_transport; set_ shaped the region against the STORED material and refused it as
# "not a setting of this zone". The region is now shaped against the REQUESTED material (_region_template, used by
# set_), and a solid transport sent for a fluid material is refused with the reason and what makes it accepted.
_CONDITIONAL_REASONS = {'solid_transport': 'the solid thermal transport applies to a solid material only; '
                                           'choose a solid material for the region to set it'}


def _material_is_solid(mid) -> bool:
    from foamflow.base.material.material import Phase
    from foamflow.coredb.material_db import MaterialDB
    try:
        return MaterialDB.getPhase(mid) == Phase.SOLID
    except Exception:                                  # noqa: BLE001 - an unknown material: the choice check refuses it
        return False


def _region_template(db, rname, stored, given) -> dict:
    """The region settings ``given`` is shaped against: the stored ones, with the solid transport of the
    requested material (a newly picked solid brings its transport group, a picked fluid drops it)."""
    material = given.get('material') if isinstance(given, dict) else None
    if not isinstance(material, str) or material == stored.get('material'):
        return stored
    out = dict(stored)
    if _material_is_solid(material):
        out.setdefault('solid_transport', _read_solid_transport(db, rname))
    else:
        out.pop('solid_transport', None)
    return out


# ------------------------------------------------------------------ HO3 W4A (2026-12-06; module tail)
# Owner decision (DECISIONS.md HO3): the rotor walls of a .foammesh rotating part follow the person's choice.
# Making the part's zone an MRF zone here gives its walls v13 MRFnoSlip; taking the MRF off gives a wall that
# still holds the value FoamFlow set its stationary wall back (base/boundary/handoff_rotor.py syncRotorWalls).
# Same transaction as the zone write; a wall sync fault never fails the person's own save (safeSync).
_set_before_rotor_walls_W4A = set_


def set_(czid, settings: dict = None) -> dict:  # noqa: F811
    result = _set_before_rotor_walls_W4A(czid, settings)
    from foamflow.base.boundary import handoff_rotor
    handoff_rotor.safeSync()
    return result


set_.__wrapped__ = _set_before_rotor_walls_W4A
