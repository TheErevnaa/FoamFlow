"""The application's Run for a moving-body remesh case (WP0a.6).

The normal Run launches one solver process and watches it. A remesh run is the ``RemeshDriver`` loop (chunk, check,
event, chunk, ...), so the application starts this module as its own Python process instead:

    python -m foamflow.services.dynamic_mesh.remesh.run_controller --case <case dir>

That process is tracked, monitored and killed exactly like a solver process (a pid and start time the project
stores, ``stdout.log`` / ``stderr.log`` in the case that the log panel tails, the exit-code sidecar the case
manager reads), and the GUI thread is never blocked. What this module adds:

* ``launch`` starts the process (the facade calls it);
* ``main`` runs the capability gate again (a case can change between the click and the start), builds the driver
  from ``system/remeshDict`` and ``constant/dynamicMeshDict`` and runs it to the end, a stop or a failure;
* Stop is a file, ``<case>/remesh/STOP``. ``ControlledRunner`` wraps the solver runner and raises ``StopRequested``
  before the next chunk starts, so the run ends at a chunk boundary: after an event has been accepted or rolled
  back, never inside a solver step. The case is left as the driver's own restart expects it (``controlDict`` put
  back, ``remesh/LAST_CHUNK.json`` current), so the next Run continues;
* ``remesh/RUN_STATUS.json`` records how the last run ended (``finished``, ``stopped``, ``named_stop``,
  ``failed``, ``refused``) for the next Run to decide between a fresh start and a resume.

Exit code: 0 finished or stopped by the user, 1 failed, 2 refused by the gate, 3 named stop (contact / boundary).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from typing import Callable, Optional
import logging

logger = logging.getLogger(__name__)

STATUS_NAME = 'RUN_STATUS.json'
STOP_NAME = 'STOP'
EXIT_FINISHED, EXIT_FAILED, EXIT_REFUSED, EXIT_NAMED_STOP = 0, 1, 2, 3

#: states of RUN_STATUS.json after which the next Run continues the case instead of starting it again
RESUMABLE_STATES = ('stopped', 'named_stop', 'failed', 'running')


class StopRequested(Exception):
    """The user asked to stop; raised before the next chunk, so the case is at a chunk boundary."""


def remesh_dir(case_dir) -> str:
    return os.path.join(str(case_dir), 'remesh')


def stop_path(case_dir) -> str:
    return os.path.join(remesh_dir(case_dir), STOP_NAME)


def status_path(case_dir) -> str:
    return os.path.join(remesh_dir(case_dir), STATUS_NAME)


def request_stop(case_dir) -> None:
    """Ask the running remesh process to stop at the next chunk boundary."""
    os.makedirs(remesh_dir(case_dir), exist_ok=True)
    with open(stop_path(case_dir), 'w', encoding='utf-8') as fh:
        fh.write(time.strftime('%Y-%m-%dT%H:%M:%S') + '\n')


def stop_requested(case_dir) -> bool:
    return os.path.isfile(stop_path(case_dir))


def clear_stop(case_dir) -> None:
    try:
        os.remove(stop_path(case_dir))
    except OSError:
        pass


def read_status(case_dir) -> dict:
    try:
        with open(status_path(case_dir), encoding='utf-8') as fh:
            doc = json.load(fh)
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def write_status(case_dir, state: str, **extra) -> None:
    os.makedirs(remesh_dir(case_dir), exist_ok=True)
    doc = dict(extra, state=state, updated=time.strftime('%Y-%m-%dT%H:%M:%S'))
    tmp = status_path(case_dir) + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(doc, fh, indent=1, sort_keys=True)
    os.replace(tmp, status_path(case_dir))


def _latest_numeric_time(case_dir) -> float:
    best = 0.0
    try:
        for n in os.listdir(str(case_dir)):
            if os.path.isdir(os.path.join(str(case_dir), n)):
                try:
                    best = max(best, float(n))
                except ValueError:
                    pass
    except OSError:
        pass
    return best


def can_resume(case_dir) -> bool:
    """True when an earlier remesh run left this case part-way: the next Run continues it (no regeneration, so the
    remeshed mesh and the written times survive). False for a case never run, or whose last run finished."""
    state = read_status(case_dir).get('state')
    return state in RESUMABLE_STATES and _latest_numeric_time(case_dir) > 0.0


def set_aside_previous_run(case_dir, keep_times=None) -> Optional[str]:
    """Before a fresh start: move a finished (or orphaned) ``remesh`` folder aside so its event log, checkpoints and
    runner state do not leak into the new run. With ``keep_times`` (a fresh Generate & Run) the numeric time
    directories not in it go too, because the driver starts from the case's latest time and must not pick up an
    older run's. They land in ``<case>/remesh_previous_<stamp>/``. Nothing is deleted. Returns that folder or None."""
    case_dir = str(case_dir)
    movers = []
    if os.path.isdir(remesh_dir(case_dir)):
        movers.append(('remesh', remesh_dir(case_dir)))
    if keep_times is not None:
        keep = {str(k) for k in keep_times}
        for n in sorted(os.listdir(case_dir)):
            p = os.path.join(case_dir, n)
            try:
                float(n)
            except ValueError:
                continue
            if os.path.isdir(p) and n not in keep:
                movers.append((os.path.join('times', n), p))
    if not movers:
        return None
    base = os.path.join(case_dir, f'remesh_previous_{time.strftime("%Y%m%d_%H%M%S")}')
    n = 0
    dst = base
    while os.path.exists(dst):
        n += 1
        dst = f'{base}_{n}'
    for rel, src in movers:
        target = os.path.join(dst, rel)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.move(src, target)
    return dst


# --------------------------------------------------------------------------
# Runner wrapper: stop at a chunk boundary and stream progress
# --------------------------------------------------------------------------

class ControlledRunner:
    """Wraps a ``SolverRunner``: honours the STOP file before each chunk and prints one line per chunk and per
    new event record. Everything else (``halve_dt``, ``probe``, ``mark_remeshed`` ...) is the inner runner's."""

    def __init__(self, inner, case_dir, out: Optional[Callable[[str], None]] = None):
        self._inner = inner
        self._case_dir = str(case_dir)
        self._out = out or (lambda s: None)
        self._event_offset = self._log_size()

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def _log_path(self) -> str:
        return os.path.join(remesh_dir(self._case_dir), 'events.jsonl')

    def _log_size(self) -> int:
        try:
            return os.path.getsize(self._log_path())
        except OSError:
            return 0

    def _new_events(self) -> None:
        try:
            with open(self._log_path(), 'rb') as fh:
                fh.seek(self._event_offset)
                data = fh.read()
        except OSError:
            return
        end = data.rfind(b'\n')
        if end < 0:
            return
        self._event_offset += end + 1
        for line in data[:end].decode('utf-8', 'replace').splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if 'event' not in r:
                continue
            self._out(f'[remesh] event {r.get("event")} at t={r.get("time")}: '
                      f'{"accepted" if r.get("accepted") else "not accepted"}'
                      + (f' ({r.get("stop_reason")})' if r.get('stop_reason') else ''))

    def run_chunk(self, case_dir, n_steps, **kw):
        if kw:
            # an event's restart test (boost_correctors ...): part of the event, which is never cut in half.
            # Stop is honoured at the next ordinary chunk boundary.
            return self._inner.run_chunk(case_dir, n_steps, **kw)
        if stop_requested(self._case_dir):
            raise StopRequested()
        self._out(f'[remesh] running {n_steps} steps ...')
        res = self._inner.run_chunk(case_dir, n_steps)
        self._new_events()
        if res.ok:
            self._out(f'[remesh] chunk done, time {res.time_name}' + (' (end time reached)' if res.finished else ''))
        else:
            self._out(f'[remesh] chunk failed at time {res.time_name}: {res.message}')
        return res

    def settle(self) -> None:
        """Print the event records written since the last chunk (an event runs after its chunk)."""
        self._new_events()


# --------------------------------------------------------------------------
# Run loop
# --------------------------------------------------------------------------

@dataclass
class RunOutcome:
    state: str                  # finished | stopped | named_stop | failed | refused
    message: str = ''
    exit_code: int = EXIT_FINISHED
    time_name: str = ''
    events: int = 0
    accepted: int = 0
    rollbacks: int = 0
    stops: list = field(default_factory=list)


def run_remesh(case_dir, driver, *, runner: Optional[ControlledRunner] = None,
               out: Optional[Callable[[str], None]] = None) -> RunOutcome:
    """Run ``driver`` until the case finishes, the user stops it, a named stop or a failure.

    ``driver`` is a ``RemeshDriver`` whose solver runner is ``runner`` (a ``ControlledRunner``); tests pass a driver
    built on a fake solver. The final state is written to ``remesh/RUN_STATUS.json``.
    """
    out = out or (lambda s: None)
    case_dir = str(case_dir)
    # a STOP sent while this process was still starting must be seen, so it is not cleared here (``launch`` clears
    # a stale one before starting the process)
    write_status(case_dir, 'running', pid=os.getpid())
    events = accepted = rollbacks = 0
    time_name = ''
    try:
        res = driver.run()
        events, accepted, rollbacks = len(res.events), sum(1 for e in res.events if e.accepted), res.rollbacks
        time_name = res.time_name
        if runner is not None:
            runner.settle()
        if res.finished:
            outcome = RunOutcome('finished', 'the run reached its end time', EXIT_FINISHED, time_name,
                                 events, accepted, rollbacks)
        elif res.named_stop:
            outcome = RunOutcome('named_stop', res.stop_reason, EXIT_NAMED_STOP, time_name, events, accepted,
                                 rollbacks, [res.stop_reason])
        else:
            outcome = RunOutcome('failed', res.stop_reason or 'the driver returned without finishing',
                                 EXIT_FAILED, time_name, events, accepted, rollbacks, [res.stop_reason])
    except StopRequested:
        _put_control_back(driver)
        if runner is not None:
            runner.settle()
        recs = _event_records(case_dir)
        outcome = RunOutcome('stopped', 'stopped by the user at a chunk boundary', EXIT_FINISHED,
                             _latest_name(case_dir), len(recs), sum(1 for r in recs if r.get('accepted')), rollbacks)
    except Exception as ex:                                  # a bug must end the run visibly, not hang it
        outcome = RunOutcome('failed', f'{type(ex).__name__}: {str(ex)[:400]}', EXIT_FAILED,
                             _latest_name(case_dir), events, accepted, rollbacks)
    clear_stop(case_dir)
    write_status(case_dir, outcome.state, message=outcome.message, time=outcome.time_name,
                 events=outcome.events, accepted=outcome.accepted, rollbacks=outcome.rollbacks)
    out(f'[remesh] {outcome.state}: {outcome.message} (time {outcome.time_name or "-"}, '
        f'{outcome.events} event(s), {outcome.accepted} accepted)')
    if outcome.state in ('named_stop', 'failed'):                  # diagnostics bundle on a stop (WP8.5)
        try:
            from foamflow.services.dynamic_mesh.remesh import diagnostics
            out(f'[remesh] diagnostics bundle: {diagnostics.write_bundle(case_dir)}')
        except Exception as ex:                                    # never lose the run's own result over it
            out(f'[remesh] diagnostics bundle not written: {type(ex).__name__}: {ex}')
    return outcome


def _event_records(case_dir) -> list:
    try:
        with open(os.path.join(str(case_dir), 'remesh', 'events.jsonl'), encoding='utf-8') as fh:
            return [json.loads(x) for x in fh.read().splitlines() if x.strip()]
    except (OSError, ValueError):
        return []


def _latest_name(case_dir) -> str:
    v = _latest_numeric_time(case_dir)
    return f'{v:g}' if v else ''


def _put_control_back(driver) -> None:
    """After a stop the runner has left its chunk entries in controlDict (endTime = the chunk end ...). Put the
    case's own values back; the next chunk sets its own again, so a restart is unaffected."""
    inner = getattr(getattr(driver, 'runner', None), '_inner', None) or getattr(driver, 'runner', None)
    restore, state = getattr(inner, '_restore_control', None), getattr(inner, '_state', None)
    if callable(restore) and callable(state):
        try:
            restore(driver.case_dir, state(driver.case_dir))
        except Exception as exc:
            logger.warning('control restore failed: %s', exc); _mark_restore_failed(driver.case_dir, exc)  # noqa: E702 FA-A64-5


# --------------------------------------------------------------------------
# Process entry
# --------------------------------------------------------------------------

def _write_exit_code(case_dir, code: int) -> None:
    try:
        from foamflow_core.run import SOLVER_EXIT_FILE
    except Exception:
        SOLVER_EXIT_FILE = '.foamflow_solver.exit_code'
    try:
        with open(os.path.join(str(case_dir), SOLVER_EXIT_FILE), 'w', encoding='utf-8') as fh:
            fh.write(str(code))
    except OSError:
        pass


def build_driver(case_dir, gate, out: Callable[[str], None]):
    """The driver for ``case_dir``: settings from remeshDict, bodies from dynamicMeshDict, snappy rebuild, the WSL
    solver runner wrapped for Stop and progress. Returns ``(driver, controlled_runner)``."""
    from foamflow.services.dynamic_mesh.remesh.backends import SnappyRegionBackend
    from foamflow.services.dynamic_mesh.remesh.gui_adapter import make_runner
    from foamflow.services.dynamic_mesh.remesh.steps import make_driver
    runner = make_runner(gate.settings, case_dir, out)
    driver = make_driver(str(case_dir), gate.settings, SnappyRegionBackend(), runner=runner,
                         generator=gate.generator)
    return driver, runner


def main(argv=None, *, driver_factory: Optional[Callable] = None, gate_fn: Optional[Callable] = None,
         np_: int = 1) -> int:
    ap = argparse.ArgumentParser(prog='remesh run controller')
    ap.add_argument('--case', required=True)
    ap.add_argument('--np', type=int, default=np_)
    a = ap.parse_args(argv)
    case_dir = os.path.abspath(a.case)

    def out(msg: str) -> None:
        print(msg, flush=True)

    from foamflow.services.dynamic_mesh.remesh import run_gate
    gate = (gate_fn or run_gate.check_run)(case_dir, a.np)
    if not gate.ok:
        out(gate.message())
        write_status(case_dir, 'refused', message=gate.message(), codes=gate.codes)
        _write_exit_code(case_dir, EXIT_REFUSED)
        return EXIT_REFUSED
    run_gate.write_origin(case_dir, gate.generator)
    out(f'[remesh] starting in {case_dir}' + (' (resuming)' if can_resume(case_dir) else ''))
    driver, runner = (driver_factory or build_driver)(case_dir, gate, out)
    outcome = run_remesh(case_dir, driver, runner=runner, out=out)
    _write_exit_code(case_dir, outcome.exit_code)
    return outcome.exit_code


def launch(case_dir, np_: int = 1) -> tuple:
    """Start the controller as its own process; returns ``(pid, create_time)`` like ``launchSolver``.

    stdout and stderr go to the case's ``stdout.log`` / ``stderr.log`` (what the log panel tails), with a header
    line like the normal run's.
    """
    import psutil
    import foamflow; from foamflow.coredb import host_environment  # noqa: E702
    case_dir = os.path.abspath(str(case_dir))
    app_root = os.path.dirname(os.path.dirname(os.path.abspath(foamflow.__file__)))
    env = dict(os.environ, **host_environment.variables())
    env['PYTHONPATH'] = app_root + os.pathsep + env.get('PYTHONPATH', '')
    env['PYTHONUNBUFFERED'] = '1'
    env['MSYS_NO_PATHCONV'] = '1'
    clear_stop(case_dir)
    write_status(case_dir, 'running', pid=0, note='starting')      # so a Stop sent at once is seen
    cmd = [sys.executable, '-m', 'foamflow.services.dynamic_mesh.remesh.run_controller',
           '--case', case_dir, '--np', str(int(np_))]
    kwargs = {}
    if os.name == 'nt':
        kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs['start_new_session'] = True
    with open(os.path.join(case_dir, 'stdout.log'), 'w', encoding='utf-8') as so, \
            open(os.path.join(case_dir, 'stderr.log'), 'w', encoding='utf-8') as se:
        so.write('moving-body remeshing run\n')
        so.flush()
        p = subprocess.Popen(cmd, cwd=app_root, env=env, stdout=so, stderr=se, stdin=subprocess.DEVNULL, **no_window_kwargs(kwargs.pop('creationflags', 0)), **kwargs)
    ps = psutil.Process(p.pid)
    return ps.pid, ps.create_time()


# --------------------------------------------------------------------------
# Is remeshing on?  (the facade's dispatch decision)
# --------------------------------------------------------------------------

def enabled_in_case(case_dir) -> bool:
    """``system/remeshDict`` exists and names a formulation other than off (the case on disk is authoritative)."""
    path = os.path.join(str(case_dir), 'system', 'remeshDict')
    if not os.path.isfile(path):
        return _regionRemeshDictEnabled(case_dir)  # FA-A78-7
    try:
        from foamflow.services.dynamic_mesh.remesh.steps import read_remesh_dict
        return read_remesh_dict(str(case_dir)).enabled
    except Exception:
        return True            # unreadable: let the gate name the problem instead of silently running a plain solver


def enabled_in_coredb() -> bool:
    """Any region's remesh formulation is on in the project (CoreDB), read before the case is generated."""
    try:
        from foamflow.coredb.coredb_reader import CoreDBReader
        from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
        from foamflow.services.dynamic_mesh.remesh.case_zones import region_remesh
        root = DynamicMeshService().getDynamicMesh()
        regions = list(CoreDBReader().getRegions()) or ['']
        return any((s := region_remesh(root, r)) is not None and s.enabled for r in regions)
    except Exception:
        logger.warning('Remesh setting could not be read; the remesh run gate checks the case', exc_info=True); return _project_open()  # noqa: E702 FA-A64-6: never a silent plain solver


# No console window for background child processes (FoamFlow.exe is a windowed build).
# Imported at the end so the lines cited in planning/DEFECT_REGISTER.md do not move;
# the name is looked up when a launch runs.
from foamflow_core.no_window import no_window_kwargs  # noqa: E402


if __name__ == '__main__':
    # run under the package name: ``python -m`` would otherwise make a second copy of this module as __main__, and
    # the StopRequested the runner (imported through the package) raises would not be the one ``run_remesh`` catches
    from foamflow.services.dynamic_mesh.remesh.run_controller import main as _package_main
    sys.exit(_package_main())


def _regionRemeshDictEnabled(case_dir) -> bool:
    """FA-A78-7: a named region's remeshDict is system/<region>/remeshDict (RemeshDict writer).
    Any of them with a formulation other than off sends the run to the remesh path, where
    run_gate refuses a multi-region case with its message instead of a silent plain solver."""
    system = os.path.join(str(case_dir), 'system')
    try:
        names = sorted(os.listdir(system))
    except OSError:
        return False
    for name in names:
        path = os.path.join(system, name, 'remeshDict')
        if not os.path.isfile(path):
            continue
        try:
            from PyFoam.RunDictionary.ParsedParameterFile import ParsedParameterFile
            if str(ParsedParameterFile(path).content.get('formulation', 'off')) != 'off':
                return True
        except Exception:
            return True        # unreadable: let the gate name the problem
    return False


def _project_open() -> bool:
    """FA-A64-6: a read error with a project open is sent to the remesh gate (answer on); with no project
    there is nothing that could have remeshing on."""
    try:
        from foamflow.coredb import coredb
        return bool(coredb.loaded())
    except Exception:   # noqa: BLE001
        return False


def _mark_restore_failed(case_dir, exc) -> None:
    """FA-A64-5: record the failed put-back so the next plain Run is refused with the reason."""
    from foamflow.openfoam.control_dict_runtime import mark_restore_failed
    mark_restore_failed(case_dir, 'the stopped remesh run', exc)
