# -*- coding: utf-8 -*-
"""``monitoring.residuals.get``: solver residuals by value, read from the case
files (no window, no residual dock).

Two sources:

* ``log`` -- the solver log (:mod:`.logparse`): per time step, region and
  field the initial residual (first solve of the step), the final residual
  (last solve), the iterations (summed over the step's solves) and the
  number of solves; ``per_solve`` adds every solve with its outer (PIMPLE)
  iteration. Multi-region runs are labelled by the region prefix OpenFOAM 13
  writes on each line.
* ``files`` -- the residual function-object output under ``postProcessing``:
  v13 ``residuals`` (``[<region>/]<name>/<start time>/residuals.dat``: the
  initial residual only, ``N/A`` when the field was not solved) and
  ``solverInfo`` (``_initial``, ``_final``, ``_iters`` columns). Restart
  segments are folded (a later segment replaces the rows from its first time
  on).

``auto`` reads the log when there is one (it has final residuals and
iterations), else the files.
"""
from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Optional

from ..operations import Operation, Param
from . import casepath as C
from . import logparse as L

FAMILY = 'monitoring'
SOURCES = ('auto', 'log', 'files')


def _key(region: str, field: str) -> str:
    return f'{region}:{field}' if region else field


def _wanted(regions, fields):
    regions = None if regions is None else {str(r) for r in regions}
    fields = None if fields is None else {str(f) for f in fields}

    def ok(region, field):
        return (regions is None or region in regions) and (fields is None or field in fields)
    return ok


# --------------------------------------------------------------------- from the log
def from_log(log: L.SolverLog, *, regions=None, fields=None, since_time=None, since_row=None,
             max_rows=10000, per_solve=False) -> dict:
    ok = _wanted(regions, fields)
    start = log.index_after(since_time, since_row)
    stop = min(len(log.steps), start + max_rows)
    series: dict = {}
    solves = []
    nonfinite = 0
    for step in log.steps[start:stop]:
        for (region, field), r in step.residuals().items():
            if not ok(region, field):
                continue
            s = series.get(_key(region, field))
            if s is None:
                s = series[_key(region, field)] = {'region': region, 'field': field, 'time': [], 'initial': [],
                                                   'final': [], 'iterations': [], 'solves': []}
            s['time'].append(step.time)
            s['initial'].append(C.num(r['initial']))
            s['final'].append(C.num(r['final']))
            s['iterations'].append(r['iterations'])
            s['solves'].append(r['solves'])
            nonfinite += (not math.isfinite(r['initial'])) + (not math.isfinite(r['final']))
        if per_solve:
            for sv in step.solves:
                if ok(sv.region, sv.field):
                    solves.append({'time': step.time, 'region': sv.region, 'field': sv.field, 'solver': sv.solver,
                                   'outer_iteration': sv.outer, 'initial': C.num(sv.initial),
                                   'final': C.num(sv.final), 'iterations': sv.iterations, 'line': sv.line})
    out = {'source': 'log', 'path': str(log.path) if log.path else None, 'mode': log.mode,
           'regions': [r for r in log.regions], 'series': series,
           'first_row': start, 'next_row': stop, 'rows': stop - start, 'total_rows': len(log.steps),
           'truncated': stop < len(log.steps),
           'last_time': log.steps[stop - 1].time if stop > start else None,
           'nonfinite': nonfinite, 'files': []}
    if per_solve:
        out['per_solve'] = solves
    return out


# --------------------------------------------------------------------- from the function-object files
_DAT_NAMES = ('residuals.dat', 'solverInfo.dat')
_SOLVER_INFO = re.compile(r'^solverInfo(?:_\d+(?:\.\d+)?)?\.dat$')


def residual_files(case: Path) -> list:
    """[(region, function name, start time, path)] of every residual output file."""
    pp = case / 'postProcessing'
    if not pp.is_dir():
        return []
    out = []
    for path in list(pp.glob('*/*/*.dat')) + list(pp.glob('*/*/*/*.dat')):
        if not (path.name == 'residuals.dat' or _SOLVER_INFO.match(path.name)):
            continue
        rel = path.relative_to(pp).parts
        try:
            start = float(rel[-2])
        except ValueError:
            continue
        region, fn = (rel[0], rel[1]) if len(rel) == 4 else ('', rel[0])
        out.append((region, fn, start, path))
    return sorted(out, key=lambda t: (t[0], t[1], t[2], t[3].name))


def _value(text: str) -> Optional[float]:
    if text in ('N/A', 'n/a'):
        return None
    return L.number(text)


def read_dat(path: Path) -> tuple:
    """(header, rows) of one residual output file; rows are lists of text cells."""
    header, rows = [], []
    with open(path, 'r', encoding='utf-8', errors='ignore') as f:
        for line in f:
            if line.startswith('#'):
                names = line[1:].split()
                if names and names[0] == 'Time':
                    header = names
                continue
            cells = line.split()
            if cells and header:
                rows.append(cells)
    return header, rows


def _segment_columns(header: list, rows: list) -> dict:
    """field -> {'time': [...], 'initial': [...], 'final': [...] | None, 'iterations': [...] | None}."""
    cols = {}
    esi = any(h.endswith('_initial') for h in header[1:])
    index = {h: i for i, h in enumerate(header)}
    times = []
    for cells in rows:
        try:
            times.append(float(cells[0]))
        except (ValueError, IndexError):
            times.append(None)
    if esi:
        names = [h[:-len('_initial')] for h in header[1:] if h.endswith('_initial')]
        for name in names:
            ii, fi, ni = index.get(name + '_initial'), index.get(name + '_final'), index.get(name + '_iters')
            cols[name] = {'time': [], 'initial': [], 'final': [] if fi is not None else None,
                          'iterations': [] if ni is not None else None}
            for t, cells in zip(times, rows):
                if t is None or len(cells) <= ii:
                    continue
                c = cols[name]
                c['time'].append(t)
                c['initial'].append(_value(cells[ii]))
                if fi is not None:
                    c['final'].append(_value(cells[fi]) if len(cells) > fi else None)
                if ni is not None:
                    try:
                        c['iterations'].append(int(float(cells[ni])) if len(cells) > ni else None)
                    except ValueError:
                        c['iterations'].append(None)
    else:
        for i, name in enumerate(header[1:], start=1):
            cols[name] = {'time': [], 'initial': [], 'final': None, 'iterations': None}
            for t, cells in zip(times, rows):
                if t is None or len(cells) <= i:
                    continue
                cols[name]['time'].append(t)
                cols[name]['initial'].append(_value(cells[i]))
    return cols


def from_files(case: Path, *, regions=None, fields=None, since_time=None, since_row=None,
               max_rows=10000) -> dict:
    ok = _wanted(regions, fields)
    folded: dict = {}                         # (region, field) -> {'time', 'initial', 'final', 'iterations'}
    files = residual_files(case)
    for region, _fn, _start, path in files:
        header, rows = read_dat(path)
        for field, c in _segment_columns(header, rows).items():
            if not ok(region, field):
                continue
            key = (region, field)
            prev = folded.get(key)
            if prev is None:
                folded[key] = c
            elif c['time']:
                # a restart segment replaces the earlier rows from its first time on
                keep = [i for i, t in enumerate(prev['time']) if t < c['time'][0]]
                merged = {}
                for k in ('time', 'initial', 'final', 'iterations'):
                    a = None if prev[k] is None else [prev[k][i] for i in keep]
                    b = c[k]
                    merged[k] = None if (a is None and b is None) else \
                        (a if a is not None else [None] * len(keep)) + (b if b is not None else [None] * len(c['time']))
                folded[key] = merged
    all_times = sorted({t for c in folded.values() for t in c['time']})
    start = 0
    if since_row is not None:
        start = int(since_row)
    if since_time is not None:
        while start < len(all_times) and not all_times[start] > float(since_time):
            start += 1
    stop = min(len(all_times), start + max_rows)
    window = set(all_times[start:stop])
    series = {}
    nonfinite = 0
    for (region, field), c in sorted(folded.items()):
        idx = [i for i, t in enumerate(c['time']) if t in window]
        if not idx:
            continue
        s = {'region': region, 'field': field, 'time': [c['time'][i] for i in idx]}
        for k in ('initial', 'final', 'iterations'):
            v = c[k]
            if v is None:
                s[k] = None
                continue
            vals = [v[i] for i in idx]
            if k != 'iterations':
                nonfinite += sum(1 for x in vals if x is not None and not math.isfinite(x))
                vals = [C.num(x) for x in vals]
            s[k] = vals
        s['solves'] = None
        series[_key(region, field)] = s
    found_regions = sorted({r for r, _f in folded})
    return {'source': 'files', 'path': str(case / 'postProcessing'), 'mode': '', 'regions': found_regions,
            'series': series, 'first_row': start, 'next_row': stop, 'rows': stop - start,
            'total_rows': len(all_times), 'truncated': stop < len(all_times),
            'last_time': all_times[stop - 1] if stop > start else None, 'nonfinite': nonfinite,
            'files': [str(p) for *_x, p in files]}


# --------------------------------------------------------------------- the operation
def residuals_get(path=None, log_path=None, source='auto', regions=None, fields=None, since_time=None,
                  since_row=None, max_rows=10000, per_solve=False) -> dict:
    C.check_window(since_time, since_row, max_rows)
    case = C.case_folder(path)
    log = C.log_file(case, log_path) if source in ('auto', 'log') else None
    if source == 'log' and log is None:
        C.refuse('source', 'not_applicable', 'the case has no solver log')
    window = dict(regions=regions, fields=fields, since_time=since_time, since_row=since_row, max_rows=max_rows)
    if log is not None:
        return from_log(L.parsed(log), per_solve=per_solve, **window)
    out = from_files(case, **window)
    if per_solve:
        out['per_solve'] = []
    return out


SERIES_SCHEMA = {
    'type': 'object', 'required': ['region', 'field', 'time', 'initial', 'final', 'iterations', 'solves'],
    'properties': {
        'region': {'type': 'string', 'description': "'' for a single-region case"},
        'field': {'type': 'string', 'description': 'the solved field or component (Ux, p_rgh, e, ...)'},
        'time': {'type': 'array', 'items': {'type': 'number'}, 'description': 'solve time (iteration when steady)'},
        'initial': {'type': 'array', 'items': {'type': ['number', 'null']},
                    'description': 'initial residual of the first solve of the step (null: not a number)'},
        'final': {'type': ['array', 'null'], 'items': {'type': ['number', 'null']},
                  'description': 'final residual of the last solve of the step (null: the source has none)'},
        'iterations': {'type': ['array', 'null'], 'items': {'type': ['integer', 'null']},
                       'description': 'linear-solver iterations summed over the step'},
        'solves': {'type': ['array', 'null'], 'items': {'type': 'integer'},
                   'description': 'how many times the field was solved in the step'}}}
RESULT_SCHEMA = {
    'type': 'object',
    'required': ['source', 'path', 'regions', 'series', 'first_row', 'next_row', 'rows', 'total_rows',
                 'truncated', 'last_time', 'nonfinite'],
    'properties': {
        'source': {'type': 'string', 'enum': ['log', 'files']},
        'path': {'type': ['string', 'null'], 'description': 'the log read, or the postProcessing folder'},
        'mode': {'type': 'string', 'description': "'steady', 'transient' or '' (not stated)"},
        'regions': {'type': 'array', 'items': {'type': 'string'}},
        'series': {'type': 'object', 'additionalProperties': SERIES_SCHEMA,
                   'description': "one entry per 'region:field' ('field' when single-region)"},
        'per_solve': {'type': 'array', 'items': {'type': 'object'},
                      'description': 'with per_solve: every solve {time, region, field, solver, outer_iteration, '
                                     'initial, final, iterations, line}'},
        'first_row': {'type': 'integer'}, 'next_row': {'type': 'integer',
                                                       'description': 'give it as since_row to read on'},
        'rows': {'type': 'integer'}, 'total_rows': {'type': 'integer'}, 'truncated': {'type': 'boolean'},
        'last_time': {'type': ['number', 'null']},
        'nonfinite': {'type': 'integer', 'description': 'residual values that were nan or inf (returned as null)'},
        'files': {'type': 'array', 'items': {'type': 'string'}}}}


def operations() -> list:
    return [Operation(
        'monitoring.residuals.get', FAMILY, residuals_get,
        (C.PATH_PARAM, C.LOG_PARAM,
         Param('source', 'string', required=False, default='auto', choices=SOURCES,
               description="where to read: 'log' (initial, final, iterations), 'files' (the residual "
                           "function-object output), 'auto' (the log when there is one)"),
         Param('regions', 'array', required=False, default=None, nullable=True,
               schema={'type': ['array', 'null'], 'items': {'type': 'string'}},
               description="only these regions ('' is the single region; null: all)"),
         Param('fields', 'array', required=False, default=None, nullable=True,
               schema={'type': ['array', 'null'], 'items': {'type': 'string'}},
               description='only these fields or components (null: all)'),
         C.SINCE_TIME, C.SINCE_ROW, C.MAX_ROWS_PARAM,
         Param('per_solve', 'boolean', required=False, default=False,
               description='also list every solve with its outer (PIMPLE) iteration (log only)')),
        result='object', result_schema=RESULT_SCHEMA,
        errors=('validation_failed', 'no_case', 'internal_error'),
        description='Residuals by value from the case files: per region and field, per time step, the initial '
                    'and final residual and the iterations, from the solver log or the residual '
                    'function-object output; incremental with since_time / since_row. No window needed.',
        reads=True, writes=False, needs_case=False, source='foamflow.commands.monitoring.residuals')]


__all__ = ['operations', 'residuals_get', 'from_log', 'from_files', 'residual_files', 'read_dat']
