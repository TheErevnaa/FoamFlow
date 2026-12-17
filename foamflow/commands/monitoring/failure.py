# -*- coding: utf-8 -*-
"""How the last (or current) run ended, and the signs of divergence, by value
(no window).

``monitoring.failure.get``: ended or not, the exit code, the failure kind
matched in the log tail, the failure text and a log excerpt.

* exit code: the WSL wrapper's sidecar ``.foamflow_solver.exit_code`` while
  it exists; once the window's run monitor has read it (and the facade has
  removed the sidecars) ``case_manager`` keeps it in
  ``.foamflow_solver.last_exit_code`` (carried through by this sub-stream).
  A last-exit file older than the log belongs to an earlier run and is not
  used. A run not started through WSL has no exit code (null).
* kinds, the first cause in this order: ``foam_fatal_io_error``,
  ``foam_fatal_error``, ``floating_point_exception``, ``segmentation_fault``,
  ``mpi_abort``, ``killed`` (exit code 137/143 or a signal 9/15 text),
  ``stopped_by_user`` (the window's run state STOPPED/STOPPING, or
  ``stopAt writeNow|noWriteNow`` left in ``system/controlDict`` by a
  graceful stop and the log reached ``End``), ``nonzero_exit`` (an exit code
  other than 0 and no text matched).

``monitoring.divergence.get``: counts and last occurrences of non-finite
numbers (nan/inf), of non-finite residuals, of ``bounding`` lines (per
field), and of time steps whose continuity error (sum local) is not finite or
above ``continuity_limit``; counts can start at ``since_line``.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from ..operations import Operation, Param
from . import casepath as C
from . import logparse as L

FAMILY = 'monitoring'

SOLVER_EXIT_FILE = '.foamflow_solver.exit_code'      # foamflow_core.run.SOLVER_EXIT_FILE
SOLVER_PID_FILE = '.foamflow_solver.pid'
LAST_EXIT_FILE = '.foamflow_solver.last_exit_code'   # written by case_manager (MONa)
KILL_CODES = {137: 'SIGKILL', 143: 'SIGTERM', -9: 'SIGKILL', -15: 'SIGTERM'}
MAX_TAIL_LINES = 1000

KINDS = ('foam_fatal_io_error', 'foam_fatal_error', 'floating_point_exception', 'segmentation_fault',
         'mpi_abort', 'killed', 'stopped_by_user', 'nonzero_exit')
FAILED_KINDS = frozenset(KINDS) - {'stopped_by_user'}

SIGNATURES = (
    ('foam_fatal_io_error', re.compile(r'FOAM FATAL IO ERROR')),
    ('foam_fatal_error', re.compile(r'FOAM FATAL ERROR')),
    # case-sensitive: the log header's 'sigFpe : Enabling floating point exception trapping' is no failure
    ('floating_point_exception', re.compile(r'Floating point exception|sigFpe::sigHandler')),
    ('segmentation_fault', re.compile(r'Segmentation fault|sigSegv::sigHandler')),
    ('mpi_abort', re.compile(r'MPI_ABORT was invoked|MPI_Abort|mpirun has exited due to process rank|'
                             r'mpirun noticed that process rank|prterun noticed that process rank')),
    ('killed', re.compile(r'^\s*Killed\b|exited on signal (?:9|15)\b|signal 9 \(Killed\)|'
                          r'signal 15 \(Terminated\)|^\s*Terminated\s*$', re.MULTILINE)),
)
_STACK_START = re.compile(r'^#0\s+Foam::error::printStack')
_TEXT_END = re.compile(r'^\s*FOAM (?:exiting|aborting)\b')


def _read_int(path: Path) -> Optional[int]:
    try:
        return int(path.read_text(encoding='utf-8', errors='ignore').strip())
    except (OSError, ValueError):
        return None


def exit_code(case: Path, log: Optional[Path]) -> tuple:
    """(code, source) of the last run: 'sidecar', 'last_exit_file' or None."""
    code = _read_int(case / SOLVER_EXIT_FILE)
    if code is not None:
        return code, 'sidecar'
    last = case / LAST_EXIT_FILE
    code = _read_int(last)
    if code is None:
        return None, None
    if log is not None:
        try:
            if last.stat().st_mtime + 2.0 < log.stat().st_mtime:
                return None, None            # a later run wrote the log: the code is an earlier run's
        except OSError:
            pass
    return code, 'last_exit_file'


def _running(case: Path, open_case: bool) -> Optional[bool]:
    """True / False when known, None when this process cannot tell."""
    from .. import run_state
    if open_case and run_state.facade() is not None:
        return bool(run_state.solver_running() or run_state.solver_active())
    if (case / SOLVER_EXIT_FILE).is_file():
        return False
    return None


def _failure_text(lines: list, index: int, kind: str) -> str:
    start = index
    if kind in ('floating_point_exception', 'segmentation_fault'):
        for j in range(index, max(-1, index - 4), -1):
            if _STACK_START.match(lines[j]):
                start = j
                break
    elif kind.startswith('foam_fatal'):
        start = max(0, index)
    out = []
    for line in lines[start:start + 40]:
        out.append(line)
        if _TEXT_END.match(line):
            break
    return '\n'.join(out).strip()[:4000]


def scan(text: str) -> Optional[tuple]:
    """(kind, line index, text) of the first cause found in ``text``, or None."""
    lines = text.split('\n')
    for kind, regex in SIGNATURES:
        for i, line in enumerate(lines):
            if regex.search(line):
                return kind, i, _failure_text(lines, i, kind)
    return None


def _excerpt(path: Path, tail_lines: int, total: Optional[int] = None) -> dict:
    text, _cut = L.read_tail(path)
    lines = text.split('\n')
    if lines and lines[-1] == '':
        lines.pop()
    lines = lines[-tail_lines:] if tail_lines else []
    if total is None:
        total = L.count_lines(path)
        if path.stat().st_size and not text.endswith('\n'):
            total += 1                       # a last line without its newline yet
    return {'path': str(path), 'from_line': max(0, total - len(lines)), 'end_line': total, 'lines': lines}


def failure_get(path=None, log_path=None, tail_lines=40) -> dict:
    if not 0 <= tail_lines <= MAX_TAIL_LINES:
        C.refuse('tail_lines', 'out_of_range', f'tail_lines must be from 0 to {MAX_TAIL_LINES}')
    case = C.case_folder(path)
    open_case = path is None
    log = C.log_file(case, log_path)
    from .. import run_state
    state = run_state.run_state() if open_case else None
    running = _running(case, open_case)
    code, code_source = exit_code(case, log)

    found = None
    found_path = None
    for p in [x for x in (log, L.stderr_log(case, log)) if x is not None]:
        text, _cut = L.read_tail(p)
        hit = scan(text)
        if hit is not None and (found is None or KINDS.index(hit[0]) < KINDS.index(found[0])):
            found, found_path = hit, p
    log_state = L.parsed(log) if log is not None else None
    ended_normally = bool(log_state is not None and log_state.ended)

    kind, text = (found[0], found[2]) if found else (None, '')
    if kind is None and code in KILL_CODES:
        kind, text = 'killed', f'exit code {code} ({KILL_CODES[code]})'
    if kind is None and state in ('STOPPED', 'STOPPING'):
        kind, text = 'stopped_by_user', f'run state {state}'
    if kind is None and ended_normally and (L.control_dict_value(case, 'stopAt') or '') in ('writeNow', 'noWriteNow'):
        kind, text = 'stopped_by_user', 'stopAt ' + L.control_dict_value(case, 'stopAt') + ' in system/controlDict'
    if kind is None and code not in (None, 0):
        kind, text = 'nonzero_exit', f'exit code {code}'
    if kind == 'killed' and state == 'STOPPED':
        text = (text + '\n' if text else '') + 'run state STOPPED (the window\'s Kill)'

    if running is None:
        running = False if (code is not None or ended_normally or kind is not None) else None
    ended = running is False and log is not None
    failed = kind in FAILED_KINDS
    excerpt_path = found_path or log
    return {'case': str(case), 'log_path': str(log) if log else None, 'ran': log is not None,
            'running': running, 'ended': ended, 'ended_normally': ended_normally and not failed,
            'run_state': state, 'exit_code': code, 'exit_code_source': code_source,
            'failed': failed, 'kind': kind, 'failure_text': text,
            'failure_log': str(found_path) if found_path else None,
            'excerpt': _excerpt(excerpt_path, tail_lines) if excerpt_path is not None else None}


def divergence_get(path=None, log_path=None, since_line=0, continuity_limit=1.0) -> dict:
    if since_line < 0:
        C.refuse('since_line', 'out_of_range', 'since_line must be 0 or more')
    if not continuity_limit > 0:
        C.refuse('continuity_limit', 'out_of_range', 'continuity_limit must be above 0')
    case = C.case_folder(path)
    log_file = C.log_file(case, log_path)
    log = L.parsed(log_file) if log_file is not None else L.SolverLog()
    blow = L.Sign()
    max_local, last_local = None, None
    for step in log.steps:
        for region, (local, glob, cum) in step.continuity.items():
            if L.finite(local):
                max_local = abs(local) if max_local is None else max(max_local, abs(local))
            last_local = local
            if not L.finite(local) or abs(local) > continuity_limit:
                blow.add(step.line, step.time, region, f'time step continuity errors : sum local = {local}',
                         sum_local=C.num(local), cumulative=C.num(cum))
    max_courant = None
    for step in log.steps:
        for _mean, mx in step.courant.values():
            if L.finite(mx):
                max_courant = mx if max_courant is None else max(max_courant, mx)

    def sign(s: L.Sign) -> dict:
        last = s.last if (s.last is not None and s.last['line'] >= since_line) else None
        if last is not None:
            last = {k: (C.num(v) if isinstance(v, float) else v) for k, v in last.items()}
        return {'count': s.count(since_line), 'last': last}

    out = {'case': str(case), 'log_path': str(log_file) if log_file else None, 'log_lines': log.lines,
           'since_line': since_line, 'nonfinite': sign(log.nonfinite),
           'nonfinite_residuals': sign(log.nonfinite_residuals), 'bounding': sign(log.bounding),
           'continuity': dict(sign(blow), limit=continuity_limit, max_sum_local=C.num(max_local),
                              last_sum_local=C.num(last_local)),
           'max_courant': C.num(max_courant)}
    out['bounding']['by_field'] = dict(log.bounding_by_field)
    out['diverging'] = bool(out['nonfinite_residuals']['count'] or out['continuity']['count']
                            or out['nonfinite']['count'])
    return out


_LAST = {'type': ['object', 'null'], 'description': '{line, time, region, text, ...} of the last occurrence'}
_SIGN = {'type': 'object', 'required': ['count', 'last'],
         'properties': {'count': {'type': 'integer'}, 'last': _LAST}}
FAILURE_SCHEMA = {
    'type': 'object',
    'required': ['case', 'log_path', 'ran', 'running', 'ended', 'ended_normally', 'run_state', 'exit_code',
                 'exit_code_source', 'failed', 'kind', 'failure_text', 'excerpt'],
    'properties': {
        'case': {'type': 'string'}, 'log_path': {'type': ['string', 'null']},
        'ran': {'type': 'boolean', 'description': 'a solver log exists'},
        'running': {'type': ['boolean', 'null'], 'description': 'null: this process cannot tell'},
        'ended': {'type': 'boolean'},
        'ended_normally': {'type': 'boolean', 'description': 'the log reached End and nothing failed'},
        'run_state': {'type': ['string', 'null'], 'description': "the window's run state (null: no window)"},
        'exit_code': {'type': ['integer', 'null']},
        'exit_code_source': {'type': ['string', 'null'], 'enum': ['sidecar', 'last_exit_file', None]},
        'failed': {'type': 'boolean'},
        'kind': {'type': ['string', 'null'], 'enum': list(KINDS) + [None]},
        'failure_text': {'type': 'string'}, 'failure_log': {'type': ['string', 'null']},
        'excerpt': {'type': ['object', 'null'], 'description': '{path, from_line, end_line, lines}: the last '
                    'tail_lines lines of the log the failure was found in (0-based line numbers)'}}}
DIVERGENCE_SCHEMA = {
    'type': 'object',
    'required': ['log_path', 'log_lines', 'nonfinite', 'nonfinite_residuals', 'bounding', 'continuity',
                 'max_courant', 'diverging'],
    'properties': {
        'case': {'type': 'string'}, 'log_path': {'type': ['string', 'null']}, 'log_lines': {'type': 'integer'},
        'since_line': {'type': 'integer'},
        'nonfinite': dict(_SIGN, description='lines holding nan or inf'),
        'nonfinite_residuals': dict(_SIGN, description='solves whose initial or final residual is nan or inf'),
        'bounding': dict(_SIGN, description="'bounding <field>' lines; by_field counts per 'region:field'"),
        'continuity': dict(_SIGN, description='time steps whose sum-local continuity error is not finite or '
                           'above limit; with max_sum_local and last_sum_local'),
        'max_courant': {'type': ['number', 'null']},
        'diverging': {'type': 'boolean', 'description': 'any non-finite value or continuity blow-up'}}}


def operations() -> list:
    return [
        Operation('monitoring.failure.get', FAMILY, failure_get,
                  (C.PATH_PARAM, C.LOG_PARAM,
                   Param('tail_lines', 'integer', required=False, default=40,
                         description=f'lines of the log tail to return (0-{MAX_TAIL_LINES})')),
                  result='object', result_schema=FAILURE_SCHEMA,
                  errors=('validation_failed', 'no_case', 'internal_error'),
                  description='How the last or current run ended: running, ended, exit code, the failure kind '
                              '(FOAM FATAL (IO) ERROR, floating point exception, segmentation fault, MPI abort, '
                              'killed, stopped by user), its text and a log excerpt. No window needed.',
                  reads=True, writes=False, needs_case=False, source='foamflow.commands.monitoring.failure'),
        Operation('monitoring.divergence.get', FAMILY, divergence_get,
                  (C.PATH_PARAM, C.LOG_PARAM,
                   Param('since_line', 'integer', required=False, default=0,
                         description='count only occurrences on this log line or later (0-based)'),
                   Param('continuity_limit', 'number', required=False, default=1.0,
                         description='a time step whose sum-local continuity error is above this counts as a '
                                     'continuity blow-up')),
                  result='object', result_schema=DIVERGENCE_SCHEMA,
                  errors=('validation_failed', 'no_case', 'internal_error'),
                  description='Signs of divergence in the solver log: counts and last occurrences of nan/inf, '
                              'non-finite residuals, bounding lines (per field) and continuity blow-ups, and '
                              'the largest Courant number. No window needed.',
                  reads=True, writes=False, needs_case=False, source='foamflow.commands.monitoring.failure'),
    ]


__all__ = ['operations', 'failure_get', 'divergence_get', 'scan', 'exit_code', 'KINDS']


# D-JOBLOST (R11.19 r1119-a; module tail): a run that wrote no solver log reported verdict not_run with an empty
# failure text even when Run had refused or failed (nc7h16). The open case's last refusal, kept by the workflow
# facade (last_run_refusal), is now its failure text.
_failureGetOwn = failure_get


def _lastRunRefusalText() -> str:
    try:
        from foamflow.services.workflow_state_service import WorkflowStateService
        refusal = WorkflowStateService.load_metadata().get('last_run_refusal')
    except Exception:   # noqa: BLE001 - no metadata: nothing to add
        return ''
    if not isinstance(refusal, dict) or not refusal.get('message'):
        return ''
    return (f"The last run request ({refusal.get('mode', '?')}, {refusal.get('at', '?')}) did not launch the "
            f"solver: {refusal['message']}")


def failure_get(path=None, log_path=None, tail_lines=40) -> dict:  # noqa: F811
    result = _failureGetOwn(path, log_path, tail_lines)
    if path is None and not result.get('ran') and not result.get('failure_text'):
        result['failure_text'] = _lastRunRefusalText()
    return result


failure_get.__doc__, failure_get.__wrapped__ = _failureGetOwn.__doc__, _failureGetOwn

