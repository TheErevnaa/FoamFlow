# -*- coding: utf-8 -*-
"""``results().graphics`` -- graphics (API_CONTRACTS §7, GFX-01..19; owner GFX).

Identity is the persisted graphic uuid; ``etag`` is the sha256 of the C14N
of the persisted ``<graphic>`` element.  Getters read the PERSISTED element
(``Graphic.fromElement`` of what CoreDB holds), never the live object a
view may be editing, so a read-back proves the write.

Mutations (T ops) follow §2.2/§2.4: guard, validate a DETACHED copy built
from the persisted element (``base/graphic/validation.graphicProblems`` --
the rules ``Graphic.saveToCoreDB`` also enforces), write it inside one
``_tx.transaction()``, then -- at commit -- swap the persisted fields into
the live ``GraphicsDB`` object in place and announce the store signals
(queued on the running loop in the GUI; run to completion headless).

Decisions applied: D-2 ``set_time`` is live-only (``Graphic.time`` is not
persisted); D-6 a v13 cloud (no ``origId``) gets track CONNECTIVITY from the
particleTracks function-object output only -- never an index join.

R ops (``inspect_effect``, ``render``) and ``probe(rctx=...)`` take a
:class:`RenderContext`; without one they raise ``RenderContextRequired``.
No QtGui/QtWidgets import here: colours cross as ``#rrggbb`` text
(``graphic.colorFromHex``).
"""
from __future__ import annotations

import asyncio
import copy
import logging
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional
from uuid import UUID, uuid4

from . import _units
from ._base import SubAPI
from ._jobs import Job, start_job
from ._tx import transaction
from .context import CATEGORY_SOURCE
from .errors import (ConflictError, FieldUnavailableError, NotFoundError,
                     ReferencedError, RenderContextRequired, ResultsApiError, TimeUnavailableError,
                     UnsupportedError, ValidationError)
from .types import (FieldRef, ObjectRef, OpReceipt, Reference, Resolution,
                    ValidationReport, _ApiValue, check_etag, etag_of_element, finite, store_text)

logger = logging.getLogger(__name__)

GRAPHICS_XPATH = '/graphics'

# --------------------------------------------------------------------- tables
COMPONENT_FLAG = {'magnitude': 1, 'x': 2, 'y': 4, 'z': 8}          # VectorComponent values
RANGE_MODES = ('auto', 'all_times', 'surfaces', 'custom')
STREAMLINE_TYPES = ('line', 'ribbon')
# FA-RR4-4: clip / threshold / isoVolume are not offered (nothing draws them);
# graphic_kind.UNDRAWN_ITEM_TYPES keeps an old project's item readable
ITEM_TYPES = ('scaffold', 'contour', 'vectors', 'pathlines', 'particles', 'particleTracks',
              'setsVtk', 'mesh')
VORTEX_METHODS = ('Q', 'lambda2')
MESH_QUALITY_KEYWORDS = ('nonOrthoAngle', 'skewness', 'aspectRatio', 'cellVolume',
                         'cellDeterminant', 'faceWeight')
DELETE_POLICIES = ('refuse', 'detach')
VALUE_RANGE_MODES = ('current', 'all_times')
SPEC_KEYS = ('name', 'time', 'field', 'field_display_name', 'levels', 'node_values', 'range',
             'colors', 'vectors', 'streamlines', 'render_options', 'custom', 'particles')
RANGE_KEYS = ('mode', 'min', 'max', 'clip')
COLOR_KEYS = ('scheme', 'custom', 'min', 'max')
VECTOR_KEYS = ('include', 'field', 'scale', 'num_max', 'fixed_length')
STREAMLINE_KEYS = ('step_size', 'max_steps', 'max_length', 'accuracy_control', 'tolerance',
                   'type', 'line_width')
ITEM_KEYS = ('visibility', 'opacity', 'solid_color', 'color', 'edges', 'faces',
             'front_face_culling', 'vectors_on', 'streamlines_on', 'max_sample_points',
             'integrate_forward', 'integrate_backward', 'item_type', 'properties')
# item spec key -> (DisplayItem attribute, kind)
ITEM_FIELDS = {
    'visibility': ('visibility', 'bool'), 'opacity': ('opacity', 'unit'),
    'solid_color': ('solidColor', 'bool'), 'color': ('color', 'colour'),
    'edges': ('edges', 'bool'), 'faces': ('faces', 'bool'),
    'front_face_culling': ('frontFaceCulling', 'bool'), 'vectors_on': ('vectorsOn', 'bool'),
    'streamlines_on': ('streamlinesOn', 'bool'),
    'max_sample_points': ('maxNumberOfSamplePoints', 'count'),
    'integrate_forward': ('streamlinesIntegrateForward', 'bool'),
    'integrate_backward': ('streamlinesIntegrateBackward', 'bool'),
    'item_type': ('itemType', 'item_type'),
}
CUSTOM_OPTION_KEYS = {
    'vortex': ('method', 'value', 'smooth'),
    'oil': ('patch', 'seeds', 'max_steps', 'on'),      # on: W4-GFX-L2 oilflow.on
    'zone': ('visible',),
    'loadfo': ('function_object',),
    'mqf': ('fields',),
}
# per-kind option schema published by kinds() (names, types, enums, units)
OPTION_SCHEMA = {
    'name': {'type': 'str'}, 'time': {'type': 'TimeSel'},
    'field': {'type': 'FieldRef'}, 'field_display_name': {'type': 'str'},
    'levels': {'type': 'int', 'min': 1, 'max': 256}, 'node_values': {'type': 'bool'},
    'range.mode': {'type': 'enum', 'values': RANGE_MODES},
    'range.min': {'type': 'float', 'required_when': 'range.mode == custom'},
    'range.max': {'type': 'float', 'required_when': 'range.mode == custom'},
    'range.clip': {'type': 'bool'},
    'colors.scheme': {'type': 'enum', 'values': 'ColormapScheme member names'},
    'colors.custom': {'type': 'bool'}, 'colors.min': {'type': '#rrggbb'},
    'colors.max': {'type': '#rrggbb'},
    'vectors.include': {'type': 'bool'}, 'vectors.field': {'type': 'FieldRef (vector)'},
    'vectors.scale': {'type': 'float'}, 'vectors.num_max': {'type': 'int', 'min': 1},
    'vectors.fixed_length': {'type': 'bool'},
    'streamlines.step_size': {'type': 'float', 'min_exclusive': 0, 'unit': 'm'},
    'streamlines.max_steps': {'type': 'int', 'min': 1},
    'streamlines.max_length': {'type': 'float', 'min_exclusive': 0, 'unit': 'm'},
    'streamlines.accuracy_control': {'type': 'bool'},
    'streamlines.tolerance': {'type': 'float', 'min_exclusive': 0},
    'streamlines.type': {'type': 'enum', 'values': STREAMLINE_TYPES},
    'streamlines.line_width': {'type': 'float', 'min_exclusive': 0, 'unit': 'm'},
    'render_options': {'type': 'dict[str, str|None]'},
}
KIND_SPEC_GROUPS = {
    'contour': ('name', 'time', 'field', 'field_display_name', 'levels', 'node_values', 'range',
                'colors', 'render_options'),
    'vectors': ('name', 'time', 'field', 'field_display_name', 'levels', 'node_values', 'range',
                'colors', 'vectors', 'render_options'),
    'pathlines': ('name', 'time', 'field', 'field_display_name', 'levels', 'node_values', 'range',
                  'colors', 'streamlines', 'render_options'),
    'dpm': ('name', 'time', 'field', 'field_display_name', 'range', 'colors', 'particles',
            'render_options'),
    'mesh': ('name', 'time', 'render_options'),
    'custom': ('name', 'time', 'field', 'field_display_name', 'levels', 'node_values', 'range',
               'colors', 'custom', 'render_options'),
}


# --------------------------------------------------------------------- records
@dataclass(frozen=True)
class RenderContext:
    """What an R op needs from the GUI: the render window, the scene manager
    and a refresh callable; ``view`` is the canvas' graphic view (its
    ``_graphic`` and ``_controls``: DisplayControl per display item);
    ``bind(graphic) -> bool`` shows a graphic (default
    ``ResultsViewportService().bindGraphic``)."""
    render_window: Any = None
    scene_manager: Any = None
    refresh: Any = None
    view: Any = None
    bind: Any = None


@dataclass(frozen=True)
class DisplayItemRecord(_ApiValue):
    scaffold_id: str
    scaffold_name: str
    item_type: str
    visibility: bool
    opacity: float
    solid_color: bool
    color: str
    edges: bool
    faces: bool
    front_face_culling: bool
    vectors_on: bool
    streamlines_on: bool
    max_sample_points: int
    integrate_forward: bool
    integrate_backward: bool
    properties: dict = field(default_factory=dict)


@dataclass(frozen=True)
class GraphicRecord(_ApiValue):
    id: str
    name: str
    kind: str
    custom_kind: str
    time: str
    field: FieldRef
    field_display_name: str
    levels: int
    node_values: bool
    range: dict
    colors: dict
    vectors: dict
    streamlines: dict
    display_items: tuple
    render_options: dict
    particles: dict
    etag: str


@dataclass(frozen=True)
class KindInfo(_ApiValue):
    kind: str
    label: str
    tabs: tuple
    custom_kinds: tuple
    spec_groups: tuple
    options: dict
    available: Optional[bool]
    cause: str = ''


@dataclass(frozen=True)
class ValueRange(_ApiValue):
    graphic_id: str
    mode: str
    min: float
    max: float
    field: FieldRef
    dimensions: Optional[tuple]
    unit: str
    times: tuple
    note: str = ''


@dataclass(frozen=True)
class ParticleFrame(_ApiValue):
    time: str
    count: int
    positions: tuple                # ((x, y, z) m, ...), filtered
    ids: Optional[tuple]            # ((origProcId, origId), ...) aligned, None without ids
    fields: dict                    # name -> aligned tuple
    indices: tuple                  # indices into the unfiltered cloud


@dataclass(frozen=True)
class ParticleTrack(_ApiValue):
    key: Optional[tuple]            # (origProcId, origId); None for connectivity-only
    times: tuple
    positions: tuple


@dataclass(frozen=True)
class ParticleFrames(_ApiValue):
    cloud: str
    family: str
    identity: str                   # 'ids' | 'connectivity' | 'none'
    frames: tuple
    tracks: tuple
    notes: tuple = ()


@dataclass(frozen=True)
class ItemEffect(_ApiValue):
    scaffold_id: str
    role: str                       # scaffold / vectors / streamlines / ...
    visible: bool
    opacity: float
    array: str
    association: str                # point / cell / '' (solid colour)
    scalar_visibility: bool
    lut: dict
    scalar_range: tuple
    points: int
    cells: int
    glyph: dict
    stream_tracer: dict
    clip: dict


@dataclass(frozen=True)
class EffectState(_ApiValue):
    graphic_id: str
    time: str
    items: tuple
    scalar_bar: dict
    warnings: tuple = ()            # FF-1119g: plane_cut.emptyPlaneCuts records


@dataclass(frozen=True)
class RenderInfo(_ApiValue):
    graphic_id: str
    time: str
    bound: bool
    width: int
    height: int
    visible_actors: int
    note: str = ''
    warnings: tuple = ()            # FF-1119g: a plane that cuts no cell, with the mesh bounds


@dataclass(frozen=True)
class ProbeResult(_ApiValue):
    point: tuple
    field: FieldRef
    time: Resolution
    region: str
    cell_id: int
    association: str
    value: tuple
    component_value: Optional[float]
    dimensions: Optional[tuple]
    unit: str
    source: str                     # 'reader' | 'rendered'


# --------------------------------------------------------------------- helpers
def _shown(name: str, dims):
    """GH U-2: how values of ``name`` (stored dimensions ``dims``) are shown:
    the kinematic pressure family in Pa (x the reference density) on an
    incompressible case unless the project shows kinematic pressure, Celsius
    fields in °C, everything else as stored."""
    from foamflow.base.units import field_units
    try:
        return field_units.displayFor(name, dims)
    except Exception:   # noqa: BLE001 - a unit problem never fails the call
        logger.warning('unit of %s not resolved', name, exc_info=True)
        return field_units.Display(unit=_units.field_unit_text(name, dims), dims=dims)


def _err(path: str, code: str, message: str) -> dict:
    return {'path': path, 'code': code, 'message': message}


def _uuid(graphic_id, path: str = 'id') -> UUID:
    try:
        return graphic_id if isinstance(graphic_id, UUID) else UUID(str(graphic_id))
    except (TypeError, ValueError):
        raise ValidationError(errors=[_err(path, 'not_a_uuid', f'not a uuid: {graphic_id!r}')])


def _db():
    from foamflow.coredb import coredb
    return coredb.CoreDB()


def _graphics_db():
    from foamflow.base.graphic.graphics_db import GraphicsDB
    return GraphicsDB()


def _xpath(uid: UUID) -> str:
    return f'{GRAPHICS_XPATH}/graphic[uuid="{uid}"]'


def _stored(uid: UUID) -> tuple:
    """(detached copy, etag) of the persisted element; the etag is taken
    from the element IN the CoreDB tree (a detached copy's C14N carries a
    different namespace context)."""
    db = _db()
    path = _xpath(uid)
    if not db.exists(path):
        raise NotFoundError(f'no graphic {uid}', kind='graphic', id=str(uid))
    element = db.getElement(path)
    return copy.deepcopy(element), etag_of_element(element)


def _persisted_element(uid: UUID):
    return _stored(uid)[0]


def _stored_all() -> list:
    from foamflow.coredb import coredb
    if not coredb.loaded() or not _db().exists(GRAPHICS_XPATH):
        return []
    return [(copy.deepcopy(e), etag_of_element(e)) for e in _db().getElements(f'{GRAPHICS_XPATH}/graphic')]


def _graphic_of(element):
    from foamflow.base.graphic.graphic import Graphic
    return Graphic.fromElement(element)


def _live(uid: UUID):
    return _graphics_db().getVisualReports().get(uid)


def _announce(make_coro) -> None:
    """Run a store announcement: queued on the running loop (GUI), else to
    completion on a private loop (headless caller)."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is not None:
        task = loop.create_task(make_coro())
        task.add_done_callback(_log_task_failure)
        return
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(make_coro())
    except Exception:
        logger.exception('graphics: store announcement failed')
    finally:
        _drain_private_loop(loop)
        loop.close()


def _drain_private_loop(loop) -> None:
    """Cancel the tasks an announcement left on its private loop (the next-time
    prefetch a mesh read schedules) and let the VTK jobs they started finish
    before the loop closes.  A VTK job orphaned on a closed loop never runs its
    release: the rendering hold stays set and the next VTK read fails."""
    from foamflow_core import vtk_threads
    try:
        pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        loop.run_until_complete(vtk_threads.wait_idle())
    except Exception:
        logger.warning('graphics: private announcement loop not drained', exc_info=True)


def _log_task_failure(task) -> None:
    if not task.cancelled() and task.exception() is not None:
        logger.error('graphics: store announcement failed', exc_info=task.exception())


def _component_name(flag) -> str:
    value = int(getattr(flag, 'value', flag))
    for name, bit in COMPONENT_FLAG.items():
        if bit == value:
            return name
    return 'magnitude'


def _field_ref(f, component=None) -> FieldRef:
    from foamflow.base.constants import FieldType
    from foamflow.openfoam.solver_field import getSolverFieldName
    try:
        name = str(getSolverFieldName(f))
    except Exception:
        name = str(f.codeName)
    comp = _component_name(component) if (component is not None and f.type == FieldType.VECTOR) else None
    from foamflow.base.field import ExpressionField
    if isinstance(f, ExpressionField):     # B1: an expression output names its expression
        return FieldRef(name=name, component=comp, source='expression', expression_id=UUID(f.expressionUuid))
    source = CATEGORY_SOURCE.get(f.category.value, 'solver')
    return FieldRef(name=name, component=comp, source=source)


def _available_fields() -> list:
    """(field, file name, source) of the graphics field list without expression outputs
    (Phase E: ``graphicFields`` -- static p next to p_rgh on a p_rgh module, REP D-1)."""
    from foamflow.base.graphic.graphic_fields import graphicFields
    from foamflow.openfoam.solver_field import getSolverFieldName
    out = []
    for f in graphicFields(includeCoordinate=True, includeExpressions=False):
        try:
            out.append((f, str(getSolverFieldName(f)), CATEGORY_SOURCE.get(f.category.value, 'solver')))
        except Exception:
            logger.debug('graphics: field %r has no solver name', f, exc_info=True)
    return out


def _as_field_ref(value, path: str) -> FieldRef:
    if isinstance(value, FieldRef):
        return value
    if isinstance(value, str):
        return FieldRef(name=value)
    if isinstance(value, dict):
        try:
            return FieldRef(**value)
        except TypeError as exc:
            raise ValidationError(errors=[_err(path, 'shape', f'not a FieldRef: {exc}')])
    raise ValidationError(errors=[_err(path, 'type', f'not a FieldRef: {value!r}')])


def _model_field(ref: FieldRef, path: str):
    """The model ``Field`` a FieldRef names (by OpenFOAM file name + source)."""
    if ref.source == 'expression':
        return _expression_field(ref, path)
    available = _available_fields()
    for f, name, source in available:
        if name == ref.name and source == ref.source:
            return f
    raise FieldUnavailableError(f'{ref.source} field {ref.name!r} is not a field of this case',
                                field=ref.name, source=ref.source, path=path,
                                available=sorted({f'{s}:{n}' for _f, n, s in available}))


def _expression_field(ref: FieldRef, path: str):
    """B1: the ExpressionField of ``ref.expression_id``; ``ref.name`` must be its output name."""
    from foamflow.base.field import ExpressionField, findExpression
    from foamflow.openfoam.function_objects.expression_resolver import expression_field_name
    x = findExpression(ref.expression_id)
    if x is None:
        raise FieldUnavailableError(f'expression {ref.expression_id} does not exist',
                                    field=ref.name, source=ref.source, path=path)
    name = expression_field_name(x)
    if ref.name != name:
        raise ValidationError(errors=[_err(f'{path}.name', 'field_name_mismatch',
                                           f"expression '{x.name}' writes '{name}', not {ref.name!r}")])
    return ExpressionField(x.uuid)


def _expression_problems(api, g) -> list:
    """B1: an expression output is drawn only where expressions.materialize wrote it."""
    from foamflow.base.graphic.graphic_fields import expressionFieldProblem, graphicExpressionFields
    fields = graphicExpressionFields(g)
    if not fields:
        return []
    timeName = g.time or api._resolve('latest').dir_name
    out = []
    for attr, f in (('field', g.field), ('vectors.field', getattr(g, 'vectorField', None))):
        if f in fields:
            problem = expressionFieldProblem(f, api.ctx.case_root, timeName)
            if problem:
                out.append(_err(attr, 'not_materialized', problem))
    return out


def _bool(value, path, errors):
    if isinstance(value, bool):
        return value
    errors.append(_err(path, 'type', f'expected true/false, got {value!r}'))
    return None


def _count(value, path, errors, lo=1, hi=None):
    if isinstance(value, bool) or not isinstance(value, int):
        errors.append(_err(path, 'type', f'expected an integer, got {value!r}'))
        return None
    if value < lo or (hi is not None and value > hi):
        errors.append(_err(path, 'out_of_range',
                           f'{value} is outside [{lo}, {hi if hi is not None else "inf"}]'))
        return None
    return value


def _number_text(value, path, errors, positive=False):
    """Store text of a finite number (text kept as typed when it parses)."""
    if isinstance(value, bool):
        errors.append(_err(path, 'type', f'expected a number, got {value!r}'))
        return None
    try:
        number = finite(value, path)
    except ValidationError as exc:
        errors.extend(exc.errors)
        return None
    if positive and number <= 0:
        errors.append(_err(path, 'not_positive', f'{value!r} should be greater than zero'))
        return None
    return value.strip() if isinstance(value, str) else store_text(number)


def _colour(value, path, errors):
    from foamflow.base.graphic.graphic import colorFromHex
    try:
        return colorFromHex(value)
    except ValueError as exc:
        errors.append(_err(path, 'invalid_colour', str(exc)))
        return None


def _scheme(value, path, errors):
    from foamflow.base.graphic.color_scheme import ColormapScheme
    for member in ColormapScheme:
        if value in (member.name, member.value):
            return member
    errors.append(_err(path, 'enum', f'{value!r} is not one of {[m.name for m in ColormapScheme]}'))
    return None


def _unknown_keys(group: dict, allowed, path: str, errors) -> None:
    if not isinstance(group, dict):
        errors.append(_err(path, 'type', f'expected an object, got {type(group).__name__}'))
        return
    for key in group:
        if key not in allowed:
            errors.append(_err(f'{path}.{key}' if path else str(key), 'unknown_key',
                               f'{key!r} is not an option here (allowed: {", ".join(allowed)})'))


def _item_record(item) -> DisplayItemRecord:
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    scaffold = ScaffoldsDB().findScaffold(item.scaffoldUuid)
    return DisplayItemRecord(
        scaffold_id=str(item.scaffoldUuid),
        scaffold_name=getattr(scaffold, 'name', '') if scaffold is not None else '',
        item_type=item.itemType, visibility=bool(item.visibility), opacity=float(item.opacity),
        solid_color=bool(item.solidColor), color=item.color.name(), edges=bool(item.edges),
        faces=bool(item.faces), front_face_culling=bool(item.frontFaceCulling),
        vectors_on=bool(item.vectorsOn), streamlines_on=bool(item.streamlinesOn),
        max_sample_points=int(item.maxNumberOfSamplePoints),
        integrate_forward=bool(item.streamlinesIntegrateForward),
        integrate_backward=bool(item.streamlinesIntegrateBackward),
        properties=dict(item.properties))


def _range_mode(graphic) -> str:
    """The editor's Range combo reading (graphic_editor.py:615)."""
    if graphic.useCustomRange:
        return 'custom'
    if graphic.relevantScaffoldsOnly:
        return 'surfaces'
    if (graphic.renderOptions or {}).get('colormap.range', '') == 'global':
        return 'all_times'
    return 'auto'


def _record(element, etag: str) -> GraphicRecord:
    from foamflow.base.graphic.graphic_kind import customKindOf, kindOf
    from foamflow.base.graphic.particle_options import readParticleOptions
    g = _graphic_of(element)
    kind = kindOf(g)
    return GraphicRecord(
        id=str(g.uuid), name=g.name, kind=kind, custom_kind=customKindOf(g) if kind == 'custom' else '',
        time=g.time, field=_field_ref(g.field, g.fieldComponent),
        field_display_name=g.fieldDisplayName, levels=int(g.numberOfLevels),
        node_values=bool(g.useNodeValues),
        range={'mode': _range_mode(g), 'min': g.customRangeMin, 'max': g.customRangeMax,
               'clip': bool(g.clipToRange)},
        colors={'scheme': g.colorScheme.name, 'custom': bool(g.useCustomColorScheme),
                'min': g.customMinColor.name(), 'max': g.customMaxColor.name()},
        vectors={'include': bool(g.includeVectors), 'field': _field_ref(g.vectorField),
                 'scale': g.vectorScaleFactor, 'num_max': int(g.vectorNumMax),
                 'fixed_length': bool(g.vectorFixedLength)},
        streamlines={'step_size': g.stepSize, 'max_steps': int(g.maxSteps), 'max_length': g.maxLength,
                     'accuracy_control': bool(g.accuracyControl), 'tolerance': g.tolerance,
                     'type': g.streamlineType.value, 'line_width': g.lineWidth},
        display_items=tuple(_item_record(i) for i in g.displayItems.values()),
        render_options=dict(g.renderOptions),
        particles=readParticleOptions(g.renderOptions) if kind == 'dpm' else {},
        etag=etag)


def _problems_as_errors(problems) -> list:
    return [p.to_json() for p in problems]


def _user_surfaces() -> list:
    from foamflow.base.graphic.graphic_kind import MESH_DISPLAY_SCAFFOLD_NAME
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    return [s for s in ScaffoldsDB().getScaffolds().values()
            if getattr(s, 'name', None) != MESH_DISPLAY_SCAFFOLD_NAME]


def _graphic_names(exclude: Optional[UUID] = None) -> list:
    return [e.findtext('{*}name') or '' for e, _etag in _stored_all()
            if (e.findtext('{*}uuid') or '') != str(exclude)]


# --------------------------------------------------------------------- the sub-API
class GraphicsAPI(SubAPI):
    NAME = 'graphics'

    # ------------------------------------------------------------------ internals
    def _resolve(self, time, region: str = '') -> Resolution:
        if region:
            return self.api.context.resolve_time(time, region)
        return self.api.context._resolve_case_time(time)   # FF-1114j: a graphic's time needs no region

    def _receipt(self, op_id, uid, before, after, ctx) -> OpReceipt:
        return OpReceipt(op_id=op_id, object=ObjectRef('graphic', str(uid)), etag_before=before,
                         etag_after=after, generation=ctx.current_generation(), committed=True)

    def _apply_spec(self, g, spec: dict, errors: list, *, creating: bool) -> None:
        """Apply a spec/patch to the DETACHED graphic ``g``; collect every
        input error (nothing is raised half-way)."""
        from foamflow.base.constants import FieldType, VectorComponent
        from foamflow.base.graphic.graphic import StreamlineType
        if not isinstance(spec, dict):
            errors.append(_err('', 'type', f'spec must be an object, got {type(spec).__name__}'))
            return
        _unknown_keys(spec, SPEC_KEYS, '', errors)
        if 'name' in spec:
            name = spec['name']
            if not isinstance(name, str) or not name.strip():
                errors.append(_err('name', 'required', 'a graphic name is required'))
            else:
                g.name = name.strip()
        if 'time' in spec:
            try:
                g.time = self._resolve(spec['time']).dir_name
            except ResultsApiError as exc:
                errors.append(_err('time', exc.code, exc.message))
        display_name_given = 'field_display_name' in spec
        if 'field' in spec:
            try:
                ref = _as_field_ref(spec['field'], 'field')
                f = _model_field(ref, 'field')
                g.field = f
                if f.type == FieldType.VECTOR:
                    g.fieldComponent = VectorComponent(COMPONENT_FLAG[ref.component or 'magnitude'])
                elif ref.component not in (None, 'magnitude'):
                    errors.append(_err('field.component', 'component_on_scalar',
                                       f'{ref.name} is a scalar; it has no component {ref.component!r}'))
                else:
                    g.fieldComponent = VectorComponent.MAGNITUDE
                if not display_name_given:
                    g.fieldDisplayName = g.getDefaultFieldDisplayName()
            except ResultsApiError as exc:
                errors.extend(getattr(exc, 'errors', None) or [_err('field', exc.code, exc.message)])
        if display_name_given:
            text = spec['field_display_name']
            if not isinstance(text, str):
                errors.append(_err('field_display_name', 'type', 'expected text'))
            else:
                g.fieldDisplayName = text or g.getDefaultFieldDisplayName()
        if 'levels' in spec:
            levels = _count(spec['levels'], 'levels', errors, 1, 256)
            if levels is not None:
                g.numberOfLevels = levels
        if 'node_values' in spec:
            v = _bool(spec['node_values'], 'node_values', errors)
            if v is not None:
                g.useNodeValues = v
        if 'range' in spec:
            self._apply_range(g, spec['range'], errors)
        if 'colors' in spec:
            group = spec['colors']
            _unknown_keys(group, COLOR_KEYS, 'colors', errors)
            if isinstance(group, dict):
                if 'scheme' in group:
                    scheme = _scheme(group['scheme'], 'colors.scheme', errors)
                    if scheme is not None:
                        g.colorScheme = scheme
                if 'custom' in group:
                    v = _bool(group['custom'], 'colors.custom', errors)
                    if v is not None:
                        g.useCustomColorScheme = v
                for key, attr in (('min', 'customMinColor'), ('max', 'customMaxColor')):
                    if key in group:
                        c = _colour(group[key], f'colors.{key}', errors)
                        if c is not None:
                            setattr(g, attr, c)
        if 'vectors' in spec:
            group = spec['vectors']
            _unknown_keys(group, VECTOR_KEYS, 'vectors', errors)
            if isinstance(group, dict):
                if 'include' in group:
                    v = _bool(group['include'], 'vectors.include', errors)
                    if v is not None:
                        g.includeVectors = v
                if 'field' in group:
                    try:
                        f = _model_field(_as_field_ref(group['field'], 'vectors.field'), 'vectors.field')
                        if f.type != FieldType.VECTOR:
                            errors.append(_err('vectors.field', 'not_a_vector',
                                               'the vector field must be a vector field'))
                        else:
                            g.vectorField = f
                    except ResultsApiError as exc:
                        errors.extend(getattr(exc, 'errors', None) or [_err('vectors.field', exc.code, exc.message)])
                if 'scale' in group:
                    t = _number_text(group['scale'], 'vectors.scale', errors)
                    if t is not None:
                        g.vectorScaleFactor = t
                if 'num_max' in group:
                    n = _count(group['num_max'], 'vectors.num_max', errors, 1)
                    if n is not None:
                        g.vectorNumMax = n
                        # the editor couples "Max vectors" to each item's sampling budget
                        # (editor_control_map BY_KIND['vectors']): the mask reads the item
                        for item in g.displayItems.values():
                            item.maxNumberOfSamplePoints = n
                if 'fixed_length' in group:
                    v = _bool(group['fixed_length'], 'vectors.fixed_length', errors)
                    if v is not None:
                        g.vectorFixedLength = v
        if 'streamlines' in spec:
            group = spec['streamlines']
            _unknown_keys(group, STREAMLINE_KEYS, 'streamlines', errors)
            if isinstance(group, dict):
                # GH RS (S-P1): the API's lengths are metres; a graphic given
                # them traces in metres (new graphics default to model units)
                if any(k in group for k in ('step_size', 'max_length', 'line_width')):
                    g.renderOptions['stream.units'] = 'metres'
                for key, attr in (('step_size', 'stepSize'), ('max_length', 'maxLength'),
                                  ('tolerance', 'tolerance'), ('line_width', 'lineWidth')):
                    if key in group:
                        t = _number_text(group[key], f'streamlines.{key}', errors, positive=True)
                        if t is not None:
                            setattr(g, attr, t)
                if 'max_steps' in group:
                    n = _count(group['max_steps'], 'streamlines.max_steps', errors, 1)
                    if n is not None:
                        g.maxSteps = n
                if 'accuracy_control' in group:
                    v = _bool(group['accuracy_control'], 'streamlines.accuracy_control', errors)
                    if v is not None:
                        g.accuracyControl = v
                if 'type' in group:
                    if group['type'] not in STREAMLINE_TYPES:
                        errors.append(_err('streamlines.type', 'enum',
                                           f'{group["type"]!r} is not one of {STREAMLINE_TYPES}'))
                    else:
                        g.streamlineType = StreamlineType(group['type'])
        if 'render_options' in spec:
            self._apply_render_options(g.renderOptions, spec['render_options'], 'render_options', errors)
        if 'custom' in spec:
            self._apply_custom(g, spec['custom'], errors, creating=creating)
        if 'particles' in spec:
            self._apply_particles(g, spec['particles'], errors)

    @staticmethod
    def _apply_render_options(store: dict, group, path: str, errors: list) -> None:
        from foamflow.base.graphic.graphic_kind import CUSTOM_KIND_KEY, KIND_KEY
        if not isinstance(group, dict):
            errors.append(_err(path, 'type', 'expected an object of text values'))
            return
        for key, value in group.items():
            if not isinstance(key, str) or not key:
                errors.append(_err(path, 'type', f'option keys are text, got {key!r}'))
            elif key in (KIND_KEY, CUSTOM_KIND_KEY):
                errors.append(_err(f'{path}.{key}', 'immutable', 'the kind is set at create'))
            elif value is None:
                store.pop(key, None)
            elif isinstance(value, (str, bool, int, float)):
                try:
                    store[key] = store_text(value)
                except ValidationError as exc:
                    errors.extend(exc.errors)
            else:
                errors.append(_err(f'{path}.{key}', 'type', f'option values are text, got {value!r}'))

    def _apply_range(self, g, group, errors) -> None:
        _unknown_keys(group, RANGE_KEYS, 'range', errors)
        if not isinstance(group, dict):
            return
        options = g.renderOptions
        mode = group.get('mode')
        if mode is not None:
            if mode not in RANGE_MODES:
                errors.append(_err('range.mode', 'enum', f'{mode!r} is not one of {RANGE_MODES}'))
                mode = None
        if mode is not None:
            # the editor's setRange + writeRange (graphic_editor.py:623-634)
            g.useCustomRange = mode == 'custom'
            if mode != 'custom':
                g.relevantScaffoldsOnly = mode == 'surfaces'
            value = 'global' if mode == 'all_times' else 'time'
            if 'colormap.range' in options or value != 'time':
                options['colormap.range'] = value
        wrote = False
        for key, attr in (('min', 'customRangeMin'), ('max', 'customRangeMax')):
            if key in group:
                t = _number_text(group[key], f'range.{key}', errors)
                if t is not None:
                    setattr(g, attr, t)
                    wrote = True
        if wrote:
            # A4-01: the API range is in the shown unit, as the editor's
            from foamflow.base.units import field_units
            field_units.stampRangeUnit(g)
        if 'clip' in group:
            v = _bool(group['clip'], 'range.clip', errors)
            if v is not None:
                g.clipToRange = v

    def _apply_custom(self, g, group, errors, *, creating: bool) -> None:
        from foamflow.base.graphic.graphic_kind import CUSTOM_KINDS, customKindOf
        if not isinstance(group, dict):
            errors.append(_err('custom', 'type', 'expected an object'))
            return
        ck = group.get('kind', customKindOf(g))
        if ck not in CUSTOM_KINDS:
            errors.append(_err('custom.kind', 'enum', f'{ck!r} is not one of {tuple(CUSTOM_KINDS)}'))
            return
        if not creating and 'kind' in group and group['kind'] != customKindOf(g):
            errors.append(_err('custom.kind', 'immutable', 'the custom kind is set at create'))
            return
        _unknown_keys(group, ('kind',) + CUSTOM_OPTION_KEYS[ck], 'custom', errors)
        options = g.renderOptions
        if ck == 'vortex':
            if 'method' in group:
                if group['method'] not in VORTEX_METHODS:
                    errors.append(_err('custom.method', 'enum', f'one of {VORTEX_METHODS}'))
                else:
                    options['custom.vortex.method'] = group['method']
            if 'value' in group:
                v = group['value']
                text = '' if v in (None, '') else _number_text(v, 'custom.value', errors)
                if text is not None:
                    options['custom.vortex.value'] = text
            if 'smooth' in group:
                v = _bool(group['smooth'], 'custom.smooth', errors)
                if v is not None:
                    on = 'true' if v else 'false'
                    if 'custom.vortex.smooth' in options or on != 'false':
                        options['custom.vortex.smooth'] = on
        elif ck == 'oil':
            if 'patch' in group:
                patch = group['patch']
                walls = self._wall_patches()
                if str(patch) not in walls:
                    errors.append(_err('custom.patch', 'not_a_wall',
                                       f'{patch!r} is not a wall patch id of this case ({sorted(walls)})'))
                elif _oil_flow_refusal(patch):     # Q17 (owner decision 2026-12-02): fluid-region walls only
                    errors.append(_err('custom.patch', 'not_applicable', _oil_flow_refusal(patch)))
                else:
                    options['oilflow.patch'] = str(patch)
            for key, opt, lo, hi in (('seeds', 'oilflow.seeds', 10, 10000),
                                     ('max_steps', 'oilflow.maxSteps', 100, 100000)):
                if key in group:
                    n = _count(group[key], f'custom.{key}', errors, lo, hi)
                    if n is not None:
                        options[opt] = str(n)
            if 'on' in group:                      # W4-GFX-L2: the persisted on/off choice
                v = _bool(group['on'], 'custom.on', errors)
                if v is not None:
                    options['oilflow.on'] = 'true' if v else 'false'
        elif ck == 'zone':
            if 'visible' in group:
                names = group['visible']
                zones = _zone_keys(self.api.context)   # FF-0758: every region, ZonesPanel keys
                if not isinstance(names, (list, tuple)) or not all(isinstance(n, str) for n in names):
                    errors.append(_err('custom.visible', 'type', 'expected a list of zone names'))
                else:
                    unknown = [n for n in names if n not in zones]
                    if unknown:
                        errors.append(_err('custom.visible', 'not_found',
                                           f'not cell zones of this case: {unknown}'))
                    else:
                        options['zones.visible'] = ','.join(zones[n] for n in names)   # FF-0758
        elif ck == 'loadfo':
            if 'function_object' in group:          # W4-GFX-G1: persisted, restored by name
                from foamflow.base.render.sources import SetsVtkSource
                name = group['function_object']
                names = [d.name for d in SetsVtkSource.discover(Path(self._require_case().case_root) / 'postProcessing')]
                if name not in names:
                    errors.append(_err('custom.function_object', 'not_found',
                                       f'{name!r} is not a postProcessing/sets VTK output ({names})'))
                else:
                    options['setsVtk.dirs'] = name
                    options['setsVtk.enabled'] = 'true'
        elif ck == 'mqf':
            if 'fields' in group:
                fields = group['fields']
                if (not isinstance(fields, (list, tuple)) or not fields
                        or any(f not in MESH_QUALITY_KEYWORDS for f in fields)):
                    errors.append(_err('custom.fields', 'enum',
                                       f'tick at least one of {MESH_QUALITY_KEYWORDS}'))
                else:
                    options['custom.mqf.fields'] = ','.join(fields)
        options['custom.kind'] = ck

    def _apply_particles(self, g, group, errors) -> None:
        from foamflow.base.graphic.particle_options import (OPTIONS_BY_NAME, particleOptionProblems,
                                                            readParticleOptions, writeParticleOptions)
        if not isinstance(group, dict):
            errors.append(_err('particles', 'type', 'expected an object'))
            return
        _unknown_keys(group, tuple(OPTIONS_BY_NAME), 'particles', errors)
        values = {k: v for k, v in group.items() if k in OPTIONS_BY_NAME}
        for name, value in values.items():
            option = OPTIONS_BY_NAME[name]
            if option.type == 'bool' and not isinstance(value, bool):
                errors.append(_err(f'particles.{name}', 'type', 'expected true/false'))
            elif option.type in ('str', 'bound') and not isinstance(value, (str, int, float)):
                errors.append(_err(f'particles.{name}', 'type', 'expected text'))
        merged = dict(readParticleOptions(g.renderOptions))
        merged.update(values)
        problems = particleOptionProblems({k: merged[k] for k in merged
                                           if k in values or k in ('filterMin', 'filterMax')})
        errors.extend(_problems_as_errors(problems))
        cloud = values.get('cloud')
        if cloud:
            clouds = {c.name for c in self.api.context.clouds()}
            if cloud not in clouds:
                errors.append(_err('particles.cloud', 'not_found',
                                   f'{cloud!r} is not a cloud of this case ({sorted(clouds)})'))
        if not any(e['path'].startswith(('particles', 'graphic.renderOptions[particles'))
                   for e in errors):
            writeParticleOptions(g.renderOptions, values)

    def _region_for_zones(self) -> str:
        regions = _zone_regions_first(self.api.context)   # FF-0758: a region with cell zones first
        return '' if len(regions) <= 1 else regions[0]

    def _wall_patches(self) -> set:
        regions = [r.name for r in self.api.context.regions()]
        out = set()
        for region in ([''] if len(regions) <= 1 else regions):
            for p in self.api.context.patches(region):
                if p.type in ('wall', 'thermoCoupledWall'):
                    out.add(str(p.bcid))
        return out

    def _validated(self, g, errors: list, *, exclude_name_of: Optional[UUID] = None) -> None:
        from foamflow.base.graphic.validation import graphicProblems
        errors.extend(_problems_as_errors(graphicProblems(g)))
        if errors:
            raise ValidationError(errors=errors)
        if g.name.strip().casefold() in {n.strip().casefold() for n in _graphic_names(exclude_name_of)}:
            raise ConflictError(f'a graphic named {g.name!r} already exists', code='duplicate_name',
                                name=g.name)

    def _write(self, tx, g) -> None:
        """Persist ``g`` (a detached or new graphic) inside ``tx``."""
        from foamflow.base.graphic.validation import GraphicValidationError
        try:
            g.saveToCoreDB()
        except GraphicValidationError as exc:
            raise ValidationError(errors=_problems_as_errors(exc.problems)) from exc

    def _commit_swap(self, tx, uid: UUID, element, *, keep_live_time: bool) -> None:
        """At commit: put the persisted fields into the live graphic (in
        place) and announce ``instanceUpdated`` (-> GraphicsDB.reportUpdated)."""
        def swap():
            live = _live(uid)
            if live is None:
                return
            from foamflow.base.graphic.graphic import restoreGraphicFromElement
            liveTime = live.time
            restoreGraphicFromElement(live, element)
            if keep_live_time:
                live.time = liveTime              # D-2: a live time switch survives an edit
            _announce(lambda: live.instanceUpdated.emit(live.uuid))
        tx.after_commit(swap)

    def _mutate(self, op_id: str, graphic_id, if_match, change, *, keep_live_time: bool = True):
        """The shared T-op path: detached copy -> change -> validate -> write."""
        ctx = self._guard_mutation(op_id)
        uid = _uuid(graphic_id)
        element, before = _stored(uid)
        check_etag(before, if_match)
        g = _graphic_of(element)
        errors: list = []
        change(g, errors)
        self._validated(g, errors, exclude_name_of=uid)
        with transaction() as tx:
            self._write(tx, g)
            after_element, after = _stored(uid)
            self._commit_swap(tx, uid, after_element, keep_live_time=keep_live_time)
        return self._receipt(op_id, uid, before, after, ctx)

    def _new_graphic(self, kind: str, spec: dict, name, scaffold_ids, errors: list):
        """Build (not persist) the graphic ``create`` would add."""
        from foamflow.base.graphic.display_item import DisplayItem
        from foamflow.base.graphic.graphic import Graphic
        from foamflow.base.graphic.graphic_kind import (
            CUSTOM_KINDS, GRAPHIC_TABS, KIND_PRESET, MESH_DISPLAY_GRAPHIC_NAME,
            MESH_DISPLAY_SCAFFOLD_NAME, NEW_GRAPHIC_PREFIX, applyGraphicPreset, nextGraphicName,
            addMeshDisplayItem, markMeshDisplay, stampKind)
        from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
        if kind not in GRAPHIC_TABS:
            raise ValidationError(errors=[_err('kind', 'enum', f'{kind!r} is not one of {tuple(GRAPHIC_TABS)}')])
        spec = dict(spec or {})
        allowed = KIND_SPEC_GROUPS[kind]
        for key in spec:
            if key in SPEC_KEYS and key not in allowed:
                errors.append(_err(key, 'not_for_kind', f'{key!r} is not an option of a {kind} graphic'))
        preset = KIND_PRESET[kind]
        names = _graphic_names()
        if name is None:
            if kind == 'mesh':
                name = nextGraphicName(MESH_DISPLAY_GRAPHIC_NAME, names)
            else:
                name = _graphics_db().getNewGraphicName(NEW_GRAPHIC_PREFIX.get(preset, 'graphic'))
                if name.casefold() in {n.casefold() for n in names}:
                    name = nextGraphicName(NEW_GRAPHIC_PREFIX.get(preset, 'graphic'), names)
        g = Graphic(uuid=uuid4(), name=str(name))
        try:
            g.time = self._resolve('latest').dir_name
        except ResultsApiError:
            pass                                  # reported by the preconditions
        ids = list(scaffold_ids or ())
        db = ScaffoldsDB()
        if kind == 'mesh' and not ids:
            mesh = [s for s in db.getScaffolds().values()
                    if getattr(s, 'name', None) == MESH_DISPLAY_SCAFFOLD_NAME]
            if not mesh:
                errors.append(_err('scaffold_ids', 'no_mesh_scaffold',
                                   'no mesh-display boundary surface exists; pass scaffold_ids'))
            ids = [s.uuid for s in mesh]
        for i, sid in enumerate(ids):
            try:
                suid = _uuid(sid, f'scaffold_ids[{i}]')
            except ValidationError as exc:
                errors.extend(exc.errors)
                continue
            if db.findScaffold(suid) is None:
                raise NotFoundError(f'no surface {suid}', kind='scaffold', id=str(suid))
            if kind == 'mesh':   # GW.7 nsh: the page's Mesh Display item (one builder, graphic_kind)
                addMeshDisplayItem(g, suid)
                continue
            item = DisplayItem(scaffoldUuid=suid)
            g.displayItems[suid] = item
            item.instanceUpdated.asyncConnect(g._displayItemUpdated)
        if kind == 'mesh':
            # GW.7 nsh: field label and mesh.display set by the builder the page's Mesh
            # Display runs too (graphic_kind.markMeshDisplay); its surface comes from
            # create() -> _mesh_surface (workspace.mesh_display.ensure's function)
            markMeshDisplay(g)
        if kind == 'custom':
            ck = (spec.get('custom') or {}).get('kind') if isinstance(spec.get('custom'), dict) else None
            if ck not in CUSTOM_KINDS:
                errors.append(_err('custom.kind', 'required',
                                   f'a custom graphic needs custom.kind in {tuple(CUSTOM_KINDS)}'))
        self._apply_spec(g, spec, errors, creating=True)
        if isinstance(spec.get('streamlines'), dict) and 'type' in spec['streamlines']:   # RG-57: the asked style wins
            for item in g.displayItems.values():
                item.properties['stream.style'] = g.streamlineType.value
        applyGraphicPreset(g, preset)
        if not any(e['path'].startswith('custom') for e in errors):
            stampKind(g, kind, (g.renderOptions.get('custom.kind', '') if kind == 'custom' else ''))
        return g

    def _preconditions(self, kind: str) -> list:
        """``_newGraphic``'s refusals as error codes (rwp:2950-2960)."""
        out = []
        # GH RT T3: particle tracks are drawn from the cloud, not a surface
        if kind not in ('mesh', 'dpm') and not _user_surfaces():
            out.append(_err('scaffold_ids', 'no_surface',
                            'create a surface first - a graphic is drawn on one or more surfaces'))
        try:
            times = self.api.context.times()
        except ResultsApiError:
            times = ()
        if not times:
            out.append(_err('time', 'no_time', 'no results to display yet'))
        return out

    def _add_live(self, tx, g) -> None:
        db = _graphics_db()
        uid = g.uuid

        def undo():
            db._reports.pop(uid, None)
        tx.compensate(undo)
        db._reports[uid] = g
        g.instanceUpdated.asyncConnect(db._reportUpdated)

        running = _loop_running()          # decided by the CALLER's loop, not the private one

        async def announce():
            if running and g.getScaffolds() and g.polyMesh is None:
                try:
                    await g.updatePolyMesh()
                except Exception:
                    logger.exception('graphics: %s could not read its data', uid)
            await db.reportAdded.emit(uid)
        tx.after_commit(lambda: _announce(announce))

    # ------------------------------------------------------------------ GFX-01
    def kinds(self, carrier_ctx: bool = True) -> tuple:
        from foamflow.base.graphic.graphic_kind import CUSTOM_KINDS, GRAPHIC_TABS, KIND_LABELS
        avail = self._availability() if carrier_ctx else {}
        out = []
        for kind, tabs in GRAPHIC_TABS.items():
            groups = KIND_SPEC_GROUPS[kind]
            options = {k: v for k, v in OPTION_SCHEMA.items() if k.split('.')[0] in groups}
            customs = ()
            if kind == 'custom':
                customs = tuple(
                    {'kind': ck, 'label': label, 'options': CUSTOM_OPTION_KEYS[ck],
                     'available': avail.get(f'custom:{ck}', (None, ''))[0],
                     'cause': avail.get(f'custom:{ck}', (None, ''))[1]}
                    for ck, label in CUSTOM_KINDS.items())
            if kind == 'dpm':
                from foamflow.base.graphic.particle_options import PARTICLE_OPTIONS
                options = dict(options, **{f'particles.{o.name}': {'type': o.type, 'default': o.default,
                                                                    **({'values': o.choices} if o.choices else {})}
                                           for o in PARTICLE_OPTIONS})
            ok, cause = avail.get(kind, (None, ''))
            out.append(KindInfo(kind=kind, label=KIND_LABELS[kind], tabs=tuple(tabs), custom_kinds=customs,
                                spec_groups=groups, options=options, available=ok, cause=cause))
        return tuple(out)

    def _availability(self) -> dict:
        """kind -> (available, cause) for the open case; never omits a kind."""
        from foamflow.base.constants import FieldType
        ctx = self._require_case()
        root = Path(ctx.case_root)
        out = {}
        try:
            times = self.api.context.times()
        except ResultsApiError as exc:
            times, why = (), exc.message
        else:
            why = 'no time directory is written yet'
        has_times = bool(times)
        surfaces = bool(_user_surfaces())
        base = (has_times and surfaces, '' if has_times and surfaces else
                (why if not has_times else 'no surface exists yet'))
        try:
            vectors = any(f.type == FieldType.VECTOR for f, _n, _s in _available_fields())
        except Exception as exc:
            vectors, vwhy = False, f'fields unreadable: {exc}'
        else:
            vwhy = 'the case has no vector field'
        out['contour'] = base
        out['vectors'] = base if not base[0] or vectors else (False, vwhy)
        out['pathlines'] = out['vectors']
        try:
            clouds = self.api.context.clouds()
        except ResultsApiError as exc:
            clouds, cwhy = (), exc.message
        else:
            cwhy = 'no Lagrangian cloud is written (lagrangian/ or Lagrangian/)'
        out['dpm'] = (True, '') if clouds else (False, cwhy)
        meshes = [root / 'constant' / 'polyMesh'] + list(root.glob('constant/*/polyMesh')) + \
            list(root.glob('processor*/constant/polyMesh'))
        has_mesh = any(p.is_dir() for p in meshes)
        out['mesh'] = (True, '') if has_mesh else (False, 'no polyMesh in constant/')
        out['custom'] = base
        out['custom:vortex'] = base
        try:
            walls = self._wall_patches()
        except ResultsApiError as exc:
            walls, wwhy = set(), exc.message
        else:
            wwhy = 'the case has no wall patch'
        out['custom:oil'] = (bool(walls) and has_times, '' if walls and has_times else
                             (wwhy if not walls else why))
        if out['custom:oil'][0] and _oil_flow_refusal():   # Q17 (owner decision 2026-12-02)
            out['custom:oil'] = (False, _oil_flow_refusal())
        try:
            zones = self.api.context.cell_zones(self._region_for_zones())
        except ResultsApiError as exc:
            zones, zwhy = (), exc.message
        else:
            zwhy = 'the case has no cell zone'
        out['custom:zone'] = (True, '') if zones else (False, zwhy)
        from foamflow.base.render.sources import SetsVtkSource
        sets = SetsVtkSource.discover(root / 'postProcessing')
        out['custom:loadfo'] = (True, '') if sets else (
            False, 'no postProcessing/sets VTK output (streamLine function object) in this case')
        out['custom:mqf'] = (has_mesh and has_times, '' if has_mesh and has_times else
                             ('mesh-quality fields (checkMesh -allGeometry) need a mesh and a time directory'))
        return out

    # ------------------------------------------------------------------ GFX-02 / 03
    def list(self) -> tuple:
        self._require_case()
        return tuple(_record(e, etag) for e, etag in _stored_all())

    def get(self, id) -> GraphicRecord:
        self._require_case()
        return _record(*_stored(_uuid(id)))

    # ------------------------------------------------------------------ GFX-04
    def validate(self, kind: str, spec: dict) -> ValidationReport:
        self._require_case()
        errors: list = []
        try:
            g = self._new_graphic(kind, spec, (spec or {}).get('name') if isinstance(spec, dict) else None,
                                  (), errors)
        except ResultsApiError as exc:
            return ValidationReport(ok=False, errors=tuple(getattr(exc, 'errors', None)
                                                           or [_err('', exc.code, exc.message)]))
        from foamflow.base.graphic.validation import graphicProblems
        errors.extend(_problems_as_errors(graphicProblems(g)))
        warnings = tuple(self._preconditions(kind))
        return ValidationReport(ok=not errors, errors=tuple(errors), warnings=warnings,
                                extra={'kind': kind})

    # ------------------------------------------------------------------ GFX-05
    def create(self, kind: str, spec: dict, *, name=None, scaffold_ids=()) -> OpReceipt:
        ctx = self._guard_mutation('GFX-05')
        if name is None and isinstance(spec, dict) and 'name' in spec:
            name = spec['name']
        errors = self._preconditions(kind) if kind in KIND_SPEC_GROUPS else []
        g = self._new_graphic(kind, spec, name, self._mesh_surface(kind, scaffold_ids, errors), errors)
        self._validated(g, errors)
        with transaction() as tx:
            # GW.7 nsh: stored by GraphicsDB.storeNewReport, workspace.graphic.add's function
            self._store_new(tx, g)
            _element, after = _stored(g.uuid)
        return self._receipt('GFX-05', g.uuid, None, after, ctx)

    # ------------------------------------------------------------------ GFX-06 / 07
    def set(self, id, patch: dict, *, if_match: Optional[str] = None) -> OpReceipt:
        if isinstance(patch, dict) and 'kind' in patch:
            raise ValidationError(errors=[_err('kind', 'immutable', 'the kind is set at create')])
        keep_time = not (isinstance(patch, dict) and 'time' in patch)
        return self._mutate('GFX-06', id, if_match,
                            lambda g, errors: self._apply_spec(g, patch, errors, creating=False),
                            keep_live_time=keep_time)

    def rename(self, id, name: str, *, if_match: Optional[str] = None) -> OpReceipt:
        receipt = self._mutate('GFX-07', id, if_match,
                               lambda g, errors: self._apply_spec(g, {'name': name}, errors,
                                                                  creating=False))
        return receipt

    # ------------------------------------------------------------------ GFX-08
    def duplicate(self, id, *, name: Optional[str] = None) -> OpReceipt:
        """S-COPY of ``ResultsWorkspacePage._duplicateGraphic`` (rwp:2595):
        element clone, new uuid, ``_nextGraphicName(<kind prefix>)``."""
        from foamflow.base.graphic.graphic_kind import duplicatePrefix, nextGraphicName
        ctx = self._guard_mutation('GFX-08')
        uid = _uuid(id)
        element = _persisted_element(uid)
        source = _graphic_of(element)
        new_uid = uuid4()
        element.find('{*}uuid').text = str(new_uid)
        element.find('{*}name').text = (str(name).strip() if name is not None
                                        else nextGraphicName(duplicatePrefix(source), _graphic_names()))
        clone = _graphic_of(element)
        errors: list = []
        if name is not None and not str(name).strip():
            errors.append(_err('name', 'required', 'a graphic name is required'))
        self._validated(clone, errors)
        with transaction() as tx:
            self._write(tx, clone)
            self._add_live(tx, clone)
            _after, etag = _stored(new_uid)
        return self._receipt('GFX-08', new_uid, None, etag, ctx)

    # ------------------------------------------------------------------ GFX-09
    def _references(self, uid: UUID) -> list:
        from foamflow.base.graphic.scene_model import ResultsWorkspaceStateManager as S
        refs = []
        for scene in S.scenes():
            if any(m.graphicUuid == uid for m in scene.members):
                refs.append(Reference('scene', str(scene.uuid), scene.name, f'members[{uid}]'))
        for state in S.displayStates():
            if uid in state.visibleGraphics:
                refs.append(Reference('display_state', str(state.uuid), state.name,
                                      f'visibleGraphics[{uid}]'))
        for key, recipe in self._recipes():
            if recipe.graphicUid == str(uid):
                refs.append(Reference('image_recipe', key, key, 'graphicUid'))
        return refs

    def _recipes(self) -> list:
        from foamflow.base.render.image_recipes_store import ProjectImageStore
        from foamflow.services.results.media_service import MediaService
        root = MediaService.mediaRoot(self.ctx.case_root)
        if root is None or not root.is_dir():
            return []
        store = ProjectImageStore(root)
        out = []
        for key in store.recipeKeys():
            recipe = store.recipe(root / key)
            if recipe is not None:
                out.append((key, recipe))
        return out

    def remove(self, id, *, policy: str = 'refuse', if_match: Optional[str] = None) -> OpReceipt:
        from foamflow.base.graphic.scene_model import ResultsWorkspaceStateManager as S
        ctx = self._guard_mutation('GFX-09')
        if policy not in DELETE_POLICIES:
            raise ValidationError(errors=[_err('policy', 'enum', f'one of {DELETE_POLICIES}')])
        uid = _uuid(id)
        _element, before = _stored(uid)
        check_etag(before, if_match)
        refs = self._references(uid)
        if refs and policy == 'refuse':
            raise ReferencedError(f'graphic {uid} is referenced', references=refs)
        recipe_refs = [r for r in refs if r.kind == 'image_recipe']
        if recipe_refs:
            raise UnsupportedError('an image recipe cannot be detached from its graphic '
                                   '(it would no longer reproduce its picture)',
                                   reason='detach_not_offered', references=[r.to_json() for r in recipe_refs])
        db = _graphics_db()
        live = db.getVisualReports().get(uid)
        with transaction() as tx:
            for scene in S.scenes():
                if any(m.graphicUuid == uid for m in scene.members):
                    scene.members = [m for m in scene.members if m.graphicUuid != uid]
                    S.updateScene(scene)
            for state in S.displayStates():
                if uid in state.visibleGraphics:
                    state.visibleGraphics = [g for g in state.visibleGraphics if g != uid]
                    S.updateDisplayState(state)
            _db().removeElement(_xpath(uid))
            if live is not None:
                tx.compensate(lambda: db._reports.__setitem__(uid, live))
                db._reports.pop(uid, None)
                tx.after_commit(lambda: _announce(lambda: db.removingReport.emit(uid)))
        return self._receipt('GFX-09', uid, before, None, ctx)

    # ------------------------------------------------------------------ GFX-10..12
    def _item_patch(self, item, patch: dict, errors: list, prefix: str) -> None:
        _unknown_keys(patch, ITEM_KEYS, prefix, errors)
        if not isinstance(patch, dict):
            return
        for key, (attr, kind) in ITEM_FIELDS.items():
            if key not in patch:
                continue
            value, path = patch[key], f'{prefix}.{key}' if prefix else key
            if kind == 'bool':
                value = _bool(value, path, errors)
            elif kind == 'unit':
                try:
                    value = finite(value, path)
                    if not 0.0 <= value <= 1.0:
                        errors.append(_err(path, 'out_of_range', 'opacity must be between 0 and 1'))
                        value = None
                except ValidationError as exc:
                    errors.extend(exc.errors)
                    value = None
            elif kind == 'count':
                value = _count(value, path, errors, 1)
            elif kind == 'colour':
                value = _colour(value, path, errors)
            elif kind == 'item_type' and value not in ITEM_TYPES                     and value != getattr(item, attr, None):   # FA-RR4-4: an old item keeps its type
                errors.append(_err(path, 'enum', f'{value!r} is not one of {ITEM_TYPES}'))
                value = None
            if value is not None:
                setattr(item, attr, value)
        if 'properties' in patch:
            self._apply_render_options(item.properties, patch['properties'],
                                       f'{prefix}.properties' if prefix else 'properties', errors)

    def add_display_item(self, graphic_id, scaffold_id, item_spec: Optional[dict] = None, *,
                         if_match: Optional[str] = None) -> OpReceipt:
        from foamflow.base.graphic.display_item import DisplayItem
        from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
        suid = _uuid(scaffold_id, 'scaffold_id')
        scaffold = ScaffoldsDB().findScaffold(suid)
        if scaffold is None:
            raise NotFoundError(f'no surface {suid}', kind='scaffold', id=str(suid))
        made = {}

        def change(g, errors):
            if suid in g.displayItems:
                raise ConflictError(f'the graphic already draws surface {suid}', code='duplicate_item',
                                    scaffold_id=str(suid))
            item = DisplayItem(scaffoldUuid=suid)
            self._item_patch(item, item_spec or {}, errors, 'item')
            g.displayItems[suid] = item
            made['item'] = item

        uid = _uuid(graphic_id)
        receipt = self._mutate_membership('GFX-10', uid, if_match, change)
        live = _live(uid)
        if live is not None and suid not in live.displayItems:
            item = DisplayItem.fromElement(made['item'].toElement())

            async def announce():
                if live.polyMesh is not None:
                    item.dataSet = await scaffold.getDataSet(live.polyMesh)
                live.displayItems[suid] = item
                item.instanceUpdated.asyncConnect(live._displayItemUpdated)
                await live.displayItemAdded.emit(suid)
            _announce(announce)
        return receipt

    def _mutate_membership(self, op_id, uid, if_match, change) -> OpReceipt:
        """Like ``_mutate`` but the live membership change is announced by
        the caller (the views need the signal order of Graphic.add/removeDisplayItem)."""
        ctx = self._guard_mutation(op_id)
        element, before = _stored(uid)
        check_etag(before, if_match)
        g = _graphic_of(element)
        errors: list = []
        change(g, errors)
        self._validated(g, errors, exclude_name_of=uid)
        with transaction() as tx:
            self._write(tx, g)
            _after, after = _stored(uid)
        return self._receipt(op_id, uid, before, after, ctx)

    def set_display_item(self, graphic_id, scaffold_id, patch: dict, *,
                         if_match: Optional[str] = None) -> OpReceipt:
        suid = _uuid(scaffold_id, 'scaffold_id')

        def change(g, errors):
            item = g.displayItems.get(suid)
            if item is None:
                raise NotFoundError(f'the graphic draws no surface {suid}', kind='display_item',
                                    id=str(suid))
            self._item_patch(item, patch, errors, '')

        return self._mutate('GFX-11', graphic_id, if_match, change)

    def remove_display_item(self, graphic_id, scaffold_id, *, if_match: Optional[str] = None) -> OpReceipt:
        suid = _uuid(scaffold_id, 'scaffold_id')

        def change(g, errors):
            if suid not in g.displayItems:
                raise NotFoundError(f'the graphic draws no surface {suid}', kind='display_item',
                                    id=str(suid))
            del g.displayItems[suid]

        uid = _uuid(graphic_id)
        receipt = self._mutate_membership('GFX-12', uid, if_match, change)
        live = _live(uid)
        if live is not None and suid in live.displayItems:
            async def announce():
                await live.displayItemRemoving.emit(suid)
                live.displayItems.pop(suid, None)
                await live.displayItemRemoved.emit(suid)
            _announce(announce)
        return receipt

    # ------------------------------------------------------------------ GFX-13 (D-2)
    def set_time(self, graphic_id, time) -> Resolution:
        """Live-only (D-2): the shown graphic switches to ``time`` (strictly
        resolved -- a time not written refuses); ``Graphic.time`` in CoreDB is
        unchanged."""
        self._guard_mutation('GFX-13')
        uid = _uuid(graphic_id)
        _persisted_element(uid)                          # NotFoundError for an unknown id
        resolution = self._resolve(time)
        live = _live(uid)
        if live is None:
            raise UnsupportedError('the graphic is not loaded in this session; a live time switch '
                                   'needs the loaded graphic (D-2: the persisted time is unchanged)',
                                   reason='not_loaded', id=str(uid))
        live.time = resolution.dir_name
        if live.polyMesh is not None or live.getScaffolds():
            async def refresh():
                await live.updatePolyMesh()
            _announce(refresh)
        return resolution

    # ------------------------------------------------------------------ GFX-14
    def set_particle_options(self, graphic_id, opts: dict, *, if_match: Optional[str] = None) -> OpReceipt:
        from foamflow.base.graphic.graphic_kind import kindOf

        def change(g, errors):
            if kindOf(g) != 'dpm':
                raise UnsupportedError('particle options belong to a particle-tracks (dpm) graphic',
                                       reason='kind', kind=kindOf(g))
            self._apply_particles(g, opts, errors)

        return self._mutate('GFX-14', graphic_id, if_match, change)

    # ------------------------------------------------------------------ GFX-15
    def value_range(self, graphic_id, *, mode: str = 'current') -> Job:
        if mode not in VALUE_RANGE_MODES:
            raise ValidationError(errors=[_err('mode', 'enum', f'one of {VALUE_RANGE_MODES}')])
        ctx = self._guard_job('GFX-15', post_process=False)
        uid = _uuid(graphic_id)
        g = _graphic_of(_persisted_element(uid))
        resolution = self._resolve(g.time)
        g.time = resolution.dir_name
        ref = _field_ref(g.field, g.fieldComponent)
        times = tuple(t.value for t in self.api.context.times()) if mode == 'all_times' \
            else (str(resolution.value),)

        async def run(job):
            note = ''
            if mode == 'current':
                await g.updatePolyMesh()
                if not g.displayItems:
                    note = 'the graphic draws no surface; the GUI shows (0, 1)'
                lo, hi = g.getValueRange(g.useNodeValues, g.relevantScaffoldsOnly)
            else:
                from foamflow.base.render.all_times_range import allTimesRange
                found = await allTimesRange(g)
                if found is None:
                    raise FieldUnavailableError(f'{ref.name} is written at no time', field=ref.name)
                lo, hi = found
            shown = _shown(ref.name, self._dimensions(ref.name, resolution.path))
            if shown.converted:
                note = (note + '; ' if note else '') + shown.tooltip
            return ValueRange(graphic_id=str(uid), mode=mode, min=shown.value(float(lo)),
                              max=shown.value(float(hi)), field=ref, dimensions=shown.dims,
                              unit=shown.unit, times=times, note=note)

        return start_job('GFX-15', ctx, run, times=times, key=('graphics.value_range', str(uid), mode))

    def _dimensions(self, name: str, time_dir: Path):
        regions = [r.name for r in self.api.context.regions()]
        for sub in ([''] if len(regions) <= 1 else regions):
            path = _units.field_file(Path(time_dir) / sub if sub else Path(time_dir), name)
            if path is not None:
                return _units.read_field_header(path)['dimensions']
        return None

    # ------------------------------------------------------------------ GFX-16
    def particle_frames(self, cloud: str, times, *, filters: Optional[dict] = None,
                        history: Optional[int] = None) -> Job:
        """Frames of ``cloud`` at exactly ``times`` (each must be WRITTEN for
        the cloud: no nearest-time snap) and its tracks.  Identity: legacy
        clouds with ``origId`` join by ``(origProcId, origId)``; a v13 cloud
        (D-6) gets connectivity from the particleTracks FO output only."""
        ctx = self._guard_job('GFX-16', post_process=False)
        clouds = {c.name: c for c in self.api.context.clouds()}
        if cloud not in clouds:
            raise FieldUnavailableError(f'{cloud!r} is not a cloud of this case', cloud=cloud,
                                        available=sorted(clouds))
        if isinstance(times, (str, int, float)):
            times = [times]
        if not times:
            raise ValidationError(errors=[_err('times', 'required', 'name at least one time')])
        written = set(clouds[cloud].times)
        resolutions = []
        for i, t in enumerate(times):
            res = self._resolve(t)
            if res.dir_name not in written:
                raise TimeUnavailableError(f'cloud {cloud!r} is not written at t={res.dir_name}',
                                           time=str(t), cloud=cloud, available=sorted(written))
            resolutions.append(res)
        resolutions.sort(key=lambda r: r.value)
        flt = self._particle_filters(filters)
        if history is not None:
            errs: list = []
            if _count(history, 'history', errs, 1) is None:
                raise ValidationError(errors=errs)
        root = Path(ctx.case_root)

        async def run(job):
            return await asyncio.get_running_loop().run_in_executor(
                None, _read_frames, root, cloud, resolutions, flt, history)

        return start_job('GFX-16', ctx, run, times=[r.value for r in resolutions],
                         key=('graphics.particle_frames', cloud))

    @staticmethod
    def _particle_filters(filters) -> dict:
        allowed = ('field', 'min', 'max', 'every_nth', 'max_count')
        if filters is None:
            return {}
        errors: list = []
        _unknown_keys(filters, allowed, 'filters', errors)
        if not isinstance(filters, dict):
            raise ValidationError(errors=errors)
        out = {'field': filters.get('field'), 'min': None, 'max': None,
               'every_nth': 1, 'max_count': None}
        for key in ('min', 'max'):
            if filters.get(key) is not None:
                try:
                    out[key] = finite(filters[key], f'filters.{key}')
                except ValidationError as exc:
                    errors.extend(exc.errors)
        if out['min'] is not None and out['max'] is not None and out['min'] > out['max']:
            errors.append(_err('filters.max', 'range_order', 'min is greater than max'))
        if (out['min'] is not None or out['max'] is not None) and not out['field']:
            errors.append(_err('filters.field', 'required', 'a range filter needs a field'))
        if 'every_nth' in filters:
            out['every_nth'] = _count(filters['every_nth'], 'filters.every_nth', errors, 1)
        if filters.get('max_count') is not None:
            out['max_count'] = _count(filters['max_count'], 'filters.max_count', errors, 1)
        if errors:
            raise ValidationError(errors=errors)
        return out

    # ------------------------------------------------------------------ GFX-17
    def _controls(self, rctx, uid: UUID) -> list:
        if rctx is None:
            raise RenderContextRequired('inspect_effect needs a RenderContext (the shown graphic view)')
        view = getattr(rctx, 'view', None)
        shown = getattr(getattr(view, '_graphic', None), 'uuid', None)
        if view is None or shown != uid:
            raise RenderContextRequired(f'graphic {uid} is not shown in this render context',
                                        shown=str(shown) if shown else None)
        return list(getattr(view, '_controls', {}).values())

    def inspect_effect(self, rctx, graphic_id) -> EffectState:
        self._require_case()
        uid = _uuid(graphic_id)
        controls = self._controls(rctx, uid)
        items = []
        for control in controls:
            item = control.displayItem() if callable(getattr(control, 'displayItem', None)) \
                else getattr(control, '_displayItem', None)
            sid = str(getattr(item, 'scaffoldUuid', ''))
            for role, actor in _actor_roles(control):
                items.append(_effect_of(sid, role, actor, control, item))
        graphic = getattr(rctx.view, '_graphic', None)
        return EffectState(graphic_id=str(uid), time=str(getattr(graphic, 'time', '')),
                           items=tuple(items), scalar_bar=_scalar_bar(rctx),
                           warnings=_empty_plane_warnings(graphic))

    # ------------------------------------------------------------------ GFX-18
    def render(self, rctx, graphic_id, *, time=None) -> RenderInfo:
        if rctx is None or getattr(rctx, 'render_window', None) is None:
            raise RenderContextRequired('render needs a RenderContext with a render window')
        uid = _uuid(graphic_id)
        note = ''
        if time is not None:
            self.set_time(uid, time)
            note = 'the time switch reads its data on the event loop' if _loop_running() else ''
        live = _live(uid)
        if live is None:
            raise UnsupportedError('the graphic is not loaded in this session', reason='not_loaded',
                                   id=str(uid))
        bind = rctx.bind
        if bind is None:
            from foamflow.services.results.viewport_service import ResultsViewportService
            bind = ResultsViewportService().bindGraphic
        bound = bool(bind(live))
        if rctx.refresh is not None:
            rctx.refresh()
        window = rctx.render_window
        window.Render()
        width, height = (int(v) for v in window.GetSize())
        visible = 0
        renderers = window.GetRenderers()
        renderers.InitTraversal()
        renderer = renderers.GetNextItem()
        while renderer is not None:
            visible += int(renderer.VisibleActorCount())
            renderer = renderers.GetNextItem()
        warnings = _empty_plane_warnings(live, _shown_bounds(window))
        if warnings:
            note = '; '.join(n for n in (note, *(w['message'] for w in warnings)) if n)
        return RenderInfo(graphic_id=str(uid), time=str(live.time), bound=bound, width=width,
                          height=height, visible_actors=visible, note=note, warnings=warnings)

    # ------------------------------------------------------------------ GFX-19
    def probe(self, point, field, *, time='latest', region: str = '', rctx=None) -> Job:
        from .types import vec3
        ctx = self._guard_job('GFX-19', post_process=False)
        xyz = vec3(point, 'point')
        ref = _as_field_ref(field, 'field')
        f = _model_field(ref, 'field')
        region_dir = self.api.context._check_region(region)
        resolution = self._resolve(time, region_dir)
        from foamflow.openfoam.solver_field import getSolverFieldName
        array_name = str(getSolverFieldName(f))
        rendered = None
        if rctx is not None:
            graphic = getattr(getattr(rctx, 'view', None), '_graphic', None)
            mesh = getattr(graphic, 'internalMesh', None)
            if mesh is None:
                raise RenderContextRequired('the render context shows no graphic data to probe')
            shown = self._resolve(graphic.time)
            if shown.value != resolution.value:
                raise ValidationError(errors=[_err('time', 'time_mismatch',
                                                   f'the shown graphic is at t={shown.dir_name}, '
                                                   f'not t={resolution.dir_name}')])
            rendered = _shown_region_checked(mesh, graphic, region_dir)   # FF-0758
            # R11.14 A2.4 P5: the graphic's held volume when it has one, else its grid (report phase)
            from foamflow.volume_ops import isHeld, refOf
            shown_ref = refOf(graphic)
            if shown_ref is not None and isHeld(shown_ref):
                rendered = shown_ref
        root = Path(ctx.case_root)

        async def run(job):
            # FF-1115z (R11.14 A2.4 P5): the probe runs where the volume is held (volume_ops
            # 'probe.points'); the API no longer reads and merges the case in the window.
            cell, value = await _probe_volume(root, resolution, region_dir, rendered, xyz, array_name)
            if cell < 0:
                raise ValidationError(errors=[_err('point', 'outside_mesh',
                                                   f'{xyz} is in no cell of the mesh')])
            if value is None:
                raise FieldUnavailableError(f'{array_name} is not in the dataset at t={resolution.dir_name}',
                                            field=array_name)
            comp = None
            if len(value) == 3:
                key = ref.component or 'magnitude'
                comp = math.sqrt(sum(v * v for v in value)) if key == 'magnitude' \
                    else value['xyz'.index(key)]
            elif len(value) == 1:
                comp = value[0]
            dims = self._dimensions(array_name, resolution.path.parent if region_dir else resolution.path)
            shown = _shown(array_name, dims)
            return ProbeResult(point=xyz, field=ref, time=resolution, region=region_dir, cell_id=cell,
                               association='cell', value=tuple(shown.value(float(v)) for v in value),
                               component_value=None if comp is None else shown.value(comp),
                               dimensions=shown.dims, unit=shown.unit,
                               source='rendered' if rendered is not None else 'reader')

        return start_job('GFX-19', ctx, run, times=[resolution.value])


SUBAPI = GraphicsAPI


# --------------------------------------------------------------------- module workers
def _loop_running() -> bool:
    try:
        asyncio.get_running_loop()
        return True
    except RuntimeError:
        return False


def _read_frames(root: Path, cloud: str, resolutions, flt: dict, history) -> ParticleFrames:
    """Worker of GFX-16 (runs in an executor: file reads only)."""
    from foamflow.base.render.lagrangian_core import Frame, filterIndices, stitchTracks
    from foamflow.base.render.sources import readCloud
    frames, cores, notes = [], [], []
    family, has_ids = '', True
    for res in resolutions:
        data = readCloud(root / res.dir_name, cloud)
        family = family or data.family
        for n in data.notes:
            if n not in notes:
                notes.append(n)
        n = len(data.positions)
        ids = data.labelFields.get('origId')
        procs = data.labelFields.get('origProcId')
        if ids is None or len(ids) != n:
            has_ids = False
        values = data.scalarFields.get(flt.get('field')) if flt.get('field') else None
        if flt.get('field') and values is None:
            raise FieldUnavailableError(f'cloud {cloud!r} has no scalar field {flt["field"]!r} at '
                                        f't={res.dir_name}', field=flt['field'], cloud=cloud)
        keep = filterIndices(n, values, flt.get('min'), flt.get('max'),
                             flt.get('every_nth') or 1, flt.get('max_count'))
        positions = tuple(tuple(float(c) for c in data.positions[i]) for i in keep)
        id_pairs = None
        if ids is not None and len(ids) == n:
            pp = procs if procs is not None and len(procs) == n else [0] * n
            id_pairs = tuple((int(pp[i]), int(ids[i])) for i in keep)
        fields = {k: tuple(float(v[i]) for i in keep) for k, v in data.scalarFields.items()}
        fields.update({k: tuple(tuple(float(c) for c in v[i]) for i in keep)
                       for k, v in data.vectorFields.items()})
        frames.append(ParticleFrame(time=res.dir_name, count=len(keep), positions=positions,
                                    ids=id_pairs, fields=fields, indices=tuple(keep)))
        if id_pairs is not None:
            cores.append(Frame(time=float(res.value), positions=list(positions),
                               origIds=[p[1] for p in id_pairs], origProcIds=[p[0] for p in id_pairs]))
    tracks: tuple = ()
    if has_ids and cores:
        identity = 'ids'
        tracks = tuple(ParticleTrack(key=t.key, times=tuple(t.times), positions=tuple(t.positions))
                       for t in stitchTracks(cores, history))
    elif family == 'v13':
        identity, tracks = _fo_connectivity(root, cloud, float(resolutions[-1].value), history, notes)
    else:
        identity = 'none'
        notes.append('particle ids (origId) are missing: no track is joined by array index '
                     '(W4-DPM-03)')
    return ParticleFrames(cloud=cloud, family=family, identity=identity, frames=tuple(frames),
                          tracks=tracks, notes=tuple(notes))


def _fo_connectivity(root: Path, cloud: str, until: float, history, notes: list):
    """D-6: v13 track connectivity from the particleTracks FO output."""
    from foamflow.base.render.lagrangian import ParticleTracksSource
    path = ParticleTracksSource.findFoTracksFile(root, cloud)
    if path is None:
        notes.append('OpenFOAM v13 writes no particle ids and no particleTracks output exists for '
                     'this cloud: no tracks (D-6)')
        return 'none', ()
    from vtkmodules.vtkIOLegacy import vtkPolyDataReader
    from vtkmodules.vtkIOXML import vtkXMLPolyDataReader
    reader = vtkXMLPolyDataReader() if path.suffix == '.vtp' else vtkPolyDataReader()
    reader.SetFileName(str(path))
    reader.Update()
    poly = reader.GetOutput()
    lines = poly.GetLines()
    lines.InitTraversal()
    from vtkmodules.vtkCommonCore import vtkIdList
    ids = vtkIdList()
    tracks = []
    while lines.GetNextCell(ids):
        pts = tuple(tuple(poly.GetPoint(ids.GetId(i))) for i in range(ids.GetNumberOfIds()))
        if history:
            pts = pts[-int(history):]
        tracks.append(ParticleTrack(key=None, times=(), positions=pts))
    notes.append(f'tracks from {path.name}: connectivity only, identity not proved (D-6)')
    return 'connectivity', tuple(tracks)


async def _probe_volume(root: Path, resolution, region_dir: str, rendered, xyz, array_name: str):
    """``(cell id, value tuple | None)`` of ``array_name`` at ``xyz`` (GFX-19).

    ``rendered``: the shown graphic's volume (its ``VolumeRef``, or the grid in the
    report phase), probed as it is; else the case read at ``resolution``
    (``volume_ops.volumeAt``), ``region_dir``'s block when named, else the whole read."""
    from foamflow.volume_ops import request
    from foamflow.volume_ops._case_volume import volumeAt, volumeOf
    params = {'points': [list(xyz)], 'field': array_name}
    if rendered is not None:
        async with volumeOf(rendered) as ref:
            res = await request('probe.points', dict(params, mode='held'), ref)
    else:
        ref = await volumeAt(root, float(resolution.value), region_dir or None)
        res = await request('probe.points', dict(params, mode='named', region=region_dir), ref)
    return res.value['cells'][0], res.value['values'][0]


def _probe_cell(mesh, xyz, array_name: str):
    """``(cell id, value)`` on a grid held here (``volume_ops.number_ops.cellProbe``)."""
    from foamflow.volume_ops.number_ops import cellProbe
    return cellProbe(mesh, xyz, array_name)


# FF-0758: custom-zone names are the ZonesPanel keys of every region
# (zones_panel.caseZoneKeys: 'region:zone' in a multi-region case, the bare
# name otherwise); a bare name unique across the regions is accepted too.
def _zone_keys(context) -> dict:
    regions = [r.name for r in context.regions()]
    if len(regions) <= 1:
        return {z.name: z.name for z in context.cell_zones('')}
    keys, bare = {}, {}
    for region in regions:
        for z in context.cell_zones(region):
            key = f'{region}:{z.name}'
            keys[key] = key
            bare.setdefault(z.name, []).append(key)
    for name, found in bare.items():
        if len(found) == 1 and name not in keys:
            keys[name] = found[0]
    return keys


def _zone_regions_first(context) -> list:
    """Region names, those holding a cell zone first (custom:zone availability)."""
    regions = [r.name for r in context.regions()]
    if len(regions) <= 1:
        return regions
    return sorted(regions, key=lambda r: not context.cell_zones(r))


def _shown_region_checked(mesh, graphic, region_dir: str):
    """FF-0758: a probe through the render context reads the shown view, so the
    asked region must be the one the graphic shows ('' = every region)."""
    shown = str(getattr(graphic, 'region', '') or '')
    if shown and region_dir and shown != region_dir:
        raise ValidationError(errors=[_err('region', 'region_mismatch',
                                           f'the shown graphic is on region {shown!r}, '
                                           f'not {region_dir!r}')])
    return mesh


_ROLE_ATTRS = (('vectors', '_vectorActor'), ('streamlines', '_streamActor'),
               ('stream_arrows', '_streamArrowActor'), ('contour_lines', '_contourLinesActor'),
               ('pulse', '_pulseActor'), ('seed_preview', '_seedPreviewActor'))


def _actor_roles(control) -> list:
    out = []
    scaffold = getattr(control, '_scaffoldActor', None)
    if scaffold is not None:
        out.append(('scaffold', scaffold))
    for role, attr in _ROLE_ATTRS:
        actor = getattr(control, attr, None)
        if actor is not None:
            out.append((role, actor))
    if not out and callable(getattr(control, 'actors', None)):
        out = [(f'actor{i}', a) for i, a in enumerate(control.actors())]
    return out


def _effect_of(sid, role, actor, control, item) -> ItemEffect:
    mapper = actor.GetMapper()
    data = mapper.GetInput() if mapper is not None else None
    mode = mapper.GetScalarMode() if mapper is not None else 0
    association = {1: 'point', 3: 'point', 2: 'cell', 4: 'cell'}.get(mode, '')
    array = mapper.GetArrayName() if mapper is not None and mode in (3, 4) else ''
    if not array and data is not None:
        scalars = (data.GetCellData() if association == 'cell' else data.GetPointData()).GetScalars()
        array = scalars.GetName() if scalars is not None else ''
    lut = mapper.GetLookupTable() if mapper is not None else None
    lut_info = {}
    if lut is not None:
        lut_info = {'n_colors': int(lut.GetNumberOfTableValues()) if hasattr(lut, 'GetNumberOfTableValues')
                    else int(lut.GetSize()),
                    'range': tuple(float(v) for v in lut.GetRange()),
                    'vector_mode': int(lut.GetVectorMode()),
                    'vector_component': int(lut.GetVectorComponent()),
                    'scale': 'log' if getattr(lut, 'GetScale', lambda: 0)() == 1 else 'linear'}
    glyph = {}
    if role == 'vectors':
        g = getattr(control, '_vectorGlyph', None)
        mask = getattr(control, '_vectorMask', None)
        if g is not None:
            glyph = {'scale_factor': float(g.GetScaleFactor()), 'scale_mode': int(g.GetScaleMode()),
                     'output_points': int(g.GetOutput().GetNumberOfPoints()) if g.GetOutput() else 0,
                     'source': type(getattr(control, '_vectorSource', None)).__name__,
                     'source_points': int(_source_points(getattr(control, '_vectorSource', None))),
                     'fixed_length': int(g.GetScaleMode()) == 3,      # VTK_DATA_SCALING_OFF
                     'orient': bool(g.GetOrient())}
            # the number of arrows: one per point the mask passes to the glyph filter
            glyph['count'] = (glyph['output_points'] // glyph['source_points']
                              if glyph['source_points'] else 0)
        if mask is not None:
            glyph['max_points'] = int(mask.GetMaximumNumberOfPoints())
            glyph['on_ratio'] = int(mask.GetOnRatio())
    tracer = {}
    if role == 'streamlines':
        t = getattr(control, '_streamTracer', None)
        if t is not None:
            tracer = {'max_propagation': float(t.GetMaximumPropagation()),
                      'initial_step': float(t.GetInitialIntegrationStep()),
                      'max_steps': int(t.GetMaximumNumberOfSteps()),
                      'direction': int(t.GetIntegrationDirection()),
                      'integrator': type(t.GetIntegrator()).__name__ if t.GetIntegrator() else '',
                      'lines': int(t.GetOutput().GetNumberOfLines()) if t.GetOutput() else 0}
    props = dict(getattr(item, 'properties', {}) or {})
    clip = {k: v for k, v in props.items() if k.startswith(('clip.', 'thresh.', 'threshold.'))}
    return ItemEffect(
        scaffold_id=sid, role=role, visible=bool(actor.GetVisibility()),
        opacity=float(actor.GetProperty().GetOpacity()), array=array or '', association=association,
        scalar_visibility=bool(mapper.GetScalarVisibility()) if mapper is not None else False,
        lut=lut_info, scalar_range=tuple(float(v) for v in mapper.GetScalarRange()) if mapper is not None else (),
        points=int(data.GetNumberOfPoints()) if data is not None else 0,
        cells=int(data.GetNumberOfCells()) if data is not None else 0,
        glyph=glyph, stream_tracer=tracer, clip=clip)


def _empty_plane_warnings(graphic, shown_bounds=None) -> tuple:
    """FF-1119g: the graphic's plane surfaces that cut no cell, with the mesh
    bounds (render and inspect_effect answered ok with an empty cut)."""
    if graphic is None:
        return ()
    from foamflow.base.scaffold import plane_cut
    try:
        return tuple(plane_cut.emptyPlaneCuts(graphic, fallbackBounds=shown_bounds))
    except Exception:       # noqa: BLE001 - a failed check never fails the render
        logger.debug('empty plane check failed', exc_info=True)
        return ()


def _shown_bounds(window):
    """Bounds of the 3D props the window's first renderer shows (the mesh), or
    None: a render that switches time answers before the graphic holds its mesh."""
    try:
        renderers = window.GetRenderers()
        renderers.InitTraversal()
        renderer = renderers.GetNextItem()
        return tuple(renderer.ComputeVisiblePropBounds()) if renderer is not None else None
    except Exception:       # noqa: BLE001 - no bounds: the check is skipped
        return None


def _source_points(source) -> int:
    if source is None:
        return 0
    source.Update()
    return source.GetOutput().GetNumberOfPoints()


def _scalar_bar(rctx) -> dict:
    bar = getattr(getattr(rctx, 'scene_manager', None), '_scalarBar', None)
    if bar is None:
        colormap = getattr(getattr(rctx, 'view', None), '_colormap', None)
        bar = colormap.GetScalarBarActor() if colormap is not None and hasattr(colormap, 'GetScalarBarActor') else None
    if bar is None:
        return {}
    lut = bar.GetLookupTable()
    return {'title': bar.GetTitle() or '', 'visible': bool(bar.GetVisibility()),
            'labels': int(bar.GetNumberOfLabels()),
            'range': tuple(float(v) for v in lut.GetRange()) if lut is not None else ()}


# ------------------------------------------------------------------ Phase E B1
# A spec that sets the field, the vector field or the time is checked against
# the files expressions.materialize (EXP-19) wrote: an expression output that
# is not written at the graphic's time is refused (code not_materialized), the
# same rule the Classic graphic dialog applies (graphic_fields.expressionFieldProblem).
_apply_spec_unchecked = GraphicsAPI._apply_spec


def _apply_spec_b1(self, g, spec: dict, errors: list, *, creating: bool) -> None:
    _apply_spec_unchecked(self, g, spec, errors, creating=creating)
    if isinstance(spec, dict) and ({'field', 'time', 'vectors'} & set(spec)):
        errors.extend(_expression_problems(self, g))


GraphicsAPI._apply_spec = _apply_spec_b1


__all__ = ['GraphicsAPI', 'RenderContext', 'GraphicRecord', 'DisplayItemRecord', 'KindInfo',
           'ValueRange', 'ParticleFrame', 'ParticleTrack', 'ParticleFrames', 'ItemEffect',
           'EffectState', 'RenderInfo', 'ProbeResult', 'SUBAPI']


# --------------------------------------------------------------------------- #
# W4-GFX Phase E (B2, SCF side): graphics as a scaffold reference slot.
#
# Registered through SCF's module-level hook
# ``services/results_api/scaffolds.register_reference_slot('graphic', fn,
# detach=...)``; registering the built-in kind supersedes ScaffoldsDB's own
# graphic query, so ScaffoldsDB.scaffoldReferences (Classic delete guard and the
# Results workspace's _deleteScaffold), SCF-09 references and SCF-10 remove all
# answer from this slot.  It covers everything the built-in query covered (the
# live GraphicsDB graphics, ``graphic.hasScaffold``) plus saved graphics not
# loaded live; detach runs GFX-12 in the caller's transaction.
# --------------------------------------------------------------------------- #
GRAPHIC_SCAFFOLD_SLOT = 'displayItems[<scaffold>]'


def _graphics_drawing(suid) -> list:
    """(uuid, name) of every graphic drawing scaffold ``suid``: first exactly
    the graphic rows of ScaffoldsDB's built-in query (the live GraphicsDB
    graphics), so the slot covers it by construction, then saved-only ones."""
    from foamflow.base.scaffold import scaffolds_db as _sdb
    seen, out = set(), []
    for r in _sdb._scaffoldReferencesLegacy(_sdb.ScaffoldsDB(), suid):
        if r.kind == 'graphic' and r.uuid not in seen:
            seen.add(r.uuid)
            out.append((r.uuid, r.name))
    for element, _etag in _stored_all():
        graphic = _graphic_of(element)
        if graphic.uuid not in seen and suid in graphic.displayItems:
            seen.add(graphic.uuid)
            out.append((graphic.uuid, graphic.name))
    return out


def scaffold_slot_references(scaffold_id) -> list:
    """Reference('graphic', <id>, <name>, 'displayItems[<scaffold>]') for every
    graphic that draws scaffold ``scaffold_id``."""
    suid = _uuid(scaffold_id, 'scaffold_id')
    return [Reference('graphic', str(uid), name, GRAPHIC_SCAFFOLD_SLOT) for uid, name in _graphics_drawing(suid)]


def detach_scaffold_slot(scaffold_id, ref=None) -> list:
    """Remove scaffold ``scaffold_id`` from the display items of every graphic
    drawing it (or only of ``ref``'s graphic) through GFX-12; the references
    removed.  A repeat call is a no-op."""
    import foamflow.services.results_api as _R
    refs = scaffold_slot_references(scaffold_id)
    if ref is not None:
        rid = str(getattr(ref, 'uuid', None) or getattr(ref, 'id', ''))
        refs = [r for r in refs if r.id == rid]
    for r in refs:
        _R.results().graphics.remove_display_item(r.id, str(scaffold_id))
    return refs


def register_reference_slots() -> list:
    """Register the graphics slot with SCF's hook; the hosts registered with
    ([] when the scaffolds module offers no module-level hook)."""
    import importlib
    try:
        host = importlib.import_module('foamflow.services.results_api.scaffolds')
    except Exception:
        logging.getLogger(__name__).warning('graphics scaffold slot: scaffolds API not importable',
                                            exc_info=True)
        return []
    register = getattr(host, 'register_reference_slot', None)
    if not callable(register):
        return []
    register('graphic', scaffold_slot_references, detach=detach_scaffold_slot)
    # per reference, as the built-in path did (one GFX-12 per referring graphic):
    # the hook's detach(scaffold_id) would remove every graphic on each call
    from foamflow.base.scaffold import scaffold_references as _sr
    _sr.set_detach('graphic', _detach_one)
    return ['scaffolds']


def _detach_one(scaffold_uuid, reference) -> None:
    detach_scaffold_slot(scaffold_uuid, reference)


try:
    register_reference_slots()
except Exception:  # never break the graphics API on a host's refusal
    logging.getLogger(__name__).warning('graphics scaffold slot not registered', exc_info=True)


# ---------------------------------------------------------------------------
# FF-0281 (step 4 S4, 2026-11-20): a RenderContext by value.  A JSON caller
# cannot hand a render window; it names the app's open Results viewport,
# ``{"viewport": "current"}``, and the context is built from that viewport's
# canvas (the render window of its view, its scene manager, the view's refresh,
# the canvas as the graphic view, ResultsViewportService.bindGraphic).  No
# viewport open: render_context_required (precondition_failed) saying to open
# the Results viewport.  An in-process RenderContext (or None) is taken as
# before.  Appended: the lines above are register-cited (FF-H712).
VIEWPORT_FORMS = ('current',)


def render_context_of(value, op: str = 'rctx'):
    """A RenderContext from a RenderContext (as is), None (as is) or the JSON
    form ``{"viewport": "current"}`` (the open Results viewport)."""
    if not isinstance(value, dict):
        return value
    extra = sorted(set(value) - {'viewport'})
    if extra or value.get('viewport') not in VIEWPORT_FORMS:
        raise ValidationError(errors=[_err('rctx', 'enum', 'rctx is {"viewport": "current"} (the open Results '
                                           'viewport)' + (f'; unknown keys {extra}' if extra else ''))])
    import sys
    vmod = sys.modules.get('foamflow.services.results.viewport_service')
    service = getattr(getattr(vmod, 'ResultsViewportService', None), '_instance', None) if vmod else None
    canvas = getattr(service, 'canvas', None) if service is not None else None
    if canvas is None:
        raise RenderContextRequired(f'{op}: no Results viewport is open. Open the Results tab (its viewport '
                                    'shows the graphics), then call again', reason='no_viewport')
    rendering = canvas.view()
    return RenderContext(render_window=rendering.renderer().GetRenderWindow(),
                         scene_manager=getattr(canvas, '_sceneManager', None),
                         refresh=getattr(rendering, 'refresh', None), view=canvas, bind=service.bindGraphic)


def _taking_render_context_json(method, op: str, *, keyword: bool):
    import functools

    if keyword:
        @functools.wraps(method)
        def wrapped(self, *args, rctx=None, **kwargs):
            return method(self, *args, rctx=render_context_of(rctx, op), **kwargs)
    else:
        @functools.wraps(method)
        def wrapped(self, rctx, *args, **kwargs):
            return method(self, render_context_of(rctx, op), *args, **kwargs)
    return wrapped


GraphicsAPI.inspect_effect = _taking_render_context_json(GraphicsAPI.inspect_effect, 'inspect_effect',
                                                          keyword=False)
GraphicsAPI.render = _taking_render_context_json(GraphicsAPI.render, 'render', keyword=False)
GraphicsAPI.probe = _taking_render_context_json(GraphicsAPI.probe, 'probe', keyword=True)


def _oil_flow_refusal(patch=None) -> str:
    """Q17: why oil flow cannot run on the open case (no fluid region, or ``patch`` in a solid region); ''
    when it can, or when no case store is open to judge."""
    from foamflow.commands.results_graphics.custom import oil_flow_refusal
    try:
        return oil_flow_refusal(patch)
    except Exception:                  # noqa: BLE001 - no case store open: nothing to judge here
        return ''


# ---- GW.7 nsh (EOF seam; no cited line moves): one code path for person and API.
# create('mesh') makes its surface with workspace.mesh_display.ensure's function and
# every create stores its graphic with workspace.graphic.add's function
# (GraphicsDB.storeNewReport), so the page and the API store the same graphic.
def _mesh_surface(self, kind: str, scaffold_ids, errors: list):
    """``create('mesh')`` with no ``scaffold_ids``: the Mesh Display surface, made
    or brought up to date by ``objects_vf4.mesh_display_surface`` (the function the
    page's Mesh Display runs through workspace.mesh_display.ensure), committed by
    its own CoreDB write and announced at once, as on the page.  Other kinds, given ids, or a refused
    precondition: ``scaffold_ids`` unchanged (no surface is made)."""
    if kind != 'mesh' or scaffold_ids or errors:
        return scaffold_ids
    from foamflow.commands.workspace.objects_vf4 import mesh_display_announce, mesh_display_surface
    scaffold, created, updated = mesh_display_surface()
    if scaffold is None:
        return scaffold_ids                       # _new_graphic reports no_mesh_scaffold
    if created or updated:
        _announce(lambda: mesh_display_announce(scaffold, created, updated))
    return (scaffold.uuid,)


def _store_new(self, tx, g) -> None:
    """Persist and keep the new graphic ``g`` with ``GraphicsDB.storeNewReport`` (the
    store function ``workspace.graphic.add`` runs through ``addVisualReport``),
    undone on a rollback; ``reportAdded`` after commit (``_add_live``'s announce)."""
    from foamflow.base.graphic.validation import GraphicValidationError
    db = _graphics_db()
    uid = g.uuid
    tx.compensate(lambda: db._reports.pop(uid, None))
    try:
        db.storeNewReport(g)
    except GraphicValidationError as exc:
        raise ValidationError(errors=_problems_as_errors(exc.problems)) from exc
    running = _loop_running()

    async def announce():
        if running and g.getScaffolds() and g.polyMesh is None:
            try:
                await g.updatePolyMesh()
            except Exception:
                logger.exception('graphics: %s could not read its data', uid)
        await db.reportAdded.emit(uid)
    tx.after_commit(lambda: _announce(announce))


GraphicsAPI._mesh_surface = _mesh_surface
GraphicsAPI._store_new = _store_new


# GW.7 nsh: the field's default colour map (colormap_defaults hook on storeNewReport) fills
# only the colours a create spec leaves unset; the ones the caller set explicitly win.
_apply_spec_before_colours = GraphicsAPI._apply_spec


def _explicit_colours(spec) -> tuple:
    """The colormap_defaults.COLOUR_FIELDS a create spec sets explicitly."""
    from foamflow.base.render import colormap_options as O
    out = []
    group = spec.get('colors') if isinstance(spec, dict) else None
    if isinstance(group, dict):
        out += [field for key, field in (('scheme', 'scheme'), ('custom', 'useCustomColorScheme'),
                                         ('min', 'customMinColor'), ('max', 'customMaxColor'))
                if key in group]
    options = spec.get('render_options') if isinstance(spec, dict) else None
    if isinstance(options, dict):
        if O.REVERSE in options:
            out.append('reverse')
        if O.IMPORTED in options or O.IMPORTED_NAME in options:
            out.append('imported')
    return tuple(out)


def _apply_spec_marking_colours(self, g, spec: dict, errors: list, *, creating: bool) -> None:
    _apply_spec_before_colours(self, g, spec, errors, creating=creating)
    if creating:
        from foamflow.base.render.colormap_defaults import EXPLICIT_COLOURS
        setattr(g, EXPLICIT_COLOURS, _explicit_colours(spec))


GraphicsAPI._apply_spec = _apply_spec_marking_colours


# GW.7 nsh: create('mesh') with no scaffold_ids does what the page's Mesh Display does
# when a Mesh Display graphic already exists: that graphic is returned (the page shows
# it), none is made (no mesh-display-2).  The receipt is not committed and says so.
_create_before_existing_mesh = GraphicsAPI.create
EXISTING_MESH_NOTE = 'mesh display graphic exists: returned, none created'


def _create_or_existing_mesh(self, kind: str, spec: dict, *, name=None, scaffold_ids=()) -> OpReceipt:
    if kind == 'mesh' and not scaffold_ids:
        from foamflow.base.graphic.graphic_kind import findMeshDisplayGraphic
        ctx = self._guard_mutation('GFX-05')
        existing = findMeshDisplayGraphic(_graphics_db().getVisualReports().values())
        if existing is not None:
            _element, etag = _stored(existing.uuid)
            return OpReceipt(op_id='GFX-05', object=ObjectRef('graphic', str(existing.uuid)),
                             etag_before=etag, etag_after=etag, generation=ctx.current_generation(),
                             committed=False, notes=(EXISTING_MESH_NOTE,))
    return _create_before_existing_mesh(self, kind, spec, name=name, scaffold_ids=scaffold_ids)


_create_or_existing_mesh.__doc__ = _create_before_existing_mesh.__doc__
GraphicsAPI.create = _create_or_existing_mesh
