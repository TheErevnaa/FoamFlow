# -*- coding: utf-8 -*-
"""``results().plots`` -- Results Workspace plot definitions (W4 PLOT, 17 ops).

Owner PLOT; contract API_CONTRACTS.md §11.  The store is the existing one
(``/reports/plots/plot``, ``foamflow.base.plot.plot_definition``); options are
kept in the exact string form ``PlotEditor.collectOptions`` writes, so a plot
made here opens in the editor and the reverse (parity: tests/test_w4_api_plots.py).

Semantics the GUI leaves implicit, fixed here:

* Kinds are the editor's (``line curve wall time fft hist scatter``); the
  stored ``kind`` is the definition kind (``xy curve wall history fft
  histogram scatter``).
* A plot may be saved as a draft: an empty source (``paths``, ``file``,
  ``patch``, hist ``field``, scatter series, ``tlist`` with ``times=list``) is
  a warning (``incomplete``) at create/set and a ``ValidationError`` at
  ``build_data``.  Anything malformed is refused at create/set.
* ``times='current'`` means the latest written time (the API has no workspace
  time); ``build_data(time=...)`` overrides the plot's own time selection.
  Every time resolves exactly through ``results().context`` (never snapped:
  product gap G3).
* Names are unique, and so is ``plot_builder.foName(name)``: the function
  object owner is keyed by it (``plot_builder.plotOwner``), so two plots with
  one word would share a function object (product gap G4).
* Series that name an expression's output field link the plot to the
  expression; the link pins the expression's output field name (D-4) and is
  reported by the ``'plot'`` reference slot (``plot_definition``).
"""
from __future__ import annotations

import hashlib
import logging
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional
from uuid import UUID

import numpy as np
import pandas as pd

from foamflow.base.plot import plot_builder
from foamflow.base.plot.plot_definition import (PlotDefinition, PlotDefinitionManager, _plotXPath,
                                                plotQuantityFields)

from . import _plot_frames
from ._base import SubAPI
from ._jobs import Job, start_job
from ._tx import transaction
from .errors import (ConflictError, FieldUnavailableError, NotFoundError, RegionUnavailableError,
                     ResultsApiError, StaleContextError, TimeUnavailableError, UnsupportedError,
                     ValidationError)
from .types import (ExportReceipt, FieldRef, ObjectRef, OpReceipt, ValidationReport, check_etag,
                    etag_of_element)

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------- kind tables
KINDS = ('line', 'curve', 'wall', 'time', 'fft', 'hist', 'scatter')
# kinds that read the mesh and so take the optional ``region`` option (W4 PLOT G9).
# It has no default and no editor widget: it is stored only when given (or set
# from a region-qualified FieldRef) and the editor keeps it on a round trip.
REGION_KINDS = ('line', 'curve', 'wall', 'hist', 'scatter')
# plots_page.DEFINITION_KIND (parity-tested)
DEFINITION_KIND = {'line': 'xy', 'curve': 'curve', 'wall': 'wall', 'time': 'history', 'fft': 'fft',
                   'hist': 'histogram', 'scatter': 'scatter'}
API_KIND = {'xy': 'line', 'curve': 'curve', 'wall': 'wall', 'history': 'time', 'fft': 'fft',
            'histogram': 'hist', 'scatter': 'scatter'}

# PlotEditor.collectOptions() of a fresh editor, per kind (parity-tested)
COMMON_DEFAULTS = {
    'cmp': '', 'exfmt': 'png', 'exfs': '11', 'exh': '900', 'exleg': 'true', 'exlt': '1.5',
    'exmk': '', 'exp': 'false', 'expf': '', 'exw': '1600', 'exx0': 'auto', 'exx1': 'auto',
    'exy0': 'auto', 'exy1': 'auto', 'grid': 'true', 'legend': 'inside', 'logy': 'false',
    'revx': 'false', 'times': 'current', 'tlist': '', 'yl': '', 'ysc': 'none',
}
KIND_DEFAULTS = {
    'line': {'cumulative': 'false', 'fields': '', 'from_': '', 'logY': 'false', 'point1': '0,0,0',
             'point2': '1,0,0', 'samples': '100', 'xAxis': 'arc', 'series': '|line'},
    'curve': {'fields': '', 'points': '0.0,0.0,0.0;0.5,0.2,0.0;1.0,0.0,0.0', 'samples': '200',
              'shape': 'spline', 'xAxis': 's', 'series': '|line'},
    'wall': {'direction': 'top', 'fields': '', 'normal': '2', 'origin': '0,0,0', 'patch': '',
             'start': 'front', 'startPoint': '0,0,0', 'xAxis': 's', 'series': '|line'},
    'time': {'avg': '0.0', 'from': 'auto', 'live': 'false', 'paths': '', 'to': 'auto',
             'series': '|line'},
    'fft': {'column': '', 'file': '', 'from': 'auto', 'output': 'hz', 'to': 'auto', 'window': 'hann',
            'series': '|line'},
    'hist': {'bins': '32', 'cloud': '', 'field': 'p', 'particleQuantity': 'd', 'source': 'cells',
             'weight': 'vol', 'series': 'p|line'},
    'scatter': {'qx': '', 'series': '|markers'},
}

# widget ranges (QSpinBox / QDoubleSpinBox of the editor; parity-tested)
INT_RANGES = {'samples': (2, 100000), 'bins': (2, 1000), 'exw': (100, 12000), 'exh': (100, 12000),
              'exfs': (6, 72)}
FLOAT_RANGES = {'exlt': (0.1, 20.0), 'avg': (0.0, 1e9)}
BOOL_KEYS = ('cumulative', 'logY', 'live', 'logy', 'revx', 'exleg', 'exp', 'grid')
VECTOR_KEYS = ('point1', 'point2', 'origin', 'startPoint')
OPEN_FLOAT_KEYS = ('from', 'to', 'exx0', 'exx1', 'exy0', 'exy1')
# combo data (parity-tested against the widgets)
COMMON_ENUMS = {
    'ysc': ('none', 'max', 'ref'), 'legend': ('inside', 'outside', 'off'),
    'times': ('current', 'list', 'all'), 'exfmt': ('png', 'svg', 'pdf'),
    'exmk': ('', 'o', 's', '^', 'x', '.'),   # FF-0451: '.' = Point
}
KIND_ENUMS = {
    'line': {'xAxis': ('arc', 'x', 'y', 'sL', 'z')},
    'curve': {'xAxis': ('s', 'sL', 'x', 'y'), 'shape': ('spline', 'poly', 'arc')},
    'wall': {'xAxis': ('s', 'sL', 'theta', 'x', 'xc'), 'normal': ('0', '1', '2'),
             'start': ('front', 'rear', 'point'), 'direction': ('top', 'bottom')},
    'time': {},
    'fft': {'window': ('hann', 'none'), 'output': ('hz', 'period', 'St')},
    'hist': {'source': ('cells', 'particles'), 'particleQuantity': ('d', 'U', 'T', 'age'),
             'weight': ('vol', 'count')},
    'scatter': {},
}
SERIES_STYLE_KEYS = ('line', 'markers', 'both')

# validation-manifest / readable spellings -> stored option keys
ALIASES = {
    'p1': 'point1', 'p2': 'point2', 'n': 'samples', 'average': 'avg', 'timeList': 'tlist',
    'yLabel': 'yl', 'width': 'exw', 'height': 'exh', 'lineWidth': 'exlt', 'marker': 'exmk',
    'fontSize': 'exfs', 'x0': 'exx0', 'x1': 'exx1', 'y0': 'exy0', 'y1': 'exy1', 'format': 'exfmt',
    'yScale': 'ysc', 'reverseX': 'revx', 'sourceKind': 'source', 'experiment': 'exp',
    'experimentFile': 'expf', 'plot': 'cmp', 'compare': 'cmp', 'legendLoc': 'legend',
}

# x axis: (index name the frame gets, GUI axis label, dimensions)
_M = (0, 1, 0, 0, 0, 0, 0)
_S = (0, 0, 1, 0, 0, 0, 0)
_ONE = (0, 0, 0, 0, 0, 0, 0)
X_AXES = {
    ('line', 'arc'): ('distance', 'Distance from P1 [m]', _M),
    ('line', 'sL'): ('distance / L', 'Distance / line length [–]', _ONE),
    ('line', 'x'): ('x', 'x [m]', _M), ('line', 'y'): ('y', 'y [m]', _M), ('line', 'z'): ('z', 'z [m]', _M),
    ('curve', 's'): ('s', 'Arc length along the curve [m]', _M),
    ('curve', 'sL'): ('sL', 'Arc length / curve length [–]', _ONE),
    ('curve', 'x'): ('x', 'x [m]', _M), ('curve', 'y'): ('y', 'y [m]', _M),
    ('wall', 'theta'): ('theta', 'Angle from the start point [°]', _ONE),
    ('wall', 's'): ('s', 'Wetted length s [m]', _M),
    ('wall', 'sL'): ('sL', 's / wetted length L [–]', _ONE),
    ('wall', 'x'): ('x', 'x [m]', _M), ('wall', 'xc'): ('xc', 'x / chord (diameter) [–]', _ONE),
    ('time', ''): ('Time', 'Time [s]', _S),
    ('fft', 'hz'): ('f (Hz)', 'Frequency [Hz]', (0, 0, -1, 0, 0, 0, 0)),
    ('fft', 'period'): ('T (s)', 'Period [s]', _S),
    ('fft', 'St'): ('St', 'Strouhal number f·D/U∞ [–]', _ONE),
}
# plot_editor_builder._LINE_FO_AXIS / _CURVE_FO_AXIS (parity-tested)
LINE_FO_AXIS = {'arc': 'distance', 'sL': 'distance', 'x': 'x', 'y': 'y', 'z': 'z'}
CURVE_FO_AXIS = {'s': 'distance', 'sL': 'distance', 'x': 'x', 'y': 'y'}

TRANSFORM_OPS = ('window', 'moving_average', 'fft', 'scale', 'resample', 'cumulative', 'histogram')
DATA_FORMATS = ('csv', 'txt', 'profile')
IMAGE_FORMATS = ('png', 'svg', 'pdf')

_TOKEN = r'[A-Za-z_][A-Za-z0-9_.:]*'
_TOKEN_RE = re.compile(rf'^(?:mag\({_TOKEN}\)|{_TOKEN})$')
_WORD_RE = re.compile(r'^[^\s"\'{};()]+$')
_CONTROL_RE = re.compile(r'[\x00-\x1f\x7f]')
_INT_RE = re.compile(r'^[+-]?\d+$')
_FLOAT_RE = re.compile(r'^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$')
_UUID_RE = re.compile(r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')


# --------------------------------------------------------------------- records
@dataclass(frozen=True)
class KindInfo:
    kind: str
    definition_kind: str
    label: str
    description: str
    sampled: bool
    defaults: dict
    schema: dict


@dataclass(frozen=True)
class PlotRecord:
    id: str
    name: str
    kind: str
    definition_kind: str
    options: dict
    etag: str
    function_object: bool = False

    def to_json(self) -> dict:
        return {'id': self.id, 'name': self.name, 'kind': self.kind,
                'definition_kind': self.definition_kind, 'options': dict(self.options),
                'etag': self.etag, 'function_object': self.function_object}


@dataclass(frozen=True)
class SeriesOption:
    token: str
    label: str
    field: Optional[FieldRef]
    source: str                 # solver | expression | particle | ...
    ftype: str
    dimensions: Optional[tuple]
    unit: str
    kinds: tuple
    cloud: str = ''
    note: str = ''


def _shown_units(frame, series):
    """GH U-2: sampled series of kinematic pressure (p/rho, m²/s²) and its family
    are shown in Pa (x the reference density the forces use), per the unit
    module's display rule; everything else is returned as it is."""
    from foamflow.base.units import field_units
    out, copied = [], False
    for s in series:
        if s.association not in ('point', 'cell') or s.dimensions is None:
            out.append(s)
            continue
        try:
            display = field_units.displayFor(plot_builder.baseField(s.quantity), s.dimensions)
        except Exception:   # noqa: BLE001 - a unit problem never stops a plot
            logger.debug('plot unit not resolved for %s', s.column, exc_info=True)
            out.append(s)
            continue
        if display.factor == 1.0 or s.column not in frame.columns:
            out.append(s)
            continue
        if not copied:
            frame, copied = frame.copy(), True
        frame[s.column] = frame[s.column] * display.factor
        out.append(SeriesMeta(s.column, s.quantity, s.field, s.association, s.component,
                              display.dims, display.unit, s.time))
    if copied:
        # GH LX: tell scaleFrame which columns are already in Pa (Cp formula)
        frame.attrs[plot_builder.SHOWN_UNITS_ATTR] = {s.column: s.unit for s in out}
    return frame, out


@dataclass(frozen=True)
class SeriesMeta:
    column: str
    quantity: str
    field: Optional[FieldRef]
    association: str            # point (VTK sample) | cell | file (postProcessing) | particle
    component: Optional[str]
    dimensions: Optional[tuple]
    unit: str
    time: str = ''


@dataclass(frozen=True)
class PlotData:
    """One plot's chart data: ``frame`` index = x, one column per series."""
    kind: str
    frame: Any
    x: str
    x_label: str
    x_dimensions: Optional[tuple]
    series: tuple
    times: tuple
    source: str                 # vtk_sample | postProcessing | particles | file
    plot_id: Optional[str] = None
    name: str = ''
    options: dict = field(default_factory=dict)
    meta: dict = field(default_factory=dict)

    @property
    def columns(self) -> tuple:
        return tuple(str(c) for c in self.frame.columns)

    def to_json(self) -> dict:
        return {'kind': self.kind, 'x': self.x, 'x_label': self.x_label,
                'x_dimensions': list(self.x_dimensions) if self.x_dimensions else None,
                'index': [float(v) for v in self.frame.index.to_numpy(dtype=float)],
                'columns': {str(c): [None if not np.isfinite(v) else float(v)
                                     for v in self.frame[c].to_numpy(dtype=float)]
                            for c in self.frame.columns},
                'series': [{'column': s.column, 'quantity': s.quantity,
                            'field': s.field.to_json() if s.field else None,
                            'association': s.association, 'component': s.component,
                            'dimensions': list(s.dimensions) if s.dimensions else None,
                            'unit': s.unit, 'time': s.time} for s in self.series],
                'times': list(self.times), 'source': self.source, 'plot_id': self.plot_id,
                'name': self.name}


# --------------------------------------------------------------------- option parsing
def _err(path, code, message, **extra) -> dict:
    return {'path': path, 'code': code, 'message': message, **extra}


def _api_kind(kind) -> str:
    if kind in DEFINITION_KIND:
        return kind
    if kind in API_KIND:
        return API_KIND[kind]
    raise ValidationError(errors=[_err('kind', 'enum', f'kind must be one of {KINDS}, got {kind!r}')])


def _kind_keys(kind: str) -> set:
    return set(COMMON_DEFAULTS) | set(KIND_DEFAULTS[kind]) | ({'region'} if kind in REGION_KINDS else set())


def defaults_of(kind: str) -> dict:
    out = dict(COMMON_DEFAULTS)
    out.update(KIND_DEFAULTS[kind])
    return out


def _text(value) -> str:
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, float):
        return repr(value)
    return str(value)


def _int_text(key, value, errors):
    lo, hi = INT_RANGES[key]
    if isinstance(value, bool):
        errors.append(_err(key, 'type', f'{key} must be an integer'))
        return None
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            errors.append(_err(key, 'not_integer', f'{key} must be an integer, got {value!r}'))
            return None
        value = int(value)
    text = str(value).strip()
    if text == '':
        errors.append(_err(key, 'required', f'{key} is required'))
        return None
    if not _INT_RE.match(text):
        code = 'not_integer' if _FLOAT_RE.match(text) else 'malformed'
        errors.append(_err(key, code, f'{key} must be an integer, got {text!r}'))
        return None
    n = int(text)
    if not lo <= n <= hi:
        errors.append(_err(key, 'out_of_range', f'{key} must be in [{lo}, {hi}], got {n}',
                           min=lo, max=hi))
        return None
    return str(n)


def _float_value(key, value, errors, *, allow_auto=False):
    """(ok, float|None) of a float option; None = auto (when allowed)."""
    if isinstance(value, bool):
        errors.append(_err(key, 'type', f'{key} must be a number'))
        return False, None
    text = str(value).strip() if not isinstance(value, (int, float)) else None
    if text is not None:
        if allow_auto and text.lower() in ('', 'auto'):
            return True, None
        if text == '':
            errors.append(_err(key, 'required', f'{key} is required'))
            return False, None
        if text.lower() in ('nan', '+nan', '-nan', 'inf', '+inf', '-inf', 'infinity', '+infinity',
                            '-infinity'):
            errors.append(_err(key, 'non_finite', f'{key} must be finite, got {text!r}'))
            return False, None
        if not _FLOAT_RE.match(text):
            code = 'shape' if re.match(r'^[^,;\s]+([,;\s]+[^,;\s]+)+$', text) else 'malformed'
            errors.append(_err(key, code, f'{key} is not a number: {text!r}'))
            return False, None
        value = float(text)
    value = float(value)
    if not math.isfinite(value):
        errors.append(_err(key, 'non_finite', f'{key} must be finite'))
        return False, None
    return True, value


def _float_text(key, value, errors):
    ok, v = _float_value(key, value, errors)
    if not ok:
        return None
    lo, hi = FLOAT_RANGES[key]
    if not lo <= v <= hi:
        errors.append(_err(key, 'out_of_range', f'{key} must be in [{lo}, {hi}], got {v}', min=lo, max=hi))
        return None
    return str(float(v))          # str(QDoubleSpinBox.value()), as the editor stores it


def parse_vec3(key, value, errors):
    """A finite 3-vector from 'x,y,z' or a sequence (no silent default: gap G5)."""
    if isinstance(value, str):
        text = value.strip()
        if text == '':
            errors.append(_err(key, 'required', f'{key} is required'))
            return None
        parts = [p.strip() for p in text.split(',')]
    else:
        try:
            parts = list(value)
        except TypeError:
            errors.append(_err(key, 'malformed', f'{key} is not a 3-vector: {value!r}'))
            return None
    vals = []
    for p in parts:
        sub: list = []
        ok, v = _float_value(key, p, sub)
        if not ok:
            code = sub[0]['code'] if sub else 'malformed'
            code = 'malformed' if code in ('required', 'shape') else code
            errors.append(_err(key, code, f'{key}: component {p!r} is not a finite number'))
            return None
        vals.append(v)
    if len(vals) != 3:
        errors.append(_err(key, 'shape', f'{key} needs 3 components, got {len(vals)}'))
        return None
    return tuple(vals)


def _vec_text(value) -> str:
    if isinstance(value, str):
        return value.strip()
    return ','.join(repr(float(v)) for v in value)


def parse_points(value, errors):
    """Curve points: 'x,y,z;x,y,z;...' or a sequence of 3-sequences (gap G6:
    a malformed cell is refused, never read as 0.0)."""
    rows = value.split(';') if isinstance(value, str) else list(value)
    pts = []
    for i, row in enumerate(rows):
        sub: list = []
        v = parse_vec3(f'points[{i}]', row, sub)
        if v is None:
            e = sub[0]
            errors.append(_err('points', 'malformed_cell', f'row {i}: {e["message"]}', row=i))
            return None
        pts.append(v)
    if len(pts) < 2:
        errors.append(_err('points', 'too_few', 'the curve needs at least two points'))
        return None
    return pts


def _points_text(pts) -> str:
    """PlotEditor.collectOptions spelling (``repr`` of each float)."""
    return ';'.join(','.join(repr(float(v)) for v in p) for p in pts)


def parse_series(value, errors) -> list:
    """``[(token, style, expression_id|None)]`` from 'q|s;q|s' or a list of
    tokens, 'q|s' strings, (q, s) pairs, {'field'|'quantity', 'style'} dicts
    or FieldRefs."""
    items = value.split(';') if isinstance(value, str) else list(value)
    out = []
    for i, item in enumerate(items):
        link = None
        style = 'line'
        if isinstance(item, FieldRef):
            q, link = item.to_plot_token(), item.expression_id if item.source == 'expression' else None
        elif isinstance(item, dict):
            ref = item.get('field', item.get('quantity', ''))
            style = item.get('style', 'line')
            if isinstance(ref, FieldRef):
                q, link = ref.to_plot_token(), ref.expression_id if ref.source == 'expression' else None
            else:
                q = str(ref or '')
        elif isinstance(item, (tuple, list)):
            q = item[0] if item else ''
            style = item[1] if len(item) > 1 else 'line'
            if isinstance(q, FieldRef):
                q, link = q.to_plot_token(), q.expression_id if q.source == 'expression' else None
            q = str(q or '')
        else:
            q, _, s = str(item).partition('|')
            style = s or 'line'
        q = q.strip()
        if q and (not _TOKEN_RE.match(q)):
            errors.append(_err(f'series[{i}]', 'malformed', f'not a plot quantity: {q!r}'))
            continue
        if style not in SERIES_STYLE_KEYS:
            errors.append(_err(f'series[{i}].style', 'enum',
                               f'style must be one of {SERIES_STYLE_KEYS}, got {style!r}'))
            continue
        out.append((q, style, link))
    return out


def series_text(series) -> str:
    return ';'.join(f'{q}|{s}' for q, s, *_ in series)


def series_rows(text: str) -> list:
    """``_applyBuilderOptions`` reading of the stored series."""
    rows = []
    for part in (text or '').split(';'):
        q, _, s = part.partition('|')
        rows.append((q, s or 'line'))
    return rows


def _token_list(key, text, errors) -> list:
    out = []
    for tok in [t.strip() for t in str(text).split(',')]:
        if not tok:
            continue
        if not _TOKEN_RE.match(tok):
            errors.append(_err(key, 'malformed', f'{key}: {tok!r} is not a field name'))
            continue
        out.append(tok)
    return out


def _paths_list(value) -> list:
    if isinstance(value, (list, tuple)):
        return [str(p) for p in value if str(p)]
    return [p for p in str(value).split('|') if p]


def time_tokens(text, errors) -> list:
    """``timesFor`` tokenisation of a typed time list."""
    out = []
    for token in re.split(r'[\s,;]+', text or ''):
        if not token:
            continue
        sub: list = []
        ok, _v = _float_value('tlist', token, sub)
        if not ok:
            errors.append(_err('tlist', sub[0]['code'] if sub else 'malformed', f'not a time: {token!r}'))
            continue
        out.append(token)
    return out


def check_name(name, errors) -> Optional[str]:
    if not isinstance(name, str):
        errors.append(_err('name', 'type', 'name must be a string'))
        return None
    if name.strip() == '':
        errors.append(_err('name', 'required', 'name is required'))
        return None
    if name != name.strip():
        errors.append(_err('name', 'whitespace', 'name has leading or trailing whitespace'))
        return None
    if _CONTROL_RE.search(name):
        errors.append(_err('name', 'illegal_character',
                           'name contains a control character (not storable in the project XML)'))
        return None
    return name


def vec3_or_raise(text, key: str = 'point') -> tuple:
    """``parse_vec3`` for the editor (``plots_page._vec3``): ValueError instead of
    a silent default (gap G5)."""
    errors: list = []
    value = parse_vec3(key, text, errors)
    if errors:
        raise ValueError(errors[0]['message'])
    return value


def case_regions() -> list:
    """Regions of the open project (CoreDB), as ``context._regions``; [] with no project."""
    from foamflow.coredb import coredb
    if not coredb.loaded():
        return []
    return list(coredb.CoreDB().getRegions())


def region_errors(region: str, regions) -> list:
    """The refusal of a ``region`` the case does not have (G9): one rule for
    ``results().plots`` (``_case_checks``) and the plot editor."""
    if region and region not in regions:
        return [_err('region', 'stale_or_missing_reference', f'no region {region!r}',
                     available=list(regions))]
    return []


def name_conflict(name: str, definitions, own=None):
    """``(definition, word)`` of the first other plot whose name equals ``name``
    (word None) or whose function-object word ``foName`` equals ``name``'s (gap
    G4); None when the name is free.  Shared by the API and ``PlotEditor``."""
    word = plot_builder.foName(name)
    for d in definitions:
        if own is not None and str(d.uuid) == str(own):
            continue
        if d.name == name:
            return d, None
        if plot_builder.foName(d.name) == word:
            return d, word
    return None


def name_conflict_text(name: str, conflict) -> str:
    d, word = conflict
    if word is None:
        return f'a plot named {name!r} exists'
    return f'{name!r} and the existing plot {d.name!r} share the function-object word {word!r}'


def editor_option_errors(kind: str, options: dict) -> list:
    """Spec-level errors of a ``PlotEditor.collectOptions`` dict: the same
    ``normalize_options`` the API runs, so the editor refuses what the API
    refuses (gaps G5, G6, G7)."""
    _opts, errors, _warnings, _links = normalize_options(kind, options)
    return errors


def normalize_options(kind: str, patch: dict, base: Optional[dict] = None):
    """``(options, errors, warnings, links)``: ``patch`` (aliases resolved,
    values in API or GUI spelling) applied to ``base`` (defaults when None)
    and checked at the spec level (no case needed)."""
    errors: list = []
    warnings: list = []
    links: dict = {}
    opts = dict(base) if base is not None else defaults_of(kind)
    keys = _kind_keys(kind)
    patch = dict(patch or {})
    series_given = 'series' in patch
    fields_given = 'fields' in patch or 'field' in patch and kind == 'hist'
    # readable aliases
    resolved: dict = {}
    for key, value in patch.items():
        if key == 'legend' and (isinstance(value, bool) or str(value).lower() in ('true', 'false')):
            resolved['exleg'] = value
            continue
        if key == 'field' and kind != 'hist':
            resolved.setdefault('_series0', value)
            continue
        if key == 'style':
            resolved['_style0'] = value
            continue
        resolved[ALIASES.get(key, key)] = value
    if 'exmk' in resolved and resolved['exmk'] in (None, 'None'):
        resolved['exmk'] = ''
    if 'cmp' in resolved and resolved['cmp'] in (None, 'Nothing'):
        resolved['cmp'] = ''
    for key in list(resolved):
        if key.startswith('_'):
            continue
        if key not in keys:
            known = any(key in KIND_DEFAULTS[k] for k in KINDS) or key == 'region'
            errors.append(_err(key, 'not_for_kind' if known else 'unknown_option',
                               f'{key} is not an option of a {kind} plot'))
            resolved.pop(key)
    enums = dict(COMMON_ENUMS)
    enums.update(KIND_ENUMS[kind])
    for key, value in resolved.items():
        if key.startswith('_'):
            continue
        if value is None:
            errors.append(_err(key, 'required', f'{key} must not be None'))
            continue
        if key in INT_RANGES:
            text = _int_text(key, value, errors)
        elif key in FLOAT_RANGES:
            text = _float_text(key, value, errors)
        elif key in BOOL_KEYS:
            text = _text(value) if isinstance(value, bool) else str(value).strip().lower()
            if text not in ('true', 'false'):
                errors.append(_err(key, 'enum', f'{key} must be true or false, got {value!r}'))
                text = None
        elif key in enums:
            text = str(value)
            if text not in enums[key]:
                errors.append(_err(key, 'enum', f'{key} must be one of {enums[key]}, got {value!r}'))
                text = None
        elif key in VECTOR_KEYS:
            text = None
            if key == 'startPoint' and isinstance(value, str) and value.strip() == '':
                text = ''
            elif parse_vec3(key, value, errors) is not None:
                text = _vec_text(value)
        elif key in OPEN_FLOAT_KEYS:
            ok, _v = _float_value(key, value, errors, allow_auto=True)
            text = str(value).strip() if isinstance(value, str) else (_text(float(value)) if ok else None)
            text = text if ok else None
        elif key == 'points':
            pts = parse_points(value, errors)
            text = _points_text(pts) if pts is not None else None
        elif key == 'series':
            rows = parse_series(value, errors)
            for q, _s, link in rows:
                if link is not None:
                    links[q] = link
            text = series_text(rows)
        elif key == 'paths':
            items = _paths_list(value)
            bad = [p for p in items if _CONTROL_RE.search(p)]
            for p in bad:
                errors.append(_err('paths', 'malformed', f'path has a control character: {p!r}'))
            text = None if bad else '|'.join(items)
        elif key == 'region':
            text = str(value).strip()
            if text and not _WORD_RE.match(text):
                errors.append(_err(key, 'malformed', f'{text!r} is not a region name'))
                text = None
        elif key in ('file', 'expf', 'column', 'yl', 'tlist', 'cloud', 'patch', 'from_', 'cmp'):
            text = str(value)
            if _CONTROL_RE.search(text):
                errors.append(_err(key, 'malformed', f'{key} contains a control character'))
                text = None
            elif key == 'patch' and text.strip() and not _WORD_RE.match(text.strip()):
                errors.append(_err(key, 'malformed', f'{text!r} is not a patch name'))
                text = None
            elif key in ('from_', 'cmp') and text and not _UUID_RE.match(text):
                errors.append(_err(key, 'malformed', f'{key} must be a plot/scaffold id, got {text!r}'))
                text = None
            elif key == 'tlist':
                time_tokens(text, errors)
        elif key in ('fields',):
            _token_list(key, value if isinstance(value, str) else ','.join(map(str, value)), errors)
            text = value if isinstance(value, str) else ','.join(map(str, value))
        elif key in ('field', 'qx'):
            if isinstance(value, FieldRef):
                if value.source == 'expression':
                    links[value.to_plot_token()] = value.expression_id
                value = value.to_plot_token()
            text = str(value).strip()
            if text and not _TOKEN_RE.match(text):
                errors.append(_err(key, 'malformed', f'{key}: {text!r} is not a plot quantity'))
                text = None
        else:                                       # pragma: no cover - every key is typed above
            text = str(value)
        if text is not None:
            opts[key] = text
    # series[0] shortcuts (the manifest's series.0.field / series.0.style rows)
    if '_series0' in resolved or '_style0' in resolved:
        rows = series_rows(opts.get('series', ''))
        q0, s0 = rows[0] if rows else ('', 'line')
        if '_series0' in resolved:
            v = resolved['_series0']
            if isinstance(v, FieldRef):
                if v.source == 'expression':
                    links[v.to_plot_token()] = v.expression_id
                v = v.to_plot_token()
            v = str(v or '').strip()
            if v and not _TOKEN_RE.match(v):
                errors.append(_err('series[0]', 'malformed', f'not a plot quantity: {v!r}'))
            else:
                q0 = v
            series_given = True
        if '_style0' in resolved:
            st = str(resolved['_style0'])
            if st not in SERIES_STYLE_KEYS:
                errors.append(_err('series[0].style', 'enum', f'style must be one of {SERIES_STYLE_KEYS}'))
            else:
                s0 = st
        rows = [(q0, s0)] + rows[1:]
        opts['series'] = series_text(rows)
    # G9: a region-qualified FieldRef names the region the plot reads
    ref_regions = sorted({r for r in _ref_regions(resolved) if r})
    if len(ref_regions) > 1:
        errors.append(_err('series', 'mixed_regions', 'one plot reads one region; the fields name '
                           + ', '.join(ref_regions), available=ref_regions))
    elif ref_regions and kind not in REGION_KINDS:
        errors.append(_err('region', 'not_for_kind', f'a {kind} plot reads files, not a region'))
    elif ref_regions:
        if 'region' in resolved and opts.get('region', '') not in ('', ref_regions[0]):
            errors.append(_err('region', 'conflict', f'region {opts["region"]!r} but the fields '
                               f'are of region {ref_regions[0]!r}'))
        else:
            opts['region'] = ref_regions[0]
    # PlotBuilderMixin._applySeries: the series drive the tab's field list
    if series_given and not fields_given:
        quantities = [q for q, _s in series_rows(opts['series'])]
        if kind in plot_builder.SAMPLED_KINDS:
            opts['fields'] = ','.join(plot_builder.seriesFields(quantities))
        elif kind == 'hist' and quantities and quantities[0]:
            opts['field'] = plot_builder.baseField(quantities[0])
    elif kind == 'hist' and 'field' in resolved and not series_given and opts.get('field'):
        rows = series_rows(opts['series'])
        rows[0] = (opts['field'], rows[0][1] if rows else 'line')
        opts['series'] = series_text(rows)
    _cross_checks(kind, opts, errors, warnings)
    return opts, errors, warnings, links


def _ref_regions(resolved: dict) -> list:
    """Regions of the FieldRefs among the series / field / qx values."""
    out = []

    def visit(item):
        if isinstance(item, FieldRef):
            out.append(item.region)
        elif isinstance(item, dict):
            visit(item.get('field', item.get('quantity')))
        elif isinstance(item, (tuple, list)) and item:
            visit(item[0])

    for key in ('series', 'field', 'qx', '_series0'):
        value = resolved.get(key)
        if isinstance(value, (list, tuple)):
            for item in value:
                visit(item)
        else:
            visit(value)
    return out


def _cross_checks(kind, opts, errors, warnings) -> None:
    def num(key):
        text = str(opts.get(key, '')).strip().lower()
        if text in ('', 'auto'):
            return None
        try:
            v = float(text)
        except ValueError:
            return None
        return v if math.isfinite(v) else None

    for lo, hi in (('from', 'to'), ('exx0', 'exx1'), ('exy0', 'exy1')):
        a, b = num(lo), num(hi)
        if a is not None and b is not None and a >= b and lo in opts:
            errors.append(_err(hi, 'range_order', f'{lo} ({a}) must be below {hi} ({b})'))
    if kind == 'wall' and opts.get('start') == 'point':
        sub: list = []
        if parse_vec3('startPoint', opts.get('startPoint', ''), sub) is None:
            errors.append(dict(sub[0], message='start=point needs startPoint: ' + sub[0]['message']))
    if opts.get('times') == 'list' and not time_tokens(opts.get('tlist', ''), []):
        warnings.append(_err('tlist', 'incomplete', 'times=list needs a time list before it can be plotted'))
    if opts.get('exp') == 'true' and not opts.get('expf'):
        warnings.append(_err('expf', 'incomplete', 'experiment=true without an experiment file'))
    rows = series_rows(opts.get('series', ''))
    if kind == 'time' and not _paths_list(opts.get('paths', '')):
        warnings.append(_err('paths', 'incomplete', 'pick at least one postProcessing file'))
    elif kind == 'fft' and not str(opts.get('file', '')).strip():
        warnings.append(_err('file', 'incomplete', 'choose the series file'))
    elif kind == 'wall' and not str(opts.get('patch', '')).strip():
        warnings.append(_err('patch', 'incomplete', 'choose a patch'))
    elif kind == 'hist':
        if opts.get('source') == 'particles':
            if not opts.get('cloud'):
                warnings.append(_err('cloud', 'incomplete', 'choose a cloud'))
        elif not ((rows and rows[0][0]) or opts.get('field')):
            warnings.append(_err('field', 'incomplete', 'choose the field'))
    elif kind == 'scatter':
        if not opts.get('qx'):
            warnings.append(_err('qx', 'incomplete', 'pick the X field'))
        if not (rows and rows[0][0]):
            warnings.append(_err('series[0]', 'incomplete', 'pick the Y field'))


def option_schema(kind: str) -> dict:
    """Machine-readable schema of every option of ``kind``."""
    enums = dict(COMMON_ENUMS)
    enums.update(KIND_ENUMS[kind])
    out = {}
    for key, default in defaults_of(kind).items():
        if key in INT_RANGES:
            entry = {'type': 'int', 'min': INT_RANGES[key][0], 'max': INT_RANGES[key][1]}
        elif key in FLOAT_RANGES:
            entry = {'type': 'float', 'min': FLOAT_RANGES[key][0], 'max': FLOAT_RANGES[key][1]}
        elif key in BOOL_KEYS:
            entry = {'type': 'bool'}
        elif key in enums:
            entry = {'type': 'enum', 'values': list(enums[key])}
        elif key in VECTOR_KEYS:
            entry = {'type': 'vec3'}
        elif key in OPEN_FLOAT_KEYS:
            entry = {'type': 'float_or_auto'}
        elif key == 'points':
            entry = {'type': 'points', 'min_rows': 2}
        elif key == 'series':
            entry = {'type': 'series', 'styles': list(SERIES_STYLE_KEYS)}
        elif key in ('fields',):
            entry = {'type': 'quantity_list'}
        elif key in ('field', 'qx'):
            entry = {'type': 'quantity'}
        elif key == 'paths':
            entry = {'type': 'path_list'}
        elif key in ('cmp', 'from_'):
            entry = {'type': 'id'}
        else:
            entry = {'type': 'text'}
        entry['default'] = default
        out[key] = entry
    if kind in REGION_KINDS:
        out['region'] = {'type': 'region', 'default': '', 'optional': True}
    return out


def x_axis(kind: str, opts: dict) -> tuple:
    """(index name, GUI label, dimensions) of the x axis of a plot."""
    if kind in ('line', 'curve', 'wall'):
        return X_AXES[(kind, opts.get('xAxis'))]
    if kind == 'time':
        return X_AXES[('time', '')]
    if kind == 'fft':
        return X_AXES[('fft', opts.get('output', 'hz'))]
    rows = series_rows(opts.get('series', ''))
    if kind == 'hist':
        q = (rows[0][0] if rows else '') or opts.get('field', '')
        if opts.get('source') == 'particles':
            q = opts.get('particleQuantity', 'd'); rows = [(q, '')]   # RG-150: not the cell field
        return q, (rows[0][0] if rows else ''), None
    return opts.get('qx', ''), opts.get('qx', ''), None


def _float_or_none(text):
    text = (text or '').strip().lower()
    if text in ('', 'auto'):
        return None
    return float(text)


def _component(column: str):
    name = str(column).split(' @ ', 1)[0]
    if re.fullmatch(r'mag\(.+\)', name):
        return 'magnitude'
    m = re.fullmatch(r'.+_([xyz])', name)
    return m.group(1) if m else None


# --------------------------------------------------------------------- the sub-API
class PlotsAPI(SubAPI):
    """``results().plots`` (PLT-01..PLT-17)."""

    NAME = 'plots'

    # ------------------------------------------------------------------ store helpers
    @staticmethod
    def _definitions() -> list:
        return PlotDefinitionManager.plots()

    def _definition(self, plot_id) -> PlotDefinition:
        uid = self._uid(plot_id)
        for d in self._definitions():
            if d.uuid == uid:
                return d
        raise NotFoundError(f'no plot {uid}', id=str(uid))

    @staticmethod
    def _uid(plot_id) -> UUID:
        if isinstance(plot_id, PlotRecord):
            plot_id = plot_id.id
        if isinstance(plot_id, UUID):
            return plot_id
        try:
            return UUID(str(plot_id))
        except (TypeError, ValueError):
            raise ValidationError(errors=[_err('id', 'malformed', f'not a plot id: {plot_id!r}')])

    @staticmethod
    def _etag(uid) -> str:
        from foamflow.coredb import coredb
        return etag_of_element(coredb.CoreDB().getElement(_plotXPath(uid)))

    @staticmethod
    def _has_function_object(name: str) -> bool:
        from foamflow.coredb.user_function_objects_db import UserFunctionObjectsDB
        return bool(UserFunctionObjectsDB.functionObjects(owner=plot_builder.plotOwner(name)))

    def _record(self, d: PlotDefinition) -> PlotRecord:
        kind = API_KIND.get(d.kind)
        if kind is None:
            raise UnsupportedError(f'plot {d.uuid} has an unknown kind {d.kind!r}', reason='kind',
                                   id=str(d.uuid))
        return PlotRecord(id=str(d.uuid), name=d.name, kind=kind, definition_kind=d.kind,
                          options=dict(d.options or {}), etag=self._etag(d.uuid),
                          function_object=self._has_function_object(d.name))

    def _receipt(self, op_id, uid, before, after, ctx) -> OpReceipt:
        return OpReceipt(op_id=op_id, object=ObjectRef('plot', str(uid)) if uid else None,
                         etag_before=before, etag_after=after, generation=ctx.current_generation(),
                         committed=True)

    def _check_unique(self, name: str, own: Optional[UUID] = None) -> None:
        conflict = name_conflict(name, self._definitions(), own)
        if conflict is None:
            return
        d, word = conflict
        extra = {} if word is None else {'word': word}
        raise ConflictError(name_conflict_text(name, conflict), code='duplicate_name',
                            name=name, existing=str(d.uuid), **extra)

    # ------------------------------------------------------------------ case-level checks
    def _case_checks(self, kind, opts, errors, warnings, own: Optional[UUID] = None) -> dict:
        """Reference checks against the open case (guard step 4).  Returns
        ``extra`` facts for the report."""
        extra = {'case_checked': False}
        ctx = self.ctx
        if ctx is None or not ctx.is_current():
            return extra
        extra['case_checked'] = True
        root = Path(ctx.case_root)
        context = self.api.context
        try:
            times = [t.name for t in context.times()]
        except ResultsApiError:
            times = []
        # region (G9): a named region must be a region of the case
        case_regions = context._regions()
        region = opts.get('region', '')
        region_errs = region_errors(region, case_regions)   # shared with the editor (G9)
        errors.extend(region_errs)
        region_ok = not region_errs
        time_region = self._time_region(opts)
        # times / tlist (gap G3: never snapped)
        if opts.get('times') in ('list', 'all') and not times:
            errors.append(_err('times', 'no_items_available', 'no time is written in this case'))
        elif opts.get('times') == 'list' and region_ok:
            for token in time_tokens(opts.get('tlist', ''), []):
                try:
                    context.resolve_time(token, time_region)
                except TimeUnavailableError as exc:
                    errors.append(_err('tlist', 'stale_or_missing_reference',
                                       f'time {token} is not written (available: {", ".join(times)})',
                                       available=list(exc.details.get('available', times))))
                except ResultsApiError as exc:
                    errors.append(_err('tlist', 'stale_or_missing_reference', str(exc)))
        # quantities
        if kind in ('line', 'curve', 'wall', 'hist', 'scatter') and region_ok and not (
                kind == 'hist' and opts.get('source') == 'particles'):
            try:
                # one region, or (none named) the union the merged mesh carries
                available = set()
                for r in self._read_regions(opts):
                    available |= {o.token for o in self.series_options(region=r)
                                  if o.source != 'particle'}
            except (RegionUnavailableError, TimeUnavailableError) as exc:
                available = None
                warnings.append(_err('series', 'not_checked', f'quantities not checked: {exc}'))
            if available is not None:
                bases = {plot_builder.baseField(t) for t in available}
                wanted = []
                rows = series_rows(opts.get('series', ''))
                wanted += [(f'series[{i}]', q, available) for i, (q, _s) in enumerate(rows) if q]
                if kind in plot_builder.SAMPLED_KINDS:
                    wanted += [('fields', t, bases) for t in _token_list('fields', opts.get('fields', ''), [])]
                if kind == 'hist' and opts.get('field'):
                    wanted.append(('field', opts['field'], available | bases))
                if kind == 'scatter' and opts.get('qx'):
                    wanted.append(('qx', opts['qx'], available))
                for path, q, pool in wanted:
                    if q in pool or plot_builder.baseField(q) in bases and q in pool:
                        continue
                    code = 'no_items_available' if not available else 'stale_or_missing_reference'
                    errors.append(_err(path, code, f'{q!r} is not a field of this case at the latest time'
                                       + (f' (available: {", ".join(sorted(available))})' if available else ''),
                                       available=sorted(available)))
        if kind == 'hist' and opts.get('source') == 'particles':
            try:
                clouds = [c.name for c in context.clouds()]
            except ResultsApiError:
                clouds = []
            held = _plot_frames.case_clouds(root)     # G10: <t>/<region>/lagrangian too
            if opts.get('region'):
                clouds = sorted(c for c, rs in held.items() if opts['region'] in rs)
            else:
                clouds = sorted(set(clouds) | set(held))
            cloud = opts.get('cloud', '')
            if not clouds:
                errors.append(_err('cloud', 'no_items_available', 'no Lagrangian cloud is written in this case'))
            elif cloud and cloud not in clouds:
                errors.append(_err('cloud', 'stale_or_missing_reference', f'no cloud {cloud!r}',
                                   available=clouds))
            elif cloud and not opts.get('region') and len(held.get(cloud, [])) > 1:
                errors.append(_err('region', 'required', f'cloud {cloud!r} is in several regions '
                                   f'({", ".join(r or "(case)" for r in held[cloud])}): name one',
                                   available=held[cloud]))
        if kind == 'wall' and opts.get('patch', '').strip() and region_ok:
            holders: dict = {}                    # patch -> regions holding it (G9)
            for r in self._read_regions(opts):
                try:
                    for p in context.patches(r):
                        holders.setdefault(p.name, []).append(r)
                except ResultsApiError:
                    pass
            patches = sorted(holders)
            patch = opts['patch'].strip()
            if not patches:
                errors.append(_err('patch', 'no_items_available', 'the case has no boundary patches'))
            elif patch not in patches:
                errors.append(_err('patch', 'stale_or_missing_reference', f'no patch {patch!r}',
                                   available=patches))
            elif len(holders[patch]) > 1:
                errors.append(_err('region', 'required', f'patch {patch!r} is in several regions '
                                   f'({", ".join(holders[patch])}): name one',
                                   available=holders[patch]))
        for key in ('file', 'expf'):
            text = str(opts.get(key, '')).strip()
            if text and not self._case_path(root, text).is_file():
                if key == 'expf' and opts.get('exp') != 'true':
                    continue
                errors.append(_err(key, 'stale_or_missing_reference', f'no file {text}'))
        if kind == 'fft' and str(opts.get('file', '')).strip() and str(opts.get('column', '')).strip():
            path = self._case_path(root, opts['file'].strip())
            if path.is_file():
                try:
                    from foamflow.openfoam.post_processing.post_file_reader import readOutputSeries
                    columns = list(_plot_frames._unique_columns(readOutputSeries(path)).columns)
                except Exception as exc:          # unreadable file: refused with the reason
                    errors.append(_err('file', 'unreadable', f'{path}: {exc}'))
                    columns = None
                if columns is not None and opts['column'].strip() not in columns:
                    errors.append(_err('column', 'stale_or_missing_reference',
                                       f'no column {opts["column"]!r} in {path.name}',
                                       available=[str(c) for c in columns]))
        for p in _paths_list(opts.get('paths', '')):
            if not self._case_path(root, p).is_file():
                errors.append(_err('paths', 'stale_or_missing_reference', f'no file {p}'))
        cmp = opts.get('cmp', '')
        if cmp:
            ids = {str(d.uuid) for d in self._definitions()}
            if own is not None and cmp == str(own):
                errors.append(_err('cmp', 'self_reference', 'a plot cannot be compared with itself'))
            elif cmp not in ids:
                errors.append(_err('cmp', 'stale_or_missing_reference', f'no plot {cmp}'))
        extra['times'] = times
        return extra

    @staticmethod
    def _case_path(root: Path, text: str) -> Path:
        from foamflow.services.results.result_files import case_path   # FF-1119o: one helper
        return case_path(text, root)

    def _prepare(self, kind, patch, base=None, own=None):
        """Normalise + spec checks + case checks; raises on errors."""
        opts, errors, warnings, links = normalize_options(kind, patch, base)
        extra = self._case_checks(kind, opts, errors, warnings, own) if not errors else {}
        links = self._expression_links(opts, links, errors)
        if errors:
            raise ValidationError(errors=errors)
        return opts, warnings, links, extra

    # ------------------------------------------------------------------ expressions (D-4)
    def _expression_links(self, opts, links, errors) -> dict:
        """``{expression uuid: ExpressionConfiguration}`` this plot's quantities
        consume: explicit FieldRef links plus tokens equal to an expression's
        effective output field name (symbol table, E2)."""
        try:
            from foamflow.base.expression.expression import ExpressionManager
            from foamflow.coredb import coredb
            if not coredb.loaded():
                return {}
            expressions = {str(e.uuid): e for e in ExpressionManager.getExpressions()}
        except Exception:
            return {}
        if not expressions:
            return {}
        out = {}
        for token, eid in links.items():
            e = expressions.get(str(eid))
            if e is None:
                errors.append(_err('series', 'stale_or_missing_reference', f'no expression {eid}'))
                continue
            out[str(e.uuid)] = e
        from foamflow.openfoam.function_objects.expression_resolver import expression_field_name
        by_field = {expression_field_name(e): e for e in expressions.values()}
        for base in plot_quantity_fields(opts):
            e = by_field.get(base)
            if e is not None:
                out[str(e.uuid)] = e
        return out

    @staticmethod
    def _pin_expressions(links: dict) -> None:
        """D-4: the first consumer link pins the expression's output field name
        (inside the caller's transaction)."""
        if not links:
            return
        from foamflow.base.expression.expression import ExpressionManager
        from foamflow.openfoam.function_objects.expression_resolver import expression_field_name
        for e in links.values():
            if not (e.fieldName or '').strip():
                e.fieldName = expression_field_name(e)
                ExpressionManager.updateExpression(e)

    # ================================================================== PLT-01
    def kinds(self) -> tuple:
        """Every plot kind with its definition kind and option schema."""
        out = []
        for kind in KINDS:
            _icon, label, description = plot_builder.KIND_INFO[kind]
            out.append(KindInfo(kind=kind, definition_kind=DEFINITION_KIND[kind], label=label,
                                description=description, sampled=kind in plot_builder.SAMPLED_KINDS,
                                defaults=defaults_of(kind), schema=option_schema(kind)))
        return tuple(out)

    # ================================================================== PLT-02/03
    def list(self) -> tuple:
        self._require_case()
        return tuple(self._record(d) for d in self._definitions())

    def get(self, id) -> PlotRecord:
        self._require_case()
        return self._record(self._definition(id))

    # ================================================================== PLT-04
    def validate(self, kind, options=None) -> ValidationReport:
        """Spec-level checks always; reference checks when a current case is bound."""
        kind = _api_kind(kind)
        opts, errors, warnings, links = normalize_options(kind, options or {})
        extra = {}
        if not errors:
            extra = self._case_checks(kind, opts, errors, warnings)
        self._expression_links(opts, links, errors)
        extra['options'] = opts
        return ValidationReport(ok=not errors, errors=tuple(errors), warnings=tuple(warnings), extra=extra)

    # ================================================================== PLT-05
    def create(self, kind, options=None, *, name=None) -> OpReceipt:
        ctx = self._guard_mutation('PLT-05')
        kind = _api_kind(kind)
        opts, _warnings, links, _extra = self._prepare(kind, _with_first_wall(kind, options))
        if name is None:
            name = PlotDefinitionManager.newName(DEFINITION_KIND[kind])
        errors: list = []
        if check_name(name, errors) is None:
            raise ValidationError(errors=errors)
        self._check_unique(name)
        definition = PlotDefinition.new(name, DEFINITION_KIND[kind], opts)
        with transaction():
            PlotDefinitionManager.addPlot(definition)
            self._pin_expressions(links)
        return self._receipt('PLT-05', definition.uuid, None, self._etag(definition.uuid), ctx)

    # ================================================================== PLT-06
    def set(self, id, patch, *, if_match=None) -> OpReceipt:
        ctx = self._guard_mutation('PLT-06')
        d = self._definition(id)
        before = self._etag(d.uuid)
        check_etag(before, if_match)
        patch = dict(patch or {})
        new_name = patch.pop('name', None)
        kind = API_KIND[d.kind]
        base = dict(d.options or {})
        if 'kind' in patch:
            new_kind = _api_kind(patch.pop('kind'))
            if new_kind != kind:
                # the editor's kind switch: the new kind's tab state, common keys kept
                base = {k: v for k, v in base.items() if k in COMMON_DEFAULTS}
                base = _with_kind_chart(kind, new_kind, base)
                kind = new_kind
        opts, _warnings, links, _extra = self._prepare(kind, patch, base, own=d.uuid)
        old_name = d.name
        if new_name is not None:
            errors: list = []
            if check_name(new_name, errors) is None:
                raise ValidationError(errors=errors)
            self._check_unique(new_name, d.uuid)
        updated = PlotDefinition(uuid=d.uuid, name=new_name if new_name is not None else d.name,
                                 kind=DEFINITION_KIND[kind], options=opts)
        with transaction() as tx:
            self._replace(updated)
            self._pin_expressions(links)
            if updated.name != old_name:
                self._move_function_object(tx, ctx, old_name, updated.name)
            self._sync_function_object(tx, ctx, updated, kind)   # FA-A70-3
        return self._receipt('PLT-06', d.uuid, before, self._etag(d.uuid), ctx)

    def _sync_function_object(self, tx, ctx, d, kind) -> None:
        """FA-A70-3: a plot that owns a ``sets`` function object keeps it in step
        with its definition: removed when the kind is no longer sampled, planned
        again for a line or curve.  A wall plot's set samples the cut a build found
        (attach_function_object with its data), so it is left for attach to redo."""
        prior = self._stored_function_object(d.name)
        if prior is None:
            return
        root = Path(ctx.case_root)
        if kind not in plot_builder.SAMPLED_KINDS:
            tx.compensate(lambda: plot_builder.addFunctionObject(root, d.name, prior))
            plot_builder.removeFunctionObject(root, d.name)
        elif kind != 'wall':
            fo = self.plan_function_object(d.uuid)
            tx.compensate(lambda: plot_builder.addFunctionObject(root, d.name, prior))
            plot_builder.addFunctionObject(root, d.name, fo)

    @staticmethod
    def _replace(definition: PlotDefinition) -> None:
        """In place (the editor's ``updatePlot`` moves the plot to the end of the list)."""
        from foamflow.coredb import coredb
        coredb.CoreDB().replaceElement(_plotXPath(definition.uuid), definition.toElement())

    @staticmethod
    def _move_function_object(tx, ctx, old: str, new: str) -> None:
        state = {'moved': False}
        root = Path(ctx.case_root)

        def undo():
            if state['moved']:
                plot_builder.renameFunctionObject(root, new, old)

        tx.compensate(undo)
        try:
            state['moved'] = plot_builder.renameFunctionObject(root, old, new)
        except ValueError as exc:
            raise UnsupportedError(f'the function object of {old!r} cannot be renamed: {exc}',
                                   reason='carrier') from exc

    # ================================================================== PLT-07
    def rename(self, id, name) -> OpReceipt:
        ctx = self._guard_mutation('PLT-07')
        d = self._definition(id)
        errors: list = []
        if check_name(name, errors) is None:
            raise ValidationError(errors=errors)
        before = self._etag(d.uuid)
        if name == d.name:
            return self._receipt('PLT-07', d.uuid, before, before, ctx)
        self._check_unique(name, d.uuid)
        old = d.name
        d.name = name
        with transaction() as tx:
            self._replace(d)
            self._move_function_object(tx, ctx, old, name)
        return self._receipt('PLT-07', d.uuid, before, self._etag(d.uuid), ctx)

    # ================================================================== PLT-08
    def duplicate(self, id) -> OpReceipt:
        """``PlotEditor.duplicatePlot``: '<name> copy', '<name> copy 2', ...; the
        function object is not duplicated (the copy gets its own on attach)."""
        ctx = self._guard_mutation('PLT-08')
        source = self._definition(id)
        existing = self._definitions()
        names = {d.name for d in existing}
        words = {plot_builder.foName(d.name) for d in existing}
        name, i = f'{source.name} copy', 2
        while name in names or plot_builder.foName(name) in words:
            name, i = f'{source.name} copy {i}', i + 1
        copy = PlotDefinition.new(name, source.kind, dict(source.options or {}))
        with transaction():
            PlotDefinitionManager.addPlot(copy)
        return self._receipt('PLT-08', copy.uuid, None, self._etag(copy.uuid), ctx)

    # ================================================================== PLT-09
    def remove(self, id) -> OpReceipt:
        """Removes the plot and the function object it owns (project + controlDict)."""
        ctx = self._guard_mutation('PLT-09')
        d = self._definition(id)
        before = self._etag(d.uuid)
        root = Path(ctx.case_root)
        prior = self._stored_function_object(d.name)
        with transaction() as tx:
            if prior is not None:
                tx.compensate(lambda: plot_builder.addFunctionObject(root, d.name, prior))
            PlotDefinitionManager.removePlot(d.uuid)
            plot_builder.removeFunctionObject(root, d.name)
        return self._receipt('PLT-09', d.uuid, before, None, ctx)

    @staticmethod
    def _stored_function_object(name: str) -> Optional[dict]:
        from foamflow.coredb.user_function_objects_db import UserFunctionObjectsDB
        stored = UserFunctionObjectsDB.functionObjects(owner=plot_builder.plotOwner(name))
        return stored[0].functionDict() if stored else None

    # ================================================================== PLT-10
    def series_options(self, *, region: str = '', time='latest') -> tuple:
        """Plot quantity tokens at ``time``: written fields (CTX-06; a vector
        gives ``mag(U)`` and ``U_x/U_y/U_z``), materialized expression outputs
        (symbol table) and Lagrangian particle quantities."""
        self._require_case()
        context = self.api.context
        infos = context.fields(region, time)
        symbols = {}
        try:
            from foamflow.base.expressions.symbols import build_symbol_table
            table = build_symbol_table(region or '')
            symbols = {s.field_name: s for s in table.expression_symbols() if s.field_name}
        except Exception as exc:                 # no expression model: none are listed
            logger.debug('plots: no expression symbols (%s)', exc)
        out = []
        sampled = ('line', 'curve', 'wall', 'hist', 'scatter')
        for info in infos:
            if not info.written_at_time or info.ftype not in ('scalar', 'vector'):
                continue
            name = info.ref.name
            sym = symbols.get(name)
            ref, source, note = info.ref, info.source, info.note
            if sym is not None:
                ref = FieldRef(name, region=info.ref.region, source='expression', expression_id=sym.id)
                source, note = 'expression', f'output of expression {sym.name!r}'
            if info.ftype == 'scalar':
                out.append(SeriesOption(name, name, ref, source, 'scalar', info.dimensions, info.unit,
                                        sampled, note=note))
                continue
            out.append(SeriesOption(f'mag({name})', f'|{name}|', _with_component(ref, 'magnitude'), source,
                                    'scalar', info.dimensions, info.unit, sampled, note=note))
            for c in 'xyz':
                out.append(SeriesOption(f'{name}_{c}', f'{name} {c.upper()}', _with_component(ref, c), source,
                                        'scalar', info.dimensions, info.unit, sampled, note=note))
        try:
            clouds = context.clouds(None if time == 'latest' else time)
        except ResultsApiError:
            clouds = ()
        from foamflow.base.plot import plot_paths
        for cloud in clouds:
            for q, label in plot_paths.PARTICLE_QUANTITIES:
                out.append(SeriesOption(q, label, None, 'particle', 'scalar', None, '', ('hist',),
                                        cloud=cloud.name))
        return tuple(out)

    # ================================================================== PLT-11
    def build_data(self, id_or_spec, *, time=None) -> Job:
        """``Job[PlotData]``.  ``time``: None = the plot's own selection
        ('current' = latest), 'latest', 'all', one time or a list."""
        ctx = self._guard_job('PLT-11', post_process=False)
        kind, name, opts, plot_id = self._spec_of(id_or_spec)
        self._require_buildable(kind, opts)
        resolutions = self._resolutions(kind, opts, time)
        times = [r.value for r in resolutions]

        async def produce(job):
            return await self._build(ctx, kind, name, opts, plot_id, resolutions)

        return start_job('PLT-11', ctx, produce, times=times or None,
                         key=('plot', plot_id) if plot_id else None)

    def _spec_of(self, id_or_spec):
        if isinstance(id_or_spec, dict):
            kind = _api_kind(id_or_spec.get('kind'))
            opts, errors, _w, _l = normalize_options(kind, id_or_spec.get('options') or {})
            if not errors:
                self._case_checks(kind, opts, errors, [])
            if errors:
                raise ValidationError(errors=errors)
            return kind, str(id_or_spec.get('name') or ''), opts, None
        d = self._definition(id_or_spec)
        kind = API_KIND.get(d.kind)
        if kind is None:
            raise UnsupportedError(f'unknown plot kind {d.kind!r}', reason='kind')
        # the stored options are re-checked: a store edited elsewhere is never plotted blind
        opts, errors, _w, _l = normalize_options(kind, {}, dict(defaults_of(kind), **(d.options or {})))
        if errors:
            raise ValidationError(errors=errors, id=str(d.uuid))
        return kind, d.name, opts, str(d.uuid)

    @staticmethod
    def _require_buildable(kind, opts) -> None:
        errors, warnings = [], []
        _cross_checks(kind, opts, errors, warnings)
        problems = errors + [dict(w, code='no_source' if w['path'] in ('paths', 'file', 'patch', 'cloud')
                                  else 'empty_series' if w['path'] in ('field', 'qx', 'series[0]')
                                  else 'incomplete') for w in warnings if w['path'] != 'expf']
        if problems:
            raise ValidationError(errors=problems)

    def _read_regions(self, opts) -> list:
        """Regions a mesh plot reads: the named one, else every region ('' of a
        single-region case)."""
        if opts.get('region'):
            return [opts['region']]
        regions = self.api.context._regions()
        return regions if len(regions) > 1 else ['']

    def _time_region(self, opts) -> str:
        """The region a time is resolved in (G9): the named one, else the first
        region of a multi-region case ('' of a single-region case)."""
        return self._read_regions(opts)[0]

    def _resolutions(self, kind, opts, time) -> list:
        """Exact resolutions of the times a mesh plot reads (time/fft read files: none)."""
        if kind in ('time', 'fft'):
            return []
        context = self.api.context
        tr = self._time_region(opts)
        if time is None:
            mode = opts.get('times', 'current')
            if mode == 'all':
                time = 'all'
            elif mode == 'list':
                time = time_tokens(opts.get('tlist', ''), [])
            else:
                time = 'latest'
        if time == 'all':
            names = [t.name for t in context.times()]
            if not names:
                raise TimeUnavailableError('no time is written', time='all', available=[])
            return [context.resolve_time(n, tr) for n in names]
        if isinstance(time, (list, tuple)):
            if not time:
                raise ValidationError(errors=[_err('time', 'required', 'an empty time list')])
            out = []
            for t in time:
                r = context.resolve_time(t, tr)
                if all(r.value != o.value for o in out):
                    out.append(r)
            return out
        return [context.resolve_time(time, tr)]

    async def _build(self, ctx, kind, name, opts, plot_id, resolutions) -> PlotData:
        root = Path(ctx.case_root)
        xname, xlabel, xdims = x_axis(kind, opts)
        meta: dict = {}
        if kind == 'time':
            frame, failed, info = _plot_frames.history_data(
                root, [str(self._case_path(root, p)) for p in _paths_list(opts['paths'])])
            meta.update(info, failed=failed)
            if frame is None:
                raise ValidationError(errors=[_err('paths', 'no_data', 'no series could be read',
                                                   failed=[list(f) for f in failed])])
            frame = plot_builder.timeWindow(frame, _float_or_none(opts.get('from')),
                                            _float_or_none(opts.get('to')))
            frame = plot_builder.movingAverage(frame, float(opts.get('avg') or 0))
            source, used = 'postProcessing', ()
        elif kind == 'fft':
            frame, info = self._fft_frame(root, opts)
            meta.update(info)
            source, used = 'postProcessing', ()
        else:
            frames, used = [], []
            for r in resolutions:
                frames.append((r.dir_name, await self._sample(ctx, kind, opts, r, meta)))
                used.append(r.dir_name)
            frame = plot_builder.combineTimes(frames, **_chart_options.timeStatArgs(opts))  # P4 PLOT-26
            source = 'particles' if kind == 'hist' and opts.get('source') == 'particles' else 'vtk_sample'
        try:
            frame = plot_builder.scaleFrame(frame, opts.get('ysc', 'none'))
        except ValueError as exc:
            raise ValidationError(errors=[_err('ysc', 'unavailable', str(exc))]) from exc
        if frame is None or frame.empty or len(frame.columns) == 0:
            raise ValidationError(errors=[_err('series', 'empty_series',
                                               'nothing was sampled: check that the sample crosses '
                                               'the domain and the fields exist')])
        series = self._series_meta(root, kind, opts, frame, resolutions)
        frame, series = _shown_units(frame, series)     # GH U-2: kinematic pressure in Pa
        return PlotData(kind=kind, frame=frame, x=str(frame.index.name or xname), x_label=xlabel,
                        x_dimensions=xdims, series=tuple(series), times=tuple(used), source=source,
                        plot_id=plot_id, name=name, options=dict(opts), meta=meta)

    def _fft_frame(self, root, opts):
        from foamflow.openfoam.post_processing.post_file_reader import readOutputSeries
        path = self._case_path(root, opts['file'].strip())
        if not path.is_file():
            raise NotFoundError(f'no series file {path}', path=str(path))
        df = _plot_frames._unique_columns(readOutputSeries(path))
        df, masked = _plot_frames._mask_sentinels(df)
        column = opts.get('column', '').strip() or (str(df.columns[0]) if len(df.columns) else '')
        if column not in df.columns:
            raise ValidationError(errors=[_err('column', 'stale_or_missing_reference',
                                               f'column {column!r} not found',
                                               available=[str(c) for c in df.columns])])
        if column in masked:
            raise ValidationError(errors=[_err('column', 'sentinel_values',
                                               f'{column!r} holds OpenFOAM no-value markers (-VGREAT): '
                                               'a probe outside the mesh has no spectrum')])
        try:
            frame = plot_builder.fftFrame(df, column, opts.get('window', 'hann'), opts.get('output', 'hz'),
                                          _float_or_none(opts.get('from')), _float_or_none(opts.get('to')))
        except ValueError as exc:
            raise ValidationError(errors=[_err('output', 'unavailable', str(exc))]) from exc
        return frame, {'column': column, 'file': str(path)}

    async def _read_mesh(self, ctx, resolution, patch: Optional[str] = None, region: str = ''):
        """Internal mesh (or ``patch``'s boundary mesh) at exactly ``resolution``,
        of ``region`` only when one is named (G9; '' merges every region)."""
        from foamflow.openfoam.file_system import FileSystem
        from foamflow.openfoam.openfoam_reader import OpenFOAMReader, TimeMismatch
        from foamflow.services.results.results_context import TimeUnavailable
        try:
            same = Path(FileSystem.caseRoot()).resolve() == Path(ctx.case_root).resolve()
        except OSError:
            same = False
        if not same:
            raise StaleContextError(f'the reader is bound to {FileSystem.caseRoot()}, not {ctx.case_root}',
                                    bound_case=ctx.case_id)
        try:
            async with _readerContext() as reader:  # FF-1115a: in the data server when it runs
                mBlock = await reader.readResolved(resolution)
                try:
                    if patch is not None:
                        return await _plot_frames.region_boundary_mesh(mBlock, patch, region)
                    return await _plot_frames.region_internal_mesh(mBlock, region)
                except LookupError as exc:
                    if patch is not None and 'region' not in str(exc):
                        raise NotFoundError(str(exc), patch=patch) from exc
                    raise RegionUnavailableError(str(exc), region=region) from exc
        except (TimeUnavailable, TimeMismatch) as exc:
            raise TimeUnavailableError(str(exc), time=resolution.dir_name) from exc

    async def _sample(self, ctx, kind, opts, resolution, meta):
        from foamflow.base.plot import plot_paths
        from foamflow.base.render.plot_math import arcLength, cumulativeAlong
        rows = series_rows(opts.get('series', ''))
        quantities = [q for q, _s in rows]
        wanted = _token_list('fields', opts.get('fields', ''), [])
        if kind == 'line':
            ref = await self._volume(ctx, resolution, opts)
            p1 = np.array(parse_vec3('point1', opts['point1'], []))
            p2 = np.array(parse_vec3('point2', opts['point2'], []))
            n = int(opts['samples'])
            pts = p1[None, :] + (p2 - p1)[None, :] * np.linspace(0, 1, n)[:, None]
            axis = opts['xAxis']
            s = arcLength(pts)
            if axis == 'arc':
                x, name = s, 'distance'
            elif axis == 'sL':
                x, name = (s / s[-1] if s[-1] > 0 else s), 'distance / L'
            else:
                x, name = pts[:, 'xyz'.index(axis)], axis
            frame = await self._probe(ref, opts, pts, x, name, wanted)
            if opts.get('cumulative') == 'true':
                for c in frame.columns:
                    xs, cum = cumulativeAlong(frame.index.to_numpy(), frame[c].to_numpy())
                    frame = frame.copy()
                    frame[c] = pd.Series(cum, index=xs)
        elif kind == 'curve':
            ref = await self._volume(ctx, resolution, opts)
            pts, s = plot_paths.curvePoints(parse_points(opts['points'], []), opts['shape'],
                                            int(opts['samples']))
            axis = opts['xAxis']
            x = {'s': s, 'sL': s / s[-1] if s[-1] > 0 else s, 'x': pts[:, 0], 'y': pts[:, 1]}[axis]
            frame = await self._probe(ref, opts, pts, x, axis, wanted)
        elif kind == 'wall':
            patch = opts['patch'].strip()
            ref = await self._volume(ctx, resolution, opts)
            start = opts['start']
            if start == 'point':
                start = list(parse_vec3('startPoint', opts['startPoint'], []))
            frame = await self._frame(ref, opts, {'frame': 'wall', 'patch': patch, 'normal': int(opts['normal']),
                                                  'origin': list(parse_vec3('origin', opts['origin'], [])),
                                                  'start': start, 'direction': opts['direction'],
                                                  'xAxis': opts['xAxis'], 'wanted': list(wanted)}, patch=patch)
            if frame is not None:
                meta.setdefault('points', {})[resolution.dir_name] = np.asarray(
                    frame.attrs.get('points'), dtype=float).tolist()
        elif kind == 'hist' and opts.get('source') == 'particles':
            root = Path(ctx.case_root)
            q = opts.get('particleQuantity', 'd')
            try:                                      # G10: the cloud's region lagrangian
                data = _plot_frames.read_cloud(root, resolution.dir_name, opts['cloud'], wanted=[q],
                                               region=opts.get('region', ''))
            except LookupError as exc:
                raise RegionUnavailableError(str(exc), region=opts.get('region', '')) from exc
            values = plot_paths.particleValues(data, q)
            if values is None:
                raise FieldUnavailableError(f'cloud {opts["cloud"]!r} has no {q!r} at time '
                                            f'{resolution.dir_name}', field=q)
            return plot_paths.particleHistogram(values, q, int(opts['bins']))
        elif kind == 'hist':
            ref = await self._volume(ctx, resolution, opts)
            quantity = (quantities[0] if quantities else '') or opts.get('field', '').strip()
            frame = await self._frame(ref, opts, {'frame': 'hist', 'quantity': quantity, 'bins': int(opts['bins']),
                                                  'weight': opts.get('weight', 'vol')})
            if frame is None:
                raise FieldUnavailableError(f'field {quantity!r} not found at t={resolution.dir_name}',
                                            field=quantity)
            return frame
        elif kind == 'scatter':
            ref = await self._volume(ctx, resolution, opts)
            xq, yq = opts.get('qx', ''), (quantities[0] if quantities else '')
            frame = await self._frame(ref, opts, {'frame': 'scatter', 'x': xq, 'y': yq})
            if frame is None:
                raise FieldUnavailableError(f'field {xq!r} or {yq!r} not found at t={resolution.dir_name}',
                                            field=f'{xq},{yq}')
            return frame
        else:                                    # pragma: no cover - kinds are validated
            raise UnsupportedError(kind, reason='kind')
        if frame is None:
            return None
        try:
            return plot_builder.seriesColumns(frame, quantities)
        except ValueError as exc:
            raise FieldUnavailableError(str(exc), field=','.join(q for q in quantities if q)) from exc

    # FF-1115z (R11.14 A2.4 P5): mesh plots ask volume_ops for their numbers; the
    # case is read by the time cache and held (volume_ops volumeAt), the probe,
    # histogram, scatter and wall cut run where the volume is held.  ``_read_mesh``
    # above is no longer called (kept for A2.3's reader swap; removed after it merges).
    async def _volume(self, ctx, resolution, opts):
        """The held volume of the case at exactly ``resolution`` (stale-context and
        time errors as ``_read_mesh`` raises them)."""
        from foamflow.openfoam.file_system import FileSystem
        from foamflow.openfoam.openfoam_reader import TimeMismatch
        from foamflow.services.results.results_context import TimeUnavailable
        from foamflow.volume_ops._case_volume import volumeAt
        try:
            same = Path(FileSystem.caseRoot()).resolve() == Path(ctx.case_root).resolve()
        except OSError:
            same = False
        if not same:
            raise StaleContextError(f'the reader is bound to {FileSystem.caseRoot()}, not {ctx.case_root}',
                                    bound_case=ctx.case_id)
        try:
            return await volumeAt(Path(ctx.case_root), float(resolution.value), self._time_region(opts) or None)
        except (TimeUnavailable, TimeMismatch) as exc:
            raise TimeUnavailableError(str(exc), time=resolution.dir_name) from exc

    async def _ask(self, kind, params, ref, opts, patch: Optional[str] = None):
        """``volume_ops.request`` with the plot rule G9 for the region; a region or
        patch the read does not hold raises as ``_read_mesh`` did."""
        from foamflow.volume_ops import request
        region = opts.get('region', '')
        try:
            return await request(kind, dict(params, mode='case', region=region), ref)
        except LookupError as exc:
            if patch is not None and 'region' not in str(exc):
                raise NotFoundError(str(exc), patch=patch) from exc
            raise RegionUnavailableError(str(exc), region=region) from exc

    async def _probe(self, ref, opts, pts, x, xLabel, wanted):
        res = await self._ask('probe.line', {'points': np.asarray(pts, dtype=float), 'wanted': list(wanted)},
                              ref, opts)
        columns = dict(zip(res.value['names'], res.value['columns']))
        return _plot_frames.probe_frame_of(res.value['valid'], columns, pts, x, xLabel)

    async def _frame(self, ref, opts, params, patch: Optional[str] = None):
        from foamflow.volume_ops.number_ops import frameOf
        return frameOf((await self._ask('plot.frame', params, ref, opts, patch=patch)).value)

    def _series_meta(self, root, kind, opts, frame, resolutions) -> list:
        from . import _units
        out = []
        by_time = {r.dir_name: r for r in resolutions}
        rdir = ''                          # the region's directory level (G9)
        if opts.get('region') and kind in REGION_KINDS:
            try:
                rdir = self.api.context._check_region(opts['region'])
            except ResultsApiError:
                rdir = ''
        for column in frame.columns:
            col = str(column)
            base_col, _, t = col.partition(' @ t=')
            r = by_time.get(t) or (resolutions[-1] if resolutions else None)
            scaled = base_col.endswith(' / max') or base_col.endswith(' / U∞') or base_col.startswith('Cp')
            quantity = base_col.replace(' / max', '').replace(' / U∞', '')
            if kind in ('time', 'fft'):
                out.append(SeriesMeta(col, quantity, None, 'file', None, _ONE if scaled else None,
                                      '-' if scaled else '', t))
                continue
            if kind == 'hist':
                dims = _ONE
                out.append(SeriesMeta(col, quantity, None, 'particle' if opts.get('source') == 'particles'
                                      else 'cell', None, dims, _units.unit_text(dims), t or (r.dir_name if r else '')))
                continue
            name = plot_builder.baseField(quantity)
            dims = None
            if r is not None:
                path = _units.field_file(r.path / rdir if rdir else r.path, name)
                if path is not None:
                    try:
                        dims = _units.read_field_header(path)['dimensions']
                    except OSError:
                        dims = None
            if scaled:
                dims = _ONE
            try:
                ref = FieldRef(name, component=_component(quantity), region=opts.get('region', ''))
            except ValidationError:
                ref = None
            out.append(SeriesMeta(col, quantity, ref, 'point' if kind != 'scatter' else 'cell',
                                  _component(quantity), dims, _units.field_unit_text(name, dims),
                                  t or (r.dir_name if r else '')))
        return out

    # ================================================================== PLT-12
    def transform(self, data: PlotData, ops) -> PlotData:
        """Pure numpy/pandas transforms; each op is a dict ``{'op': ...}``:
        window(lo, hi), moving_average(seconds), fft(column, window, output, lo,
        hi), scale(mode), resample(n), cumulative(), histogram(column, bins)."""
        if not isinstance(data, PlotData):
            raise ValidationError(errors=[_err('data', 'type', 'transform needs a PlotData')])
        frame = data.frame
        x, xlabel, xdims = data.x, data.x_label, data.x_dimensions
        applied = list(data.meta.get('transforms', ()))
        for i, op in enumerate(list(ops or ())):
            if not isinstance(op, dict) or op.get('op') not in TRANSFORM_OPS:
                raise ValidationError(errors=[_err(f'ops[{i}]', 'enum',
                                                   f'op must be one of {TRANSFORM_OPS}, got {op!r}')])
            name = op['op']
            if name == 'window':
                lo, hi = op.get('lo'), op.get('hi')
                for key, v in (('lo', lo), ('hi', hi)):
                    if v is not None:
                        _finite_arg(f'ops[{i}].{key}', v)
                frame = plot_builder.timeWindow(frame, lo, hi)
            elif name == 'moving_average':
                seconds = _finite_arg(f'ops[{i}].seconds', op.get('seconds', 0))
                if seconds < 0:
                    raise ValidationError(errors=[_err(f'ops[{i}].seconds', 'out_of_range', 'seconds >= 0')])
                frame = plot_builder.movingAverage(frame, seconds)
            elif name == 'fft':
                column = op.get('column') or (str(frame.columns[0]) if len(frame.columns) else '')
                if column not in frame.columns:
                    raise ValidationError(errors=[_err(f'ops[{i}].column', 'stale_or_missing_reference',
                                                       f'no column {column!r}')])
                window, output = op.get('window', 'hann'), op.get('output', 'hz')
                if window not in ('hann', 'none') or output not in ('hz', 'period', 'St'):
                    raise ValidationError(errors=[_err(f'ops[{i}]', 'enum', 'window hann|none, output hz|period|St')])
                frame = plot_builder.fftFrame(frame, column, window, output, op.get('lo'), op.get('hi'),
                                              ref=op.get('ref'))
                x, xlabel, xdims = X_AXES[('fft', output)]
            elif name == 'scale':
                mode = op.get('mode', 'max')
                if mode not in ('none', 'max', 'ref'):
                    raise ValidationError(errors=[_err(f'ops[{i}].mode', 'enum', 'mode none|max|ref')])
                frame = plot_builder.scaleFrame(frame, mode, op.get('ref'),
                                                units={s.column: s.unit for s in data.series})
            elif name == 'resample':
                n = op.get('n')
                # One uniform grid for every curve (T3-13): each column is
                # interpolated on its own samples and is NaN outside its own span,
                # so no curve is drawn on another curve's times.
                spans = {}
                for c in frame.columns:
                    s = frame[c].dropna()
                    if len(s):
                        spans[c] = (s.index.to_numpy(dtype=float), s.to_numpy(dtype=float))
                if spans:
                    lo = min(float(t[0]) for t, _ in spans.values())
                    hi = max(float(t[-1]) for t, _ in spans.values())
                    count = int(n) if n is not None else max(len(t) for t, _ in spans.values())
                    xs = np.linspace(lo, hi, count)
                else:
                    xs = np.array([], dtype=float)
                cols = {}
                for c in frame.columns:
                    if c not in spans:
                        cols[c] = np.full(len(xs), np.nan)
                        continue
                    t, v = spans[c]
                    ys = np.interp(xs, t, v)
                    ys[(xs < t[0]) | (xs > t[-1])] = np.nan
                    cols[c] = ys
                frame = pd.DataFrame(cols, index=pd.Index(xs, name=frame.index.name))
            elif name == 'cumulative':
                from foamflow.base.render.plot_math import cumulativeAlong
                out = frame.copy()
                for c in frame.columns:
                    xs, cum = cumulativeAlong(frame.index.to_numpy(), frame[c].to_numpy())
                    out[c] = pd.Series(cum, index=xs)
                frame = out
            elif name == 'histogram':
                from foamflow.base.render.plot_math import histogramSeries
                column = op.get('column') or (str(frame.columns[0]) if len(frame.columns) else '')
                if column not in frame.columns:
                    raise ValidationError(errors=[_err(f'ops[{i}].column', 'stale_or_missing_reference',
                                                       f'no column {column!r}')])
                bins = op.get('bins', 20)
                if isinstance(bins, bool) or not isinstance(bins, int) or bins < 1:
                    raise ValidationError(errors=[_err(f'ops[{i}].bins', 'out_of_range', 'bins >= 1')])
                centers, counts = histogramSeries(frame[column].dropna().to_numpy(dtype=float), bins)
                frame = pd.DataFrame({f'count({column})': counts}, index=pd.Index(centers, name=column))
                x, xlabel, xdims = column, column, None
            applied.append(dict(op))
        series = tuple(s for s in data.series if s.column in {str(c) for c in frame.columns})
        meta = dict(data.meta, transforms=applied)
        return PlotData(kind=data.kind, frame=frame, x=str(frame.index.name or x), x_label=xlabel,
                        x_dimensions=xdims, series=series, times=data.times, source=data.source,
                        plot_id=data.plot_id, name=data.name, options=dict(data.options), meta=meta)

    # ================================================================== PLT-13
    def export_data(self, data: PlotData, path, *, fmt: str = 'csv') -> Job:
        """``Job[ExportReceipt]``: csv / txt (``_exportPlotData``) or an OpenFOAM
        table of the first series (``profile``, ``_exportProfile``)."""
        ctx = self._guard_job('PLT-13', post_process=False)
        if not isinstance(data, PlotData):
            raise ValidationError(errors=[_err('data', 'type', 'export_data needs a PlotData')])
        if fmt not in DATA_FORMATS:
            raise ValidationError(errors=[_err('fmt', 'enum', f'fmt must be one of {DATA_FORMATS}')])
        if data.frame is None or data.frame.empty:
            raise ValidationError(errors=[_err('data', 'empty_series', 'nothing to export')])
        path = Path(path)
        if not path.parent.is_dir():
            raise NotFoundError(f'no directory {path.parent}', path=str(path))

        async def produce(job):
            if fmt == 'profile':
                from foamflow.base.render.plot_math import writeOpenFoamTable
                column = data.frame.columns[0]
                # T3-21: no nan / inf rows; A4-04: stored solver values
                x, y, comment, _left = plot_builder.profileTable(data.frame, column)
                if not len(x):
                    raise ValidationError(errors=[_err('data', 'empty_series',
                                                       f'{column} has no finite value to export')])
                writeOpenFoamTable(path, x, y, comment=comment)
                columns = (str(column),)
            else:
                _plot_frames.write_frame(data.frame, path, fmt)
                columns = data.columns
            return ExportReceipt(path=path, sha256=_sha256(path), rows=int(len(data.frame)), columns=columns)

        return start_job('PLT-13', ctx, produce, times=(), key=None)

    # ================================================================== PLT-14
    def export_image(self, id_or_data, path, *, fmt: Optional[str] = None, time=None) -> Job:
        """``Job[ExportReceipt]``: the editor's figure (``_buildFigure``) written
        through ``image_export.export`` with the plot's export options."""
        ctx = self._guard_job('PLT-14', post_process=False)
        if fmt is not None and fmt not in IMAGE_FORMATS:
            raise ValidationError(errors=[_err('fmt', 'enum', f'fmt must be one of {IMAGE_FORMATS}')])
        path = Path(path)
        if not path.parent.is_dir():
            raise NotFoundError(f'no directory {path.parent}', path=str(path))
        if isinstance(id_or_data, PlotData):
            data, pending = id_or_data, None
            if data.frame is None or data.frame.empty:
                raise ValidationError(errors=[_err('data', 'empty_series', 'nothing to export')])
            resolutions, opts = None, dict(data.options)
        else:
            kind, name, opts, plot_id = self._spec_of(id_or_data)
            self._require_buildable(kind, opts)
            resolutions = self._resolutions(kind, opts, time)
            data, pending = None, (kind, name, opts, plot_id)
        overlays_spec = self._overlay_sources(opts, time)

        async def produce(job):
            nonlocal data
            if data is None:
                data = await self._build(ctx, *pending, resolutions)
            overlays = []
            for label, source in overlays_spec:
                try:
                    overlays.append((label, source() if callable(source) else await source))
                except ResultsApiError as exc:
                    logger.warning('plots: overlay %s skipped: %s', label, exc)
            from foamflow.base.render import image_export
            spec = export_spec(data, path, fmt=fmt, overlays=overlays)
            fig = _plot_frames.build_figure(data.frame, spec)
            result = image_export.export(spec, fig)
            written = Path(result.paths[0]) if result.paths else path
            return ExportReceipt(path=written, sha256=_sha256(written), rows=int(len(data.frame)),
                                 columns=data.columns)

        return start_job('PLT-14', ctx, produce, times=None if resolutions is None else
                         [r.value for r in resolutions] or None, key=None)

    def _overlay_sources(self, opts, time) -> list:
        """(label, loader) of the experiment file and the compared plot."""
        out = []
        root = Path(self.ctx.case_root)
        if opts.get('exp') == 'true' and opts.get('expf'):
            path = self._case_path(root, opts['expf'])
            out.append(('Experiment', lambda: plot_builder.readXYFile(path)))
        cmp = opts.get('cmp', '')
        if cmp:
            try:
                kind, name, copts, pid = self._spec_of(cmp)
                self._require_buildable(kind, copts)
                res = self._resolutions(kind, copts, time)
            except ResultsApiError as exc:
                logger.warning('plots: compared plot %s skipped: %s', cmp, exc)
            else:
                async def frame(kind=kind, name=name, copts=copts, pid=pid, res=res):
                    return (await self._build(self.ctx, kind, name, copts, pid, res)).frame
                out.append((name, frame()))
        return out

    # ================================================================== PLT-15
    def plan_function_object(self, id, *, data: Optional[PlotData] = None) -> dict:
        """The OpenFOAM 13 ``sets`` function object of a line/curve/wall plot
        (``PlotBuilderMixin.functionObject``).  A wall plot needs ``data`` (a
        PlotData built from it): the set samples the cut the plot found."""
        self._require_case()
        d = self._definition(id)
        kind = API_KIND.get(d.kind)
        if kind not in plot_builder.SAMPLED_KINDS:
            raise UnsupportedError(f'a {kind} plot is not a sampled set', reason='kind', kind=kind)
        opts, errors, _w, _l = normalize_options(kind, {}, dict(defaults_of(kind), **(d.options or {})))
        if errors:
            raise ValidationError(errors=errors)
        quantities = [q for q, _s in series_rows(opts['series'])]
        fields = plot_builder.seriesFields(quantities) or _token_list('fields', opts.get('fields', ''), [])
        if not fields:
            raise ValidationError(errors=[_err('fields', 'required',
                                               'pick at least one field for the function object')])
        name = d.name.strip() or plot_builder.KIND_INFO[kind][1]
        try:   # FA-A70-1: a multi-region case needs the plot's region
            region = plot_builder.functionObjectRegion(opts.get('region', ''), case_regions())
        except ValueError as exc:
            raise ValidationError(errors=[_err('region', 'required', str(exc))]) from exc
        if kind == 'line':
            return plot_builder.setsFunctionObject(
                'line', name, fields, axis=LINE_FO_AXIS[opts['xAxis']],
                start=parse_vec3('point1', opts['point1'], []), end=parse_vec3('point2', opts['point2'], []),
                nPoints=int(opts['samples']), region=region)
        if kind == 'curve':
            from foamflow.base.plot import plot_paths
            pts, _s = plot_paths.curvePoints(parse_points(opts['points'], []), opts['shape'],
                                             int(opts['samples']))
            return plot_builder.setsFunctionObject('curve', name, fields,
                                                   axis=CURVE_FO_AXIS[opts['xAxis']], points=pts,
                                                   region=region)
        points = None
        if isinstance(data, PlotData) and data.plot_id == str(d.uuid):
            by_time = data.meta.get('points') or {}
            if by_time:
                points = by_time[sorted(by_time)[-1]] if len(by_time) > 1 else next(iter(by_time.values()))
        if points is None or len(points) < 2:
            raise ValidationError(errors=[_err('data', 'needs_sample',
                                               'plot the wall first (build_data): the function object '
                                               'samples the cut it found')])
        pts = np.asarray(points, dtype=float)
        diag = float(np.linalg.norm(np.ptp(pts, axis=0)))
        return plot_builder.setsFunctionObject(
            'wall', name, fields, axis='x' if opts['xAxis'] == 'x' else 'distance', points=pts,
            patch=opts['patch'].strip(), maxDistance=max(1e-6, 0.01 * diag), region=region)

    # ================================================================== PLT-16
    def attach_function_object(self, id, *, data: Optional[PlotData] = None) -> OpReceipt:
        """Write the plan into ``system/controlDict`` and the project
        (``UserFunctionObjectsDB`` origin 'plot', owner ``plot:<foName(name)>``)."""
        ctx = self._guard_mutation('PLT-16', post_process=True)
        d = self._definition(id)
        fo = self.plan_function_object(id, data=data)
        root = Path(ctx.case_root)
        prior = self._stored_function_object(d.name)
        before = self._etag(d.uuid)
        with transaction() as tx:
            if prior is not None:
                tx.compensate(lambda: plot_builder.addFunctionObject(root, d.name, prior))
            else:
                tx.compensate(lambda: plot_builder.removeFunctionObject(root, d.name))
            try:
                plot_builder.addFunctionObject(root, d.name, fo)
            except ValueError as exc:
                raise UnsupportedError(f'the function object cannot be written: {exc}',
                                       reason='carrier') from exc
        return self._receipt('PLT-16', d.uuid, before, self._etag(d.uuid), ctx)

    # ================================================================== PLT-17
    def import_curve(self, path, *, mode: str = 'points') -> Job:
        """``Job[PlotData]``: curve points from a CSV/text file or the longest
        open edge of an STL (``mode='points'``), or experiment x/y data
        (``mode='xy'``, ``readXYFile``)."""
        if mode not in ('points', 'xy'):
            raise ValidationError(errors=[_err('mode', 'enum', "mode must be 'points' or 'xy'")])
        path = Path(path)
        if not path.is_file():
            raise NotFoundError(f'no file {path}', path=str(path))
        ctx = self.ctx

        async def produce(job):
            try:
                if mode == 'xy':
                    frame = plot_builder.readXYFile(path)
                    return PlotData(kind='xy-file', frame=frame, x='x', x_label='x', x_dimensions=None,
                                    series=(SeriesMeta(str(frame.columns[0]), str(frame.columns[0]), None,
                                                       'file', None, None, ''),),
                                    times=(), source='file', name=path.stem, meta={'path': str(path)})
                if path.suffix.lower() == '.stl':
                    points = plot_builder.pointsFromStlEdge(path)
                else:
                    points = plot_builder.pointsFromCsv(path)
            except ValueError as exc:
                raise ValidationError(errors=[_err('path', 'malformed', str(exc))]) from exc
            arr = np.asarray(points, dtype=float)
            frame = pd.DataFrame({'x': arr[:, 0], 'y': arr[:, 1], 'z': arr[:, 2]},
                                 index=pd.Index(np.arange(len(arr)), name='i'))
            return PlotData(kind='curve-points', frame=frame, x='i', x_label='point', x_dimensions=None,
                            series=tuple(SeriesMeta(c, c, None, 'file', None, _M, 'm') for c in 'xyz'),
                            times=(), source='file', name=path.stem,
                            options={'points': _points_text(points)}, meta={'path': str(path),
                                                                           'points': [list(p) for p in points]})

        return start_job('PLT-17', ctx, produce, times=(), key=None)


# --------------------------------------------------------------------- module helpers
def _with_component(ref: FieldRef, component: str) -> FieldRef:
    return FieldRef(ref.name, component=component, region=ref.region, phase=ref.phase, source=ref.source,
                    expression_id=ref.expression_id)


def _finite_arg(path, value) -> float:
    errors: list = []
    ok, v = _float_value(path, value, errors)
    if not ok:
        raise ValidationError(errors=errors)
    return v


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def plot_quantity_fields(opts: dict) -> list:
    """Field names a plot's quantities read (``plot_definition.plotQuantityFields``)."""
    return plotQuantityFields(opts)


def export_spec(data: PlotData, path, *, fmt: Optional[str] = None, overlays=()) -> _plot_frames.ExportSpec:
    """``PlotEditor.exportSpec`` from a plot's stored options."""
    opts = dict(defaults_of(data.kind), **data.options) if data.kind in DEFINITION_KIND else dict(data.options)
    kind = data.kind
    fmt = fmt or opts.get('exfmt', 'png')
    rows = series_rows(opts.get('series', ''))
    logy = opts.get('logy') == 'true' or (kind == 'line' and opts.get('logY') == 'true')
    return _plot_frames.ExportSpec(
        path=str(path), fmt=fmt, vector=fmt in ('svg', 'pdf'),
        widthPx=int(float(opts.get('exw', 1600))), heightPx=int(float(opts.get('exh', 900))), dpi=100,
        legend=opts.get('exleg', 'true') == 'true',
        extra={'lineWidth': float(opts.get('exlt', 1.5)), 'marker': opts.get('exmk', ''),
               'xRange': _plot_frames.parse_range(opts.get('exx0'), opts.get('exx1')),
               'yRange': _plot_frames.parse_range(opts.get('exy0'), opts.get('exy1')),
               'fontSize': int(float(opts.get('exfs', 11))), 'logY': logy,
               'yLabel': str(opts.get('yl', '')).strip(), 'xLabel': data.x_label,
               'reverseX': opts.get('revx') == 'true', 'legendLoc': opts.get('legend', 'inside'),
               'grid': opts.get('grid', 'true') == 'true',
               'styles': [] if kind in ('time', 'fft', 'hist') else [s for _q, s in rows],
               'scatter': kind == 'scatter', 'overlays': list(overlays),
               **({'yUnits': units[0]} if len(units := sorted({s.unit for s in data.series if s.unit})) == 1 else {})})   # R5-PLOT-03


SUBAPI = PlotsAPI


# --- P4 PLOT (append): chart kinds, axis controls, statistics, time averaging -------------
# The keys live in ``foamflow.base.plot.plot_chart_options`` (one table for the editor and
# this API); they are merged into the schema here so ``normalize_options`` validates them,
# ``option_schema`` lists them and ``export_spec`` draws with them.
from foamflow.base.plot import plot_chart_options as _chart_options  # noqa: E402

COMMON_DEFAULTS.update(_chart_options.DEFAULTS); KIND_DEFAULTS['hist']['chart'] = 'bar'   # RG-75
COMMON_ENUMS.update(_chart_options.ENUMS)
INT_RANGES.update(_chart_options.INT_RANGES)
BOOL_KEYS = BOOL_KEYS + _chart_options.BOOL_KEYS
OPEN_FLOAT_KEYS = OPEN_FLOAT_KEYS + _chart_options.OPEN_FLOAT_KEYS
_export_spec_base = export_spec


def export_spec(data: PlotData, path, *, fmt: Optional[str] = None, overlays=()) -> _plot_frames.ExportSpec:
    """``PlotEditor.exportSpec`` from a plot's stored options, with the chart and axis keys."""
    spec = _export_spec_base(data, path, fmt=fmt, overlays=overlays)
    opts = dict(defaults_of(data.kind), **data.options) if data.kind in DEFINITION_KIND else dict(data.options)
    spec.extra.update(_chart_options.chartExtra(opts))
    return spec


# --------------------------------------------------------------------- APP_FAULTS G-S6 (step 4 S5 phase 2)
# PlotData back from its JSON form, so a JSON caller can hand results.plots.transform / export_data the
# data results.plots.build_data answered (PlotData.to_json). The form carries no options or meta, so a
# transform history (meta['transforms']) starts afresh. Appended so no register-cited line moves.
def plot_data_from_json(data, path: str = 'data') -> 'PlotData':
    """A ``PlotData`` from ``PlotData.to_json()`` output; a ``PlotData`` is returned as it is."""
    if isinstance(data, PlotData):
        return data
    if not isinstance(data, dict):
        raise ValidationError(errors=[_err(path, 'type', 'plot data is the object results.plots.build_data '
                                                         'answers')])
    missing = [k for k in ('kind', 'x', 'index', 'columns') if k not in data]
    if missing:
        raise ValidationError(errors=[_err(f'{path}.{k}', 'required', f'{k} is required') for k in missing])
    try:
        index = [float(v) for v in data['index']]
        columns = {str(c): [np.nan if v is None else float(v) for v in values]
                   for c, values in dict(data['columns']).items()}
    except (TypeError, ValueError) as e:
        raise ValidationError(errors=[_err(path, 'type', f'index and columns hold numbers ({e})')]) from e
    short = [c for c, values in columns.items() if len(values) != len(index)]
    if short:
        raise ValidationError(errors=[_err(f'{path}.columns.{c}', 'length', 'a column has one value per index '
                                           'entry') for c in short])
    series = []
    for i, s in enumerate(data.get('series') or ()):
        if not isinstance(s, dict) or 'column' not in s:
            raise ValidationError(errors=[_err(f'{path}.series[{i}]', 'type', 'a series names its column')])
        ref = s.get('field')
        if isinstance(ref, dict):
            ref = dict(ref)
            if ref.get('expression_id'):
                ref['expression_id'] = UUID(str(ref['expression_id']))
            ref = FieldRef(**{k: v for k, v in ref.items() if k in FieldRef.__dataclass_fields__})
        dims = s.get('dimensions')
        series.append(SeriesMeta(column=str(s['column']), quantity=str(s.get('quantity') or ''), field=ref,
                                 association=str(s.get('association') or ''), component=s.get('component'),
                                 dimensions=tuple(dims) if dims else None, unit=str(s.get('unit') or ''),
                                 time=str(s.get('time') or '')))
    x = str(data['x'])
    dims = data.get('x_dimensions')
    frame = pd.DataFrame(columns, index=pd.Index(index, name=x))
    return PlotData(kind=str(data['kind']), frame=frame, x=x, x_label=str(data.get('x_label') or x),
                    x_dimensions=tuple(dims) if dims else None, series=tuple(series),
                    times=tuple(data.get('times') or ()), source=str(data.get('source') or 'file'),
                    plot_id=data.get('plot_id'), name=str(data.get('name') or ''))


def _takingPlotDataJson(method):
    """``method`` with its ``data`` given as a PlotData or as its JSON form."""
    import functools

    @functools.wraps(method)
    def call(self, data, *args, **kwargs):
        return method(self, plot_data_from_json(data), *args, **kwargs)
    return call


PlotsAPI.transform = _takingPlotDataJson(PlotsAPI.transform)
PlotsAPI.export_data = _takingPlotDataJson(PlotsAPI.export_data)


# ---------------------------------------------------------------------------
# FF-0281 (step 4 S4, folded onto S5's reader above when api-int 42ddb9b8 was
# merged): the one PlotData JSON reader also takes a wall or curve plot's sampled
# points (``points``: {time: [[x, y, z], ...]}, into ``meta['points']``) and
# ``options`` when given, and refuses a boolean or text where a number belongs;
# ``to_json`` gives the points back, so plan_function_object and
# attach_function_object take the JSON form too.  Appended (FF-H712).
_plot_data_from_json_without_points = plot_data_from_json


def _plot_numbers_are_numbers(data, path: str) -> None:
    index, columns = data.get('index'), data.get('columns')
    cells = [(f'{path}.index[{i}]', v) for i, v in enumerate(index)] if isinstance(index, (list, tuple)) else []
    if isinstance(columns, dict):
        cells += [(f'{path}.columns.{c}[{i}]', v) for c, col in columns.items() if isinstance(col, (list, tuple))
                  for i, v in enumerate(col)]
    bad = [(where, v) for where, v in cells if isinstance(v, (bool, str))]
    if bad:
        raise ValidationError(errors=[_err(where, 'type', f'a number or null, got {type(v).__name__}')
                                      for where, v in bad])


def _plot_data_from_json_with_points(data, path: str = 'data') -> 'PlotData':
    """``plot_data_from_json`` plus ``points`` and ``options`` (FF-0281)."""
    if not isinstance(data, dict):
        return _plot_data_from_json_without_points(data, path)
    _plot_numbers_are_numbers(data, path)
    out = _plot_data_from_json_without_points(data, path)
    meta, options = {}, data.get('options') or {}
    points = data.get('points')
    if points is not None:
        try:
            meta['points'] = {str(t): [[float(c) for c in p] for p in pts] for t, pts in dict(points).items()}
        except (TypeError, ValueError) as e:
            raise ValidationError(errors=[_err(f'{path}.points', 'type', f'{{time: [[x, y, z], ...]}} ({e})')]) from e
    if not isinstance(options, dict):
        raise ValidationError(errors=[_err(f'{path}.options', 'type', 'an object')])
    if meta or options:
        import dataclasses
        out = dataclasses.replace(out, meta=meta, options=dict(options))
    return out


_plot_data_from_json_with_points.__name__ = 'plot_data_from_json'
_plot_data_from_json_with_points.__qualname__ = 'plot_data_from_json'
_plot_data_from_json_with_points.__wrapped__ = _plot_data_from_json_without_points
plot_data_from_json = _plot_data_from_json_with_points

_plot_data_to_json_without_points = PlotData.to_json


def _plot_data_to_json(self) -> dict:
    out = _plot_data_to_json_without_points(self)
    points = self.meta.get('points') if isinstance(self.meta, dict) else None
    if isinstance(points, dict):          # a wall / curve plot's sampled cut, by time
        out['points'] = {str(t): np.asarray(p, dtype=float).tolist() for t, p in points.items()}
    return out


_plot_data_to_json.__name__ = 'to_json'
_plot_data_to_json.__qualname__ = 'PlotData.to_json'
_plot_data_to_json.__wrapped__ = _plot_data_to_json_without_points
PlotData.to_json = _plot_data_to_json


def _takingPlotDataJsonKeyword(method):
    """``method`` with its keyword ``data`` given as a PlotData, its JSON form or None."""
    import functools

    @functools.wraps(method)
    def call(self, *args, data=None, **kwargs):
        return method(self, *args, data=None if data is None else plot_data_from_json(data), **kwargs)
    return call


PlotsAPI.plan_function_object = _takingPlotDataJsonKeyword(PlotsAPI.plan_function_object)
PlotsAPI.attach_function_object = _takingPlotDataJsonKeyword(PlotsAPI.attach_function_object)


# --------------------------------------------------------------------------- FF-0281
# Step 4 S4 phase 2: export_image takes plot data as results.plots.build_data answers
# it (the JSON PlotData), read by the one reader plot_data_from_json, as transform and
# export_data do.  A dict holding 'index' or 'columns' is plot data; any other dict is
# a plot spec, a string a plot uuid.  The figure is still drawn by the one generator
# (_plot_frames.build_figure, tests/test_app_def_plot2_parity.py 2b).
def _isPlotDataJson(value) -> bool:
    return isinstance(value, dict) and ('index' in value or 'columns' in value)


def _takingPlotDataJsonOrSpec(method):
    """``method`` with its ``id_or_data`` given as a plot uuid, a plot spec, a PlotData
    or the PlotData's JSON form."""
    import functools

    @functools.wraps(method)
    def call(self, id_or_data, *args, **kwargs):
        if _isPlotDataJson(id_or_data):
            id_or_data = plot_data_from_json(id_or_data)
        return method(self, id_or_data, *args, **kwargs)
    return call


PlotsAPI.export_image = _takingPlotDataJsonOrSpec(PlotsAPI.export_image)


def _readerContext():
    from foamflow.base.render.time_cache import readerContext
    return readerContext()


def _with_first_wall(kind, options) -> dict:
    """RG-73: a wall plot made without a wall starts on the case's first wall, as in the window."""
    options = dict(options or {})
    if kind != 'wall' or 'patch' in options:
        return options
    try:
        from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
        rows = BoundaryDB.getBoundaryConditionsByType(BoundaryType.WALL)
        return dict(options, patch=str(rows[0][1])) if rows else options
    except Exception:   # noqa: BLE001 - no project: the wall stays to be chosen
        return options


def _with_kind_chart(old, new, base) -> dict:
    """RG-75: a chart style still at the old kind's own default follows the new kind's (bars for a histogram)."""
    if base.get('chart') == defaults_of(old).get('chart'):
        base = {k: v for k, v in base.items() if k != 'chart'}
    return dict(defaults_of(new), **base)
