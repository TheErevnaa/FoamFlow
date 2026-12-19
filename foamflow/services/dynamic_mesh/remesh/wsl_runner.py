"""Run OpenFOAM v13 in WSL for the remesh driver.

``WslSolverRunner`` implements ``driver.SolverRunner`` on top of a small
``WslExecutor`` that calls ``wsl.exe`` through a script file (never ``bash -c``
with ``$VARS``: Windows would expand them).

Chunk protocol
--------------
``run_chunk(case_dir, n_steps)`` advances the solver by ``n_steps`` time
steps and makes sure the last one is written:

* ``startFrom latestTime``; ``endTime = t_latest + n_steps * deltaT`` (clipped
  to the case's own end time, which is remembered in ``remesh/runner.json``
  the first time the runner touches a case and put back when the run
  finishes);
* fixed time step: ``writeControl timeStep; writeInterval <index0 + n_steps>``.
  OpenFOAM writes when the global time index (restored from the start time's
  ``uniform/time``) is a multiple of the interval, so the chunk end is the
  only write time whatever step the chunk starts on;
* ``adjustTimeStep yes``: ``writeControl adjustableRunTime; writeInterval
  <chunk duration>; beginTime <chunk start>`` (run-time writes count from
  ``beginTime``). The controller then adjusts the step to land exactly on
  the write time, which is also ``endTime``; the chunk length is "about
  n_steps steps at the nominal deltaT", not exactly n_steps;
* all other controlDict entries are kept; the ones the runner added are
  removed when the run finishes.

After the solver it runs ``checkMesh -latestTime`` and returns the parsed
metrics (see ``driver.parse_checkmesh_output``), plus the largest
``sum local`` continuity error found in the solver log. When the case runs the
``checkMesh`` function object every step, the worst metrics over the chunk's
steps are used instead and no separate checkMesh is run.

Mesh-only
---------
``mesh_only=True`` runs ``foamRun -solver movingMesh``: the mesh moves and is
remeshed as usual but no flow is solved (the bodies in rigidBodyMotion test
mode). It checks the remeshing along a body's path quickly, not the forces.

First chunk after a remesh
--------------------------
``transfer.py`` rebuilds the flux of the new faces from the mapped velocity;
that flux is not divergence free. The first chunk after an accepted event is
therefore run with ``PIMPLE.nCorrectors >= post_remesh_correctors`` and the
original ``fvSolution`` is put back afterwards (also on failure; a crash
leaves the original in ``remesh/runner.json`` and the next call restores it).
An accepted event is recognised from ``remesh/events.jsonl`` (written by the
driver) or from ``mark_remeshed``.

Mesh motion in every outer corrector on a non-conformal mesh
------------------------------------------------------------
OpenFOAM 13 cannot START a step with ``PIMPLE.moveMeshOuterCorrectors yes``
on a moving mesh with non-conformal couples: the first step after any restart
stops with "old-time volume conservation error" (3e-5), even from the solver's
own written state, while a running solver switched to ``yes`` after its first
step goes on at round-off (B02 restart case, 2026-10-31). Every chunk is a
restart, so on such a mesh the chunk runs its first step with ``no`` and the
script switches the case's own ``yes`` back in once the second step starts
(``runTimeModifiable true`` for the chunk); a one-step chunk runs with ``no``.
OpenFOAM sees a changed file only when its time stamp is more than
``fileModificationSkew`` (10 s by default) newer than the one it read, so the
runner stamps the chunk's first-step ``fvSolution`` a day back (WSL may not set
a time on a Windows-owned file, only "now", so the script cannot stamp ahead) (D22: B03 reached
its second step 3 s after start-up, the switch was never seen, and every step
moved the body once, an explicit coupling that diverged at rho_p / rho_f 1.15). The user's setting is kept for
every step but the first of each chunk; ``fvSolution`` is put back as for the
corrector boost.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from typing import Optional

from foamflow.services.dynamic_mesh.remesh.driver import (
    ChunkResult, coupling_divergence, parse_checkmesh_output, parse_checkmesh_steps,
)

DEFAULT_DISTRO = 'OpenFOAM13Runtime'
DEFAULT_USER = 'foamuser'
DEFAULT_BASHRC = '/opt/openfoam13/etc/bashrc'

_SCRIPT = """#!/bin/bash
# usage: wsl_run.sh BASHRC TIMEOUT_SECONDS CASE_DIR LOGFILE COMMAND [ARGS...]
source "$1" || exit 91
T=$2
D=$3
L=$4
shift 4
cd "$D" || exit 90
timeout -k 15 "$T" "$@" > "$L" 2>&1
exit $?
"""

SWITCH_BACKDATE_S = 86400.0   # the first-step fvSolution is dated this far back (D22)

_SWITCH_SCRIPT = """#!/bin/bash
# usage: wsl_run_switch.sh BASHRC TIMEOUT_SECONDS CASE_DIR LOGFILE STAGED TARGET COMMAND [ARGS...]
# runs COMMAND; once the log shows the second time step, copies STAGED over TARGET (both relative to CASE_DIR)
source "$1" || exit 91
T=$2
D=$3
L=$4
S=$5
F=$6
shift 6
cd "$D" || exit 90
timeout -k 15 "$T" "$@" > "$L" 2>&1 &
pid=$!
while kill -0 $pid 2>/dev/null; do
    if [ "$(grep -c '^Time = ' "$L" 2>/dev/null)" -ge 2 ]; then
        # copy beside, then rename over: the solver re-reads TARGET when its time stamp changes, and an in-place cp
        # can be caught half-written ("problem while reading header for object fvSolution"). The new stamp must be
        # more than fileModificationSkew past the one read, so the runner dates TARGET a day back (D22)
        cp "$S" "$F.switch" && touch "$F.switch" && mv -f "$F.switch" "$F" && rm -f "$S"
        break
    fi
    sleep 0.2
done
wait $pid
exit $?
"""


def to_wsl_path(path: str) -> str:
    """``D:\\a\\b`` or ``D:/a/b`` -> ``/mnt/d/a/b``; POSIX paths are returned as they are."""
    p = str(path).replace('\\', '/')
    m = re.match(r'^([A-Za-z]):/*(.*)$', p)
    if m:
        return f'/mnt/{m.group(1).lower()}/{m.group(2)}'
    return p


@dataclass
class WslResult:
    returncode: int
    seconds: float
    log_path: str
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out

    def log_text(self) -> str:
        try:
            with open(self.log_path, encoding='utf-8', errors='replace') as fh:
                return fh.read()
        except OSError:
            return ''

    def tail(self, n: int = 12) -> str:
        return '\n'.join(self.log_text().splitlines()[-n:])


class WslExecutor:
    """Runs one OpenFOAM command in a case directory inside WSL, output to a log file."""

    def __init__(self, distro: str = DEFAULT_DISTRO, user: str = DEFAULT_USER,
                 bashrc: str = DEFAULT_BASHRC, script_dir: Optional[str] = None):
        self.distro, self.user, self.bashrc = distro, user, bashrc
        self.script_dir = script_dir or os.environ.get('FOAMFLOW_WSL_SCRIPT_DIR') or \
            os.path.join(tempfile.gettempdir(), 'foamflow_wsl')
        self._scripts: dict = {}

    def script_path(self, name: str = 'wsl_run.sh', body: str = _SCRIPT) -> str:
        path = os.path.join(self.script_dir, name)
        if self._scripts.get(name) != path or not os.path.isfile(path):     # written once per executor
            os.makedirs(self.script_dir, exist_ok=True)
            with open(path, 'w', newline='\n') as fh:
                fh.write(body)
            self._scripts[name] = path
        return path

    def run(self, case_dir: str, argv: list, log_name: str, timeout: float = 600.0) -> WslResult:
        """``argv`` is the command (first item an OpenFOAM tool); ``log_name`` is relative to case_dir."""
        return self._run(case_dir, [to_wsl_path(self.script_path())], argv, log_name, timeout)

    def run_switching(self, case_dir: str, argv: list, log_name: str, staged: str, target: str,
                      timeout: float = 600.0) -> WslResult:
        """As ``run``, and once the command's log shows its second ``Time =`` line, ``staged`` is copied over
        ``target`` (paths relative to case_dir) for the running solver to re-read."""
        script = self.script_path('wsl_run_switch.sh', _SWITCH_SCRIPT)
        return self._run(case_dir, [to_wsl_path(script)], argv, log_name, timeout, [staged, target])

    def _run(self, case_dir, script, argv, log_name, timeout, extra=()) -> WslResult:
        log = os.path.join(str(case_dir), log_name)
        env = dict(os.environ, MSYS_NO_PATHCONV='1')
        cmd = ['wsl', '-d', self.distro, '-u', self.user, 'bash', *script,
               self.bashrc, str(int(timeout)), to_wsl_path(str(case_dir)), log_name, *extra,
               *[str(a) for a in argv]]
        t0 = time.perf_counter()
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 60, env=env, **no_window_kwargs())
            code, timed = r.returncode, code_is_timeout(r.returncode)
        except subprocess.TimeoutExpired:
            code, timed = 124, True
        return WslResult(code, time.perf_counter() - t0, log, timed)


def code_is_timeout(code: int) -> bool:
    return code in (124, 137)       # coreutils timeout, or killed by -k


def wsl_available(distro: str = DEFAULT_DISTRO, user: str = DEFAULT_USER) -> bool:
    try:
        r = subprocess.run(['wsl', '-d', distro, '-u', user, 'test', '-d', '/opt/openfoam13'],
                           capture_output=True, timeout=60, **no_window_kwargs())
        return r.returncode == 0
    except Exception:
        return False


# --------------------------------------------------------------------------
# Foam dictionary text helpers (just enough for controlDict / fvSolution)
# --------------------------------------------------------------------------

def _entry_re(key: str):
    return re.compile(r'(?m)^([ \t]*)' + re.escape(key) + r'([ \t]+)([^;\n]*?)[ \t]*;')


def get_entry(text: str, key: str) -> Optional[str]:
    m = _entry_re(key).search(text)
    return m.group(3).strip() if m else None


def set_entry(text: str, key: str, value) -> str:
    """Replace ``key <old>;`` (first occurrence) or append ``key value;`` if absent."""
    value = _fmt(value)
    m = _entry_re(key).search(text)
    if m:
        return text[:m.start()] + f'{m.group(1)}{key}{m.group(2)}{value};' + text[m.end():]
    tail = '// ***'
    i = text.rfind(tail)
    ins = f'{key:<16}{value};\n'
    if i >= 0:
        return text[:i] + ins + '\n' + text[i:]
    return text.rstrip('\n') + '\n' + ins


def remove_entry(text: str, key: str) -> str:
    """Drop a top-level ``key value;`` line (one the runner added)."""
    return re.sub(r'(?m)^' + re.escape(key) + r'[ \t]+[^;\n]*;[ \t]*\r?\n?', '', text, count=1)


def time_index(case_dir: str, time_name: str) -> int:
    """OpenFOAM's global time index at a written time (``uniform/time`` ``index``; 0 when there is none)."""
    path = os.path.join(case_dir, time_name, 'uniform', 'time')
    if not os.path.isfile(path):
        return 0
    v = get_entry(_read(path), 'index')
    try:
        return int(float(v)) if v is not None else 0
    except ValueError:
        return 0


def _fmt(v) -> str:
    if isinstance(v, bool):
        return 'yes' if v else 'no'
    if isinstance(v, float):
        return f'{v:.12g}'
    return str(v)


def is_yes(value: Optional[str]) -> bool:
    return (value or '').strip().lower() in ('yes', 'on', 'true', 'y', 't', '1')


def find_block(text: str, name: str):
    """(start, end) of the *contents* of the first ``name { ... }`` block, or None."""
    m = re.search(r'(?m)^[ \t]*' + re.escape(name) + r'\s*\{', text)
    if not m:
        return None
    depth, i = 1, m.end()
    while i < len(text) and depth:
        c = text[i]
        depth += (c == '{') - (c == '}')
        i += 1
    return (m.end(), i - 1) if depth == 0 else None


def set_block_entry(text: str, block: str, key: str, value) -> str:
    span = find_block(text, block)
    if span is None:
        raise ValueError(f'no {block} block')
    a, b = span
    inner = text[a:b]
    m = _entry_re(key).search(inner)
    value = _fmt(value)
    if m:
        inner = inner[:m.start()] + f'{m.group(1)}{key}{m.group(2)}{value};' + inner[m.end():]
    else:
        inner = inner.rstrip() + f'\n    {key:<22}{value};\n'
    return text[:a] + inner + text[b:]


def get_block_entry(text: str, block: str, key: str) -> Optional[str]:
    span = find_block(text, block)
    if span is None:
        return None
    return get_entry(text[span[0]:span[1]], key)


_STAGED_FVSOLUTION = 'fvSolution.remesh_on'


def has_nonconformal_couples(case_dir: str) -> bool:
    """True when ``constant/polyMesh/boundary`` declares non-conformal coupled patches (after a remesh event)."""
    try:
        return 'nonConformalCyclic' in _read(os.path.join(str(case_dir), 'constant', 'polyMesh', 'boundary'))
    except OSError:
        return False


def time_dirs(case_dir: str) -> list:
    """[(value, name)] of numeric time directories, ascending."""
    out = []
    try:
        names = os.listdir(case_dir)
    except OSError:
        return out
    for n in names:
        if os.path.isdir(os.path.join(case_dir, n)):
            try:
                out.append((float(n), n))
            except ValueError:
                pass
    return sorted(out)


def latest_time(case_dir: str):
    t = time_dirs(case_dir)
    return t[-1] if t else (0.0, '0')


def _read(path: str) -> str:
    with open(path, encoding='utf-8', errors='replace') as fh:
        return fh.read()


def _write(path: str, text: str) -> None:
    from foamflow.services.dynamic_mesh.remesh.recovery import write_text_atomic
    write_text_atomic(path, text, '\n')    # FA-A61-1: temp + fsync + replace, never a truncated live file


_CONT = re.compile(r'sum local = ([-+0-9.eE]+)')


class WslSolverRunner:
    """``driver.SolverRunner`` that runs foamRun and checkMesh in WSL."""

    def __init__(self, executor: Optional[WslExecutor] = None, *, solver_timeout: float = 3600.0,
                 checkmesh_timeout: float = 600.0, post_remesh_correctors: int = 2,
                 check_all_geometry: bool = False, chunk_log_prefix: str = 'log.chunk', mesh_only: bool = False,
                 allow_relaxation_change: bool = True, min_relaxation: float = 0.05):
        self.exe = executor or WslExecutor()
        self.mesh_only = mesh_only
        self.solver_timeout = solver_timeout
        self.checkmesh_timeout = checkmesh_timeout
        self.post_remesh_correctors = post_remesh_correctors
        self.check_all_geometry = check_all_geometry
        self.prefix = chunk_log_prefix
        self.allow_relaxation_change = allow_relaxation_change   # FA-A76-9: off = never lower accelerationRelaxation
        self.min_relaxation = min_relaxation                     # FA-A76-9: floor of the lowered value

    # -- state (remesh/runner.json) -----------------------------------------
    @staticmethod
    def _state_path(case_dir: str) -> str:
        return os.path.join(str(case_dir), 'remesh', 'runner.json')

    def _state(self, case_dir: str) -> dict:
        try:
            with open(self._state_path(case_dir), encoding='utf-8') as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {}

    def _save(self, case_dir: str, st: dict) -> None:
        p = self._state_path(case_dir)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        _write(p, json.dumps(st, indent=1, sort_keys=True))

    def mark_remeshed(self, case_dir: str) -> None:
        st = self._state(case_dir)
        st['boost_pending'] = True
        self._save(case_dir, st)

    def _accepted_events(self, case_dir: str) -> list:
        p = os.path.join(str(case_dir), 'remesh', 'events.jsonl')
        out = []
        try:
            with open(p, encoding='utf-8') as fh:
                for line in fh:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    if r.get('accepted'):
                        out.append(str(r.get('event')))
        except OSError:
            pass
        return out

    # -- time step ------------------------------------------------------------
    def relax_added_mass(self, case_dir: str) -> str:
        """Lower ``accelerationRelaxation`` to what the last diverging chunk's iteration factor says is stable
        (``added_mass.advice``); '' when it is already that low or the log gives no usable factor. The driver tries
        this once before it halves the step (WP3.4, open item 14)."""
        from foamflow.services.dynamic_mesh.remesh import added_mass as am
        path = os.path.join(str(case_dir), 'constant', 'dynamicMeshDict')
        log = getattr(self, '_divergent_log', '')
        if not self.allow_relaxation_change or not log or not os.path.isfile(path):
            return ''
        text = _read(path)
        current = am.relaxation_of(text)
        adv = am.advice(log, current, floor=self.min_relaxation)
        if adv is None or adv['recommended'] >= current - 1e-9:
            return ''
        try:
            new = am.set_relaxation(text, adv['recommended'])
        except ValueError:
            return ''
        _write(path, new)
        self._divergent_log = ''                       # measured at the old relaxation: used once
        return (f"accelerationRelaxation {current:.3g} -> {adv['recommended']:.3g} (measured iteration factor "
                f"{adv['factor']:.3g}, coupling stiffness {adv['k']:.3g}, stable below {adv['stable_below']:.3g})")

    def halve_dt(self, case_dir: str) -> None:
        path = os.path.join(str(case_dir), 'system', 'controlDict')
        text = _read(path)
        for key in ('deltaT', 'maxDeltaT'):
            v = get_entry(text, key)
            if v is not None:
                text = set_entry(text, key, float(v) / 2.0)
        if is_yes(get_entry(text, 'adjustTimeStep')):
            v = get_entry(text, 'maxCo')
            if v is not None:
                text = set_entry(text, 'maxCo', float(v) / 2.0)
        _write(path, text)

    # -- one chunk ------------------------------------------------------------
    def run_chunk(self, case_dir: str, n_steps: int, *, boost_correctors: Optional[bool] = None,
                  run_checkmesh: bool = True) -> ChunkResult:
        case_dir = str(case_dir)
        cdict = os.path.join(case_dir, 'system', 'controlDict')
        fvs = os.path.join(case_dir, 'system', 'fvSolution')
        st = self._state(case_dir)
        if 'fvsolution_backup' in st:                       # a previous chunk died with the boost on
            _write(fvs, st.pop('fvsolution_backup'))
            self._save(case_dir, st)
        text = _read(cdict)
        t0_val, t0_name = latest_time(case_dir)
        dt = float(get_entry(text, 'deltaT') or 0.0)
        if dt <= 0.0:
            return ChunkResult(False, t0_name, message='controlDict has no positive deltaT')
        if 'final_end' not in st:
            st['final_end'] = float(get_entry(text, 'endTime') or 0.0)
            st['orig'] = {k: get_entry(text, k) for k in ('writeControl', 'writeInterval', 'startFrom',
                                                           'stopAt', 'endTime', 'beginTime')}
        final_end = float(st['final_end'])
        # OpenFOAM's Time::run() stops once t > endTime - deltaT/2: a remainder under half a step is never
        # solved, so the run has finished there (an endTime that is not a whole number of steps is common)
        done_at = final_end - max(0.5 * dt, 1e-9 * max(1.0, abs(final_end)))
        if t0_val >= done_at:
            self._restore_control(case_dir, st)
            return ChunkResult(True, t0_name, finished=True)
        end = min(t0_val + n_steps * dt, final_end)
        steps = max(1, int(round((end - t0_val) / dt)))
        adjust = is_yes(get_entry(text, 'adjustTimeStep'))
        text = set_entry(text, 'startFrom', 'latestTime')
        text = set_entry(text, 'stopAt', 'endTime')
        text = set_entry(text, 'endTime', float(end))
        # the write must fall on the chunk end whatever step the chunk starts on: OpenFOAM counts timeStep writes
        # on the global time index restored from uniform/time, and run-time writes from beginTime
        st['orig'].setdefault('beginTime', get_entry(text, 'beginTime'))
        if adjust:
            text = set_entry(text, 'writeControl', 'adjustableRunTime')
            text = set_entry(text, 'writeInterval', float(end - t0_val))
            text = set_entry(text, 'beginTime', float(t0_val))
        else:
            text = set_entry(text, 'writeControl', 'timeStep')
            text = set_entry(text, 'writeInterval', time_index(case_dir, t0_name) + steps)
        ftext0 = _read(fvs) if os.path.isfile(fvs) else ''
        # a one-step chunk runs that step with 'no' and needs no switch
        outer_off = (is_yes(get_block_entry(ftext0, 'PIMPLE', 'moveMeshOuterCorrectors'))
                     and has_nonconformal_couples(case_dir))
        switch = outer_off and steps > 1 and hasattr(self.exe, 'run_switching') and not self.mesh_only
        if switch:
            st['orig'].setdefault('runTimeModifiable', get_entry(text, 'runTimeModifiable'))
            text = set_entry(text, 'runTimeModifiable', 'true')
        _write(cdict, text)

        if boost_correctors is None:
            seen = set(st.get('events_seen', []))
            acc = self._accepted_events(case_dir)
            fresh = [e for e in acc if e not in seen]
            boost_correctors = bool(fresh) or bool(st.get('boost_pending'))
            if fresh:
                st['events_seen'] = sorted(seen | set(fresh))
            st.pop('boost_pending', None)
        boosted = False
        ftext = ftext0
        if boost_correctors and os.path.isfile(fvs):
            cur = get_block_entry(ftext, 'PIMPLE', 'nCorrectors')
            if cur is None or int(float(cur)) < self.post_remesh_correctors:
                ftext = set_block_entry(ftext, 'PIMPLE', 'nCorrectors', self.post_remesh_correctors)
                boosted = True
        staged = os.path.join(case_dir, 'system', _STAGED_FVSOLUTION)
        if switch:
            _write(staged, ftext)                            # the case's own 'yes', for the second step on
        if outer_off:
            ftext = set_block_entry(ftext, 'PIMPLE', 'moveMeshOuterCorrectors', 'no')
        if boosted or outer_off:
            st['fvsolution_backup'] = ftext0
            self._save(case_dir, st)
            _write(fvs, ftext)
            boosted = True
        if switch:
            # the switched file must be more than fileModificationSkew newer than this one to be re-read (D22)
            back = time.time() - SWITCH_BACKDATE_S
            os.utime(fvs, (back, back))
        self._save(case_dir, st)

        logname = f'{self.prefix}_{t0_name}'
        argv = ['foamRun', '-solver', 'movingMesh'] if self.mesh_only else ['foamRun']
        try:
            if switch:
                solved = self.exe.run_switching(case_dir, argv, logname + '.foamRun',
                                                'system/' + _STAGED_FVSOLUTION, 'system/fvSolution',
                                                self.solver_timeout)
            else:
                solved = self._run_solver(case_dir, argv, logname + '.foamRun')
        finally:
            if boosted:
                st = self._state(case_dir)
                if 'fvsolution_backup' in st:
                    _write(fvs, st.pop('fvsolution_backup'))
                    self._save(case_dir, st)
            if os.path.isfile(staged):
                os.remove(staged)
        t1_val, t1_name = latest_time(case_dir)
        log = solved.log_text()
        if not solved.ok:
            why = 'timed out' if solved.timed_out else f'exit {solved.returncode}'
            lines = log.splitlines()
            at = next((i for i, ln in enumerate(lines) if 'FATAL' in ln), max(0, len(lines) - 6))
            return ChunkResult(False, t1_name, message=f'foamRun {why}: ' + ' | '.join(
                [ln.strip() for ln in lines[at:at + 8] if ln.strip()])[:700])
        if t1_val <= t0_val:
            return ChunkResult(False, t1_name, message='foamRun wrote no new time: ' + solved.tail(4))
        diverging = '' if self.mesh_only else coupling_divergence(log)
        if diverging:
            self._divergent_log = log
            # the run finished, but the state it wrote is already oscillating; the driver reruns at a smaller step
            return ChunkResult(False, t1_name, message='fluid-body coupling diverging: ' + diverging,
                               metrics={'coupling_divergence': True})
        metrics: dict = {'solver_seconds': round(solved.seconds, 3), 'chunk_steps': steps}
        cont = [abs(float(x)) for x in _CONT.findall(log)]
        if cont:
            metrics['max_continuity_error'] = max(cont)
            metrics['first_continuity_error'] = cont[0]
        per_step = parse_checkmesh_steps(log)
        metrics.update(per_step)
        if run_checkmesh and not per_step:
            args = ['checkMesh', '-latestTime']
            if self.check_all_geometry:
                args += ['-allGeometry', '-allTopology']
            cm = self.exe.run(case_dir, args, logname + '.checkMesh', self.checkmesh_timeout)
            if not cm.ok:
                return ChunkResult(False, t1_name, message='checkMesh failed: ' + cm.tail(4))
            metrics.update(parse_checkmesh_output(cm.log_text()))
            metrics['checkmesh_seconds'] = round(cm.seconds, 3)
        finished = t1_val >= done_at
        if finished:
            self._restore_control(case_dir, self._state(case_dir) or st)
        return ChunkResult(True, t1_name, finished=finished, metrics=metrics)

    def _run_solver(self, case_dir: str, argv: list, log_name: str) -> WslResult:
        """Run the chunk's solver command; ``parallel.ParallelWslRunner`` overrides it (WP5.2)."""
        return self.exe.run(case_dir, argv, log_name, self.solver_timeout)

    def probe(self, case_dir: str) -> ChunkResult:
        """The metrics of the latest written time without advancing the solver (checkMesh only).

        The driver calls it after a restart when the process died between a chunk and the moment its metrics
        were stored, so the trigger can be judged on the state that is on disk.
        """
        case_dir = str(case_dir)
        t1_val, t1_name = latest_time(case_dir)
        args = ['checkMesh', '-latestTime']
        if self.check_all_geometry:
            args += ['-allGeometry', '-allTopology']
        cm = self.exe.run(case_dir, args, f'{self.prefix}_{t1_name}.probe.checkMesh', self.checkmesh_timeout)
        if not cm.ok:
            return ChunkResult(False, t1_name, message='checkMesh failed: ' + cm.tail(4))
        metrics = dict(parse_checkmesh_output(cm.log_text()))
        metrics['checkmesh_seconds'] = round(cm.seconds, 3)
        return ChunkResult(True, t1_name, metrics=metrics)

    def _restore_control(self, case_dir: str, st: dict) -> None:
        orig = st.get('orig') or {}
        cdict = os.path.join(case_dir, 'system', 'controlDict')
        if not orig or not os.path.isfile(cdict):
            return
        text = _read(cdict)
        for k, v in orig.items():
            text = set_entry(text, k, v) if v is not None else remove_entry(text, k)
        _write(cdict, text)


# --------------------------------------------------------------------------
# Host environment: the machine, user and bashrc the program that started FoamFlow set for this session
# (or the marked machine another program looks after) are the defaults of every executor here. Without
# one the runtime's own names hold, as before.
# --------------------------------------------------------------------------

def session_machine(own=(DEFAULT_DISTRO, DEFAULT_USER, DEFAULT_BASHRC)) -> tuple:
    """(distribution, user, bashrc): this session's values over ``own``."""
    from foamflow.coredb import host_environment
    return tuple(host_environment.value(key) or default
                 for key, default in zip(('wsl_distro', 'wsl_user', 'bashrc'), own))


_executor_init_own = WslExecutor.__init__
_wsl_available_own = wsl_available


def _executor_init_session(self, distro: Optional[str] = None, user: Optional[str] = None,
                           bashrc: Optional[str] = None, script_dir: Optional[str] = None):
    machine = session_machine()
    _executor_init_own(self, distro or machine[0], user or machine[1], bashrc or machine[2], script_dir)


def wsl_available(distro: Optional[str] = None, user: Optional[str] = None) -> bool:  # noqa: F811
    machine = session_machine()
    distro, user = distro or machine[0], user or machine[1]
    if machine[2] == DEFAULT_BASHRC:
        return _wsl_available_own(distro, user)
    try:
        return subprocess.run(['wsl', '-d', distro, '-u', user, 'test', '-f', machine[2]],
                              capture_output=True, timeout=60, **no_window_kwargs()).returncode == 0
    except Exception:  # noqa: BLE001 - as the runtime's own test: no answer is "not there"
        return False


wsl_available.__doc__ = _wsl_available_own.__doc__
WslExecutor.__init__ = _executor_init_session

# No console window for background child processes (FoamFlow.exe is a windowed build).
# Imported at the end so the lines cited in planning/DEFECT_REGISTER.md do not move;
# the name is looked up when a launch runs.
from foamflow_core.no_window import no_window_kwargs  # noqa: E402
