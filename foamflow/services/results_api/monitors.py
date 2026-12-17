# -*- coding: utf-8 -*-
"""``results().monitors`` -- monitor definitions (owner MON-EXPR, API_CONTRACTS §9).

12 ops (MON-08 rename removed by D-3).  Monitors are the five persisted kinds
of ``foamflow.base.monitor.monitor``: ``force``, ``point``, ``surface``,
``volume`` and ``function_object``.  A spec is a plain dict::

    common : name, writeInterval (int >= 1), showChart (bool), enabled (bool)
    force  : boundaries [bcid|patch name], centerOfRotation Vec3, pitchAxisDirection Vec3,
             forceDirection {specificationMethod 'direct'|'AoA_AoS', dragDirection, liftDirection,
                             angleOfAttack, angleOfSideslip}
    point  : field {field, category?, component?}, coordinate Vec3,
             snapOntoBoundary bcid|None, region (required when not snapped)
    surface: field, reportType (SurfaceReportType value), surface bcid
    volume : field, reportType (VolumeReportType value), volume czid
    function_object: functionObjectKey, region, patches [bcid], fields [str], expressionRefs [uuid]

``set_enabled`` writes the schema-v64 leaf ``enabled`` (default true).  On a
v63 schema the typed kinds refuse it (PersistenceError, rolled back); the
function-object kind accepts it already.
"""
from __future__ import annotations

import copy
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ._base import SubAPI
from ._jobs import start_job
from ._tx import transaction
from .errors import (NotFoundError, PersistenceError, ReferencedError, UnsupportedError,
                     ValidationError)
from .types import (ObjectRef, OpReceipt, Reference, ValidationReport, _ApiValue, check_etag,
                    etag_of_element, store_text, vec3)

KINDS = ('force', 'point', 'surface', 'volume', 'function_object')
COMPONENTS = {'magnitude': 1, 'x': 2, 'y': 4, 'z': 8, 'vector': 16}  # 16: monitor.FULL_VECTOR (GG-077)
COMMON_KEYS = ('name', 'writeInterval', 'showChart', 'enabled')
KIND_KEYS = {
    'force': ('boundaries', 'centerOfRotation', 'pitchAxisDirection', 'forceDirection'),
    'point': ('field', 'coordinate', 'snapOntoBoundary', 'region'),
    'surface': ('field', 'reportType', 'surface'),
    'volume': ('field', 'reportType', 'volume'),
    'function_object': ('functionObjectKey', 'region', 'patches', 'fields', 'expressionRefs'),
}
FLOW_RATE_REPORTS = ('massFlowRate', 'volumeFlowRate', 'flowSplit')   # AK P303: the flow split sums the flux too
UNSAFE_NAME = re.compile(r'["\[\]<>&]')


# --------------------------------------------------------------------- values
@dataclass(frozen=True)
class MonitorRecord(_ApiValue):
    id: str
    name: str
    kind: str
    writeInterval: str
    functionName: str
    showChart: bool
    enabled: bool
    region: str
    fields: tuple
    patches: tuple
    expressionRefs: tuple
    etag: str
    options: dict = field(default_factory=dict)


@dataclass(frozen=True)
class MonitorSeries(_ApiValue):
    id: str
    function_name: str
    region: str
    times: tuple                  # union of every quantity's times, strictly increasing
    quantities: dict              # file name -> {'times': (...), 'columns': {name: (...)}}
    files: tuple                  # ({'path', 'sha256'}, ...)
    dimensions: Optional[tuple] = None
    note: str = ''


# --------------------------------------------------------------------- model access
def _mon():
    from foamflow.base.monitor import monitor
    return monitor


def _kind_of(monitor_type) -> str:
    m = _mon()
    return {m.MonitorType.FORCE: 'force', m.MonitorType.POINT: 'point', m.MonitorType.SURFACE: 'surface',
            m.MonitorType.VOLUME: 'volume', m.MonitorType.FUNCTION_OBJECT: 'function_object'}[monitor_type]


def _locate(mid):
    """(kind, xpath, config) of monitor ``mid`` or NotFoundError."""
    m = _mon()
    kind, xpath = m.monitorXPath(str(mid))
    if kind is None:
        raise NotFoundError(f'monitor {mid} not found', id=str(mid))
    return _kind_of(kind), xpath, m.MonitorManager.getMonitor(str(mid))


def _etag(xpath) -> str:
    from foamflow.coredb import coredb
    return etag_of_element(coredb.CoreDB().getElement(xpath))


def _field_spec(mf) -> dict:
    from foamflow.openfoam.solver_field import getSolverFieldName
    comp = {v: k for k, v in COMPONENTS.items()}.get(int(mf.component), 'magnitude')
    return {'field': mf.field.codeName, 'category': mf.field.category.value,
            'solverName': getSolverFieldName(mf.field), 'component': comp}


def _record(kind, xpath, cfg) -> MonitorRecord:
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.coredb.cell_zone_db import CellZoneDB
    from foamflow.coredb import coredb
    base = cfg.monitorBase
    region, fields, patches, refs, options = '', (), (), (), {}
    if kind == 'force':
        region, patches = cfg.region, tuple(BoundaryDB.getBoundaryName(b) for b in cfg.boundaries)
        fd = cfg.forceDirection
        options = {'boundaries': tuple(cfg.boundaries),
                   'centerOfRotation': tuple(cfg.centerOfRotation.toFloatList()),
                   'pitchAxisDirection': None if cfg.pitchAxisDirection is None else tuple(cfg.pitchAxisDirection.toFloatList()),  # DF-23
                   'forceDirection': {'specificationMethod': fd.specificationMethod.value,
                                      'dragDirection': tuple(fd.dragDirection.toFloatList()),
                                      'liftDirection': tuple(fd.liftDirection.toFloatList()),
                                      'angleOfAttack': fd.angleOfAttack,
                                      'angleOfSideslip': fd.angleOfSideslip}}
    elif kind == 'point':
        snapped = cfg.snapOntoBoundary not in ('0', '', None)
        region = BoundaryDB.getBoundaryRegion(cfg.snapOntoBoundary) if snapped else cfg.region
        fields = (cfg.field.openfoamField(),)
        options = {'field': _field_spec(cfg.field), 'coordinate': tuple(cfg.coordinate.toFloatList()),
                   'snapOntoBoundary': cfg.snapOntoBoundary if snapped else None}
    elif kind == 'surface':
        region = BoundaryDB.getBoundaryRegion(cfg.surface)
        patches = (BoundaryDB.getBoundaryName(cfg.surface),)
        fields = (cfg.field.openfoamField(),)
        options = {'field': _field_spec(cfg.field), 'reportType': cfg.reportType.value,
                   'surface': cfg.surface}
    elif kind == 'volume':
        known = coredb.CoreDB().exists(CellZoneDB.getXPath(cfg.volume))  # FF-1114f: a gone zone has no region
        region = CellZoneDB.getCellZoneRegion(cfg.volume) if known else ''
        fields = (cfg.field.openfoamField(),)
        options = {'field': _field_spec(cfg.field), 'reportType': cfg.reportType.value,
                   'volume': cfg.volume}
    else:
        region, fields, patches = cfg.region, tuple(cfg.fields), tuple(cfg.patches)
        refs = tuple(str(r) for r in cfg.expressionRefs)
        options = {'functionObjectKey': cfg.functionObjectKey}
    return MonitorRecord(id=str(base.uuid), name=base.name, kind=kind, writeInterval=str(base.writeInterval),
                         functionName=base.functionName, showChart=bool(base.showChart),
                         enabled=bool(getattr(base, 'enabled', True)), region=region or '',
                         fields=fields, patches=patches, expressionRefs=refs,
                         etag=_etag(xpath), options=options)


def _spec_of(kind, cfg) -> dict:
    """The spec dict that rebuilds ``cfg`` (the base of a ``set`` patch)."""
    from foamflow.coredb.boundary_db import BoundaryDB
    base = cfg.monitorBase
    spec = {'name': base.name, 'writeInterval': base.writeInterval, 'showChart': bool(base.showChart),
            'enabled': bool(getattr(base, 'enabled', True))}
    if kind == 'force':
        fd = cfg.forceDirection
        spec.update(boundaries=list(cfg.boundaries), centerOfRotation=cfg.centerOfRotation.toFloatList(),
                    pitchAxisDirection=None if cfg.pitchAxisDirection is None else cfg.pitchAxisDirection.toFloatList(),  # DF-23
                    forceDirection={'specificationMethod': fd.specificationMethod.value,
                                    'dragDirection': fd.dragDirection.toFloatList(),
                                    'liftDirection': fd.liftDirection.toFloatList(),
                                    'angleOfAttack': fd.angleOfAttack, 'angleOfSideslip': fd.angleOfSideslip})
    elif kind == 'point':
        snapped = cfg.snapOntoBoundary not in ('0', '', None)
        spec.update(field=_field_spec(cfg.field), coordinate=cfg.coordinate.toFloatList(),
                    snapOntoBoundary=cfg.snapOntoBoundary if snapped else None,
                    region=BoundaryDB.getBoundaryRegion(cfg.snapOntoBoundary) if snapped else cfg.region)
    elif kind == 'surface':
        spec.update(field=_field_spec(cfg.field), reportType=cfg.reportType.value, surface=cfg.surface)
    elif kind == 'volume':
        spec.update(field=_field_spec(cfg.field), reportType=cfg.reportType.value, volume=cfg.volume)
    else:
        spec.update(functionObjectKey=cfg.functionObjectKey, region=cfg.region, patches=list(cfg.patches),
                    fields=list(cfg.fields), expressionRefs=[str(r) for r in cfg.expressionRefs])
    return spec


# --------------------------------------------------------------------- spec -> configuration
class _Errors:
    def __init__(self):
        self.items = []

    def add(self, path, code, message):
        self.items.append({'path': path, 'code': code, 'message': message})

    def raise_if_any(self, cls=ValidationError):
        if self.items:
            raise cls(errors=self.items)


def offered_function_object_keys() -> tuple:
    """Registry keys the function-object monitor dialog offers (function_object_dialog.py:123)."""
    from foamflow.openfoam.function_objects.registry import get_function_object_registry
    reg = get_function_object_registry()
    return tuple(s.key for s in reg.by_workflow('monitor')
                 if s.writer_functions.get('monitor') and not s.gui.monitor_action
                 and s.gui.monitor_group not in ('Cloud', 'Typed'))  # GG-796: needs a cloud + options; the dialog only


def _interval(value, errs) -> str:
    if isinstance(value, bool):
        errs.add('writeInterval', 'interval', 'writeInterval must be an integer >= 1')
        return '1'
    try:
        f = float(str(value).strip())
    except (TypeError, ValueError):
        errs.add('writeInterval', 'interval', f'writeInterval {value!r} is not a number')
        return '1'
    if not f.is_integer() or f < 1:
        # the dialogs accept any PFloat > 0 (e.g. 0.5) but ControlDict int()s it (A2 finding)
        errs.add('writeInterval', 'interval', f'writeInterval {value!r} must be an integer >= 1 '
                                              '(the function objects use timeStep intervals)')
        return '1'
    return str(int(f))


def _vector(value, path, errs):
    from foamflow.base.xml_helper import Vector
    try:
        x, y, z = vec3(value, path)
    except ValidationError as e:
        errs.items.extend(e.errors)
        return Vector.zero()
    from foamflow_core.pfloat import PFloat
    return Vector(PFloat(store_text(x)), PFloat(store_text(y)), PFloat(store_text(z)))


def _bcid(value, path, errs, *, case_checks=True) -> Optional[str]:
    """A boundary id from a bcid or a patch name ('region:name' or 'name')."""
    from foamflow.coredb import coredb
    if not case_checks:
        return str(value)
    db = coredb.CoreDB()
    s = str(value).strip()
    if s and db.exists(f'/regions/region/boundaryConditions/boundaryCondition[@bcid="{s}"]'):
        return s
    # FF-1114k: a patch name may hold ':' ('motorBike_frt-fairing:001%1'): split only after a region's name
    wanted = [(r, s[len(r) + 1:]) for r in db.getRegions() if r and s.startswith(r + ':')] + [(None, s)]
    elements = db.getElements('/regions/region/boundaryConditions/boundaryCondition')
    for rname, bname in wanted:
        for e in elements:
            name = e.findtext('{*}name')
            region = e.getparent().getparent().findtext('{*}name')
            if name == bname and (rname is None or rname == region):
                return e.get('bcid')
    errs.add(path, 'not_found', f'no boundary {value!r}')
    return None


def _monitor_field(spec, path, errs, *, case_checks=True, expressions=False):
    from foamflow.base.constants import VectorComponent
    from foamflow.base.monitor.monitor import MonitorField
    from foamflow.openfoam.solver_field import getSolverFieldName, reportFields  # P-RMEX-23: static p offered
    if isinstance(spec, str):
        spec = {'field': spec}
    if not isinstance(spec, dict) or not spec.get('field'):
        errs.add(path, 'required', 'select a field')
        return None
    name, category = str(spec['field']), spec.get('category')
    comp = str(spec.get('component') or 'magnitude').lower()
    if comp not in COMPONENTS:
        errs.add(path + '.component', 'component', f'component {comp!r} is not one of {sorted(COMPONENTS)}')
        comp = 'magnitude'
    candidates = reportFields() if case_checks else []   # STATIC_PRESSURE beside p_rgh (REP D-1)
    if case_checks and expressions:    # X1a: surface / volume monitors also report a saved expression
        from foamflow.base.expression.expression import ExpressionManager
        from foamflow.base.field import ExpressionField
        candidates = list(candidates) + [ExpressionField(x.uuid) for x in ExpressionManager.getExpressions()]
    match = next((f for f in candidates if (f.codeName == name or getSolverFieldName(f) == name or getattr(f, 'expressionUuid', None) == name)
                  and (category in (None, '') or f.category.value == category)), None)
    if match is None:
        if case_checks:
            errs.add(path, 'field_unavailable', f'field {name!r} is not available for the current models')
        return None
    return MonitorField(match, VectorComponent(COMPONENTS[comp]))


def _check_region_field(region, mf, path, errs, what):
    """The dialogs' solid-region and user-scalar refusals (point/surface/volume dialogs)."""
    from foamflow.base.constants import FieldCategory
    from foamflow.base.field import TEMPERATURE
    from foamflow.base.material.material import Phase
    from foamflow.coredb.region_db import RegionDB
    from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
    if mf is None:
        return
    if RegionDB.getPhase(region) == Phase.SOLID and mf.field != TEMPERATURE:
        errs.add(path, 'solid_region_field', 'only the temperature field can be configured for a solid region')
    if mf.field.category == FieldCategory.USER_SCALAR and region != UserDefinedScalarsDB.getRegion(
            mf.field.codeName):
        errs.add(path, 'scalar_region', f'the region where the scalar field is configured does not contain '
                                        f'the selected {what}')


def build_configuration(kind, spec, *, existing=None, own_id=None, case_checks=True):
    """(configuration, errors) for ``spec``; ``existing`` is the edited configuration."""
    m = _mon()
    from foamflow.base.base import DirectionSpecificationMethod
    from foamflow.coredb import coredb
    from foamflow.openfoam.function_objects.surface_field_value import SurfaceReportType
    from foamflow.openfoam.function_objects.vol_field_value import VolumeReportType
    errs = _Errors()
    if kind not in KINDS:
        errs.add('kind', 'kind', f'unknown monitor kind {kind!r}; one of {list(KINDS)}')
        return None, errs
    if not isinstance(spec, dict):
        errs.add('', 'shape', 'spec must be a dict')
        return None, errs
    for k in spec:
        if k not in COMMON_KEYS + KIND_KEYS[kind]:
            errs.add(k, 'unknown_key', f'{k!r} is not an option of a {kind} monitor')

    mtype = {'force': m.MonitorType.FORCE, 'point': m.MonitorType.POINT, 'surface': m.MonitorType.SURFACE,
             'volume': m.MonitorType.VOLUME, 'function_object': m.MonitorType.FUNCTION_OBJECT}[kind]
    if existing is not None:
        cfg = copy.deepcopy(existing)
    elif kind == 'function_object':
        cfg = m.FunctionObjectMonitorConfiguration.new(str(spec.get('functionObjectKey') or ''))
    else:
        cfg = {'force': m.ForceMonitorConfiguration, 'point': m.PointMonitorConfiguration,
               'surface': m.SurfaceMonitorConfiguration, 'volume': m.VolumeMonitorConfiguration}[kind].new()
    base = cfg.monitorBase
    base.type = mtype

    name = str(spec.get('name', base.name) or '').strip()
    if not name:
        errs.add('name', 'required', 'enter a monitor name')
    elif UNSAFE_NAME.search(name):
        errs.add('name', 'name_syntax', 'a monitor name cannot contain " [ ] < > &')
    elif case_checks and name != (existing.monitorBase.name if existing is not None else None) \
            and m.MonitorManager.isExistingName(name):
        errs.add('name', 'name_collision', f'name "{name}" already exists')
    base.name = name
    base.writeInterval = _interval(spec.get('writeInterval', base.writeInterval), errs)
    for flag in ('showChart', 'enabled'):
        if flag in spec:
            if not isinstance(spec[flag], bool):
                errs.add(flag, 'type', f'{flag} must be a bool')
            else:
                setattr(base, flag, spec[flag])

    db = coredb.CoreDB() if case_checks else None
    regions = db.getRegions() if case_checks else []

    if kind == 'force':
        bcs = spec.get('boundaries', cfg.boundaries)
        if not bcs:
            errs.add('boundaries', 'required', 'select boundaries')
        resolved = [b for i, x in enumerate(bcs or ()) if (b := _bcid(x, f'boundaries[{i}]', errs,
                                                                       case_checks=case_checks))]
        cfg.boundaries = resolved
        if case_checks and resolved:
            from foamflow.coredb.boundary_db import BoundaryDB
            rs = {BoundaryDB.getBoundaryRegion(b) for b in resolved}
            if len(rs) > 1:
                errs.add('boundaries', 'region_mix', f'boundaries span regions {sorted(rs)}')
            cfg.region = sorted(rs)[0]
        if 'centerOfRotation' in spec:
            cfg.centerOfRotation = _vector(spec['centerOfRotation'], 'centerOfRotation', errs)
        if 'pitchAxisDirection' in spec:
            cfg.pitchAxisDirection = None if spec['pitchAxisDirection'] is None else _vector(spec['pitchAxisDirection'], 'pitchAxisDirection', errs)  # DF-23: None = blank
        fd = spec.get('forceDirection')
        if fd is not None:
            if not isinstance(fd, dict):
                errs.add('forceDirection', 'shape', 'forceDirection must be a dict')
            else:
                try:
                    method = DirectionSpecificationMethod(fd.get('specificationMethod',
                                                                 cfg.forceDirection.specificationMethod.value))
                except ValueError:
                    errs.add('forceDirection.specificationMethod', 'choice',
                             f"specificationMethod must be one of {[x.value for x in DirectionSpecificationMethod]}")
                    method = cfg.forceDirection.specificationMethod
                cfg.forceDirection.specificationMethod = method
                for key in ('dragDirection', 'liftDirection'):
                    if key in fd:
                        setattr(cfg.forceDirection, key, _vector(fd[key], f'forceDirection.{key}', errs))
                for key in ('angleOfAttack', 'angleOfSideslip'):
                    if key in fd:
                        try:
                            v = float(fd[key])
                            if v != v or v in (float('inf'), float('-inf')):
                                raise ValueError
                            setattr(cfg.forceDirection, key, str(fd[key]))
                        except (TypeError, ValueError):
                            errs.add(f'forceDirection.{key}', 'not_a_number', f'{key} must be a finite number')
    elif kind in ('point', 'surface', 'volume'):
        if 'field' in spec or existing is None:
            mf = _monitor_field(spec.get('field'), 'field', errs, case_checks=case_checks, expressions=kind != 'point')
            if mf is not None:
                cfg.field = mf
        if kind == 'point':
            if 'coordinate' in spec:
                cfg.coordinate = _vector(spec['coordinate'], 'coordinate', errs)
            snap = spec.get('snapOntoBoundary', cfg.snapOntoBoundary)
            if snap in (None, '', '0', 0):
                cfg.snapOntoBoundary = '0'
                region = spec.get('region', cfg.region)
                if not region and '' not in regions:   # '' names the single-region case (P-RMEX-21)
                    errs.add('region', 'required', 'a point monitor needs its region (the API does not '
                                                   'locate points in the mesh)')
                elif case_checks and region not in regions:
                    errs.add('region', 'region_unavailable', f'no region {region!r}')
                cfg.region = region or ''
            else:
                b = _bcid(snap, 'snapOntoBoundary', errs, case_checks=case_checks)
                cfg.snapOntoBoundary = b or '0'
                if b and case_checks:
                    from foamflow.coredb.boundary_db import BoundaryDB
                    cfg.region = BoundaryDB.getBoundaryRegion(b)
            if case_checks and cfg.region in regions:
                _check_region_field(cfg.region, cfg.field, 'field', errs, 'Point')
        elif kind == 'surface':
            if 'reportType' in spec:
                try:
                    cfg.reportType = SurfaceReportType(spec['reportType'])
                except ValueError:
                    errs.add('reportType', 'choice', f'reportType must be one of '
                                                     f'{[x.value for x in SurfaceReportType]}')
            if cfg.reportType.value in FLOW_RATE_REPORTS:      # surface_dialog._updateInputFields
                from foamflow.base.constants import VectorComponent
                from foamflow.base.field import VELOCITY
                from foamflow.base.monitor.monitor import MonitorField
                cfg.field = MonitorField(VELOCITY, VectorComponent.MAGNITUDE)
            surface = spec.get('surface', None if existing is None else cfg.surface)
            if not surface or surface == '0':
                errs.add('surface', 'required', 'select a surface')
            else:
                b = _bcid(surface, 'surface', errs, case_checks=case_checks)
                if b:
                    cfg.surface = b
                    if case_checks:
                        from foamflow.coredb.boundary_db import BoundaryDB
                        _check_region_field(BoundaryDB.getBoundaryRegion(b), cfg.field, 'field', errs, 'Surface')
        else:
            if 'reportType' in spec:
                try:
                    cfg.reportType = VolumeReportType(spec['reportType'])
                except ValueError:
                    errs.add('reportType', 'choice', f'reportType must be one of '
                                                     f'{[x.value for x in VolumeReportType]}')
            volume = spec.get('volume', None if existing is None else cfg.volume)
            if not volume or volume == '0':
                errs.add('volume', 'required', 'select a volume')
            elif case_checks:
                from foamflow.coredb.cell_zone_db import CellZoneDB
                czid, why = CellZoneDB.resolveCellZone(volume)  # FF-1114f: a czid or a zone name
                if czid is None:
                    errs.add('volume', 'not_found', why)
                else:
                    cfg.volume = czid
                    _check_region_field(CellZoneDB.getCellZoneRegion(czid), cfg.field, 'field', errs, 'Volume')
            else:
                cfg.volume = str(volume)
    else:
        _function_object_spec(cfg, spec, errs, regions, case_checks)
    return cfg, errs


def _function_object_spec(cfg, spec, errs, regions, case_checks):
    from foamflow.openfoam.function_objects.registry import (fields_refusal, get_function_object_registry,
                                                              region_refusal)
    key = str(spec.get('functionObjectKey', cfg.functionObjectKey) or '')
    offered = offered_function_object_keys()
    if key not in offered:
        errs.add('functionObjectKey', 'choice', f'function object {key!r} is not offered as a monitor; '
                                                f'one of {list(offered)}')
        return
    cfg.functionObjectKey = key
    fo = get_function_object_registry().get(key)
    region = spec.get('region', cfg.region) or ''
    if case_checks and region and region not in regions:
        errs.add('region', 'region_unavailable', f'no region {region!r}')
    cfg.region = region
    needs_patches = 'patches' in fo.required_inputs or 'patch' in fo.required_inputs
    needs_fields = 'fields' in fo.required_inputs or 'field' in fo.required_inputs
    patches = list(spec.get('patches', cfg.patches) or [])
    if needs_patches and not patches:
        errs.add('patches', 'required', 'select patches')
    cfg.patches = [b for i, p in enumerate(patches)
                   if (b := _bcid(p, f'patches[{i}]', errs, case_checks=case_checks))]
    fields = spec.get('fields', cfg.fields) or []
    if isinstance(fields, str):
        fields = [f for f in fields.replace(',', ' ').split() if f]
    cfg.fields = [str(f) for f in fields]
    if needs_fields and not cfg.fields:
        errs.add('fields', 'required', 'enter fields')
    elif needs_fields and (msg := fields_refusal(key, cfg.fields)):
        errs.add('fields', 'fields_refused', msg)
    if case_checks and (msg := region_refusal(key, region)):
        errs.add('region', 'region_refused', msg)
    refs = [str(r) for r in (spec.get('expressionRefs', cfg.expressionRefs) or [])]
    cfg.expressionRefs = refs
    if case_checks and refs:
        _check_expression_refs(refs, region, errs)


def _check_expression_refs(refs, region, errs):
    """Each ref exists, lives in the monitor region (or ''), and validates with its closure."""
    from foamflow.base.expression.expression import ExpressionManager, validateExpressionStrict
    from .expressions import api_error_of
    by_id = {str(x.uuid): x for x in ExpressionManager.getExpressions()}
    for i, ref in enumerate(refs):
        x = by_id.get(ref)
        if x is None:
            errs.add(f'expressionRefs[{i}]', 'expression_not_found', f'no expression {ref}')
            continue
        if (x.region or '') not in ('', region or ''):
            errs.add(f'expressionRefs[{i}]', 'region_mismatch',
                     f"expression '{x.name}' belongs to region '{x.region}', not '{region}'")
            continue
        try:
            validateExpressionStrict(x)
        except Exception as exc:  # noqa: BLE001 -- every refusal is reported by code
            api = api_error_of(exc)
            code = api.errors[0]['code'] if isinstance(api, ValidationError) and api.errors else api.code
            errs.add(f'expressionRefs[{i}]', code, f"expression '{x.name}': {exc}")


# --------------------------------------------------------------------- persistence helpers
def _add(kind, cfg):
    mm = _mon().MonitorManager
    {'force': mm.addForceMonitor, 'point': mm.addPointMonitor, 'surface': mm.addSurfaceMonitor,
     'volume': mm.addVolumeMonitor, 'function_object': mm.addFunctionObjectMonitor}[kind](cfg)


def _update(kind, cfg):
    mm = _mon().MonitorManager
    try:
        {'force': mm.updateForceMonitor, 'point': mm.updatePointMonitor, 'surface': mm.updateSurfaceMonitor,
         'volume': mm.updateVolumeMonitor, 'function_object': mm.updateFunctionObjectMonitor}[kind](cfg)
    except ValueError as exc:                     # ValueException via dbErrorToMessage
        raise ValidationError(errors=[{'path': '', 'code': 'store_value', 'message': str(exc)}]) from exc


def _remove(kind, mid):
    mm = _mon().MonitorManager
    {'force': mm.removeForceMonitor, 'point': mm.removePointMonitor, 'surface': mm.removeSurfaceMonitor,
     'volume': mm.removeVolumeMonitor, 'function_object': mm.removeFunctionObjectMonitor}[kind](mid)


def _plot_references(record) -> list:
    """Plot definitions whose options name this monitor's functionName or id (MON-10 consumers)."""
    from foamflow.base.plot.plot_definition import PlotDefinitionManager
    wanted = {record.functionName, record.id}
    out = []

    def hits(value, path):
        if isinstance(value, dict):
            for k, v in value.items():
                yield from hits(v, f'{path}.{k}')
        elif isinstance(value, (list, tuple)):
            for i, v in enumerate(value):
                yield from hits(v, f'{path}[{i}]')
        elif any(w and (str(value) == w or str(value).startswith(w + '/') or str(value).startswith(w + '_'))
                 for w in wanted):
            yield path

    for plot in PlotDefinitionManager.plots():
        for slot in hits(plot.options, 'plot.options'):
            out.append(Reference('plot', str(plot.uuid), plot.name, slot))
    return out


def plan_for(cfgs) -> dict:
    from foamflow.openfoam.system.control_dict import plan_monitor_functions
    return plan_monitor_functions([copy.deepcopy(c) for c in cfgs])


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _canonical_names(function_dir: Path) -> list:
    """Quantity file names below ``<fn>/<time>/``, restart rewrites (``x_<t>.dat``) folded."""
    names = set()
    for d in function_dir.iterdir() if function_dir.is_dir() else ():
        if d.is_dir():
            names.update(f.name for f in d.iterdir() if f.is_file())
    out = []
    for n in sorted(names):
        stem, dot, suffix = n.partition('.')
        base, _, tail = stem.rpartition('_')
        try:
            float(tail)
            rewrite = bool(base) and (base + (dot + suffix if dot else '')) in names
        except ValueError:
            rewrite = False
        if not rewrite:
            out.append(n)
    return out


def read_monitor_series(case_root, record, time_range=None, columns=None, since_time=None) -> MonitorSeries:
    import math
    from foamflow.openfoam.post_processing.post_file_reader import outputSegments, readFunctionObjectOutput
    pp = Path(case_root) / 'postProcessing'
    if record.region:
        pp = pp / record.region
    dirs = [pp / record.functionName]
    if record.kind == 'force':
        dirs.append(pp / (record.functionName + '_forces'))
    quantities, files, all_times = {}, [], set()
    for d in dirs:
        for name in _canonical_names(d):
            frame = readFunctionObjectOutput(d, name)
            if frame is None or frame.empty:
                continue
            if time_range is not None:
                lo, hi = time_range
                frame = frame[(frame.index >= float(lo)) & (frame.index <= float(hi))]
            if since_time is not None:          # incremental read: only rows after the caller's last time
                frame = frame[frame.index > float(since_time)]
            # FF-1117u: a name repeated in one v13 header (volFieldValue ``location cell`` per field) is read
            # by POSITION and named like the History frame (_plot_frames._unique_columns: ``location (2)``);
            # frame[name] on a repeated name is a frame, and iterating it gave "could not convert 'hB'".
            from ._plot_frames import _unique_columns
            frame = _unique_columns(frame)
            cols = [c for c in frame.columns if columns is None or c in columns]
            key = name if d.name == record.functionName else f'{d.name}/{name}'
            times = tuple(float(t) for t in frame.index)
            quantities[key] = {'times': times,
                               'columns': {str(c): tuple(float(v) if v == v else math.nan for v in frame[c])
                                           for c in cols}}
            all_times.update(times)
            for seg in outputSegments(d, name):
                files.append({'path': str(seg), 'sha256': _sha256(seg)})
    note = '' if quantities else f'no output under {pp / record.functionName}'
    return MonitorSeries(id=record.id, function_name=record.functionName, region=record.region,
                         times=tuple(sorted(all_times)), quantities=quantities, files=tuple(files),
                         dimensions=None, note=note or 'function-object .dat files carry no dimensions')


# --------------------------------------------------------------------- the sub-API
class MonitorsAPI(SubAPI):
    NAME = 'monitors'

    # MON-01 D
    def kinds(self) -> tuple:
        """Kinds, their option keys and the offered function-object registry keys."""
        from foamflow.openfoam.function_objects.surface_field_value import SurfaceReportType
        from foamflow.openfoam.function_objects.vol_field_value import VolumeReportType
        out = []
        for k in KINDS:
            info = {'kind': k, 'options': list(COMMON_KEYS + KIND_KEYS[k])}
            if k == 'surface':
                info['reportType'] = [x.value for x in SurfaceReportType]
            elif k == 'volume':
                info['reportType'] = [x.value for x in VolumeReportType]
            elif k == 'function_object':
                info['functionObjectKeys'] = list(offered_function_object_keys())
            out.append(info)
        return tuple(out)

    # MON-02 G
    def list(self, kind=None) -> tuple:
        self._require_case()
        if kind is not None and kind not in KINDS:
            raise ValidationError(errors=[{'path': 'kind', 'code': 'kind', 'message': f'unknown kind {kind!r}'}])
        m = _mon()
        out = []
        for mk, xp in m._MONITOR_KIND_XPATHS:
            k = _kind_of(mk)
            if kind is not None and k != kind:
                continue
            from foamflow.coredb import coredb
            for e in coredb.CoreDB().getElements(xp):
                uid = e.findtext('{*}uuid')
                out.append(self.get(uid))
        return tuple(out)

    # MON-03 G
    def get(self, id) -> MonitorRecord:
        self._require_case()
        kind, xpath, cfg = _locate(id)
        return _record(kind, xpath, cfg)

    # MON-04 P
    def validate(self, kind, spec, *, id=None) -> ValidationReport:
        case_checks = self.ctx is not None
        if case_checks:
            self._require_case()
        existing = None
        if id is not None and case_checks:
            k, _x, existing = _locate(id)
            if k != kind:
                return ValidationReport(False, ({'path': 'kind', 'code': 'kind',
                                                 'message': f'monitor {id} is a {k} monitor'},))
        _cfg, errs = build_configuration(kind, spec, existing=existing, case_checks=case_checks)
        warnings = () if case_checks else ('no case open: references were not checked',)
        return ValidationReport(not errs.items, tuple(errs.items), warnings, {'kind': kind})

    # MON-05 P
    def plan(self, id_or_spec) -> dict:
        """``{'functions': {name: dict}, 'emitted': bool}`` exactly as ControlDict.build writes them."""
        self._require_case()
        if isinstance(id_or_spec, dict):
            spec = dict(id_or_spec)
            kind = spec.pop('kind', None)
            cfg, errs = build_configuration(kind, spec)
            errs.raise_if_any()
        else:
            _k, _x, cfg = _locate(id_or_spec)
        enabled = bool(getattr(cfg.monitorBase, 'enabled', True))
        try:
            functions = plan_for([cfg])
        except Exception as exc:  # noqa: BLE001 -- a generator refusal is a validation result
            raise ValidationError(errors=[{'path': '', 'code': 'plan_refused', 'message': str(exc)}]) from exc
        return {'functionName': cfg.monitorBase.functionName, 'functions': functions, 'emitted': enabled}

    # MON-06 T
    def create(self, kind, spec, *, name=None) -> OpReceipt:
        self._guard_mutation('MON-06')
        spec = dict(spec or {})
        if name is not None:
            spec['name'] = name
        cfg, errs = build_configuration(kind, spec)
        errs.raise_if_any()
        enabled = bool(getattr(cfg.monitorBase, 'enabled', True))
        with transaction():
            _add(kind, cfg)
            if not enabled:
                _mon().MonitorManager.setEnabled(str(cfg.monitorBase.uuid), False)
        _k, xpath, _c = _locate(cfg.monitorBase.uuid)
        return OpReceipt('MON-06', ObjectRef('monitor', str(cfg.monitorBase.uuid)), None, _etag(xpath),
                         self.ctx.current_generation(), True)

    # MON-07 T
    def set(self, id, patch, *, if_match=None) -> OpReceipt:
        self._guard_mutation('MON-07')
        kind, xpath, cfg = _locate(id)
        before = _etag(xpath)
        check_etag(before, if_match)
        patch = dict(patch or {})
        if 'name' in patch and patch['name'] != cfg.monitorBase.name:
            raise UnsupportedError('monitor rename is not offered (D-3)', reason='not_offered', op='MON-08')
        if 'kind' in patch and patch['kind'] != kind:
            raise UnsupportedError('a monitor cannot change kind', reason='kind')
        patch.pop('kind', None)
        new, errs = build_configuration(kind, patch, existing=cfg)
        errs.raise_if_any()
        mm = _mon().MonitorManager
        with transaction():
            _update(kind, new)
            if kind == 'force' and 'pitchAxisDirection' in patch:
                from foamflow.coredb import coredb
                coredb.CoreDB().replaceElement(xpath + '/pitchAxisDirection',
                                               _mon().pitchAxisOrBlank(new.pitchAxisDirection).toElement('pitchAxisDirection'))  # DF-23
            if 'showChart' in patch:
                mm.setShowChart(str(id), bool(new.monitorBase.showChart))
            if 'enabled' in patch and bool(new.monitorBase.enabled) != mm.isEnabled(str(id)):
                mm.setEnabled(str(id), bool(new.monitorBase.enabled))
        return OpReceipt('MON-07', ObjectRef('monitor', str(id)), before, _etag(xpath),
                         self.ctx.current_generation(), True)

    # MON-09 T
    def duplicate(self, id, *, name=None) -> OpReceipt:
        self._guard_mutation('MON-09')
        from uuid import uuid4
        from foamflow_core.natural_name_uuid import uuidToNnstr
        m = _mon()
        kind, _xpath, cfg = _locate(id)
        dup = copy.deepcopy(cfg)
        dup.monitorBase.uuid = uuid4()
        dup.monitorBase.functionName = uuidToNnstr(dup.monitorBase.uuid)
        new_name = name if name is not None else m.MonitorBaseConfiguration.newName(cfg.monitorBase.type)
        _c, errs = build_configuration(kind, {'name': new_name}, existing=dup)
        errs.raise_if_any()
        dup.monitorBase.name = str(new_name).strip()
        with transaction():
            _add(kind, dup)
        _k, nx, _c = _locate(dup.monitorBase.uuid)
        return OpReceipt('MON-09', ObjectRef('monitor', str(dup.monitorBase.uuid)), None, _etag(nx),
                         self.ctx.current_generation(), True)

    # MON-10 T
    def remove(self, id, *, policy='refuse', if_match=None) -> OpReceipt:
        self._guard_mutation('MON-10')
        kind, xpath, cfg = _locate(id)
        before = _etag(xpath)
        check_etag(before, if_match)
        if policy not in ('refuse', 'detach'):
            raise ValidationError(errors=[{'path': 'policy', 'code': 'choice',
                                           'message': "policy must be 'refuse' or 'detach'"}])
        refs = _plot_references(_record(kind, xpath, cfg))
        if refs:
            if policy == 'detach':
                raise UnsupportedError('a plot of a removed monitor has no data; detach is not offered',
                                       reason='not_offered')
            raise ReferencedError(f'monitor {cfg.monitorBase.name} is used by {len(refs)} plot(s)',
                                  references=refs)
        with transaction():
            _remove(kind, str(id))
        return OpReceipt('MON-10', ObjectRef('monitor', str(id)), before, None,
                         self.ctx.current_generation(), True)

    # MON-11 T
    def set_enabled(self, id, enabled) -> OpReceipt:
        self._guard_mutation('MON-11')
        if not isinstance(enabled, bool):
            raise ValidationError(errors=[{'path': 'enabled', 'code': 'type', 'message': 'enabled must be a bool'}])
        _kind, xpath, _cfg = _locate(id)
        before = _etag(xpath)
        with transaction():
            try:
                _mon().MonitorManager.setEnabled(str(id), enabled)
            except Exception as exc:  # noqa: BLE001 -- the v63 schema refuses the leaf on typed kinds
                raise PersistenceError(f'the store refused enabled={enabled}: {exc}', code='store_refused',
                                       store_error=str(exc), schema_leaf='enabled (v64)') from exc
        return OpReceipt('MON-11', ObjectRef('monitor', str(id)), before, _etag(xpath),
                         self.ctx.current_generation(), True)

    # MON-12 T
    def set_show_chart(self, id, show) -> OpReceipt:
        self._guard_mutation('MON-12')
        if not isinstance(show, bool):
            raise ValidationError(errors=[{'path': 'show', 'code': 'type', 'message': 'show must be a bool'}])
        _kind, xpath, _cfg = _locate(id)
        before = _etag(xpath)
        with transaction():
            _mon().MonitorManager.setShowChart(str(id), show)
        return OpReceipt('MON-12', ObjectRef('monitor', str(id)), before, _etag(xpath),
                         self.ctx.current_generation(), True)

    # MON-13 A
    def read_series(self, id, *, time_range=None, columns=None, since_time=None):
        """Job[MonitorSeries]: the monitor's postProcessing output, restart segments folded;
        with ``since_time`` only the rows whose time is greater (an incremental read)."""
        ctx = self._guard_job('MON-13', post_process=False)
        record = self.get(id)
        if time_range is not None:
            try:
                lo, hi = (float(t) for t in time_range)
            except (TypeError, ValueError) as exc:
                raise ValidationError(errors=[{'path': 'time_range', 'code': 'shape',
                                               'message': 'time_range must be (start, end)'}]) from exc
            if any(t != t for t in (lo, hi)):        # FF-0817: NaN passes "lo > hi" (inf stays: an open end)
                raise ValidationError(errors=[{'path': 'time_range', 'code': 'not_a_number',
                                               'message': 'time_range start and end must be numbers, not NaN'}])
            if lo > hi:
                raise ValidationError(errors=[{'path': 'time_range', 'code': 'order',
                                               'message': 'time_range start > end'}])
        cols = None if columns is None else tuple(str(c) for c in columns)
        if since_time is not None:
            try:
                since_time = float(since_time)
            except (TypeError, ValueError) as exc:
                raise ValidationError(errors=[{'path': 'since_time', 'code': 'not_a_number',
                                               'message': 'since_time must be a number'}]) from exc
            if since_time != since_time or since_time in (float('inf'), float('-inf')):
                raise ValidationError(errors=[{'path': 'since_time', 'code': 'not_a_number',
                                               'message': 'since_time must be a finite number'}])

        async def factory(job):
            return read_monitor_series(ctx.case_root, record, time_range, cols, since_time)

        return start_job('MON-13', ctx, factory, key=('monitor', record.id))


SUBAPI = MonitorsAPI


# W4 MON-EXPR P-RMEX-22 (REP D-2, monitor side): a fieldMinMax function-object
# monitor naming a field the run cannot read (neither a solver field nor an
# expression field the same run produces) is refused before the run, with the
# rule the report planner uses (_quantity.checkMinMaxFields), as a typed
# ValidationError code 'field_unavailable' naming the fields.
def _min_max_refusal(cfg):
    """FieldUnavailableRefusal for a fieldMinMax monitor configuration, or None."""
    if str(getattr(cfg, 'functionObjectKey', '')) != 'fieldMinMax' or not list(cfg.fields):
        return None
    from foamflow.openfoam.function_objects.expression_resolver import build_expression_function_objects
    from ._quantity import FieldUnavailableRefusal, checkMinMaxFields
    try:
        made = build_expression_function_objects([str(r) for r in cfg.expressionRefs], cfg.region or '')[1]
    except Exception:  # noqa: BLE001 -- an unresolvable reference is refused by _check_expression_refs
        made = []
    try:
        checkMinMaxFields([str(f) for f in cfg.fields], made)
    except FieldUnavailableRefusal as exc:
        return exc
    return None


def _field_unavailable_error(exc) -> dict:
    return {'path': 'fields', 'code': 'field_unavailable', 'message': str(exc), 'fields': list(exc.fields)}


_function_object_spec_unchecked = _function_object_spec


def _function_object_spec(cfg, spec, errs, regions, case_checks):  # noqa: F811
    _function_object_spec_unchecked(cfg, spec, errs, regions, case_checks)
    if case_checks and not any(e['path'] == 'fields' for e in errs.items):
        exc = _min_max_refusal(cfg)
        if exc is not None:
            errs.items.append(_field_unavailable_error(exc))


_plan_unchecked = MonitorsAPI.plan


def _plan_refusing_unreadable_fields(self, id_or_spec) -> dict:
    """A saved fieldMinMax monitor (stored before this rule) is refused at plan time too."""
    if not isinstance(id_or_spec, dict):
        self._require_case()
        kind, _x, cfg = _locate(id_or_spec)
        exc = _min_max_refusal(cfg) if kind == 'function_object' else None
        if exc is not None:
            raise ValidationError(errors=[_field_unavailable_error(exc)])
    return _plan_unchecked(self, id_or_spec)


MonitorsAPI.plan = _plan_refusing_unreadable_fields


# ---------------------------------------------------------------------------
# P-RMEX-25: monitors evaluated at a WRITTEN time report the field as written.
# A monitor's function objects run once by foamPostProcess (not by the solver)
# go through the report runner, so REP's mode decision is shared, not copied:
# every FO only reads written fields -> `-fields`, no `-solver`
# (report_runner.fileReadFields); a run that keeps `-solver` and reads p_rgh on
# an isothermalFluid-family case -> SolverPrghRefusal (the re-initialised
# p_rgh = p - rho*gh - pRef is not the written p_rgh).  A fieldMinMax monitor
# is handed over as `type fieldMinMax` (runStandalone generates the same coded
# FO from it), the form the decision classifies by its fields.
_RUN_KEYS = ('executeControl', 'executeInterval', 'writeControl', 'writeInterval', 'region')


def _monitor_functions(cfg) -> dict:
    functions = plan_for([cfg])
    if str(getattr(cfg, 'functionObjectKey', '')) == 'fieldMinMax' and not list(cfg.expressionRefs):
        exc = _min_max_refusal(cfg)
        if exc is not None:
            raise ValidationError(str(exc), errors=[_field_unavailable_error(exc)])
        name = cfg.monitorBase.functionName
        planned = functions.get(name, {})
        functions[name] = {'type': 'fieldMinMax', 'fields': [str(f) for f in cfg.fields],
                           **{k: planned[k] for k in _RUN_KEYS if k in planned}}
        if (cfg.options or {}).get('mode') == 'component':  # FA-RH2-8: runStandalone codes the same mode
            functions[name]['mode'] = 'component'
    return functions


async def run_monitors_at_written_time(ids, *, time='latest', region=None, onProcess=None,
                                       receipt=None) -> dict:
    """{functionName: report_runner.ReportOutput} for the monitors ``ids`` run
    once by foamPostProcess at the written ``time`` (report_runner.runReports)."""
    from foamflow.services.results import report_runner
    functions = {}
    for mid in ids:
        functions.update(_monitor_functions(_locate(mid)[2]))
    if not functions:
        raise ValidationError(errors=[{'path': 'ids', 'code': 'empty', 'message': 'no monitor to run'}])
    return await report_runner.runReports(functions, list(functions), time=time, region=region,
                                          requireOutput=True, receipt=receipt, onProcess=onProcess)


# --------------------------------------------------------------------------- DF-23 (GW.6 gap, owner yes 2026-12-07)
# A force monitor's pitch axis starts blank (OpenFOAM 13 forceCoeffs reads pitchAxis with no default,
# forceCoeffs.C:167-168). While its coefficients are on, a blank or zero axis is refused with the reason (an in-plane
# one is accepted, owner 2026-12-09; force_coeffs.pitchAxisRefusal: the rule the dialog and monitors.force.* apply).
_build_configuration_without_pitch_axis_rule = build_configuration


def build_configuration(kind, spec, *, existing=None, own_id=None, case_checks=True):  # noqa: F811
    """(configuration, errors) for ``spec``; ``existing`` is the edited configuration. DF-23: the pitch axis rule."""
    cfg, errs = _build_configuration_without_pitch_axis_rule(kind, spec, existing=existing, own_id=own_id,
                                                             case_checks=case_checks)
    if kind == 'force' and cfg is not None and getattr(cfg, 'coefficients', True):
        from foamflow.openfoam.function_objects.force_coeffs import pitchAxisRefusal
        axis = cfg.pitchAxisDirection
        fd = cfg.forceDirection
        refusal = pitchAxisRefusal(None if axis is None else axis.toFloatList(), fd.dragDirection.toFloatList(),
                                   fd.liftDirection.toFloatList())
        if refusal:
            errs.add('pitchAxisDirection', 'required' if axis is None else 'pitch_axis', refusal)
    return cfg, errs


# --------------------------------------------------------------------------- fx11 (guard C3, after the DF-23 rework)
# While the coefficients are on, a zero drag / lift direction, or a parallel pair in the angle-of-attack mode, is
# refused with the text the case writer gives at Generate (force_coeffs.forceFrameRefusal, the rule
# monitors.force.create / .edit apply). Appended.
_build_configuration_before_fx11 = build_configuration


def build_configuration(kind, spec, *, existing=None, own_id=None, case_checks=True):  # noqa: F811
    """(configuration, errors) for ``spec``; fx11: the drag / lift pair of a force monitor's coefficients."""
    cfg, errs = _build_configuration_before_fx11(kind, spec, existing=existing, own_id=own_id, case_checks=case_checks)
    if kind == 'force' and cfg is not None and getattr(cfg, 'coefficients', True):
        from foamflow.openfoam.function_objects.force_coeffs import forceFrameRefusal
        fd = cfg.forceDirection
        from foamflow.base.base import DirectionSpecificationMethod
        turned = fd.specificationMethod == DirectionSpecificationMethod.AOA_AOS
        if found := forceFrameRefusal(fd.dragDirection.toFloatList(), fd.liftDirection.toFloatList(), turned=turned):
            errs.add(f'forceDirection.{found[0]}Direction', 'direction', found[1])
    return cfg, errs


# R11.14 lane E (FF-1114h): a monitor (a run-time function object) asked for
# sigma, sigmaEq or a sigma component is refused with v13's reason: those fields
# exist only inside solidDisplacement::postSolve at write times
# (solver_field.POST_SOLVE_ONLY_REASON).  The dialogs never list them.
# Appended so no register-cited line moves.
_monitorFieldNoPostSolveReason = _monitor_field


def _monitor_field(spec, path, errs, *, case_checks=True, expressions=False):  # noqa: F811
    name = spec.get('field') if isinstance(spec, dict) else spec
    if case_checks and name:
        from foamflow.openfoam.solver_field import POST_SOLVE_ONLY_REASON, isPostSolveOnly
        if isPostSolveOnly(name):
            errs.add(path, 'field_unavailable', f'field {str(name)!r} cannot be monitored: {POST_SOLVE_ONLY_REASON}')
            return None
    return _monitorFieldNoPostSolveReason(spec, path, errs, case_checks=case_checks, expressions=expressions)
