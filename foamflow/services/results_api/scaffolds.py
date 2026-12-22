# -*- coding: utf-8 -*-
"""``results().scaffolds`` -- the 12 scaffold kinds as an API (Wave 4 SCF, API_CONTRACTS §6).

Ops (frozen table ``_ops.OP_TABLE['results']['scaffolds']``):

=======  =======================  ====  ==============================================
SCF-01   kinds()                  D     12 kinds, menu label/group, typed param schema
SCF-02   list(kind=None)          G     ScaffoldRecord snapshots
SCF-03   get(id)                  G
SCF-04   validate(kind, params)   P     ValidationReport; store texts become codes
SCF-05   construct_plane(method)  P     (origin, normal), the Plane dialog arithmetic
SCF-06   create(kind, params)     T     newScaffold + ScaffoldsDB.addScaffold sequence
SCF-07   set(id, params_patch)    T     ScaffoldsDB.updateScaffold sequence
SCF-08   rename(id, name)         T     via SCF-07; slot ``on_rename`` hooks after commit
SCF-09   duplicate(id)            T     typed copy, new uuid + generated name
SCF-10   remove(id, policy)       T     references refused / detached, then removeScaffold
SCF-11   references(id)           G     built-in + registered slots
SCF-12   sample(id, time, ...)    A     Job[GeometrySample] through Scaffold.getDataSet
SCF-13   plan_function_object     P     v13 surfaces/sets FO plan (``_fo_plan``)
SCF-14   snap_point(point, ...)   A     Job[SnapResult]: cell centre / node / patch face
=======  =======================  ====  ==============================================

Store sequences.  The T ops run the ScaffoldsDB sequences (validate -> CoreDB
write -> live dict) inside ONE ``_tx.transaction()``; the live-dict change is
registered as a compensation before it happens, and the store signals
(``scaffoldAdded``, ``scaffoldUpdated``, ``removingScaffold``) are delivered
only after the commit, so a rolled-back op never announces.  Difference from
the store, by design: ``removingScaffold`` is delivered after the removal
committed (the store emits it before the write; its only listener is the store
itself, so nothing observes the order).

Typed parameters (§1.2).  The store keeps text; the API takes and returns
typed values: vec3 tuples, floats, ints, bools, enum strings, a FieldRef for
``field``, ``'magnitude'|'x'|'y'|'z'`` for ``fieldComponent``, a tuple of floats
for ``isoValues``, a tuple of vec3 for curve ``points`` and bcids (int) for
boundary ``boundaries`` (a patch name ``'region:patch'`` / ``'patch'`` is
accepted on input).

Qt-free apart from QtCore (via foamflow.base); no foamflow.view / foamflow.app.
"""
from __future__ import annotations

import asyncio
import dataclasses
import logging
import math
import re
from dataclasses import dataclass
from typing import Optional

from . import _geometry
from ._base import SubAPI
from ._jobs import start_job
from ._tx import transaction
from .errors import (ConflictError, FieldUnavailableError, NotFoundError, PersistenceError,
                     ReferencedError, RegionUnavailableError, UnsupportedError, ValidationError)
from .scaffold_kinds import CLASSIC_MENU_KINDS, EDITOR_METHODS, KINDS, SURFACE_NEW_MENU, newScaffold
from .types import (FieldRef, ObjectRef, OpReceipt, Reference, ValidationReport, _ApiValue,
                    check_etag, etag_of_element, finite, store_text, vec3)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------- tables
# Per kind: (param, type, minimum).  The param name is the store field (or the
# prefix of its X/Y/Z fields for a vec3).  Minimums are validation.py's MIN_*.
KIND_PARAMS = {
    'boundary': (('boundaries', 'boundaries', None),),
    'disk': (('center', 'vec3', None), ('normal', 'vec3', None), ('outerRadius', 'float', None),
             ('innerRadius', 'float', None), ('radialSamples', 'int', 1),
             ('circumferentialSamples', 'int', 3)),
    'isoSurface': (('field', 'field', None), ('fieldComponent', 'component', None),
                   ('isoValues', 'floats', None), ('surfacePerValue', 'int', 1), ('spacing', 'float', None)),
    'line': (('point1', 'vec3', None), ('point2', 'vec3', None), ('numberOfSamples', 'int', 2)),
    'rake': (('point1', 'vec3', None), ('point2', 'vec3', None), ('numberOfSamples', 'int', 2)),
    'parallelogram': (('origin', 'vec3', None), ('point1', 'vec3', None), ('point2', 'vec3', None),
                      ('point1Samples', 'int', 2), ('point2Samples', 'int', 2)),
    'plane': (('origin', 'vec3', None), ('normal', 'vec3', None), ('bounded', 'bool', None),
              ('boundsMin', 'vec3', None), ('boundsMax', 'vec3', None)),
    'sphere': (('center', 'vec3', None), ('radius', 'float', None), ('longitudeSamples', 'int', 4),
               ('latitudeSamples', 'int', 4)),
    'point': (('point', 'vec3', None),),
    'isoClip': (('field', 'field', None), ('fieldComponent', 'component', None),
                ('minValue', 'float', None), ('maxValue', 'float', None)),
    'region': (('method', 'enum', None), ('expression', 'text', None), ('zoneName', 'text', None),
               ('setName', 'text', None), ('boxMin', 'vec3', None), ('boxMax', 'vec3', None)),
    'curve': (('method', 'enum', None), ('points', 'points', None), ('numberOfSamples', 'int', 2),
              ('patch', 'text', None), ('featureAngle', 'float', None)),
}


# FF-0744: CLASS_KIND (exact class -> kind; Rake is a Line subclass, so never
# isinstance) answers a class the results API does not model (a GUI derived
# surface) with Unsupported, not a bare KeyError.
def _not_api_class(name):
    raise UnsupportedError(f'a {name} is not a results-API scaffold kind; edit it in the GUI',
                           reason='kind', kind=name)


class _KindByClass(dict):
    def __missing__(self, name):
        return _not_api_class(name)


CLASS_KIND = {
    'BoundaryScaffold': 'boundary', 'DiskScaffold': 'disk', 'IsoSurface': 'isoSurface',
    'LineScaffold': 'line', 'RakeScaffold': 'rake', 'Parallelogram': 'parallelogram',
    'PlaneScaffold': 'plane', 'SphereScaffold': 'sphere', 'PointScaffold': 'point',
    'IsoClipScaffold': 'isoClip', 'RegionScaffold': 'region', 'CurveScaffold': 'curve',
}
CLASS_KIND = _KindByClass(CLASS_KIND)
COMPONENT_NAMES = {'magnitude': 'MAGNITUDE', 'x': 'X', 'y': 'Y', 'z': 'Z'}
# validation.py / scaffolds_db.py / region / curve message -> (param, code).  A
# '{L}' group is a widget label resolved through LABEL_PARAM.
MESSAGE_CODES = (
    (r'^Enter the name\.$', 'name', 'required'),
    (r'^The name must start with a letter or "_"', 'name', 'name_rule'),   # D-8
    (r'^Surface Name already exists\.$', 'name', 'duplicate_name'),
    (r'^(?P<L>.+) must be a finite number\.$', '{L}', 'non_finite'),
    (r'^Normal must not be the zero vector\.$', 'normal', 'degenerate'),
    (r'^(?P<L>.+) should be greater than zero\.?$', '{L}', 'not_positive'),
    (r'^Spacing value should be greater than zero$', 'spacing', 'not_positive'),
    (r'^(?P<L>.+) should not be negative\.$', '{L}', 'negative'),
    (r'^Inner radius must be smaller than the outer radius\.$', 'innerRadius', 'order'),
    (r'^Origin, Point 1 and Point 2 must not be collinear or coincident\.$', 'point2', 'degenerate'),
    (r'^Point 1 and Point 2 must be different\.$', 'point2', 'degenerate'),
    (r'^(?P<L>.+) must be a whole number of at least \d+\.$', '{L}', 'below_minimum'),
    (r'^Each bounds max must be greater than the bounds min\.$', 'boundsMax', 'order'),
    (r'^Each box max must be greater than the box min\.$', 'boxMax', 'order'),
    (r'^Max must be greater than Min\.$', 'maxValue', 'order'),
    (r'^No value for Iso-Values$', 'isoValues', 'required'),
    (r'^Iso-Values must be finite numbers\.$', 'isoValues', 'non_finite'),
    (r'^Enter the cell zone name\.$', 'zoneName', 'required'),
    (r'^Enter the cell set name\.$', 'setName', 'required'),
    (r'^Enter the patch name\.$', 'patch', 'required'),
    (r'^Feature angle must be a number between 0 and 180\.$', 'featureAngle', 'out_of_range'),
    (r'^A \w+ needs (exactly|at least) \d+ points\.$', 'points', 'below_minimum'),
    (r'^The points must not all coincide\.$', 'points', 'degenerate'),
    (r'^Unknown (region|curve) method', 'method', 'enum'),
    (r'^The case file rejects this value', '', 'schema'),
    (r'^No scaffold container', '', 'schema'),
)
LABEL_PARAM = {
    'Center': 'center', 'Normal': 'normal', 'Outer radius': 'outerRadius', 'Inner radius': 'innerRadius',
    'Radius': 'radius', 'Origin': 'origin', 'Point 1': 'point1', 'Point 2': 'point2', 'Point': 'point',
    'Bounds min': 'boundsMin', 'Bounds max': 'boundsMax', 'Min value': 'minValue', 'Max value': 'maxValue',
    'Spacing': 'spacing', 'Surfaces per value': 'surfacePerValue', 'Number of samples': 'numberOfSamples',
    'Radial number of samples': 'radialSamples',
    'Circumferential number of samples': 'circumferentialSamples',
    'Longitude number of samples': 'longitudeSamples', 'Latitude number of samples': 'latitudeSamples',
    'Point 1 number of samples': 'point1Samples', 'Point 2 number of samples': 'point2Samples',
}
SNAP_TARGETS = ('cell_centre', 'node', 'patch_face')
REMOVE_POLICIES = ('refuse', 'detach')
# Probe-style kinds: the output keeps every sample point; vtkValidPointMask says
# which lie in a cell.  Empty = no valid point = outside the domain.
PROBE_KINDS = ('line', 'rake', 'point', 'curve', 'disk', 'sphere', 'parallelogram')


# ---------------------------------------------------------------------------- records
@dataclass(frozen=True)
class ParamSpec(_ApiValue):
    name: str
    type: str                       # vec3 | float | int | bool | enum | text | field | component |
    choices: tuple = ()             # floats | points | boundaries
    minimum: Optional[int] = None


@dataclass(frozen=True)
class ScaffoldKind(_ApiValue):
    kind: str
    label: str
    menu_group: str
    params: tuple
    gui_owners: tuple               # 'classic_dialog', 'classic_menu', 'surface_editor'
    editor_methods: tuple = ()


@dataclass(frozen=True)
class ScaffoldRecord(_ApiValue):
    id: str
    name: str
    kind: str
    params: dict
    etag: str


@dataclass(frozen=True)
class RenameReceipt(OpReceipt):
    """SCF-08 receipt; ``notes`` lists slot ``on_rename`` hooks that raised
    (the rename stays committed)."""
    notes: tuple = ()


@dataclass(frozen=True)
class SampledField(_ApiValue):
    field: FieldRef
    association: str                # 'point' | 'cell'
    values: object                  # numpy array (N,) or (N, 3)
    dimensions: Optional[tuple]


@dataclass(frozen=True)
class GeometrySample(_ApiValue):
    scaffold_id: str
    kind: str
    time: str                       # resolved directory name
    time_value: float
    source: str
    region: str
    n_points: int
    n_cells: int
    n_polys: int
    n_lines: int
    n_verts: int
    valid_points: Optional[int]     # probe kinds: points inside a cell
    points: object                  # numpy (n_points, 3), metres
    bounds: Optional[tuple]         # (xmin, xmax, ymin, ymax, zmin, zmax)
    normals: object                 # numpy (n_polys, 3) cell normals, or None
    area: float
    length: float
    fields: tuple = ()
    empty: bool = False
    reason: str = ''                # outside_domain | value_outside_range | no_cells_selected |
    note: str = ''                  # empty_patch | unexplained_empty


@dataclass(frozen=True)
class SnapResult(_ApiValue):
    point: tuple
    target: str
    index: int                      # cell id / point id / face index within ``patch``
    distance: float
    patch: str = ''
    time: str = ''


# ---------------------------------------------------------------------------- helpers
def _store():
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    return ScaffoldsDB()


def _kind_of(scaffold) -> str:
    return CLASS_KIND[type(scaffold).__name__]


def _uuid_text(value) -> str:
    return str(value)


def _deliver(signal, uuid) -> None:
    """Emit a store AsyncSignal after commit: queued on the running loop (GUI),
    else run to completion on a private loop (headless caller)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(signal.emit(uuid))
        finally:
            loop.close()
        return
    signal.emitLater(uuid)


def _element_of(scaffold):
    from foamflow.base.scaffold.scaffold import Scaffold
    from foamflow.base.scaffold.scaffolds_db import _CONTAINERS
    from foamflow.coredb import coredb
    xpath = scaffold.xpath()
    local = xpath.lstrip('/').split('[', 1)[0]
    return coredb.CoreDB().getElement(f'{Scaffold.SCAFFOLDS_PATH}/{_CONTAINERS[local]}{xpath}')


def _etag(scaffold) -> str:
    return etag_of_element(_element_of(scaffold))


def _err(param: str, code: str, message: str) -> dict:
    return {'path': f'params.{param}' if param and param != 'name' else param, 'code': code,
            'message': message}


def _store_message_error(message: str, kind: str) -> dict:
    text = str(message).strip()
    for pattern, param, code in MESSAGE_CODES:
        m = re.match(pattern, text)
        if m is None:
            continue
        if param == '{L}':
            label = m.group('L')
            base = re.sub(r' [XYZ]$', '', label)
            param = LABEL_PARAM.get(label, LABEL_PARAM.get(base, ''))
        return _err(param, code, text)
    if kind == 'region':
        return _err('expression', 'expression_syntax', text)
    if kind == 'curve':
        return _err('points', 'invalid', text)
    return _err('', 'invalid', text)


def _available_fields():
    from foamflow.openfoam.solver_field import getAvailableFields
    return getAvailableFields(includeCoordinate=True)


def _solver_name(f) -> str:
    from foamflow.openfoam.solver_field import getSolverFieldName
    return getSolverFieldName(f)


def _field_ref(f) -> FieldRef:
    from .context import CATEGORY_SOURCE      # one category -> FieldRef.source table (CTX-06)
    source = CATEGORY_SOURCE.get(getattr(f.category, 'value', ''), 'solver')
    return FieldRef(_solver_name(f), None, '', str(getattr(f, 'mid', '') or ''), source)


def _resolve_field(value):
    """A store Field for a FieldRef / solver name, or None."""
    if isinstance(value, FieldRef):
        name, phase, source = value.name, value.phase, value.source
    elif isinstance(value, str) and value:
        name, phase, source = value, '', None
    else:
        return None
    matches = [f for f in _available_fields() if _solver_name(f) == name
               and (not phase or str(getattr(f, 'mid', '') or '') == phase)]
    if source is not None and len(matches) > 1:
        matches = [f for f in matches if _field_ref(f).source == source] or matches
    return matches[0] if matches else None


def _bcid_of(value):
    """str(bcid) for an int bcid or a 'region:patch' / 'patch' name, else None."""
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    if isinstance(value, bool):
        return None
    if isinstance(value, int) or (isinstance(value, str) and value.isdigit()):
        bcid = int(value)
        for rname in db.getRegions():
            if any(int(b) == bcid for b, _n, _t in db.getBoundaryConditions(rname)):
                return str(bcid)
        return None
    if isinstance(value, str) and value:
        # FF-1114k: a patch name may hold ':' (snappyHexMesh names 'motorBike_frt-fairing:001%1'), so the
        # text is split only after a region's name, and a whole text that is a patch name is that patch:
        # every name boundary.list returns (``name`` and ``scoped_name``) is accepted.
        regions = db.getRegions()
        for r in regions:
            if value.startswith(r + ':'):
                pname = value[len(r) + 1:]
                for b, n, _t in db.getBoundaryConditions(r):
                    if n == pname:
                        return str(b)
        for r in regions:
            for b, n, _t in db.getBoundaryConditions(r):
                if n == value:
                    return str(b)
    return None


def _to_store(kind: str, params: dict) -> tuple:
    """(store field values, errors) for typed ``params`` of ``kind``."""
    from foamflow.base.constants import VectorComponent
    spec = {p: (t, mn) for p, t, mn in KIND_PARAMS[kind]}
    values, errors = {}, []
    if not isinstance(params, dict):
        return values, [_err('', 'shape', f'params must be a mapping, got {type(params).__name__}')]
    for name, value in params.items():
        if name not in spec:
            errors.append(_err(name, 'unknown_param',
                               f'{kind} has no parameter {name!r}; one of {", ".join(spec)}'))
            continue
        ptype, _minimum = spec[name]
        path = f'params.{name}'
        try:
            if ptype == 'vec3':
                v = vec3(value, path)
                for axis, c in zip('XYZ', v):
                    values[name + axis] = store_text(c)
            elif ptype == 'float':
                if isinstance(value, bool):
                    raise ValidationError(errors=[_err(name, 'not_a_number', f'not a number: {value!r}')])
                values[name] = store_text(finite(value, path))
            elif ptype == 'int':
                if isinstance(value, bool) or not isinstance(value, int):
                    errors.append(_err(name, 'not_an_integer', f'{name} must be an int, got {value!r}'))
                    continue
                values[name] = int(value)
            elif ptype == 'bool':
                if not isinstance(value, bool):
                    errors.append(_err(name, 'type', f'{name} must be a bool, got {value!r}'))
                    continue
                values[name] = value
            elif ptype in ('text', 'enum'):
                if not isinstance(value, str):
                    errors.append(_err(name, 'type', f'{name} must be a str, got {value!r}'))
                    continue
                if ptype == 'enum' and value not in _enum_choices(kind, name):
                    errors.append(_err(name, 'enum', f'{name} must be one of '
                                       f'{_enum_choices(kind, name)}, got {value!r}'))
                    continue
                values[name] = value
            elif ptype == 'field':
                f = _resolve_field(value)
                if f is None:
                    errors.append(_err(name, 'field_unavailable', f'no field {value!r} in this case'))
                    continue
                values[name] = f
                if isinstance(value, FieldRef) and value.component and 'fieldComponent' not in params:
                    values['fieldComponent'] = VectorComponent[COMPONENT_NAMES[value.component]]
            elif ptype == 'component':
                if value not in COMPONENT_NAMES:
                    errors.append(_err(name, 'enum', f'{name} must be one of {tuple(COMPONENT_NAMES)}, '
                                       f'got {value!r}'))
                    continue
                values[name] = VectorComponent[COMPONENT_NAMES[value]]
            elif ptype == 'floats':
                items = [value] if isinstance(value, (int, float)) and not isinstance(value, bool) else value
                if isinstance(items, (str, bytes)) or not hasattr(items, '__iter__'):
                    errors.append(_err(name, 'shape', f'{name} must be a sequence of numbers'))
                    continue
                values[name] = ' '.join(store_text(finite(v, path)) for v in items)
            elif ptype == 'points':
                if isinstance(value, (str, bytes)) or not hasattr(value, '__iter__'):
                    errors.append(_err(name, 'shape', f'{name} must be a sequence of 3-vectors'))
                    continue
                pts = [vec3(p, f'{path}[{i}]') for i, p in enumerate(value)]
                values[name] = '; '.join(' '.join(store_text(c) for c in p) for p in pts)
            elif ptype == 'boundaries':
                if isinstance(value, (str, bytes)) or not hasattr(value, '__iter__'):
                    errors.append(_err(name, 'shape', f'{name} must be a sequence of bcids/patch names'))
                    continue
                bcids = []
                for i, item in enumerate(value):
                    bcid = _bcid_of(item)
                    if bcid is None:
                        errors.append({'path': f'{path}[{i}]', 'code': 'not_found',
                                       'message': f'no boundary {item!r} in this case'})
                    else:
                        bcids.append(bcid)
                values[name] = bcids
        except ValidationError as e:
            errors.extend(e.errors)
    return values, errors


def _enum_choices(kind: str, name: str) -> tuple:
    if kind == 'region' and name == 'method':
        from foamflow.base.scaffold.region_scaffold import REGION_METHODS
        return tuple(REGION_METHODS)
    if kind == 'curve' and name == 'method':
        from foamflow.base.scaffold.curve_scaffold import CURVE_METHODS
        return tuple(CURVE_METHODS)
    return ()


def _unparseable(scaffold, name, value, exc=None):
    err = PersistenceError(f'scaffold {scaffold.uuid} {name}={value!r} does not parse',
                           code='unparseable_store_value', field=name, value=str(value))
    if exc is not None:
        err.__cause__ = exc
    return err


def _from_store(scaffold) -> dict:
    """Typed params of a stored scaffold (§1.2: never coerced)."""
    from foamflow.base.scaffold.surface_kinds import parsePoints
    kind = _kind_of(scaffold)
    out = {}
    for name, ptype, _minimum in KIND_PARAMS[kind]:
        raw = None
        try:
            if ptype == 'vec3':
                raw = tuple(getattr(scaffold, name + a) for a in 'XYZ')
                v = tuple(float(str(t).strip()) for t in raw)
                if not all(math.isfinite(c) for c in v):
                    raise ValueError(raw)
                out[name] = v
            elif ptype == 'float':
                raw = getattr(scaffold, name)
                out[name] = float(str(raw).strip())
            elif ptype == 'int':
                raw = getattr(scaffold, name)
                out[name] = int(raw)
            elif ptype == 'bool':
                out[name] = bool(getattr(scaffold, name))
            elif ptype in ('text', 'enum'):
                out[name] = str(getattr(scaffold, name))
            elif ptype == 'field':
                out[name] = _field_ref(getattr(scaffold, name))
            elif ptype == 'component':
                out[name] = getattr(scaffold, name).name.lower()
            elif ptype == 'floats':
                raw = getattr(scaffold, name)
                out[name] = tuple(float(t) for t in str(raw).split())
            elif ptype == 'points':
                raw = getattr(scaffold, name)
                out[name] = tuple(tuple(p) for p in parsePoints(raw))
            elif ptype == 'boundaries':
                raw = getattr(scaffold, name)
                out[name] = tuple(int(b) for b in raw)
        except (TypeError, ValueError, AttributeError) as exc:
            raise _unparseable(scaffold, name, raw, exc)
    return out


def _record(scaffold) -> ScaffoldRecord:
    return ScaffoldRecord(_uuid_text(scaffold.uuid), scaffold.name, _kind_of(scaffold),
                          _from_store(scaffold), _etag(scaffold))


def _draft_errors(kind: str, draft, store) -> list:
    errors = [_store_message_error(m, kind) for m in store.scaffoldErrors(draft)]
    if kind == 'boundary' and not list(draft.boundaries):
        # BoundaryScaffoldDialog._valid :85 (the store does not check it; register P-4)
        errors.append(_err('boundaries', 'required', _geometry.MSG_NO_BOUNDARY))
    return errors


def _raise_for(errors: list) -> None:
    """Validation errors first; a lone duplicate name is a ConflictError (§6 SCF-08)."""
    if not errors:
        return
    others = [e for e in errors if e['code'] != 'duplicate_name']
    if others:
        raise ValidationError(errors=errors)
    raise ConflictError(errors[0]['message'], code='duplicate_name', path='name')


def _typed_copy(scaffold):
    from foamflow.base.scaffold.scaffolds_db import _copyFields, _typedCopy
    copy = _typedCopy(scaffold)
    _copyFields(scaffold, copy)          # never share a container with the live object
    return _typedCopy(copy)


def _read_dimensions(resolution, region: str, name: str) -> Optional[tuple]:
    """The field file's dimensions through the context's header reader
    (``_units``, CTX-06); None when the file or the entry is absent."""
    from . import _units
    path = _units.field_file(resolution.path / region if region else resolution.path, name)
    if path is None:
        return None
    try:
        return _units.read_field_header(path)['dimensions']
    except OSError:
        return None


# ---------------------------------------------------------------------------- VTK helpers
def _ensure_vtk_controller() -> None:
    """main.py :134 installs a vtkDummyController because vtkProbeLineFilter
    (Line / Rake getDataSet) "runs only on parallel": without a global
    controller it dereferences NULL and the process dies (access violation).
    A headless API caller never runs main.py, so the sampler installs the same
    controller when none is set (W4-SCF-03).  Never replaces one that exists.
    SetGlobalController keeps a raw pointer, not a reference, so the Python
    object is held on this function for the life of the process."""
    from vtkmodules.vtkParallelCore import vtkDummyController, vtkMultiProcessController
    if vtkMultiProcessController.GetGlobalController() is None:
        controller = vtkDummyController()
        _ensure_vtk_controller.held = controller
        vtkMultiProcessController.SetGlobalController(controller)


def _region_block(mBlock, region: str):
    if not region:
        return mBlock
    from vtkmodules.vtkCommonDataModel import VTK_MULTIBLOCK_DATA_SET

    from foamflow_core.openfoam.polymesh import findBlock
    block = findBlock(mBlock, region, VTK_MULTIBLOCK_DATA_SET)
    if block is None:
        raise RegionUnavailableError(f'region {region!r} is not in the mesh that was read', region=region)
    return block


def _boundary_patches(block, out=None) -> list:
    """[(patch name, polydata)] under every 'boundary' block of ``block``."""
    from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet
    out = [] if out is None else out
    for i in range(block.GetNumberOfBlocks()):
        child = block.GetBlock(i)
        if child is None:
            continue
        name = block.GetMetaData(i).Get(vtkCompositeDataSet.NAME()) if block.HasMetaData(i) else ''
        if child.IsA('vtkMultiBlockDataSet'):
            if name == 'boundary':
                for j in range(child.GetNumberOfBlocks()):
                    patch = child.GetBlock(j)
                    if patch is not None and not patch.IsA('vtkCompositeDataSet'):
                        pname = child.GetMetaData(j).Get(vtkCompositeDataSet.NAME()) \
                            if child.HasMetaData(j) else ''
                        out.append((pname, patch))
            else:
                _boundary_patches(child, out)
    return out


def _np(array):
    from vtkmodules.util.numpy_support import vtk_to_numpy
    return vtk_to_numpy(array)


def _points_of(ds):
    import numpy as np
    pts = ds.GetPoints() if hasattr(ds, 'GetPoints') else None
    if pts is None or ds.GetNumberOfPoints() == 0:
        return np.zeros((0, 3))
    return np.array(_np(pts.GetData()), dtype=float).reshape(-1, 3)


def _measure(ds) -> tuple:
    """(area, length) of the cells of ``ds`` (``volume_ops.surface_build.cellMeasures``)."""
    from foamflow.volume_ops.surface_build import cellMeasures
    return cellMeasures(ds)


def _cell_normals(ds):
    if not ds.IsA('vtkPolyData') or ds.GetNumberOfPolys() == 0:
        return None
    from vtkmodules.vtkFiltersCore import vtkPolyDataNormals
    f = vtkPolyDataNormals()
    f.SetInputData(ds)
    f.ComputeCellNormalsOn()
    f.ComputePointNormalsOff()
    f.SplittingOff()
    f.ConsistencyOff()
    f.AutoOrientNormalsOff()
    f.Update()
    arr = f.GetOutput().GetCellData().GetNormals()
    return None if arr is None else _np(arr).reshape(-1, 3).copy()


def _field_values(ds, ref: FieldRef):
    import numpy as np
    for association, data in (('point', ds.GetPointData()), ('cell', ds.GetCellData())):
        arr = data.GetArray(ref.name)
        if arr is None:
            continue
        values = np.array(_np(arr), dtype=float)
        if values.ndim == 2 and ref.component is not None:
            values = (np.linalg.norm(values[:, :3], axis=1) if ref.component == 'magnitude'
                      else values[:, 'xyz'.index(ref.component)])
        elif values.ndim == 1 and ref.component in ('x', 'y', 'z'):
            raise FieldUnavailableError(f'{ref.name} is a scalar; it has no component {ref.component}',
                                        field=ref.name)
        return association, values
    raise FieldUnavailableError(f'field {ref.name!r} is not on the sampled geometry at this time',
                                field=ref.name)


async def _iso_source_range(scaffold, mBlock, *, cell: bool):
    """(min, max) of the array the iso/isoClip filter reads, or None
    (R11.14 A2.4 P2: volume_ops request field.range)."""
    import math
    from foamflow.base.constants import FieldType
    from foamflow.volume_ops import scaffold_ops
    component = None
    if getattr(scaffold.field, 'type', None) == FieldType.VECTOR:
        comp = scaffold.fieldComponent.name
        component = 'magnitude' if comp == 'MAGNITUDE' else 'XYZ'.index(comp)
    value = (await scaffold_ops.run('field.range', {'field': _solver_name(scaffold.field),
                                                    'component': component, 'points': not cell},
                                    mBlock)).value
    lo, hi = value.get('min'), value.get('max')
    if lo is None or hi is None or not (math.isfinite(lo) and math.isfinite(hi)):
        return None
    return float(lo), float(hi)


def _boxes_disjoint(a, b) -> bool:
    return any(a[2 * i + 1] < b[2 * i] or b[2 * i + 1] < a[2 * i] for i in range(3))


def _plane_misses(origin, normal, bounds) -> bool:
    import itertools
    d = [sum(n * (c - o) for n, c, o in zip(normal, corner, origin))
         for corner in itertools.product(bounds[0:2], bounds[2:4], bounds[4:6])]
    return all(x > 0 for x in d) or all(x < 0 for x in d)


async def _empty_reason(scaffold, kind, mBlock, valid_points) -> str:
    """Why an empty sample is legitimately empty (spec §6: only when predicted)."""
    from foamflow.volume_ops import scaffold_ops
    if kind == 'boundary':
        return 'empty_patch'
    domain = (await scaffold_ops.run('scaffold.domain', {}, mBlock)).value
    if not domain.get('nCells'):
        return 'unexplained_empty'
    bounds = domain['bounds']
    if kind in PROBE_KINDS:
        return 'outside_domain' if valid_points == 0 else 'unexplained_empty'
    if kind == 'plane':
        f = lambda p: tuple(float(getattr(scaffold, p + a)) for a in 'XYZ')  # noqa: E731
        if _plane_misses(f('origin'), f('normal'), bounds):
            return 'outside_domain'
        if scaffold.bounded:
            box = tuple(float(getattr(scaffold, f'bounds{m}{a}')) for a in 'XYZ' for m in ('Min', 'Max'))
            if _boxes_disjoint(box, bounds):
                return 'outside_domain'
        return 'unexplained_empty'
    if kind in ('isoSurface', 'isoClip'):
        rng = await _iso_source_range(scaffold, mBlock, cell=kind == 'isoClip')
        if rng is None:
            return 'unexplained_empty'
        if kind == 'isoSurface':
            values = [float(v) for v in str(scaffold.isoValues).split()]
            if all(v < rng[0] or v > rng[1] for v in values):
                return 'value_outside_range'
        elif float(scaffold.maxValue) < rng[0] or float(scaffold.minValue) > rng[1]:
            return 'value_outside_range'
        return 'unexplained_empty'
    if kind == 'region':
        if scaffold.method == 'box':
            box = tuple(float(getattr(scaffold, f'box{m}{a}')) for a in 'XYZ' for m in ('Min', 'Max'))
            return 'outside_domain' if _boxes_disjoint(box, bounds) else 'no_cells_selected'
        return 'no_cells_selected'
    return 'unexplained_empty'


def _face_centres(polydata):
    """Vertex-average centres of the non-degenerate polygons (surface_geometry
    .faceCentresNormalsAreas :181 rule) -> (centres (M,3), polygon index (M,))."""
    import numpy as np
    pts = _points_of(polydata)
    centres, index = [], []
    from vtkmodules.vtkCommonCore import vtkIdList
    ids = vtkIdList()
    for c in range(polydata.GetNumberOfCells()):
        polydata.GetCellPoints(c, ids)
        n = ids.GetNumberOfIds()
        if n < 3:
            continue
        p = pts[[ids.GetId(i) for i in range(n)]]
        q = np.roll(p, -1, axis=0)
        area_vec = 0.5 * np.array([((p[:, 1] - q[:, 1]) * (p[:, 2] + q[:, 2])).sum(),
                                   ((p[:, 2] - q[:, 2]) * (p[:, 0] + q[:, 0])).sum(),
                                   ((p[:, 0] - q[:, 0]) * (p[:, 1] + q[:, 1])).sum()])
        if np.linalg.norm(area_vec) <= 0:
            continue
        centres.append(p.mean(axis=0))
        index.append(c)
    return np.array(centres).reshape(-1, 3), np.array(index, dtype=int)


# ---------------------------------------------------------------------------- the sub-API
class ScaffoldsAPI(SubAPI):
    NAME = 'scaffolds'

    # ------------------------------------------------------------- SCF-01 D
    def kinds(self) -> tuple:
        labels = {k: (label, group) for group, items in SURFACE_NEW_MENU for label, k in items}
        out = []
        for kind in KINDS:
            label, group = labels[kind]
            params = tuple(ParamSpec(n, t, _enum_choices(kind, n), mn) for n, t, mn in KIND_PARAMS[kind])
            owners = ['classic_dialog']
            if kind in CLASSIC_MENU_KINDS:
                owners.append('classic_menu')
            owners.append('surface_editor')
            out.append(ScaffoldKind(kind, label, group, params, tuple(owners),
                                    tuple(EDITOR_METHODS.get(kind, ()))))
        return tuple(out)

    # ------------------------------------------------------------- SCF-02/03 G
    def list(self, kind: Optional[str] = None) -> tuple:
        self._require_case()
        if kind is not None and kind not in KINDS:
            raise UnsupportedError(f'unknown scaffold kind {kind!r}', reason='kind', kind=kind)
        return tuple(_record(s) for s in list(_store().getScaffolds().values())
                     if kind is None or _kind_of(s) == kind)

    def get(self, id) -> ScaffoldRecord:
        self._require_case()
        return _record(self._find(id))

    def _find(self, id):
        scaffold = _store().findScaffold(id)
        if scaffold is None:
            raise NotFoundError(f'no scaffold {id!r}', kind='scaffold', id=str(id))
        return scaffold

    # ------------------------------------------------------------- SCF-04/05 P
    def validate(self, kind: str, params: dict, *, id=None, name: Optional[str] = None) -> ValidationReport:
        if kind not in KINDS:
            return ValidationReport(False, ({'path': 'kind', 'code': 'unknown_kind',
                                             'message': f'unknown scaffold kind {kind!r}'},), (),
                                    {'kind': kind})
        if id is not None:
            self._require_case()
            base = self._find(id)
            if _kind_of(base) != kind:
                return ValidationReport(False, ({'path': 'kind', 'code': 'kind_mismatch',
                                                 'message': f'{id} is a {_kind_of(base)}, not a {kind}'},),
                                        (), {'kind': kind})
            base = _typed_copy(base)
        else:
            base = newScaffold(kind)
        draft, errors = self._draft(kind, base, params or {}, name)
        return ValidationReport(not errors, tuple(errors), (), {'kind': kind, 'id': str(base.uuid)})

    def _draft(self, kind, base, params, name) -> tuple:
        """(draft, errors): conversion errors first; store checks only on a
        draft whose every parameter converted."""
        values, errors = _to_store(kind, params)
        if name is not None:
            if not isinstance(name, str):
                errors.append({'path': 'name', 'code': 'type', 'message': f'name must be a str, got {name!r}'})
            else:
                values['name'] = name
        if errors:
            return None, errors
        draft = dataclasses.replace(base, **values)
        return draft, _draft_errors(kind, draft, _store())

    def construct_plane(self, method: str, **inputs) -> tuple:
        try:
            return _geometry.plane_from(method, **inputs)
        except TypeError as e:
            raise ValidationError(errors=[{'path': '', 'code': 'unknown_param', 'message': str(e)}])
        except _geometry.GeometryInputError as e:
            raise ValidationError(errors=[{'path': e.path, 'code': e.code, 'message': e.message}])

    # ------------------------------------------------------------- SCF-06 T
    def create(self, kind: str, params: dict, *, name: Optional[str] = None) -> ScaffoldRecord:
        ctx = self._guard_mutation('SCF-06')
        if kind not in KINDS:
            raise UnsupportedError(f'unknown scaffold kind {kind!r}', reason='kind', kind=kind)
        draft, errors = self._draft(kind, newScaffold(kind), params or {}, name)
        _raise_for(errors)
        self._add(draft)
        logger.info('SCF-06 created %s %s (generation %s)', kind, draft.uuid, ctx.current_generation())
        return _record(draft)

    def _add(self, scaffold) -> None:
        """GW.7 nsh: the editor's Save store function, ScaffoldsDB.storeNewScaffold (addScaffold :92),
        in one transaction; the signal after commit (one add path for person and API)."""
        store = _store()
        if scaffold.uuid in store._scaffolds:
            raise ConflictError(f'scaffold {scaffold.uuid} already exists', code='duplicate_id')
        with transaction() as tx:
            tx.compensate(lambda: store._scaffolds.pop(scaffold.uuid, None))
            store.storeNewScaffold(scaffold)
            tx.after_commit(lambda: _deliver(store.scaffoldAdded, scaffold.uuid))


    # ------------------------------------------------------------- SCF-07/08 T
    def set(self, id, params_patch: dict, *, if_match: Optional[str] = None) -> OpReceipt:
        ctx = self._guard_mutation('SCF-07')
        scaffold = self._find(id)
        before = _etag(scaffold)
        check_etag(before, if_match)
        kind = _kind_of(scaffold)
        draft, errors = self._draft(kind, _typed_copy(scaffold), _withMovedBox(kind, scaffold, params_patch or {}), None)
        _raise_for(errors)
        self._update(scaffold, draft)
        return OpReceipt('SCF-07', ObjectRef('scaffold', str(scaffold.uuid)), before, _etag(scaffold),
                         ctx.current_generation(), True)

    def _update(self, scaffold, draft) -> None:
        """ScaffoldsDB.updateScaffold :304 in one transaction, signal after commit."""
        from foamflow.base.scaffold.scaffolds_db import _copyFields
        store = _store()
        saved = _typed_copy(scaffold)
        with transaction() as tx:
            scaffold.removeElement()
            draft.addElement()
            tx.compensate(lambda: _copyFields(saved, scaffold))
            _copyFields(draft, scaffold)
            tx.after_commit(lambda: _deliver(store.scaffoldUpdated, scaffold.uuid))

    def rename(self, id, name: str, *, if_match: Optional[str] = None) -> RenameReceipt:
        from foamflow.base.scaffold.scaffold_references import notify_rename
        ctx = self._guard_mutation('SCF-08')
        scaffold = self._find(id)
        before = _etag(scaffold)
        check_etag(before, if_match)
        old = scaffold.name
        draft, errors = self._draft(_kind_of(scaffold), _typed_copy(scaffold), {}, name)
        _raise_for(errors)
        self._update(scaffold, draft)
        notes = tuple(f'{kind}: on_rename raised {exc!r}' for kind, exc in notify_rename(scaffold.uuid, old, name))
        return RenameReceipt('SCF-08', ObjectRef('scaffold', str(scaffold.uuid)), before, _etag(scaffold),
                             ctx.current_generation(), True, notes)

    # ------------------------------------------------------------- SCF-09 T
    def duplicate(self, id, *, name: Optional[str] = None) -> ScaffoldRecord:
        self._guard_mutation('SCF-09')
        source = self._find(id)
        kind = _kind_of(source)
        fresh = newScaffold(kind)              # surface_editor.duplicateAsync: new uuid + generated name
        copy = dataclasses.replace(_typed_copy(source), uuid=fresh.uuid, name=fresh.name)
        draft, errors = self._draft(kind, copy, {}, name)
        _raise_for(errors)
        self._add(draft)
        return _record(draft)

    # ------------------------------------------------------------- SCF-10/11
    def references(self, id) -> tuple:
        self._require_case()
        scaffold = self._find(id)
        return tuple(Reference(r.kind, str(r.uuid), r.name, r.slot)
                     for r in _store().scaffoldSlotReferences(scaffold.uuid))

    def remove(self, id, *, policy: str = 'refuse', if_match: Optional[str] = None) -> OpReceipt:
        from foamflow.base.scaffold.scaffold_references import BUILTIN_SLOTS, detachable, superseded_kinds
        ctx = self._guard_mutation('SCF-10')
        if policy not in REMOVE_POLICIES:
            raise ValidationError(errors=[{'path': 'policy', 'code': 'enum',
                                           'message': f'policy must be one of {REMOVE_POLICIES}'}])
        scaffold = self._find(id)
        before = _etag(scaffold)
        check_etag(before, if_match)
        store = _store()
        refs = store.scaffoldSlotReferences(scaffold.uuid)
        api_refs = tuple(Reference(r.kind, str(r.uuid), r.name, r.slot) for r in refs)
        if refs and policy == 'refuse':
            raise ReferencedError(f'scaffold {scaffold.name!r} is referenced', references=api_refs)
        superseded = superseded_kinds()
        builtin = [r for r in refs if r.kind in BUILTIN_SLOTS and r.kind not in superseded]
        graphic_refs = [r for r in builtin if r.kind == 'graphic']
        other_builtin = [r for r in builtin if r.kind != 'graphic']
        registered = [r for r in refs if r.kind not in BUILTIN_SLOTS or r.kind in superseded]
        if other_builtin:
            raise UnsupportedError('a report definition stays invalid without its surface; '
                                   'detach is not offered for it', reason='not_offered',
                                   references=[Reference(r.kind, str(r.uuid), r.name, r.slot).to_json()
                                               for r in other_builtin])
        ok, blocked = detachable(registered)
        if not ok:
            raise UnsupportedError('a referring slot has no detach', reason='not_offered',
                                   references=[Reference(r.kind, str(r.uuid), r.name, r.slot).to_json()
                                               for r in blocked])
        graphics = self.api.graphics if graphic_refs else None   # UnsupportedError when GFX is absent
        from foamflow.base.scaffold.scaffold_references import detach_all
        with transaction() as tx:
            for r in graphic_refs:
                graphics.remove_display_item(str(r.uuid), str(scaffold.uuid))
            detach_all(scaffold.uuid, registered)
            scaffold.removeElement()
            tx.compensate(lambda: store._scaffolds.__setitem__(scaffold.uuid, scaffold))
            del store._scaffolds[scaffold.uuid]
            tx.after_commit(lambda: _deliver(store.removingScaffold, scaffold.uuid))
        return OpReceipt('SCF-10', ObjectRef('scaffold', str(scaffold.uuid)), before, None,
                         ctx.current_generation(), True)

    def register_reference_slot(self, owner_kind: str, fn, *, detach=None, on_rename=None,
                                replace: bool = False):
        """PACKAGE_INTERFACES §3: ``fn(scaffold_uuid) -> iterable of Reference``
        (or SlotReference / 4-tuples).  Returns the unregister callable."""
        from foamflow.base.scaffold import scaffold_references as R

        def slot_fn(uuid):
            return [R.SlotReference(r.kind or owner_kind, r.id, r.name, r.slot) if isinstance(r, Reference)
                    else r for r in (fn(uuid) or ())]
        try:
            return R.register_reference_slot(owner_kind, slot_fn, detach=detach, on_rename=on_rename,
                                             replace=replace)
        except R.SlotRegistrationError as e:
            raise ValidationError(errors=[{'path': 'owner_kind', 'code': 'slot_registration',
                                           'message': str(e)}])

    def detach_slot(self, owner_kind: str, detach) -> None:
        """Give a registered slot its ``detach(scaffold_uuid, reference)`` (None withdraws it)."""
        from foamflow.base.scaffold import scaffold_references as R
        try:
            R.set_detach(owner_kind, detach)
        except R.SlotRegistrationError as e:
            raise ValidationError(errors=[{'path': 'owner_kind', 'code': 'slot_registration',
                                           'message': str(e)}])

    # ------------------------------------------------------------- SCF-13 P
    def plan_function_object(self, id, fields=(), options: Optional[dict] = None) -> dict:
        from . import _fo_plan
        self._require_case()
        scaffold = self._find(id)
        names = []
        for i, f in enumerate(fields or ()):
            if isinstance(f, FieldRef):
                names.append(f.name)
            elif isinstance(f, str) and f:
                names.append(f)
            else:
                raise ValidationError(errors=[{'path': f'fields[{i}]', 'code': 'type',
                                               'message': f'not a field: {f!r}'}])
        try:
            functions, geometry = _fo_plan.functionObjectsFor(_typed_copy(scaffold), fields=names or None, options=options)  # noqa: E501 -- GW.7 r3: a region's operation
        except _fo_plan.UnsupportedSurface as e:
            raise UnsupportedError(str(e), reason='fo_serialisation', kind=_kind_of(scaffold))
        return {'functions': functions, 'geometry': geometry}

    # ------------------------------------------------------------- A helpers
    def _resolve(self, time, region: str) -> tuple:
        """(Resolution, region directory) through ``results().context``: CTX-04
        ``resolve_time`` checks the region against CoreDB, refuses 'all', maps
        ambiguous / unavailable times; ``_check_region`` gives the directory
        level ('' for a single-region case)."""
        context = self.api.context
        resolution = context.resolve_time(time, region)
        return resolution, context._check_region(region)

    @staticmethod
    async def _read(ctx, resolution, region):
        """``(block, ref)``: the volume at ``resolution`` held by volume_ops
        (R11.14 A2.4 P2); release the ref when the job is done."""
        from foamflow.volume_ops import scaffold_ops
        return await scaffold_ops.holdTime(ctx.case_root, resolution.value, region or None)

    # ------------------------------------------------------------- SCF-12 A
    def sample(self, id, *, time='latest', region: str = '', fields=()):
        ctx = self._guard_job('SCF-12', post_process=False)
        scaffold = self._find(id)
        refs = []
        for i, f in enumerate(fields or ()):
            if isinstance(f, str) and f:
                f = FieldRef(f)
            if not isinstance(f, FieldRef):
                raise ValidationError(errors=[{'path': f'fields[{i}]', 'code': 'type',
                                               'message': f'not a field: {f!r}'}])
            refs.append(f)
        resolution, region = self._resolve(time, region)
        snapshot = _typed_copy(scaffold)
        kind = _kind_of(scaffold)

        async def produce(job):
            import numpy as np
            from foamflow.volume_ops import client, scaffold_ops
            mBlock, ref = await self._read(ctx, resolution, region)
            heldRegion = None
            try:
                block = mBlock if kind == 'boundary' else _region_block(mBlock, region)
                if block is not mBlock:     # the region's own volume, held and tagged
                    block, heldRegion = await scaffold_ops.holdRegion(ctx.case_root, resolution.value,
                                                                     block, region, ref.source)
                _ensure_vtk_controller()
                return await _sampleJob(block)
            finally:
                client.release(ref)
                if heldRegion is not None:
                    client.release(heldRegion)

        async def _sampleJob(block):
            import numpy as np
            ds = await snapshot.getDataSet(block)
            if ds is None:
                raise PersistenceError('the sampler returned no data set', code='no_dataset')
            mask = ds.GetPointData().GetArray('vtkValidPointMask')
            valid = int(np.count_nonzero(_np(mask))) if mask is not None else None
            n_points = ds.GetNumberOfPoints()
            is_poly = ds.IsA('vtkPolyData')
            area, length = _measure(ds)
            empty = n_points == 0 or ds.GetNumberOfCells() == 0 or valid == 0
            sampled = []
            for ref in refs:            # an empty geometry carries no arrays: nothing to sample
                association, values = ('none', np.zeros(0)) if empty else _field_values(ds, ref)
                sampled.append(SampledField(ref, association, values,
                                            _read_dimensions(resolution, region, ref.name)))
            reason = await _empty_reason(snapshot, kind, block, valid) if empty else ''
            return GeometrySample(
                str(scaffold.uuid), kind, resolution.dir_name, float(resolution.value), resolution.source,
                region, n_points, ds.GetNumberOfCells(),
                ds.GetNumberOfPolys() if is_poly else 0, ds.GetNumberOfLines() if is_poly else 0,
                ds.GetNumberOfVerts() if is_poly else 0, valid, _points_of(ds),
                tuple(ds.GetBounds()) if n_points else None, _cell_normals(ds), area, length,
                tuple(sampled), empty, reason, resolution.note)

        return start_job('SCF-12', ctx, produce, times=[resolution.value],
                         key=('scaffold.sample', str(scaffold.uuid)))

    # ------------------------------------------------------------- SCF-14 A
    def snap_point(self, point, *, target: str = 'cell_centre', region: str = '', time='latest'):
        ctx = self._guard_job('SCF-14', post_process=False)
        p = vec3(point, 'point')
        if target not in SNAP_TARGETS:
            raise ValidationError(errors=[{'path': 'target', 'code': 'enum',
                                           'message': f'target must be one of {SNAP_TARGETS}'}])
        resolution, region = self._resolve(time, region)

        async def produce(job):
            return await _onHeld(await self._read(ctx, resolution, region), _snap)

        async def _snap(mBlock):
            import numpy as np
            from foamflow.volume_ops import scaffold_ops
            block = _region_block(mBlock, region)
            if target == 'patch_face':
                best = None
                for pname, patch in _boundary_patches(block):
                    centres, index = _face_centres(patch)
                    if len(centres) == 0:
                        continue
                    d = np.linalg.norm(centres - np.array(p), axis=1)
                    k = int(np.argmin(d))
                    if best is None or d[k] < best[0]:
                        best = (float(d[k]), tuple(float(c) for c in centres[k]), int(index[k]), pname)
                if best is None:
                    raise PersistenceError('no boundary face is in the mesh that was read', code='no_faces')
                return SnapResult(best[1], target, best[2], best[0], best[3], resolution.dir_name)
            # R11.14 A2.4 P2: the nearest cell centre / mesh point is found where
            # the volume is (volume_ops request scaffold.snap)
            heldRegion = None
            if region and block is not mBlock and _serverMode():
                # R11.14 A2 switch (FF-1116f): the region's volume is in the data server;
                # its sub-block here is boundary only, so ask the region ref
                block, heldRegion = await scaffold_ops.holdRegion(ctx.case_root, resolution.value,
                                                                  block, region)
            try:
                result = await scaffold_ops.run('scaffold.snap', {'point': list(p), 'target': target},
                                                block)
            finally:
                if heldRegion is not None:
                    from foamflow.volume_ops import client
                    client.release(heldRegion)
            found = result.value
            if found.get('index', -1) < 0:
                raise PersistenceError(result.reason or 'no cell found near that point', code='no_cells')
            q = tuple(found['point'])
            return SnapResult(q, target, int(found['index']), float(found['distance']), '',
                              resolution.dir_name)

        return start_job('SCF-14', ctx, produce, times=[resolution.value])


SUBAPI = ScaffoldsAPI


# --------------------------------------------------------------------------- #
# Module-level reference-slot hook (REP Phase F item 3).  Owner packages call
#   register_reference_slot(owner_kind, fn, *, detach=None)
# with ``fn(scaffold_id) -> list[Reference]`` and ``detach(scaffold_id) -> list``
# (removes every slot of that owner holding the scaffold, in the caller's
# transaction).  Keyed by owner_kind: a repeat replaces.  A built-in kind
# ('report', 'graphic') supersedes ScaffoldsDB's built-in query for that kind,
# so ScaffoldsDB.scaffoldReferences (Classic delete guard), SCF-09 references
# and SCF-10 remove(policy='refuse'|'detach') all consult the owner's slot.
# --------------------------------------------------------------------------- #
def register_reference_slot(owner_kind: str, fn, *, detach=None):
    """Register (or replace) ``owner_kind``'s scaffold reference slot; returns the
    unregister callable."""
    from uuid import UUID

    from foamflow.base.scaffold import scaffold_references as R

    def owner_id(value):
        try:                       # CoreDB owners (reports) are UUIDs, like the built-in rows
            return UUID(str(value))
        except ValueError:
            return value           # JSON-store owners keep their text id

    def slot_fn(uuid):
        out = []
        for r in fn(str(uuid)) or ():
            if isinstance(r, Reference):
                out.append(R.SlotReference(r.kind or owner_kind, owner_id(r.id), r.name, r.slot))
            else:
                out.append(r)
        return out

    def slot_detach(uuid, _reference):
        detach(str(uuid))          # removes every slot of this owner; a repeat call is a no-op

    return R.register_reference_slot(owner_kind, slot_fn, detach=slot_detach if detach else None,
                                     replace=True, supersede_builtin=owner_kind in R.BUILTIN_SLOTS)


# ---- P4 surf (EOF seam): the GUI's derived surfaces (derived_scaffold) are not
# results-API kinds; list() leaves them out instead of failing on their class.
def _list_api_kinds(self, kind: Optional[str] = None) -> tuple:
    self._require_case()
    if kind is not None and kind not in KINDS:
        raise UnsupportedError(f'unknown scaffold kind {kind!r}', reason='kind', kind=kind)
    return tuple(_record(s) for s in list(_store().getScaffolds().values())
                 if type(s).__name__ in CLASS_KIND and (kind is None or _kind_of(s) == kind))


ScaffoldsAPI.list = _list_api_kinds


def _serverMode() -> bool:
    """New case-time volumes are held in the data server (R11.14 A2 switch)."""
    from foamflow.volume_ops import flow_ops
    return flow_ops._serverActive()


async def _onHeld(held, job):
    """``job(block)`` on a volume ``ScaffoldsAPI._read`` held; the volume is
    released when the job ends (R11.14 A2.4 P2)."""
    from foamflow.volume_ops import client
    block, ref = held
    try:
        return await job(block)
    finally:
        client.release(ref)


def _withMovedBox(kind: str, scaffold, patch: dict) -> dict:
    """RG-149: a bounded plane given a new origin or normal takes its box along, as
    the window does, unless the call gives the box too."""
    if kind != 'plane' or not {'origin', 'normal'} & set(patch) or 'boundsMin' in patch or 'boundsMax' in patch:
        return patch
    from foamflow.base.scaffold.plane_scaffold import movedBox
    normal = patch.get('normal') or [getattr(scaffold, 'normal' + a) for a in 'XYZ']
    box = movedBox(scaffold, patch.get('origin') or [getattr(scaffold, 'origin' + a) for a in 'XYZ'], normal)
    if box is None:
        return patch
    return {**patch, 'boundsMin': [float(f'{v:.12g}') for v in box[0]],
            'boundsMax': [float(f'{v:.12g}') for v in box[1]]}
