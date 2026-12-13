# -*- coding: utf-8 -*-
"""``setup_options().fields`` -- the seven Setup fields and three view-only
rules (API_CONTRACTS §12.1, owner SETUP).  Ops SET-01..SET-06.

Every read goes to the live CoreDB at call time (no setter cache).  Every write
runs inside :func:`foamflow.services.results_api._tx.transaction` (one
``with coredb.CoreDB()``); a refusal raised inside it rolls the tree back.

Field ids (scope in brackets):

* ``material.densitySpec`` [mid]       -- ``{'specification', <coefficients>}``
* ``material.thermoProperties`` [mid]  -- ``''`` / ``'liquid'``
* ``wall.prescribedNormalVelocity`` [bcid] -- ``None`` (off) or
  ``{'amplitude': (x, y, z), 'frequency', 'rampDuration', 'fixTangentialInflow'}``
  (a bare 3-vector is the amplitude); setting it makes the wall a moving wall
  with motion prescribedNormalVelocity (wall_dialog._accept)
* ``wall.mrfZone`` [bcid]               -- ``None`` (off) or an MRF cell-zone name;
  setting it makes the wall a moving wall with motion mrfNoSlip
* ``numerical.implicitPhasePressure`` [''] -- bool; multiphaseEuler only
* ``radiation.viewFactor.patchTypes`` [region] -- derived, read-only
* ``boundary.freeStream.offered`` [bcid] -- the picker's offer rule; ``set(True)``
  makes the boundary a Free Stream boundary, refused with
  ``UnsupportedError(reason='not_offered')`` when the rule hides it

Rules (``validate`` only): ``rule.positiveAbsoluteTemperature`` (R5),
``rule.zeroPolynomial`` (P1), ``rule.dynamicMeshEnabled`` -- see rules.py.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Optional

from foamflow.services.results_api import _ops
from foamflow.services.results_api._base import SubAPI
from foamflow.services.results_api._tx import transaction
from foamflow.services.results_api.errors import NotFoundError, UnsupportedError, ValidationError
from foamflow.services.results_api.types import (ObjectRef, OpReceipt, ValidationReport, _ApiValue,
                                                 check_etag, etag_of_bytes, etag_of_element, finite,
                                                 store_text, vec3)

from . import materials, radiation, rules

DENSITY = 'material.densitySpec'
THERMO_PROPERTIES = 'material.thermoProperties'
PRESCRIBED_NORMAL = 'wall.prescribedNormalVelocity'
MRF_ZONE = 'wall.mrfZone'
PHASE_PRESSURE = 'numerical.implicitPhasePressure'
VIEW_FACTOR = 'radiation.viewFactor.patchTypes'
FREE_STREAM = 'boundary.freeStream.offered'

RULE_R5 = 'rule.positiveAbsoluteTemperature'
RULE_P1 = 'rule.zeroPolynomial'
RULE_DYNAMIC_MESH = 'rule.dynamicMeshEnabled'

# (field id, scope kind, settable, persisted leaf (relative to the scope's element), GUI owner)
FIELD_TABLE = (
    (DENSITY, 'mid', True, 'density/specification (+ coefficient leaves)',
     'view/setup/materials/material_dialog.py'),
    (THERMO_PROPERTIES, 'mid', True, 'thermoType/properties', 'view/setup/materials/material_dialog.py'),
    (PRESCRIBED_NORMAL, 'bcid', True, 'wall/velocity/prescribedNormalVelocity',
     'view/setup/boundary_conditions/wall_dialog.py'),
    (MRF_ZONE, 'bcid', True, 'wall/velocity/wallMotion/movingWall/mrfZone',
     'view/setup/boundary_conditions/wall_dialog.py'),
    (PHASE_PRESSURE, 'case', True, 'regions/region/multiphase/numerics/implicitPhasePressure (page region)',
     'view/solution/numerical_conditions/numerical_conditions_page.py'),
    (VIEW_FACTOR, 'region', False, '', 'view/setup/models/radiation_dialog.py'),
    (FREE_STREAM, 'bcid', True, 'physicalType', 'view/setup/boundary_conditions/boundary_type_picker.py'),
)
RULE_TABLE = (
    (RULE_R5, 'kind', 'view/setup/boundary_conditions/temperature_widget.py'),
    (RULE_P1, '', 'view/setup/materials/material_dialog.py'),
    (RULE_DYNAMIC_MESH, '', 'view/setup/dynamic_mesh/dynamic_mesh_page.py'),
)

WALL_XPATH = '/wall/velocity'
PN_LEAVES = ('amplitude/x', 'amplitude/y', 'amplitude/z', 'frequency', 'rampDuration', 'fixTangentialInflow')
# == wall_dialog.PRESCRIBED_NORMAL_SEED == the literal seed XML of wall_dialog._accept
PN_SEED_XML = ('<prescribedNormalVelocity xmlns="https://foamflow.org">'
               '<amplitude><x>0</x><y>0</y><z>0</z></amplitude>'
               '<frequency>1</frequency><rampDuration>0</rampDuration>'
               '<fixTangentialInflow>false</fixTangentialInflow>'
               '</prescribedNormalVelocity>')
PN_KEYS = ('amplitude', 'frequency', 'rampDuration', 'fixTangentialInflow')


@dataclass(frozen=True)
class SetupFieldInfo(_ApiValue):
    field_id: str
    kind: str                 # 'field' | 'rule'
    scope: str                # 'mid' | 'bcid' | 'case' | 'region' | 'kind' | ''
    settable: bool
    leaf: str
    owner: str


@dataclass(frozen=True)
class SetupFieldValue(_ApiValue):
    """A fresh read of one field.  ``applicable`` is False when the case state
    hides the field (the GUI hides/disables it); ``reason`` says why."""
    field_id: str
    scope: str
    value: Any
    applicable: bool
    reason: str
    offered: tuple
    etag: str
    leaf: str
    extra: dict = field(default_factory=dict)


# --------------------------------------------------------------------- helpers
def _db():
    from foamflow.coredb import coredb
    return coredb.CoreDB()


def _get(db, path: str, default=None):
    try:
        if not db.exists(path):
            return default
        v = db.getValue(path)
    except LookupError:
        return default
    return default if v is None else v


def _etag_at(db, path: str) -> str:
    el = db.getElement(path) if db.exists(path) else None
    return etag_of_element(el) if el is not None else etag_of_bytes(b'')


def _json_etag(value) -> str:
    return etag_of_bytes(json.dumps(value, sort_keys=True, default=str).encode('utf-8'))


def _err(path, code, message) -> dict:
    return {'path': path, 'code': code, 'message': message}


def _material(db, scope) -> str:
    mid = str(scope)
    if not materials.material_exists(db, mid):
        raise NotFoundError(f'no material with id {mid!r}', code='material', mid=mid)
    return mid


def _boundary(db, scope) -> str:
    from foamflow.coredb.boundary_db import BoundaryDB
    bcid = str(scope)
    if not bcid or not db.exists(BoundaryDB.getXPath(bcid)):
        raise NotFoundError(f'no boundary with id {bcid!r}', code='boundary', bcid=bcid)
    return bcid


def _wall(db, scope) -> str:
    from foamflow.coredb.boundary_db import BoundaryDB
    bcid = _boundary(db, scope)
    ptype = db.getValue(BoundaryDB.getXPath(bcid) + '/physicalType')
    if ptype != 'wall':
        raise UnsupportedError(f'boundary {bcid} is a {ptype} boundary; wall fields apply to wall boundaries',
                               reason='kind', bcid=bcid, physical_type=ptype)
    return bcid


def _region(db, scope) -> str:
    rname = str(scope or '')
    if rname not in db.getRegions():
        raise NotFoundError(f'no region {rname!r}', code='region', region=rname)
    return rname


def _wall_x(bcid) -> str:
    from foamflow.coredb.boundary_db import BoundaryDB
    return BoundaryDB.getXPath(bcid) + WALL_XPATH


def _motion(db, bcid) -> tuple:
    x = _wall_x(bcid) + '/wallMotion'
    return _get(db, x + '/type', 'stationaryWall'), _get(db, x + '/movingWall/motion', '')


def _bcregion(bcid) -> str:
    from foamflow.coredb.boundary_db import BoundaryDB
    return BoundaryDB.getBoundaryRegion(bcid)


def _euler() -> bool:
    """numerical_conditions_page._PhasePressureControl._offered (same call, same fallback)."""
    try:
        from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler; from foamflow.commands.numerics.conditions_rules import mp_region
        return bool(is_multiphase_euler(rname=mp_region()))
    except Exception:
        return False


def _phase_pressure_x() -> str:
    from foamflow.coredb.region_db import RegionDB; from foamflow.commands.numerics.conditions_rules import mp_region
    return RegionDB.multiphaseNumericsXPath(mp_region()) + '/implicitPhasePressure'  # MRMP: the page region


# --------------------------------------------------------------------- reads
def _read(db, field_id: str, scope) -> SetupFieldValue:
    if field_id == DENSITY:
        mid = _material(db, scope)
        x = materials.xpath(mid) + '/density'
        return SetupFieldValue(DENSITY, mid, materials.read_density(db, mid), True, '',
                               materials.offered_density_specs(db, mid), _etag_at(db, x), x)
    if field_id == THERMO_PROPERTIES:
        mid = _material(db, scope)
        ok, reason = materials.thermo_properties_offered(db, mid)
        x = materials.xpath(mid) + '/thermoType/properties'
        value = materials.read_thermo_properties(db, mid)
        return SetupFieldValue(THERMO_PROPERTIES, mid, value, ok, reason, materials.THERMO_PROPERTIES_VALUES,
                               _json_etag(value), x)
    if field_id == PRESCRIBED_NORMAL:
        bcid = _wall(db, scope)
        x = _wall_x(bcid)
        mtype, motion = _motion(db, bcid)
        pnx = x + '/prescribedNormalVelocity'
        stored = None
        if db.exists(pnx):
            leaves = {k: db.getValue(pnx + '/' + k) for k in PN_LEAVES}
            stored = {'amplitude': (leaves['amplitude/x'], leaves['amplitude/y'], leaves['amplitude/z']),
                      'frequency': leaves['frequency'], 'rampDuration': leaves['rampDuration'],
                      'fixTangentialInflow': leaves['fixTangentialInflow'] == 'true'}
        active = mtype == 'movingWall' and motion == 'prescribedNormalVelocity'
        value = stored if active else None
        return SetupFieldValue(PRESCRIBED_NORMAL, bcid, value, True, '', (), _json_etag([mtype, motion, stored]),
                               pnx, {'stored': stored, 'wall_motion': mtype, 'motion': motion})
    if field_id == MRF_ZONE:
        from foamflow.openfoam.v13.wall_bc_availability import mrfNoSlipAvailable
        bcid = _wall(db, scope)
        rname = _bcregion(bcid)
        # GG-357: offered whatever the zones are (as the wall dialog); the reason
        # is the warning while no zone is MRF yet, re-checked at generate time.
        reason = mrfNoSlipAvailable(rname, db)[1]
        mtype, motion = _motion(db, bcid)
        zx = _wall_x(bcid) + '/wallMotion/movingWall/mrfZone'
        stored = _get(db, zx, '') or ''
        active = mtype == 'movingWall' and motion == 'mrfNoSlip'
        return SetupFieldValue(MRF_ZONE, bcid, stored if active else None, True, reason,
                               tuple(_mrf_frame_zones(rname, db)), _json_etag([mtype, motion, stored]), zx,
                               {'stored': stored, 'wall_motion': mtype, 'motion': motion})
    if field_id == PHASE_PRESSURE:
        if scope not in ('', None):
            raise ValidationError(errors=[_err('scope', 'scope', f'{PHASE_PRESSURE} is case-scoped; pass ""')])
        x = _phase_pressure_x()
        value = str(_get(db, x, 'false')).strip().lower() == 'true'
        ok = _euler()
        return SetupFieldValue(PHASE_PRESSURE, '', value, ok,
                               '' if ok else 'Only multiphaseEuler reads implicitPhasePressure; the active '
                                             'solver does not.',
                               (False, True), _json_etag([db.exists(x), value]), x)
    if field_id == VIEW_FACTOR:
        rname = _region(db, scope)
        types = tuple(t.value for t in radiation.view_factor_patch_types())
        patches = tuple(radiation.participating_patches(rname))
        return SetupFieldValue(VIEW_FACTOR, rname, types, True, '', types, _json_etag([types, patches]), '',
                               {'patches': patches})
    if field_id == FREE_STREAM:
        from foamflow.coredb.boundary_db import BoundaryDB
        bcid = _boundary(db, scope)
        offered = rules.free_stream_offered_now()
        ptype = db.getValue(BoundaryDB.getXPath(bcid) + '/physicalType')
        return SetupFieldValue(FREE_STREAM, bcid, offered, offered, rules.free_stream_refusal(), (True,),
                               _json_etag([offered, ptype]), BoundaryDB.getXPath(bcid) + '/physicalType',
                               {'applied': ptype == 'freeStream', 'physical_type': ptype})
    if field_id in (RULE_R5, RULE_P1, RULE_DYNAMIC_MESH):
        raise UnsupportedError(f'{field_id} is a rule: validate it, there is nothing to get or set',
                               reason='kind', field_id=field_id)
    raise NotFoundError(f'unknown setup field {field_id!r}', code='field', field_id=field_id)


# --------------------------------------------------------------------- checks
def _pn_value(db, bcid, value) -> tuple:
    """(leaf texts to write, errors) for a prescribedNormalVelocity value."""
    pnx = _wall_x(bcid) + '/prescribedNormalVelocity'
    current = {k: db.getValue(pnx + '/' + k) for k in PN_LEAVES} if db.exists(pnx) else {
        'amplitude/x': '0', 'amplitude/y': '0', 'amplitude/z': '0', 'frequency': '1', 'rampDuration': '0',
        'fixTangentialInflow': 'false'}
    if isinstance(value, (list, tuple)):
        value = {'amplitude': value}
    if not isinstance(value, dict):
        return None, [_err('value', 'type', 'expected None, a 3-vector amplitude or a dict '
                                            f'with keys {list(PN_KEYS)}')]
    errors = [_err(f'value.{k}', 'unknown_key', f'{k!r} is not a prescribed-normal-velocity key')
              for k in value if k not in PN_KEYS]
    out = dict(current)
    if 'amplitude' in value:
        try:
            amp = vec3(value['amplitude'], 'value.amplitude')
            out['amplitude/x'], out['amplitude/y'], out['amplitude/z'] = (
                _num_text(c, n) for c, n in zip(value['amplitude'], amp))
        except ValidationError as exc:
            errors.extend(exc.errors)
    for k in ('frequency', 'rampDuration'):
        if k in value:
            try:
                out[k] = _num_text(value[k], finite(value[k], f'value.{k}'))
            except ValidationError as exc:
                errors.extend(exc.errors)
    if 'fixTangentialInflow' in value:
        if not isinstance(value['fixTangentialInflow'], bool):
            errors.append(_err('value.fixTangentialInflow', 'type', 'expected a bool'))
        else:
            out['fixTangentialInflow'] = 'true' if value['fixTangentialInflow'] else 'false'
    return out, errors


def _num_text(given, number: float) -> str:
    """The text the dialog would store: a numeric string as typed, else the number's text."""
    if isinstance(given, str):
        return given.strip()
    return store_text(number)


def _mrf_frame_zones(rname, db) -> list:
    """The zones the wall dialog offers an MRF no-slip wall (GG-357): MRF zones
    first, then the other cell zones except the region-wide one."""
    from foamflow.coredb.region_db import CELL_ZONE_NAME_FOR_REGION
    from foamflow.openfoam.v13.wall_bc_availability import cellZoneNames, mrfZoneNames
    names = mrfZoneNames(rname, db)
    return names + [z for z in cellZoneNames(rname, db) if z not in names and z != CELL_ZONE_NAME_FOR_REGION]


def _check(db, field_id: str, scope, value) -> tuple:
    """(errors, not_offered_reason, plan) -- plan is what ``_write`` applies."""
    if field_id == DENSITY:
        mid = _material(db, scope)
        return materials.density_problems(db, mid, value), '', mid
    if field_id == THERMO_PROPERTIES:
        mid = _material(db, scope)
        ok, reason = materials.thermo_properties_offered(db, mid)
        return materials.thermo_properties_problems(db, mid, value), ('' if ok else reason), mid
    if field_id == PRESCRIBED_NORMAL:
        bcid = _wall(db, scope)
        if value is None:
            return [], '', (bcid, None)
        out, errors = _pn_value(db, bcid, value)
        return errors, '', (bcid, out)
    if field_id == MRF_ZONE:
        from foamflow.openfoam.v13.wall_bc_availability import mrfNoSlipZoneName, mrfZoneNames
        bcid = _wall(db, scope)
        if value is None:
            return [], '', (bcid, None)
        if not isinstance(value, str):
            return [_err('value', 'type', 'expected None or an MRF cell-zone name')], '', (bcid, None)
        rname = _bcregion(bcid)
        names = mrfZoneNames(rname, db)
        # GG-357: a cell zone that is not MRF yet is accepted, as the wall dialog
        # saves it; the case generator refuses it until the zone is MRF.
        if value.strip() in _mrf_frame_zones(rname, db)[len(names):] or (not names and not value.strip()):
            return [], '', (bcid, value.strip())
        if not names:
            return [_err('value', 'not_an_mrf_zone', f'MRF no-slip wall names cell zone "{value.strip()}", '
                         'which is not a cell zone of this region.')], '', (bcid, None)
        zone = value.strip() or (names[0] if len(names) == 1 else '')
        if len(names) == 1 and zone != names[0]:
            return [_err('value', 'not_an_mrf_zone', f'MRF no-slip wall names MRF cell zone "{zone}", which '
                         'is not an MRF zone of this region (OpenFOAM stops with "Cannot find MRF zone").')], \
                '', (bcid, None)
        reason = mrfNoSlipZoneName(rname, zone, db)[1]
        if reason:
            code = 'mrf_zone_required' if not zone else 'not_an_mrf_zone'
            return [_err('value', code, reason)], '', (bcid, None)
        return [], '', (bcid, zone)
    if field_id == PHASE_PRESSURE:
        if scope not in ('', None):
            return [_err('scope', 'scope', f'{PHASE_PRESSURE} is case-scoped; pass ""')], '', None
        errors = [] if isinstance(value, bool) else [_err('value', 'type', 'expected a bool')]
        reason = '' if _euler() else ('Only multiphaseEuler reads implicitPhasePressure; the active solver '
                                      'does not.')
        return errors, reason, value
    if field_id == VIEW_FACTOR:
        _region(db, scope)
        return [], 'radiation.viewFactor.patchTypes is derived from the boundary types; set the boundary ' \
                   'types instead', None
    if field_id == FREE_STREAM:
        bcid = _boundary(db, scope)
        if value is not True:
            return [_err('value', 'enum', 'only True (make this a Free Stream boundary) can be set; choose '
                         'another boundary type through the boundary-type picker')], '', bcid
        return [], rules.free_stream_refusal(), bcid
    if field_id in (RULE_R5, RULE_P1, RULE_DYNAMIC_MESH):
        return _rule_errors(field_id, scope, value), '', None
    raise NotFoundError(f'unknown setup field {field_id!r}', code='field', field_id=field_id)


def _rule_errors(field_id, scope, value) -> list:
    if field_id == RULE_R5:
        if scope not in ('piecewiseLinear', 'polynomial', 'spatial'):
            return [_err('scope', 'enum', "scope is the temperature kind: 'piecewiseLinear', 'polynomial' "
                         "or 'spatial'")]
        r = rules.positive_absolute_temperature(scope, value)
        return [_err('value', r['code'], r['message'])] if r else []
    if field_id == RULE_P1:
        return [_err('value', rules.P1_CODE, 'every polynomial coefficient is zero')] \
            if rules.zero_polynomial(value) else []
    # RULE_DYNAMIC_MESH: value is (motion, stored enabled flag)
    try:
        motion, enabled = value
    except (TypeError, ValueError):
        return [_err('value', 'type', 'expected (DynamicMesh/RegionMotion, enabled: bool)')]
    want = rules.dynamic_mesh_enabled(motion)
    if bool(enabled) != want:
        return [_err('value', 'enabled_mismatch', f'enabled must be {want} for this motion')]
    return []


# --------------------------------------------------------------------- writes
def _write(db, tx, field_id: str, plan) -> None:
    if field_id == DENSITY:
        raise AssertionError('handled by caller')
    if field_id == PRESCRIBED_NORMAL:
        bcid, leaves = plan
        x = _wall_x(bcid)
        mtype, motion = _motion(db, bcid)
        if leaves is None:
            if mtype == 'movingWall' and motion == 'prescribedNormalVelocity':
                db.setValue(x + '/wallMotion/type', 'stationaryWall')
            return
        db.setValue(x + '/wallMotion/type', 'movingWall')
        db.setValue(x + '/wallMotion/movingWall/motion', 'prescribedNormalVelocity')
        pnx = x + '/prescribedNormalVelocity'
        if not db.exists(pnx):
            db.addElementFromString(x, PN_SEED_XML)
        for k in PN_LEAVES:
            db.setValue(pnx + '/' + k, leaves[k], 'Prescribed Normal Velocity: ' + k)
        return
    if field_id == MRF_ZONE:
        bcid, zone = plan
        x = _wall_x(bcid)
        mtype, motion = _motion(db, bcid)
        if zone is None:
            if mtype == 'movingWall' and motion == 'mrfNoSlip':
                db.setValue(x + '/wallMotion/type', 'stationaryWall')
            return
        db.setValue(x + '/wallMotion/type', 'movingWall')
        db.setValue(x + '/wallMotion/movingWall/motion', 'mrfNoSlip')
        zx = x + '/wallMotion/movingWall/mrfZone'
        if not db.exists(zx):
            db.addElementFromString(x + '/wallMotion/movingWall', '<mrfZone xmlns="https://foamflow.org"/>')
        db.setValue(zx, zone, 'MRF Cell Zone')
        return
    if field_id == PHASE_PRESSURE:
        # S-COPY of conditions_rules.phase_pressure_items
        x = _phase_pressure_x()
        text = 'true' if plan else 'false'
        if db.exists(x):
            db.setValue(x, text, 'Implicit Phase Pressure')
        elif plan:
            from foamflow.coredb.region_db import RegionDB; from foamflow.commands.numerics.conditions_rules import mp_region
            db.addElementFromString(RegionDB.multiphaseNumericsXPath(mp_region(db)),
                                    '<implicitPhasePressure xmlns="https://foamflow.org">true'
                                    '</implicitPhasePressure>')
        return
    if field_id == FREE_STREAM:
        _apply_boundary_type(db, tx, plan, 'freeStream')
        return
    raise AssertionError(field_id)


def _apply_boundary_type(db, tx, bcid: str, new_type: str) -> None:
    """S-COPY of boundary.type.set (commands/boundary/type_ops.py) for a type
    that needs no coupled partner (the copy of the deleted BoundaryService rule,
    kept as is): set physicalType and the default DPM patch interaction, and
    decouple this boundary and its former partner."""
    from foamflow.base.model.DPM_model import DPMModelManager
    from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
    x = BoundaryDB.getXPath(bcid)
    if db.getValue(x + '/physicalType') == new_type:
        return
    btype = BoundaryType(new_type)
    partner = _get(db, x + '/coupledBoundary', '0') or '0'
    # FF-0256: the type change drops the couple, so the pair is released by the rule
    # boundary.type.set uses (type_ops.released_by_type_change ->
    # wall_heat_transfer.couple_dropped_steps): the partner naming this boundary back loses
    # its thermalBaffle1D mode as well as its couple; read before the couples are zeroed.
    from foamflow.commands.boundary import _bsteps, wall_heat_transfer as _wht
    released = _wht.couple_dropped_steps(db, bcid)
    db.setValue(x + '/physicalType', btype.value)
    db.setValue(x + '/coupledBoundary', '0')
    db.setValue(x + '/patchInteraction/type', DPMModelManager.getDefaultPatchInteractionType(btype).value)
    if partner != '0' and db.exists(BoundaryDB.getXPath(partner)):
        db.setValue(BoundaryDB.getXPath(partner) + '/coupledBoundary', '0')
    if released:
        _bsteps.apply_steps(db, released)
    tx.after_commit(lambda: _reload_boundaries([bcid] + ([partner] if partner != '0' else [])))


def _reload_boundaries(bcids) -> None:
    """RegionService.reloadBoundary for the boundaries the region cache holds."""
    from foamflow.base.region.regions_cache import regionCache
    from foamflow.services.region.region_service import RegionService
    for b in bcids:
        if b in getattr(regionCache, 'boundaries', {}):
            RegionService.reloadBoundary(b)


def _raise_store(exc) -> None:
    raise ValidationError(errors=[_err('value', 'store_refused', materials._store_message(exc))]) from exc


# --------------------------------------------------------------------- the sub-API
class FieldsAPI(SubAPI):
    """``setup_options().fields`` (SET-01..SET-06)."""

    FACADE = _ops.SETUP
    NAME = 'fields'

    def fields(self) -> tuple:
        """SET-01: the seven fields and the three rules."""
        self._require_case()
        return (tuple(SetupFieldInfo(fid, 'field', scope, settable, leaf, owner)
                      for fid, scope, settable, leaf, owner in FIELD_TABLE)
                + tuple(SetupFieldInfo(rid, 'rule', scope, False, '', owner) for rid, scope, owner in RULE_TABLE))

    def get(self, field_id: str, scope='') -> SetupFieldValue:
        """SET-02: a fresh read of ``field_id`` at ``scope`` from the live store."""
        self._require_case()
        return _read(_db(), field_id, scope)

    def validate(self, field_id: str, scope, value) -> ValidationReport:
        """SET-03: every refusal of ``value``, without writing.  A field the
        case state hides reports code ``not_offered``."""
        self._require_case()
        errors, not_offered, _plan = _check(_db(), field_id, scope, value)
        errors = list(errors)
        if not_offered:
            errors.insert(0, _err('field_id', 'not_offered', not_offered))
        return ValidationReport(ok=not errors, errors=tuple(errors),
                                extra={'field_id': field_id, 'scope': '' if scope is None else str(scope)})

    def set(self, field_id: str, scope, value, *, if_match: Optional[str] = None) -> OpReceipt:
        """SET-04: write ``value``; refusals raise and leave the store unchanged."""
        ctx = self._guard_mutation('SET-04')
        db = _db()
        if field_id in (RULE_R5, RULE_P1, RULE_DYNAMIC_MESH):
            raise UnsupportedError(f'{field_id} is a rule: validate it, there is nothing to set',
                                   reason='kind', field_id=field_id)
        before = _read(db, field_id, scope)
        check_etag(before.etag, if_match)
        errors, not_offered, plan = _check(db, field_id, scope, value)
        if not_offered:
            raise UnsupportedError(not_offered, reason='not_offered', field_id=field_id, scope=before.scope)
        if errors:
            raise ValidationError(errors=errors)
        with transaction() as tx:
            try:
                if field_id == DENSITY:
                    materials.write_density(db, plan, value)
                elif field_id == THERMO_PROPERTIES:
                    materials.write_thermo_properties(db, plan, value)
                else:
                    _write(db, tx, field_id, plan)
            except ValidationError:
                raise
            except Exception as exc:          # ValueException / ValueError from a schema facet
                from foamflow.coredb import coredb, libdb
                if isinstance(exc, (coredb.ValueException, libdb.DocumentInvalid, ValueError)):
                    _raise_store(exc)
                raise
        after = _read(db, field_id, scope)
        return OpReceipt(op_id='SET-04', object=ObjectRef(kind=field_id, id=before.scope),
                         etag_before=before.etag, etag_after=after.etag,
                         generation=ctx.current_generation(), committed=True)

    def offered_boundary_types(self, bcid) -> tuple:
        """SET-05: the boundary types the picker offers for ``bcid`` now, in picker order."""
        self._require_case()
        _boundary(_db(), bcid)
        return rules.offered_boundary_types_now()

    def view_factor_patch_types(self, region) -> dict:
        """SET-06: the participating types and ``region``'s participating patches."""
        self._require_case()
        rname = _region(_db(), region)
        return {'region': rname, 'types': tuple(t.value for t in radiation.view_factor_patch_types()),
                'patches': tuple(radiation.participating_patches(rname))}


SUBAPI = FieldsAPI

__all__ = ['FREE_STREAM', 'FieldsAPI', 'SUBAPI', 'SetupFieldInfo', 'SetupFieldValue']


# ------------------------------------------------- FF-0256 (2026-11-21; module tail)
# One code path for person and API (owner rule): ``boundary.freeStream.offered`` set(True) now makes the
# boundary a Free Stream boundary through the function the type picker's operation runs
# (commands/boundary/type_ops.set_type, boundary.type.set), instead of the S-COPY above: the offer rule
# (with the FoamMesh constraint-patch rule), the pair release only when the partner names this boundary
# back (FF-0410), and the refusal of a change that orphans the partner of a pair (BND2 Q3, FF-0502) are
# that operation's. A refusal of it is answered as this layer's ValidationError. Appended so no cited
# line moves (FF-H712).
_FREE_STREAM_PARTNER_WORDS = ('; this field cannot give partner_type: make the change through '
                              'boundary.type.set with type freeStream and partner_type')


def _free_stream_orphan_error(db, bcid) -> list:
    from foamflow.commands.boundary import applies, type_ops
    ctx = applies.context(db, bcid)
    if ctx['type'] == 'freeStream' or 'freeStream' not in type_ops.offered_types(ctx):
        return []
    refused = type_ops.orphan_refusal(db, ctx, 'freeStream')
    if not refused:
        return []
    return [_err('value', refused[1], refused[2] + _FREE_STREAM_PARTNER_WORDS)]


_check_copying_type_rule = _check


def _check_through_type_operation(db, field_id: str, scope, value) -> tuple:
    errors, not_offered, plan = _check_copying_type_rule(db, field_id, scope, value)
    if field_id == FREE_STREAM and not errors and not not_offered:
        errors = _free_stream_orphan_error(db, plan)
    return errors, not_offered, plan


_check_through_type_operation.__wrapped__ = _check_copying_type_rule
_check = _check_through_type_operation

_apply_boundary_type_copy = _apply_boundary_type


def _apply_boundary_type_through_type_operation(db, tx, bcid: str, new_type: str) -> None:
    from foamflow.commands.boundary import type_ops
    from foamflow.commands.errors import CommandError
    try:
        type_ops.set_type(bcid, new_type)
    except CommandError as err:
        errors = [_err(str(e.get('field', '') or 'value'), str(e.get('code', '')),
                       str(e.get('message', '')) + (_FREE_STREAM_PARTNER_WORDS if e.get('field') == 'partner_type'
                                                    else ''))
                  for e in getattr(err, 'errors', ())] or [_err('value', err.code, err.message)]
        raise ValidationError(errors=errors) from err


_apply_boundary_type_through_type_operation.__wrapped__ = _apply_boundary_type_copy
_apply_boundary_type = _apply_boundary_type_through_type_operation
