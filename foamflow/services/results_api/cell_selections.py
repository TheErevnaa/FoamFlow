# -*- coding: utf-8 -*-
"""``results().cell_selections`` -- saved whole-cell selections as an API (build CS, design section 6).

Ops (frozen table ``_ops.OP_TABLE['results']['cell_selections']``):

=======  ==============================================  ====  ======================================
CSL-01   condition_sources(region='', time='latest')     G     what a condition can test, with units
CSL-02   list()                                          G     CellSelectionRecord snapshots
CSL-03   get(id)                                         G
CSL-04   validate(definition, *, id=None, name=None)     P     ValidationReport
CSL-05   create(definition, *, name=None)                T     one derivedScaffold record
CSL-06   set(id, patch, *, if_match=None)                T
CSL-07   rename(id, name, *, if_match=None)              T     slot ``on_rename`` hooks after commit
CSL-08   duplicate(id, *, name=None)                     T     new uuid + generated name
CSL-09   remove(id, *, policy='refuse', if_match=None)   T     through SCF-10 (refuse / detach)
CSL-10   references(id)                                  G     graphics, reports, registered slots
CSL-11   evaluate(id_or_definition, *, time, include_ids) A     Job[CellSelectionEvaluation]
CSL-12   report(id, *, fields=(), times='latest')        A     Job[CellSelectionReport]
CSL-13   export_cells(id, path, *, time, all_times)      A     Job[tuple of ExportReceipt] (VTU)
CSL-14   export_quantities(report, path, *, precision)   P     ExportReceipt (CSV)
CSL-15   describe(definition)                            D     the one-line definition text
=======  ==============================================  ====  ======================================

Storage contract: a saved selection is one ``derivedScaffold`` record with
``operation = 'cellSelection'``, ``sources`` empty and ``params`` holding
exactly ``cell_selection.encode(definition)``.  Its reference everywhere else
is ``scaffold:<uuid>``; every ``id`` argument accepts the bare uuid or that
form.  The T ops follow ``ScaffoldsAPI`` (``scaffolds.py``): the store write and
the live-dict change run inside ONE ``_tx.transaction()``, the store signals
are delivered after the commit, etags are the C14N hash of the stored element.

Units.  A ``Bound.value`` is in the field file's units; ``condition_sources``
gives each field's file unit, display unit and ``display_factor``
(shown = stored x factor) so a caller converts a typed bound first.  Report
means are in the field file's units (``ReportField.unit``), with the display
unit and factor alongside.  ``fraction`` is a ratio 0..1; ``fraction_percent``
is the same x 100.  An unavailable quantity is None, never 0.

Whole-cell semantics: a matching cell counts with its full volume.  The files
of CSL-13 and CSL-14 are written by ``foamflow.base.selection.cell_selection_export``;
this module writes no file itself.
"""
from __future__ import annotations

import dataclasses
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from uuid import UUID, uuid4

from foamflow.base.selection import derived_op
from foamflow.base.selection.cell_selection import (CellSelectionDefinition, DefinitionFormatError, decode,
                                                    describe as _describe, fromDict, toDict,
                                                    validate as _validate)

from . import _units
from ._base import SubAPI
from ._jobs import start_job
from ._tx import transaction
from .errors import (ConflictError, NotFoundError, RegionUnavailableError, ResultsApiError, ValidationError)
from .types import ExportReceipt, FieldRef, ObjectRef, OpReceipt, Reference, ValidationReport, _ApiValue, check_etag

logger = logging.getLogger(__name__)

OPERATION = derived_op.OPERATION
REFERENCE_PREFIX = 'scaffold:'
PATCH_KEYS = ('v', 'region', 'scope', 'conditions', 'combine', 'pointData')
VECTOR_COMPONENTS = ('magnitude', 'x', 'y', 'z')


# ---------------------------------------------------------------------------- records
@dataclass(frozen=True)
class CellSelectionRecord(_ApiValue):
    id: str                                   # the scaffold uuid (reference: 'scaffold:<id>')
    name: str
    region: str
    definition: Optional[CellSelectionDefinition]   # None when the stored text cannot be decoded
    text: str                                 # describe(definition), or why it cannot be read
    etag: str


@dataclass(frozen=True)
class ConditionSource(_ApiValue):
    kind: str                                 # 'cellVolume' | 'field' | 'expression'
    name: str                                 # field name / expression output name / 'cell volume'
    label: str
    components: tuple                         # ('',) scalar; ('magnitude', 'x', 'y', 'z') vector
    file_unit: str                            # unit of the stored values (what a Bound holds)
    display_unit: str
    display_factor: float = 1.0               # shown = stored x factor
    expression_id: str = ''
    point_only: bool = False                  # needs pointData='average'
    written: bool = True                      # written at the time asked
    note: str = ''


@dataclass(frozen=True)
class CellSelectionEvaluation(_ApiValue):
    id: str                                   # '' for an unsaved definition
    time: str                                 # time directory name
    time_value: Optional[float]
    region: str
    status: str                               # 'ok' | 'empty' | 'unavailable'
    reason: str
    selected_count: Optional[int]
    scoped_count: Optional[int]
    selected_volume: Optional[float]          # m3
    scoped_volume: Optional[float]            # m3
    fraction: Optional[float]                 # 0..1
    fraction_percent: Optional[float]         # 0..100
    mesh_signature: str
    notes: tuple
    text: str
    units: dict
    cell_ids: Optional[tuple] = None          # only with include_ids=True


@dataclass(frozen=True)
class ReportField(_ApiValue):
    label: str
    field: str                                # array name ('' for an expression until resolved)
    component: str
    expression_id: str
    unit: str                                 # unit of the mean (field file units)
    integral_unit: str
    display_unit: str
    display_factor: float = 1.0


@dataclass(frozen=True)
class FieldValue(_ApiValue):
    mean: Optional[float]                     # volume-weighted mean (field file units)
    integral: Optional[float]                 # volume integral
    status: str
    reason: str = ''


@dataclass(frozen=True)
class ReportRow(_ApiValue):
    time: str
    time_value: Optional[float]
    status: str
    reason: str
    selected_count: Optional[int]
    scoped_count: Optional[int]
    selected_volume: Optional[float]
    scoped_volume: Optional[float]
    fraction: Optional[float]
    fraction_percent: Optional[float]
    values: tuple                             # FieldValue per ReportField
    notes: tuple = ()


@dataclass(frozen=True)
class CellSelectionReport(_ApiValue):
    id: str
    name: str
    region: str
    text: str
    fields: tuple                             # ReportField
    rows: tuple                               # ReportRow, in time order


# ---------------------------------------------------------------------------- helpers
def _store():
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    return ScaffoldsDB()


def _scf():
    from . import scaffolds
    return scaffolds


def _uuid_of(id) -> Optional[UUID]:
    text = str(id).strip()
    if text.startswith(REFERENCE_PREFIX):
        text = text[len(REFERENCE_PREFIX):]
    try:
        return UUID(text)
    except ValueError:
        return None


def _definition(value, path: str = 'definition') -> CellSelectionDefinition:
    """A CellSelectionDefinition from a definition, its dict or its JSON text."""
    try:
        if isinstance(value, CellSelectionDefinition):
            return value
        if isinstance(value, str):
            return decode(value)
        if isinstance(value, dict):
            return fromDict(value)
    except DefinitionFormatError as e:
        raise ValidationError(errors=[{'path': path, 'code': 'format', 'message': str(e)}]) from None
    raise ValidationError(errors=[{'path': path, 'code': 'type',
                                   'message': f'not a cell selection definition: {type(value).__name__}'}])


def _record(scaffold) -> CellSelectionRecord:
    try:
        defn = decode(scaffold.params or '')
        region, text = defn.region, _describe(defn)
    except DefinitionFormatError as e:
        defn, region, text = None, '', f'unreadable definition: {e}'
    return CellSelectionRecord(str(scaffold.uuid), scaffold.name, region, defn, text, _scf()._etag(scaffold))


def _err(path: str, code: str, message: str) -> dict:
    return {'path': path, 'code': code, 'message': message}


def _percent(fraction) -> Optional[float]:
    return None if fraction is None else 100.0 * float(fraction)


def _expression_table():
    try:
        return list(derived_op._expressionTable())
    except Exception:       # noqa: BLE001 - no CoreDB: nothing to resolve against
        return []


def field_resolver(definition: CellSelectionDefinition, extra_ids=()):
    """The real ``fieldResolver(expressionId) -> (arrayName | None, reason)`` for
    ``definition``'s expression conditions (and ``extra_ids``, e.g. report fields).

    Every id is resolved now against the saved expressions (output field name,
    same region), so the resolver can be called from the VTK worker thread."""
    table = _expression_table()
    ids = {c.quantity.expressionId for c in definition.conditions if c.quantity.kind == 'expression'}
    ids |= {str(i) for i in extra_ids if i}
    answers = {i: derived_op.resolveExpression(i, definition.region, table) for i in ids if i}

    def resolve(expressionId):
        key = str(expressionId)
        if key in answers:
            return answers[key]
        return None, f'expression "{key}" was not resolved for this selection'
    return resolve


def _dims_unit(name: str, dims) -> tuple:
    """(file unit, display unit, display factor) for values named ``name`` with ``dims``."""
    file_unit = _units.field_unit_text(name, dims) if dims is not None else ''
    if dims is None:
        return '', '', 1.0
    try:
        from foamflow.base.units import field_units
        shown = field_units.displayFor(name, dims)
        return file_unit, shown.unit or file_unit, float(shown.factor or 1.0)
    except Exception:       # noqa: BLE001 - a unit problem never fails the listing
        return file_unit, file_unit, 1.0


def _header(directory: Optional[Path], name: str) -> Optional[dict]:
    if directory is None:
        return None
    path = _units.field_file(directory, name)
    if path is None:
        return None
    try:
        return _units.read_field_header(path)
    except OSError:
        return None


def _expression_dims(x):
    from .types import parse_dimensions
    try:
        return parse_dimensions(getattr(x, 'dimensions', None))
    except ValidationError:
        return None


def _parse_field(f, i: int) -> tuple:
    """(field, component, expression id) of one report field argument.

    Accepts a FieldRef (``source='expression'`` with ``expression_id``), or a
    text: ``T``, ``mag(U)``, ``|U|``, ``U.x``."""
    if isinstance(f, FieldRef):
        component = f.component or ''
        if f.source == 'expression':
            return '', component, str(f.expression_id)
        return f.name, component, ''
    if isinstance(f, str) and f.strip():
        text = f.strip()
        if text.startswith('mag(') and text.endswith(')'):
            return text[4:-1].strip(), 'magnitude', ''
        if text.startswith('|') and text.endswith('|') and len(text) > 2:
            return text[1:-1].strip(), 'magnitude', ''
        for c in ('x', 'y', 'z'):
            if text.endswith('.' + c) and len(text) > 2:
                return text[:-2], c, ''
        return text, '', ''
    raise ValidationError(errors=[_err(f'fields[{i}]', 'type', f'not a field: {f!r}')])


# ---------------------------------------------------------------------------- the sub-API
class CellSelectionsAPI(SubAPI):
    NAME = 'cell_selections'

    # Injectable reader (tests): ``async read(caseRoot, timeValue, region)``;
    # None reads through ``time_cache.readTime``.
    _reader = None

    # ------------------------------------------------------------- lookup
    def _find(self, id):
        key = _uuid_of(id)
        scaffold = _store().findScaffold(key) if key is not None else None
        if scaffold is None or not derived_op.isCellSelection(scaffold):
            raise NotFoundError(f'no cell selection {id!r}', kind='cell_selection', id=str(id))
        return scaffold

    # ------------------------------------------------------------- CSL-01 G
    def condition_sources(self, region: str = '', time='latest') -> tuple:
        self._require_case()
        context = self.api.context
        regionDir = context._check_region(region)
        out = [ConditionSource('cellVolume', 'cell volume', 'Cell volume', ('',), 'm3', 'm3', 1.0)]
        directory = None
        try:
            resolution = context.resolve_time(time, region)
            directory = resolution.path / regionDir if regionDir else resolution.path
        except ResultsApiError as e:
            logger.info('CSL-01: no time to read field headers from (%s)', e)
        for info in context.fields(region, time) if directory is not None else ():
            cls = info.cls or ''
            if cls.startswith('surface'):
                continue                       # face fields cannot select cells
            name = info.ref.name
            file_unit, display_unit, factor = _dims_unit(name, info.dimensions)
            components = ('',) if (info.ftype or 'scalar') == 'scalar' else VECTOR_COMPONENTS
            out.append(ConditionSource('field', name, name, components, file_unit, display_unit, factor,
                                       point_only=cls.startswith('point'), written=bool(info.written_at_time),
                                       note=info.note))
        for x in _expression_table():
            own = getattr(x, 'region', '') or ''
            if region and own and own != region:
                continue
            name, _why = derived_op.resolveExpression(str(x.uuid), region, [x])
            dims = _expression_dims(x)
            file_unit, display_unit, factor = _dims_unit(name or x.name, dims)
            rtype = str(getattr(x, 'resultType', '') or 'scalar').lower()
            components = ('',) if rtype == 'scalar' else VECTOR_COMPONENTS
            written = directory is not None and name and _units.field_file(directory, name) is not None
            out.append(ConditionSource('expression', name or '', x.name, components, file_unit, display_unit,
                                       factor, expression_id=str(x.uuid), written=bool(written),
                                       note='' if written else 'the expression output is not written at this time'))
        return tuple(out)

    # ------------------------------------------------------------- CSL-02/03 G
    def list(self) -> tuple:
        self._require_case()
        return tuple(_record(s) for s in list(_store().getScaffolds().values()) if derived_op.isCellSelection(s))

    def get(self, id) -> CellSelectionRecord:
        self._require_case()
        return _record(self._find(id))

    # ------------------------------------------------------------- CSL-04 P
    def _context_problems(self, defn: CellSelectionDefinition) -> tuple:
        """(errors, warnings) that need the open case: region, zone, fields, expressions."""
        errors, warnings = [], []
        context = self.api.context
        try:
            context._check_region(defn.region)
        except (RegionUnavailableError, ValidationError) as e:
            errors.append(_err('definition.region', 'unknown_region', e.message))
            return errors, warnings
        s = defn.scope
        if s.kind == 'cellZone' and s.zone.strip():
            zones = [z.name for z in context.cell_zones(defn.region)]
            if s.zone not in zones:
                where = f'region "{defn.region}"' if defn.region else 'this case'
                errors.append(_err('definition.scope.zone', 'unknown_zone',
                                   f'cell zone "{s.zone}" is not a cell zone of {where}'
                                   + (f' (zones: {", ".join(zones)})' if zones else '')))
        elif s.kind == 'cellSet' and s.cellSet.strip():
            from foamflow.base.selection.cell_selection_eval import cellSetPath
            path = cellSetPath(self.ctx.case_root, defn.region, s.cellSet)
            if not path.is_file():
                warnings.append(_err('definition.scope.cellSet', 'cell_set_missing',
                                     f'cell set "{s.cellSet}" is not written yet ({path})'))
        fieldConditions = [(i, c) for i, c in enumerate(defn.conditions) if c.quantity.kind == 'field']
        if fieldConditions:
            try:
                infos = {f.ref.name: f for f in context.fields(defn.region, 'latest')}
            except ResultsApiError as e:
                infos = None
                warnings.append(_err('definition.conditions', 'fields_not_checked',
                                     f'the fields could not be listed: {e.message}'))
            for i, c in fieldConditions if infos is not None else ():
                q, where = c.quantity, f'definition.conditions[{i}].quantity'
                info = infos.get(q.field)
                if info is None:
                    errors.append(_err(where + '.field', 'unknown_field',
                                       f'field "{q.field}" is not a field of '
                                       + (f'region "{defn.region}"' if defn.region else 'this case')))
                    continue
                ftype = info.ftype or ''
                if ftype == 'scalar' and q.component:
                    errors.append(_err(where + '.component', 'component',
                                       f'"{q.field}" is a scalar: it has no {q.component}'))
                elif ftype and ftype != 'scalar' and not q.component:
                    errors.append(_err(where + '.component', 'component',
                                       f'"{q.field}" is a {ftype}: choose its magnitude or a component'))
                if (info.cls or '').startswith('point') and defn.pointData != 'average':
                    errors.append(_err(where + '.field', 'point_only',
                                       f'"{q.field}" exists only as point values: choose '
                                       '"average point values to cells" to use it'))
        table = None
        for i, c in enumerate(defn.conditions):
            if c.quantity.kind != 'expression' or not c.quantity.expressionId.strip():
                continue
            table = _expression_table() if table is None else table
            name, why = derived_op.resolveExpression(c.quantity.expressionId, defn.region, table)
            if not name:
                errors.append(_err(f'definition.conditions[{i}].quantity.expressionId', 'unknown_expression', why))
        return errors, warnings

    def _name_errors(self, name, uid) -> list:
        from foamflow.base.scaffold.validation import nameRuleError
        if not isinstance(name, str):
            return [_err('name', 'type', f'name must be a str, got {name!r}')]
        rule = nameRuleError(name)
        if rule:
            return [_scf()._store_message_error(rule, 'derived')]
        if _store().nameDuplicates(uid, name):
            return [_err('name', 'duplicate_name', 'Surface Name already exists.')]
        return []

    def _problems(self, defn, *, uid=None, name=None) -> tuple:
        errors = [_err('definition', 'invalid', m) for m in _validate(defn)]
        warnings = []
        if not errors:
            more, warnings = self._context_problems(defn)
            errors += more
        if name is not None:
            errors += self._name_errors(name, uid or uuid4())
        return errors, warnings

    def validate(self, definition, *, id=None, name=None) -> ValidationReport:
        self._require_case()
        uid = self._find(id).uuid if id is not None else None
        try:
            defn = _definition(definition)
        except ValidationError as e:
            return ValidationReport(False, tuple(e.errors), (), {'id': str(uid or '')})
        errors, warnings = self._problems(defn, uid=uid, name=name)
        return ValidationReport(not errors, tuple(errors), tuple(warnings),
                                {'id': str(uid or ''), 'text': _describe(defn)})

    # ------------------------------------------------------------- store sequences (as ScaffoldsAPI)
    def _store_errors(self, draft) -> list:
        return [_scf()._store_message_error(m, 'derived') for m in _store().scaffoldErrors(draft)]

    def _add(self, scaffold) -> None:
        store = _store()
        if scaffold.uuid in store._scaffolds:
            raise ConflictError(f'scaffold {scaffold.uuid} already exists', code='duplicate_id')
        with transaction() as tx:
            # GW.7 nsh: the store's one add path (ScaffoldsDB.storeNewScaffold: the editor's
            # Save through addScaffold, ScaffoldsAPI._add); the signal after commit
            tx.compensate(lambda: store._scaffolds.pop(scaffold.uuid, None))
            store.storeNewScaffold(scaffold)
            tx.after_commit(lambda: _scf()._deliver(store.scaffoldAdded, scaffold.uuid))

    def _update(self, scaffold, draft) -> None:
        from foamflow.base.scaffold.scaffolds_db import _copyFields
        store = _store()
        saved = _scf()._typed_copy(scaffold)
        with transaction() as tx:
            scaffold.removeElement()
            draft.addElement()
            tx.compensate(lambda: _copyFields(saved, scaffold))
            _copyFields(draft, scaffold)
            tx.after_commit(lambda: _scf()._deliver(store.scaffoldUpdated, scaffold.uuid))

    def _receipt(self, op_id, scaffold, before, ctx, cls=OpReceipt, **extra):
        return cls(op_id, ObjectRef('scaffold', str(scaffold.uuid)), before, _scf()._etag(scaffold),
                   ctx.current_generation(), True, **extra)

    # ------------------------------------------------------------- CSL-05 T
    def create(self, definition, *, name=None) -> CellSelectionRecord:
        from foamflow.base.scaffold.derived_scaffold import DerivedScaffold
        ctx = self._guard_mutation('CSL-05')
        defn = _definition(definition)
        uid = uuid4()
        if name is None:
            name = _store()._getNewScaffoldName(derived_op.NAME_PREFIX)
        errors, _warnings = self._problems(defn, uid=uid, name=name)
        _scf()._raise_for(errors)
        draft = DerivedScaffold(uuid=uid, name=name, operation=OPERATION, sources='',
                                params=derived_op.encode(defn))
        _scf()._raise_for(self._store_errors(draft))
        self._add(draft)
        logger.info('CSL-05 created cell selection %s (generation %s)', draft.uuid, ctx.current_generation())
        return _record(draft)

    # ------------------------------------------------------------- CSL-06 T
    def set(self, id, patch, *, if_match=None) -> OpReceipt:
        ctx = self._guard_mutation('CSL-06')
        scaffold = self._find(id)
        before = _scf()._etag(scaffold)
        check_etag(before, if_match)
        if isinstance(patch, (CellSelectionDefinition, str)):
            defn = _definition(patch, 'patch')
        elif isinstance(patch, dict):
            unknown = sorted(set(patch) - set(PATCH_KEYS))
            if unknown:
                raise ValidationError(errors=[_err(f'patch.{k}', 'unknown_param',
                                                   f'{k!r} is not part of a cell selection definition '
                                                   '(rename changes the name)') for k in unknown])
            current = derived_op.definitionOf(scaffold)
            merged = toDict(current)
            for k, v in patch.items():
                if k == 'scope' and isinstance(v, dict):
                    merged['scope'] = {**merged['scope'], **v}
                elif k == 'conditions' and isinstance(v, (list, tuple)):
                    merged['conditions'] = [toDict(current.withConditions(c))['conditions'][0]
                                            if not isinstance(c, dict) else c for c in v]
                else:
                    merged[k] = v
            defn = _definition(merged, 'patch')
        else:
            raise ValidationError(errors=[_err('patch', 'type', f'not a definition patch: {type(patch).__name__}')])
        errors, _warnings = self._problems(defn, uid=scaffold.uuid)
        _scf()._raise_for(errors)
        draft = dataclasses.replace(_scf()._typed_copy(scaffold), params=derived_op.encode(defn))
        _scf()._raise_for(self._store_errors(draft))
        self._update(scaffold, draft)
        return self._receipt('CSL-06', scaffold, before, ctx)

    # ------------------------------------------------------------- CSL-07 T
    def rename(self, id, name, *, if_match=None):
        from foamflow.base.scaffold.scaffold_references import notify_rename
        ctx = self._guard_mutation('CSL-07')
        scaffold = self._find(id)
        before = _scf()._etag(scaffold)
        check_etag(before, if_match)
        old = scaffold.name
        _scf()._raise_for(self._name_errors(name, scaffold.uuid))
        draft = dataclasses.replace(_scf()._typed_copy(scaffold), name=name)
        _scf()._raise_for(self._store_errors(draft))
        self._update(scaffold, draft)
        notes = tuple(f'{kind}: on_rename raised {exc!r}' for kind, exc in notify_rename(scaffold.uuid, old, name))
        return self._receipt('CSL-07', scaffold, before, ctx, cls=_scf().RenameReceipt, notes=notes)

    # ------------------------------------------------------------- CSL-08 T
    def duplicate(self, id, *, name=None) -> CellSelectionRecord:
        self._guard_mutation('CSL-08')
        source = self._find(id)
        uid = uuid4()
        if name is None:
            name = _store()._getNewScaffoldName(derived_op.NAME_PREFIX)
        _scf()._raise_for(self._name_errors(name, uid))
        draft = dataclasses.replace(_scf()._typed_copy(source), uuid=uid, name=name)
        _scf()._raise_for(self._store_errors(draft))
        self._add(draft)
        return _record(draft)

    # ------------------------------------------------------------- CSL-09/10
    def remove(self, id, *, policy='refuse', if_match=None) -> OpReceipt:
        self._guard_mutation('CSL-09')
        scaffold = self._find(id)
        receipt = self.api.scaffolds.remove(str(scaffold.uuid), policy=policy, if_match=if_match)
        return dataclasses.replace(receipt, op_id='CSL-09')

    def references(self, id) -> tuple:
        self._require_case()
        scaffold = self._find(id)
        return tuple(Reference(r.kind, str(r.uuid), r.name, r.slot)
                     for r in _store().scaffoldSlotReferences(scaffold.uuid))

    # ------------------------------------------------------------- A helpers
    def _target(self, id_or_definition) -> tuple:
        """(id text, definition) of a saved selection or of an unsaved definition."""
        if isinstance(id_or_definition, (CellSelectionDefinition, dict)):
            return '', _definition(id_or_definition)
        if isinstance(id_or_definition, (str, UUID)) and _uuid_of(id_or_definition) is not None:
            scaffold = self._find(id_or_definition)
            try:
                return str(scaffold.uuid), derived_op.definitionOf(scaffold)
            except ValueError as e:
                raise ValidationError(errors=[_err('id', 'format', str(e))]) from None
        return '', _definition(id_or_definition)

    def _times(self, times, region: str) -> list:
        """[(label, Resolution | None, reason)] for 'latest', 'all' or a list of times."""
        context = self.api.context
        if times is None or times == 'latest':
            wanted = ['latest']
        elif times == 'all':
            wanted = [t.name for t in context.times()]
        elif isinstance(times, (list, tuple)):
            wanted = list(times)
        else:
            wanted = [times]
        out = []
        for t in wanted:
            try:
                r = context.resolve_time(t, region)
                out.append((r.dir_name, r, ''))
            except RegionUnavailableError:
                raise
            except ResultsApiError as e:
                if times in (None, 'latest') or not isinstance(times, (list, tuple, str)) or len(wanted) == 1:
                    raise
                out.append((str(t), None, e.message))
        return out

    async def _series(self, ctx, defn, resolved, fields, regionDir, resolver, job=None, include_ids=False):
        # FF-1115z (R11.14 A2.4 P5): each time is evaluated where volume_ops holds the volume
        # (selection.eval); the default reader is the held volume of that time.
        from ._cell_selection_series import defaultRead, evaluate_series
        reader = type(self)._reader or defaultRead

        async def read(caseRoot, item, _region):
            label, resolution, reason = item
            if resolution is None:
                raise LookupError(reason)
            return await reader(caseRoot, resolution.value, regionDir or None)

        return await evaluate_series(defn, resolved, read=read, fields=fields, caseRoot=ctx.case_root,
                                     fieldResolver=resolver, includeIds=include_ids,
                                     progress=job.set_progress if job is not None else None)

    @staticmethod
    def _value_of(resolution) -> Optional[float]:
        return None if resolution is None else float(resolution.value)

    # ------------------------------------------------------------- CSL-11 A
    def evaluate(self, id_or_definition, *, time='latest', include_ids=False):
        ctx = self._guard_job('CSL-11', post_process=False)
        sid, defn = self._target(id_or_definition)
        problems = _validate(defn)
        if problems:
            raise ValidationError(errors=[_err('definition', 'invalid', m) for m in problems])
        regionDir = self.api.context._check_region(defn.region)
        resolved = self._times(time, defn.region)
        resolver = field_resolver(defn)

        async def produce(job):
            point = (await self._series(ctx, defn, resolved, (), regionDir, resolver, job, include_ids))[0]
            ev = point.evaluation
            label, resolution, _reason = resolved[0]
            ids = tuple(int(i) for i in ev.cellIds) if include_ids and ev.status == 'ok' else (
                () if include_ids and ev.status == 'empty' else None)
            return CellSelectionEvaluation(
                sid, label, self._value_of(resolution), defn.region, ev.status, ev.reason, ev.selectedCount,
                ev.scopedCount, ev.selectedVolume, ev.scopedVolume, ev.fraction, _percent(ev.fraction),
                ev.meshSignature, tuple(ev.notes), ev.text, dict(ev.units), ids)

        return start_job('CSL-11', ctx, produce, times=[float(r.value) for _l, r, _w in resolved if r is not None],
                         key=('cell_selection.evaluate', sid or _describe(defn)))

    # ------------------------------------------------------------- CSL-12 A
    def _report_fields(self, defn, fields, directory) -> tuple:
        table = None
        out = []
        for i, f in enumerate(fields or ()):
            name, component, eid = _parse_field(f, i)
            if component not in ('',) + VECTOR_COMPONENTS:
                raise ValidationError(errors=[_err(f'fields[{i}].component', 'enum',
                                                   f'component must be one of {VECTOR_COMPONENTS}')])
            dims, label = None, name
            if eid:
                table = _expression_table() if table is None else table
                x = next((e for e in table if str(e.uuid) == eid), None)
                if x is None:
                    raise ValidationError(errors=[_err(f'fields[{i}]', 'unknown_expression',
                                                       f'expression "{eid}" no longer exists')])
                dims, label = _expression_dims(x), x.name
                unit_name = derived_op.resolveExpression(eid, defn.region, table)[0] or x.name
            else:
                header = _header(directory, name)
                dims = header['dimensions'] if header else None
                unit_name = name
            file_unit, display_unit, factor = _dims_unit(unit_name, dims)
            if component == 'magnitude':
                label = f'|{label}|'
            elif component:
                label = f'{label}.{component}'
            out.append(ReportField(label, name, component, eid, file_unit,
                                   f'{file_unit}·m3' if file_unit else 'm3', display_unit, factor))
        return tuple(out)

    def report(self, id, *, fields=(), times='latest'):
        from ._cell_selection_series import SeriesField
        ctx = self._guard_job('CSL-12', post_process=False)
        scaffold = self._find(id)
        sid, defn = self._target(str(scaffold.uuid))
        regionDir = self.api.context._check_region(defn.region)
        resolved = self._times(times, defn.region)
        first = next((r for _l, r, _w in resolved if r is not None), None)
        directory = None if first is None else (first.path / regionDir if regionDir else first.path)
        specs = self._report_fields(defn, fields, directory)
        series_fields = tuple(SeriesField(f.field, f.component, f.unit, f.expression_id, f.label) for f in specs)
        resolver = field_resolver(defn, [f.expression_id for f in specs])
        name, text = scaffold.name, _describe(defn)

        async def produce(job):
            points = await self._series(ctx, defn, resolved, series_fields, regionDir, resolver, job)
            rows = []
            for (label, resolution, _reason), point in zip(resolved, points):
                ev = point.evaluation
                values = tuple(FieldValue(r.mean, r.integral, r.status, r.reason) for r in point.reductions)
                rows.append(ReportRow(label, self._value_of(resolution), ev.status, ev.reason, ev.selectedCount,
                                      ev.scopedCount, ev.selectedVolume, ev.scopedVolume, ev.fraction,
                                      _percent(ev.fraction), values, tuple(ev.notes)))
            return CellSelectionReport(sid, name, defn.region, text, specs, tuple(rows))

        return start_job('CSL-12', ctx, produce, times=[float(r.value) for _l, r, _w in resolved if r is not None],
                         key=('cell_selection.report', sid))

    # ------------------------------------------------------------- CSL-13 A
    def export_cells(self, id, path, *, time='latest', all_times=False):
        from foamflow.base.selection import cell_selection_export as X
        ctx = self._guard_job('CSL-13', post_process=False)
        scaffold = self._find(id)
        sid, defn = self._target(str(scaffold.uuid))
        regionDir = self.api.context._check_region(defn.region)
        resolved = self._times('all' if all_times else time, defn.region)
        resolver = field_resolver(defn)
        target = Path(path)

        async def produce(job):
            # FF-1115z (R11.14 A2.4 P5): each time is evaluated and written where
            # volume_ops holds the volume (the selection.export request); the
            # window gives the units of the time's field files.  The loop is
            # _export_cells_at at the end of this module.  These comment lines
            # hold its place so that the register-cited line numbers further
            # down this file do not move.
            #
            #
            #
            #
            #
            #
            #
            #
            #
            #
            #
            return await _export_cells_at(self, ctx, defn, sid, resolved, regionDir, resolver, target,
                                          all_times, job)

        return start_job('CSL-13', ctx, produce, times=[float(r.value) for _l, r, _w in resolved if r is not None],
                         key=('cell_selection.export', sid))

    # ------------------------------------------------------------- CSL-14 P
    def export_quantities(self, report, path, *, precision=6) -> ExportReceipt:
        from foamflow.base.selection import cell_selection_export as X
        if isinstance(report, dict):
            report = _report_from_json(report)   # FF-0274: the report by value (its JSON form)
        if not isinstance(report, CellSelectionReport):
            raise ValidationError(errors=[_err('report', 'type', 'export_quantities takes the result of report()')])
        if not isinstance(precision, int) or isinstance(precision, bool) or not 1 <= precision <= 17:
            raise ValidationError(errors=[_err('precision', 'range', 'precision is a whole number from 1 to 17')])
        written = X.writeQuantitiesCsv(report, Path(path), precision=precision)
        return ExportReceipt(written.path, written.sha256, written.rows, written.columns)

    # ------------------------------------------------------------- CSL-15 D
    def describe(self, definition) -> str:
        return _describe(_definition(definition))


SUBAPI = CellSelectionsAPI


# --------------------------------------------------------------------------- FF-0274
def _report_from_json(data: dict) -> 'CellSelectionReport':
    """A CellSelectionReport from its JSON form (what report()'s job answers through the
    API), so export_quantities is callable by value. A wrong shape is a ValidationError."""
    import dataclasses

    def build(cls, item, path):
        if not isinstance(item, dict):
            raise ValidationError(errors=[_err(path, 'type', f'{path} must be an object')])
        names = {f.name for f in dataclasses.fields(cls)}
        required = {f.name for f in dataclasses.fields(cls)
                    if f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING}
        missing = sorted(required - set(item))
        if missing:
            raise ValidationError(errors=[_err(path, 'missing', f'{path} lacks {", ".join(missing)}')])
        return {k: v for k, v in item.items() if k in names}

    def items(value, path):
        if not isinstance(value, (list, tuple)):
            raise ValidationError(errors=[_err(path, 'type', f'{path} must be a list')])
        return value

    top = build(CellSelectionReport, data, 'report')
    fields = tuple(ReportField(**build(ReportField, f, f'report.fields[{i}]'))
                   for i, f in enumerate(items(top['fields'], 'report.fields')))
    rows = []
    for i, r in enumerate(items(top['rows'], 'report.rows')):
        row = build(ReportRow, r, f'report.rows[{i}]')
        row['values'] = tuple(FieldValue(**build(FieldValue, v, f'report.rows[{i}].values[{j}]'))
                              for j, v in enumerate(items(row['values'], f'report.rows[{i}].values')))
        row['notes'] = tuple(row.get('notes') or ())
        rows.append(ReportRow(**row))
    top.update(fields=fields, rows=tuple(rows))
    return CellSelectionReport(**top)


# --------------------------------------------------------------------------- CSL-13 (R11.14 A2.4 P5)
async def _export_cells_at(api, ctx, defn, sid, resolved, regionDir, resolver, target, all_times, job):
    """CSL-13's times: each one evaluated and written where volume_ops holds its
    volume (``selection.export``); an unreadable time writes the unavailable
    record, with ``evaluate_series``'s reason."""
    from foamflow.base.selection import cell_selection_export as X
    from ._cell_selection_series import defaultRead
    from foamflow.volume_ops import request
    from foamflow.volume_ops._case_volume import volumeOf
    from foamflow.volume_ops.number_ops import selectionParams
    reader = type(api)._reader or defaultRead
    receipts, previous = [], None
    for i, item in enumerate(resolved):
        label, resolution, reason = item
        out = X.seriesPath(target, label) if all_times else target
        directory = None if resolution is None else (
            resolution.path / regionDir if regionDir else resolution.path)
        try:
            if resolution is None:
                raise LookupError(reason)
            volume = await reader(ctx.case_root, resolution.value, regionDir or None)
        except Exception as e:      # noqa: BLE001 - that time is unavailable (evaluate_series's reason)
            from ._cell_selection_series import _unavailableEvaluation
            written = X.writeCellsVtu(None, _unavailableEvaluation(defn, f'time {item} could not be read: {e}'),
                                      out, time=api._value_of(resolution),
                                      selectionId=REFERENCE_PREFIX + sid, units={})
        else:
            params = selectionParams(defn, resolver=resolver, caseRoot=ctx.case_root,
                                     previousSignature=previous, path=str(out),
                                     time=api._value_of(resolution), selectionId=REFERENCE_PREFIX + sid,
                                     units=_field_units(directory))
            async with volumeOf(volume, str(ctx.case_root), label) as ref:
                res = await request('selection.export', params, ref)
            previous = res.info['evaluation'].get('meshSignature') or previous
            written = X.WrittenFile(Path(res.value), res.info['sha256'], res.info['rows'],
                                    tuple(res.info['columns']))
        receipts.append(ExportReceipt(written.path, written.sha256, written.rows, written.columns))
        if job is not None:
            job.set_progress((i + 1) / len(resolved))
    return tuple(receipts)


def _field_units(directory: Optional[Path]) -> dict:
    """``{field: unit text}`` of every field file of ``directory`` with dimensions
    (the CSL-13 VTU ``Units``; the export keeps the arrays its mesh holds)."""
    units = {}
    if directory is None or not Path(directory).is_dir():
        return units
    names = sorted({p.name[:-3] if p.name.endswith('.gz') else p.name
                    for p in Path(directory).iterdir() if p.is_file()})
    for name in names:
        header = _header(directory, name)
        if header and header.get('dimensions') is not None:
            units[name] = _units.field_unit_text(name, header['dimensions'])
    return units
