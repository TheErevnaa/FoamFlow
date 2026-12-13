# -*- coding: utf-8 -*-
"""Shared value types of the Results/Setup options API (API_CONTRACTS §1).

Every type is a frozen dataclass, Qt-free and JSON-serialisable through
``to_json()``.  Getters return these snapshots, never a live model object and
never an echo of what a setter was asked to do.
"""
from __future__ import annotations

import dataclasses
import enum
import hashlib
import itertools
import math
import threading
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, Optional, Tuple, Union
from uuid import UUID

from foamflow.services.results.results_context import Resolution  # re-exported (§1.4)

from .errors import NoCaseError, StaleContextError, ValidationError

# --------------------------------------------------------------------- scalars (§1.2)
Vec3 = Tuple[float, float, float]
Dimensions = Tuple[int, int, int, int, int, int, int]      # [kg m s K mol A cd]
Component = Literal['x', 'y', 'z', 'magnitude']
COMPONENTS: tuple = ('x', 'y', 'z', 'magnitude')
FieldSource = Literal['solver', 'collateral', 'species', 'uds', 'expression', 'phase']
FIELD_SOURCES: tuple = ('solver', 'collateral', 'species', 'uds', 'expression', 'phase')
TimeSel = Union[Literal['latest', 'all'], str]

KINEMATIC_PRESSURE: Dimensions = (0, 2, -2, 0, 0, 0, 0)
PHYSICAL_PRESSURE: Dimensions = (1, -1, -2, 0, 0, 0, 0)


def to_json(value: Any) -> Any:
    """JSON form of any API value (dataclasses recursively, paths/decimals/uuids as text)."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else repr(value)
    if isinstance(value, enum.Enum):
        return to_json(value.value)
    if isinstance(value, (Path, Decimal, UUID)):
        return str(value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: to_json(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, dict):
        return {str(k): to_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [to_json(v) for v in value]
    return str(value)


class _ApiValue:
    def to_json(self) -> dict:
        return {f.name: to_json(getattr(self, f.name)) for f in dataclasses.fields(self)}


def vec3(value, path: str = '') -> Vec3:
    """A finite 3-vector or ``ValidationError(code='non_finite'|'shape')``."""
    try:
        items = tuple(float(v) for v in value)
    except (TypeError, ValueError):
        raise ValidationError(errors=[{'path': path, 'code': 'shape',
                                       'message': f'not a 3-vector: {value!r}'}])
    if len(items) != 3:
        raise ValidationError(errors=[{'path': path, 'code': 'shape',
                                       'message': f'expected 3 components, got {len(items)}'}])
    if not all(math.isfinite(v) for v in items):
        raise ValidationError(errors=[{'path': path, 'code': 'non_finite',
                                       'message': f'non-finite component in {items!r}'}])
    return items


def finite(value, path: str = '') -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValidationError(errors=[{'path': path, 'code': 'not_a_number',
                                       'message': f'not a number: {value!r}'}])
    if not math.isfinite(v):
        raise ValidationError(errors=[{'path': path, 'code': 'non_finite',
                                       'message': f'non-finite value {value!r}'}])
    return v


def store_text(value) -> str:
    """repr-round-trip text for a store's string leaf (§1.2)."""
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(finite(value))
    return str(value)


def parse_dimensions(text) -> Optional[Dimensions]:
    """``'[0 1 -1 0 0 0 0]'`` -> tuple; None/'' -> None; anything else -> ValidationError."""
    if text is None:
        return None
    if isinstance(text, (tuple, list)):
        parts = list(text)
    else:
        s = str(text).strip()
        if not s:
            return None
        parts = s.strip('[]').split()
    try:
        vals = tuple(int(float(p)) if float(p).is_integer() else float(p) for p in parts)
    except (TypeError, ValueError):
        raise ValidationError(errors=[{'path': 'dimensions', 'code': 'dimensions_syntax',
                                       'message': f'not an OpenFOAM dimension set: {text!r}'}])
    if len(vals) != 7:
        raise ValidationError(errors=[{'path': 'dimensions', 'code': 'dimensions_syntax',
                                       'message': f'expected 7 exponents, got {len(vals)}'}])
    return vals


def dimensions_text(dims: Optional[Dimensions]) -> str:
    return '' if dims is None else '[' + ' '.join(str(d) for d in dims) + ']'


# --------------------------------------------------------------------- context binding (§1.1)
_TOKEN_ATTR = '_w4_api_token'
_token_counter = itertools.count(1)
_token_lock = threading.Lock()


def coredb_token() -> int:
    """Identity of the loaded CoreDB: 0 when none is loaded.

    A per-instance serial stamped on first sight, so a project reload (a new
    ``_CoreDB``) gets a new token even when CPython reuses the old ``id``.
    """
    from foamflow.coredb import coredb
    if not coredb.loaded():
        return 0
    inst = coredb.CoreDB()
    with _token_lock:
        token = inst.__dict__.get(_TOKEN_ATTR)
        if token is None:
            token = next(_token_counter)
            inst.__dict__[_TOKEN_ATTR] = token
    return token


def _results_service():
    from foamflow.services.results.results_service import ResultsService
    return ResultsService.instance()


def _current_case_root() -> Optional[Path]:
    root = _results_service()._currentRoot()
    return Path(root) if root is not None else None


def _case_id_of(root: Path) -> str:
    try:
        return str(Path(root).resolve())
    except OSError:
        return str(root)


@dataclass(frozen=True)
class ApiContext(_ApiValue):
    """The case an API object is bound to (§1.1).

    ``is_current()`` is True while the same case is open on the same CoreDB.
    A generation change alone keeps the context current (definition CRUD is
    unaffected); it is the job layer that turns it into ``StaleResultError``.
    """
    case_root: Path
    case_id: str
    generation: int
    coredb_token: int

    @classmethod
    def bind(cls) -> 'ApiContext':
        root = _current_case_root()
        if root is None:
            raise NoCaseError('no case is open')
        return cls(case_root=root, case_id=_case_id_of(root),
                   generation=_results_service().generation, coredb_token=coredb_token())

    def is_current(self) -> bool:
        root = _current_case_root()
        return (root is not None and _case_id_of(root) == self.case_id
                and coredb_token() == self.coredb_token)

    def current_generation(self) -> int:
        return _results_service().generation

    def require_current(self) -> None:
        """Guard step 1 (§2.2): ``NoCaseError`` / ``StaleContextError``."""
        root = _current_case_root()
        if root is None:
            raise NoCaseError('no case is open')
        if _case_id_of(root) != self.case_id or coredb_token() != self.coredb_token:
            raise StaleContextError(
                f'bound to {self.case_id}; the open case is {_case_id_of(root)} -- rebind()',
                bound_case=self.case_id, open_case=_case_id_of(root))


# --------------------------------------------------------------------- fields (§1.3)
_REPORT_CATEGORY = {'solver': 'basic', 'collateral': 'collateral', 'species': 'specie',
                    'uds': 'userScalar', 'phase': 'phase'}
_REPORT_COMPONENT = {None: '', 'magnitude': 'MAGNITUDE', 'x': 'X', 'y': 'Y', 'z': 'Z'}


@dataclass(frozen=True)
class FieldRef(_ApiValue):
    name: str
    component: Optional[str] = None
    region: str = ''
    phase: str = ''
    source: str = 'solver'
    expression_id: Optional[UUID] = None

    def __post_init__(self):
        errors = []
        if not self.name or not isinstance(self.name, str):
            errors.append({'path': 'name', 'code': 'required', 'message': 'field name is required'})
        if self.component not in (None,) + COMPONENTS:
            errors.append({'path': 'component', 'code': 'enum',
                           'message': f'component must be one of {COMPONENTS}, got {self.component!r}'})
        if self.source not in FIELD_SOURCES:
            errors.append({'path': 'source', 'code': 'enum',
                           'message': f'source must be one of {FIELD_SOURCES}, got {self.source!r}'})
        if self.source == 'expression' and self.expression_id is None:
            errors.append({'path': 'expression_id', 'code': 'required',
                           'message': 'an expression field needs expression_id'})
        if errors:
            raise ValidationError(errors=errors)

    @property
    def qualified_name(self) -> str:
        """The field name as written (``alpha.water`` stays one name)."""
        return self.name

    def to_report_token(self) -> str:
        """The Quantities token ``<category>:<GUI codeName>:<COMP>`` (``basic:Velocity:X``),
        the spelling ``quantity_compute.fieldToken`` and the report planners use.

        FF-0243. ``name`` is the solver FILE name (``U``); the token carries the GUI code
        name, so the field is looked up among the fields the open case offers (the same
        mapping ``reports.report_token`` applies at the reports boundary).  Needs a case."""
        if self.source not in _REPORT_CATEGORY:
            from .errors import UnsupportedError
            raise UnsupportedError(f'{self.source} fields have no report token', reason='kind')
        from . import reports
        return reports.report_token(self)

    def to_plot_token(self) -> str:
        """``U_x`` / ``mag(U)`` (plot_builder.caseFieldOptions)."""
        if self.component is None:
            return self.name
        if self.component == 'magnitude':
            return f'mag({self.name})'
        return f'{self.name}_{self.component}'

    def to_expr(self) -> str:
        """``U.x`` / ``mag(U)`` in the expression grammar."""
        if self.component is None:
            return self.name
        if self.component == 'magnitude':
            return f'mag({self.name})'
        return f'{self.name}.{self.component}'


# --------------------------------------------------------------------- identity (§1.5)
def etag_of_element(element) -> str:
    """sha256 of the canonical XML (C14N) of a persisted element."""
    from lxml import etree
    data = etree.tostring(element, method='c14n')
    return hashlib.sha256(data).hexdigest()


def etag_of_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_etag(current: str, if_match: Optional[str]) -> None:
    if if_match is not None and if_match != current:
        from .errors import ConflictError
        raise ConflictError('the object changed since it was read', code='etag_mismatch',
                            expected=if_match, current=current)


@dataclass(frozen=True)
class ObjectRef(_ApiValue):
    kind: str
    id: str


@dataclass(frozen=True)
class Reference(_ApiValue):
    kind: str
    id: str
    name: str
    slot: str


@dataclass(frozen=True)
class OpReceipt(_ApiValue):
    op_id: str
    object: Optional[ObjectRef]
    etag_before: Optional[str]
    etag_after: Optional[str]
    generation: int
    committed: bool
    notes: tuple = ()   # AK FU2: what the operation did beyond the plain change


@dataclass(frozen=True)
class ValidationReport(_ApiValue):
    ok: bool
    errors: tuple = ()
    warnings: tuple = ()
    extra: dict = field(default_factory=dict)


@dataclass(frozen=True)
class ExportReceipt(_ApiValue):
    path: Path
    sha256: str
    rows: int = 0
    columns: tuple = ()


# --------------------------------------------------------------------- context records (§4)
@dataclass(frozen=True)
class ContextSnapshot(_ApiValue):
    case_root: Path
    case_id: str
    generation: int
    layout: str                       # SERIAL / DECOMPOSED / MIXED / NONE
    has_solved_result: bool
    has_post_processing: bool
    serial_mesh: bool
    decomposed_mesh: bool
    times: tuple = ()


@dataclass(frozen=True)
class TimeInfo(_ApiValue):
    name: str
    value: str                        # Decimal as text
    sources: tuple
    generated: bool


@dataclass(frozen=True)
class RegionInfo(_ApiValue):
    name: str
    type: str
    material: str = ''


@dataclass(frozen=True)
class FieldInfo(_ApiValue):
    ref: FieldRef
    cls: str
    ftype: str
    dimensions: Optional[Dimensions]
    unit: str
    active: bool
    written_at_time: bool
    source: str
    note: str = ''


@dataclass(frozen=True)
class PatchInfo(_ApiValue):
    bcid: int
    name: str
    type: str
    region: str


@dataclass(frozen=True)
class ZoneInfo(_ApiValue):
    czid: int
    name: str
    region: str = ''


@dataclass(frozen=True)
class CloudInfo(_ApiValue):
    name: str
    layout: str
    times: tuple
    format: str
    decomposed: bool


@dataclass(frozen=True)
class Selection(_ApiValue):
    shown_graphic_id: Optional[str]
    time: Optional[Resolution]
    region: str = ''


__all__ = [
    'Vec3', 'Dimensions', 'Component', 'COMPONENTS', 'FieldSource', 'FIELD_SOURCES', 'TimeSel',
    'KINEMATIC_PRESSURE', 'PHYSICAL_PRESSURE', 'Resolution',
    'to_json', 'vec3', 'finite', 'store_text', 'parse_dimensions', 'dimensions_text',
    'coredb_token', 'ApiContext', 'FieldRef', 'etag_of_element', 'etag_of_bytes', 'check_etag',
    'ObjectRef', 'Reference', 'OpReceipt', 'ValidationReport', 'ExportReceipt',
    'ContextSnapshot', 'TimeInfo', 'RegionInfo', 'FieldInfo', 'PatchInfo', 'ZoneInfo',
    'CloudInfo', 'Selection',
]
