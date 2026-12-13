# -*- coding: utf-8 -*-
"""``monitoring.metrics.get``: run metrics by value from the solver log and the
case folder (no window): per time step deltaT, Courant number (mean, max) and
interface Courant number per region, time-step continuity errors (sum local,
global, cumulative) per region, ExecutionTime and ClockTime; the current
solve time, the start and end time of ``system/controlDict``, the fraction
done, the latest written time (case root, or ``processor0`` of a decomposed
case), the solver, its process count and whether the log reached ``End``.

Lists are aligned with ``steps.time`` (null where a step has no value).
``delta_t`` is the logged ``deltaT`` when the solver writes one (adjustable
time step), else the difference from the previous step's time (a fixed step;
``delta_t_logged`` says which).
"""
from __future__ import annotations

from ..operations import Operation
from . import casepath as C
from . import logparse as L

FAMILY = 'monitoring'


def _pair(values: dict, region: str):
    v = values.get(region)
    return (None, None) if v is None else (C.num(v[0]), C.num(v[1]))


def from_log(log: L.SolverLog, *, since_time=None, since_row=None, max_rows=10000) -> dict:
    start = log.index_after(since_time, since_row)
    stop = min(len(log.steps), start + max_rows)
    steps = log.steps[start:stop]
    regions = list(log.regions) or ['']
    time, dt, dt_logged, exe, clock, outer = [], [], [], [], [], []
    courant = {r: {'mean': [], 'max': []} for r in regions}
    interface = {r: {'mean': [], 'max': []} for r in regions}
    continuity = {r: {'sum_local': [], 'global': [], 'cumulative': []} for r in regions}
    any_interface = set()
    for i, step in enumerate(steps, start=start):
        time.append(step.time)
        if step.delta_t is not None:
            dt.append(C.num(step.delta_t))
            dt_logged.append(True)
        else:
            prev = log.steps[i - 1].time if i > 0 else None
            dt.append(None if prev is None or log.mode == 'steady' else C.num(step.time - prev))
            dt_logged.append(False)
        exe.append(C.num(step.execution_time))
        clock.append(C.num(step.clock_time))
        outer.append(step.outer_iterations)
        for r in regions:
            mean, mx = _pair(step.courant, r)
            courant[r]['mean'].append(mean)
            courant[r]['max'].append(mx)
            mean, mx = _pair(step.interface_courant, r)
            interface[r]['mean'].append(mean)
            interface[r]['max'].append(mx)
            if r in step.interface_courant:
                any_interface.add(r)
            c = step.continuity.get(r)
            for k, j in (('sum_local', 0), ('global', 1), ('cumulative', 2)):
                continuity[r][k].append(None if c is None else C.num(c[j]))
    courant = {r: v for r, v in courant.items() if any(x is not None for x in v['max'])}
    continuity = {r: v for r, v in continuity.items() if any(x is not None for x in v['sum_local'])}
    interface = {r: v for r, v in interface.items() if r in any_interface}
    last = log.steps[-1] if log.steps else None
    latest = None
    if last is not None:
        maxima = [C.num(v[1]) for v in last.courant.values() if C.num(v[1]) is not None]
        latest = {'time': last.time, 'delta_t': C.num(last.delta_t), 'courant_max': max(maxima) if maxima else None,
                  'courant': {r: {'mean': C.num(v[0]), 'max': C.num(v[1])} for r, v in last.courant.items()},
                  'continuity': {r: {'sum_local': C.num(v[0]), 'global': C.num(v[1]), 'cumulative': C.num(v[2])}
                                 for r, v in last.continuity.items()},
                  'execution_time': C.num(last.execution_time), 'clock_time': C.num(last.clock_time),
                  'complete': last.closed}
    return {'path': str(log.path) if log.path else None, 'solver': log.solver, 'n_procs': log.n_procs,
            'mode': log.mode, 'regions': list(log.regions), 'ended': log.ended,
            'steps': {'time': time, 'delta_t': dt, 'delta_t_logged': dt_logged, 'execution_time': exe,
                      'clock_time': clock, 'outer_iterations': outer},
            'courant': courant, 'interface_courant': interface, 'continuity': continuity, 'latest': latest,
            'current_time': last.time if last is not None else None,
            'first_row': start, 'next_row': stop, 'rows': stop - start, 'total_rows': len(log.steps),
            'truncated': stop < len(log.steps), 'log_lines': log.lines}


def metrics_get(path=None, log_path=None, since_time=None, since_row=None, max_rows=10000) -> dict:
    C.check_window(since_time, since_row, max_rows)
    case = C.case_folder(path)
    log = C.log_file(case, log_path)
    if log is None:
        out = from_log(L.SolverLog(), since_time=since_time, since_row=since_row, max_rows=max_rows)
        out['path'] = None
    else:
        out = from_log(L.parsed(log), since_time=since_time, since_row=since_row, max_rows=max_rows)
    start_time = L.number(L.control_dict_value(case, 'startTime'))
    end_time = L.number(L.control_dict_value(case, 'endTime'))
    start_time, end_time = C.num(start_time), C.num(end_time)
    written = L.written_times(case)
    times = written['case'] + written['processor']
    current = out['current_time']
    fraction = None
    if current is not None and start_time is not None and end_time is not None and end_time > start_time:
        fraction = max(0.0, min(1.0, (current - start_time) / (end_time - start_time)))
    out.update({'start_time': start_time, 'end_time': end_time, 'stop_at': L.control_dict_value(case, 'stopAt'),
                'fraction_done': fraction, 'latest_written_time': max(times) if times else None,
                'n_processor_dirs': written['n_processors'],
                'parallel': bool((out['n_procs'] or 1) > 1 or written['n_processors'] > 0),
                'case': str(case)})
    return out


_NUMS = {'type': 'array', 'items': {'type': ['number', 'null']}}
RESULT_SCHEMA = {
    'type': 'object',
    'required': ['path', 'solver', 'n_procs', 'mode', 'regions', 'ended', 'steps', 'courant', 'interface_courant',
                 'continuity', 'latest', 'current_time', 'start_time', 'end_time', 'fraction_done',
                 'latest_written_time', 'parallel', 'first_row', 'next_row', 'rows', 'total_rows', 'truncated'],
    'properties': {
        'path': {'type': ['string', 'null'], 'description': 'the log read (null: none yet)'},
        'case': {'type': 'string'},
        'solver': {'type': 'string', 'description': "the log's Exec line (foamRun -solver fluid, ...)"},
        'n_procs': {'type': ['integer', 'null'], 'description': "the log's nProcs (null: not written yet)"},
        'parallel': {'type': 'boolean'}, 'n_processor_dirs': {'type': 'integer'},
        'mode': {'type': 'string', 'description': "'steady', 'transient' or ''"},
        'regions': {'type': 'array', 'items': {'type': 'string'}},
        'ended': {'type': 'boolean', 'description': "the log's last step is followed by End"},
        'steps': {'type': 'object', 'properties': {
            'time': {'type': 'array', 'items': {'type': 'number'}}, 'delta_t': _NUMS,
            'delta_t_logged': {'type': 'array', 'items': {'type': 'boolean'}},
            'execution_time': _NUMS, 'clock_time': _NUMS,
            'outer_iterations': {'type': 'array', 'items': {'type': 'integer'}}}},
        'courant': {'type': 'object', 'description': "region ('' single) -> {mean: [..], max: [..]}"},
        'interface_courant': {'type': 'object', 'description': 'region -> {mean, max} (interface-capturing runs)'},
        'continuity': {'type': 'object', 'description': 'region -> {sum_local, global, cumulative}'},
        'latest': {'type': ['object', 'null'], 'description': 'the last step of the whole log'},
        'current_time': {'type': ['number', 'null']}, 'start_time': {'type': ['number', 'null']},
        'end_time': {'type': ['number', 'null']}, 'stop_at': {'type': ['string', 'null']},
        'fraction_done': {'type': ['number', 'null']}, 'latest_written_time': {'type': ['number', 'null']},
        'first_row': {'type': 'integer'}, 'next_row': {'type': 'integer'}, 'rows': {'type': 'integer'},
        'total_rows': {'type': 'integer'}, 'truncated': {'type': 'boolean'}, 'log_lines': {'type': 'integer'}}}


def operations() -> list:
    return [Operation(
        'monitoring.metrics.get', FAMILY, metrics_get,
        (C.PATH_PARAM, C.LOG_PARAM, C.SINCE_TIME, C.SINCE_ROW, C.MAX_ROWS_PARAM),
        result='object', result_schema=RESULT_SCHEMA,
        errors=('validation_failed', 'no_case', 'internal_error'),
        description='Run metrics by value from the solver log and the case folder: per time step deltaT, '
                    'Courant number (mean, max) and continuity errors per region, execution and clock time; '
                    'current, start and end time, fraction done, latest written time. Incremental with '
                    'since_time / since_row. No window needed.',
        reads=True, writes=False, needs_case=False, source='foamflow.commands.monitoring.metrics')]


__all__ = ['operations', 'metrics_get', 'from_log']


# ---------------------------------------------------------------------------- defect stage (tail, cited lines keep their place)
_metrics_without_configured_step = metrics_get


def metrics_get(path=None, log_path=None, since_time=None, since_row=None, max_rows=10000) -> dict:  # noqa: F811
    """FF-0264: the first step of a fixed-step transient log (no deltaT line
    at all; an adjustable run's first step stays null) has no previous
    time and no logged deltaT; its ``delta_t`` is the configured
    ``system/controlDict`` deltaT (``delta_t_logged`` stays false)."""
    out = _metrics_without_configured_step(path, log_path, since_time, since_row, max_rows)
    steps = out['steps']
    if out['first_row'] == 0 and steps['time'] and out['mode'] != 'steady' \
            and steps['delta_t'][0] is None and not any(steps['delta_t_logged'])             and (out['latest'] or {}).get('delta_t') is None:          # a fixed step: the log has no deltaT line
        configured = C.num(L.number(L.control_dict_value(C.case_folder(path), 'deltaT')))
        if configured is not None:
            steps['delta_t'][0] = configured
    return out


metrics_get.__wrapped__ = _metrics_without_configured_step
