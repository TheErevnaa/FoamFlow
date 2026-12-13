# -*- coding: utf-8 -*-
"""Rules of the Run page (``solution/run/process_information_page.py``):
plain functions over the workflow facade, shared by the page and the ``run``
operations. No widget here: texts are returned in English and the page passes
them through its own ``tr``.

The facade is a parameter (the page passes its own instance, an operation the
window's instance: :func:`facade`).
"""
from __future__ import annotations

import logging
import time

logger = logging.getLogger(__name__)

NO_RESTART_TIME = 'No saved solver time is available to continue from.'
NO_EXISTING_FILES = 'No existing system/controlDict and constant/ case files were found.'
FAMILY_NOT_RUNNABLE = 'The selected solver family is not runnable yet.'
NO_RUNNABLE_SOLVER = 'Could not resolve a runnable solver for this setup.'
SOLVER_ACTIVE = 'A solver process is currently active.'
NO_BATCH_PARAMETER = 'No batch parameter is defined.'
NO_CASE_SCHEDULED = 'No case is scheduled.'
BATCH_NEEDS_ADMIN = 'Run {0} as administrator to enter batch mode'


def facade():
    """The window's workflow facade (made the way the window makes it when
    there is none yet)."""
    from .. import run_state
    inst = run_state.facade()
    if inst is not None:
        return inst
    from ..adapters import workflow
    return workflow._facade()


# --------------------------------------------------------------------------- status
def status_name(status) -> str:
    """The ``SolverStatus`` name, or 'NONE' for no status."""
    return getattr(status, 'name', None) or 'NONE'


def is_active(status) -> bool:
    """The solver waits or runs: the start buttons are disabled, Stop shows."""
    return status_name(status) in ('WAITING', 'RUNNING')


def status_text(status) -> str:
    name = status if isinstance(status, str) else status_name(status)
    if name == 'WAITING':
        return 'Waiting'
    if name == 'RUNNING':
        return 'Running'
    return 'Not Running'


def process_info(fc) -> tuple:
    """``(pid, create time)`` of the live solver process, '-' for none."""
    process = fc.get_solver_process()
    if process:
        return str(process.pid), time.strftime("%Y-%m-%d, %H:%M:%S", time.localtime(process.startTime))
    return '-', '-'


def start_availability(fc) -> tuple:
    """``(enabled, text)`` of Generate & Run and Start Batch Calculation."""
    try:
        from foamflow.openfoam.solver import findSolver
        from foamflow.openfoam.capability_registry import CapabilityRegistry, ImplementationLevel
        solver_cmd = findSolver()
        family_info = CapabilityRegistry.instance().get_family(solver_cmd.physics_family)
        if family_info and isinstance(family_info.status, ImplementationLevel):
            if family_info.status not in (ImplementationLevel.L5_PARITY_CANDIDATE,
                                          ImplementationLevel.L6_PARITY_COMPLETE):
                return False, FAMILY_NOT_RUNNABLE
    except Exception:
        logger.exception('Failed to check solver capability for start button')
        return False, NO_RUNNABLE_SOLVER

    run_gate = fc.can_run()
    if run_gate.success:
        return True, ""

    # An invalid or missing existing config should not trap the user: if the
    # GUI and mesh are complete, Start can regenerate the config and run.
    gen_gate = fc.can_generate_config()
    if gen_gate.success:
        return True, run_gate.message

    return False, gen_gate.message or run_gate.message


def existing_case_availability(fc) -> tuple:
    """``(enabled, text)`` of Run Solver Only."""
    enabled = fc.has_existing_case_files()
    return enabled, "" if enabled else NO_EXISTING_FILES


def continue_availability(fc, live: bool = True) -> tuple:
    """``(enabled, text)`` of Continue from Latest (live mode only)."""
    if not live:
        return False, ""
    if not fc.has_restart_time():
        return False, NO_RESTART_TIME
    return True, f"Continue from time {fc.get_latest_time()}."


def compile_failure_lines(batch: bool = False) -> list:
    """The wmake error lines of a coded boundary condition that did not
    compile in the live case ([] in batch mode or when there are none)."""
    if batch:
        return []
    try:
        from foamflow.openfoam.file_system import FileSystem
        from foamflow.openfoam.boundary_conditions.boundary_expression_runtime import solver_compile_errors
        root = FileSystem.caseRoot()
        return solver_compile_errors(root) if root is not None else []
    except Exception:  # noqa: BLE001 -- the status line must still update
        logger.debug('compile-failure scan failed', exc_info=True)
        return []


def status_rows(fc) -> list:
    """The workflow status table: ``[{item, status, details}]``."""
    out = []
    for row in fc.get_status_rows():
        status_str = row.status.value if hasattr(row.status, 'value') else str(row.status)
        out.append({'item': row.item, 'status': status_str, 'details': row.details})
    return out


def status(fc, live: bool = True, solver_status=None) -> dict:
    """Everything the Run page shows about the run, as a plain dict."""
    st = fc.get_case_status() if solver_status is None else solver_status
    if not live and fc.is_workflow_busy:
        st_shown = 'RUNNING'
    else:
        st_shown = status_name(st)
    pid, created = process_info(fc)
    lines = compile_failure_lines(not live) if st_shown == 'ERROR' else []
    active = st_shown in ('WAITING', 'RUNNING')
    actions = {}
    if active:
        for name in ('generate_and_run', 'run_solver_only', 'continue_from_latest', 'start_batch',
                     'generate_config'):
            actions[name] = {'enabled': False, 'reason': SOLVER_ACTIVE}
        actions['stop'] = {'enabled': True, 'reason': ''}
    else:
        enabled, text = start_availability(fc)
        actions['generate_and_run'] = actions['start_batch'] = {'enabled': enabled, 'reason': text}
        enabled, text = existing_case_availability(fc)
        actions['run_solver_only'] = {'enabled': bool(enabled), 'reason': text}
        enabled, text = continue_availability(fc, live)
        actions['continue_from_latest'] = {'enabled': enabled, 'reason': text}
        actions['generate_config'] = {'enabled': True, 'reason': ''}
        actions['stop'] = {'enabled': False, 'reason': ''}
    text = status_text(st_shown)
    if lines:
        text = 'Failed: boundary condition did not compile: {0}'.format(lines[0])
    return {'status': st_shown, 'text': text, 'pid': pid, 'create_time': created,
            'compile_errors': lines, 'mode': 'live' if live else 'batch', 'actions': actions,
            'rows': status_rows(fc)}


# --------------------------------------------------------------------------- question facts
def initial_field_edits(edits) -> list:
    """The edited files when every manual edit is under 0/ (the case the
    continue question names); [] otherwise."""
    classified = tuple(getattr(edits, "classified", ()))
    changed_initial = [item.path for item in classified if item.path == "0" or item.path.startswith("0/")]
    if not changed_initial or len(changed_initial) != len(classified):
        return []
    return changed_initial


def project_saved() -> bool:
    """False while the project is the unsaved temporary one."""
    from foamflow.coredb.project import Project
    return not Project.instance().isTempProject


def fresh_run_plan(fc) -> dict:
    """The facts of the Generate & Run questions: manual edits that the run
    overwrites, result times it may overwrite, the time it starts at."""
    fc.detect_manual_edits()
    times = list(fc.existing_result_times())
    return {'project_saved': project_saved(), 'manual_edits': bool(fc.has_manual_edits()),
            'result_times': times, 'start_time': fc.generated_start_time() if times else None}


def continue_plan_restart(fc) -> bool:
    """A saved solver time to continue from (else ``no_restart_time``)."""
    return bool(fc.has_restart_time())


def continue_plan(fc) -> dict:
    """The facts of the Continue question."""
    restart = continue_plan_restart(fc)
    edits = initial_field_edits(fc.detect_manual_edits()) if restart else []
    return {'project_saved': project_saved(), 'restart_time_available': restart,
            'latest_time': fc.get_latest_time() if restart else None, 'initial_field_edits': edits}


# --------------------------------------------------------------------------- runs
def approve_overwrite(fc) -> None:
    """A confirmed Generate & Run overwrites the manual edits (P-FX4-1)."""
    if fc.has_manual_edits():
        fc.approve_regeneration_once()


async def start_fresh(fc):
    """Generate the configuration and start the solver (confirmed: force)."""
    from foamflow.services.run_modes import RunMode
    return await fc.run_solver(RunMode.GENERATE_AND_RUN, force=True)


async def run_existing(fc):
    """Run the solver on the case files as they are."""
    from foamflow.services.run_modes import RunMode
    return await fc.run_solver(RunMode.RUN_EXISTING_CASE)


async def continue_latest(fc):
    """Continue the solver from the latest saved time."""
    from foamflow.services.run_modes import RunMode
    return await fc.run_solver(RunMode.CONTINUE_LATEST)


async def start_batch(fc, cases):
    """Run the scheduled batch cases ``[(name, {parameter: value})]``."""
    from foamflow.case_manager import BatchCase
    return await fc.run_batch([BatchCase(name, parameters) for name, parameters in cases])


async def request_stop(fc, write_now: bool):
    """Ask the solver to stop (``writeNow`` / ``noWriteNow``)."""
    await fc.stop_solver(write_now=write_now)


def stop_batch(fc) -> str:
    """Stop the batch after the running case; the failure text ('' when none)."""
    return fc.stop_batch_run()


async def force_stop_kill(fc):
    """Kill the solver process in a worker thread."""
    import asyncio
    await asyncio.to_thread(fc.case_manager.kill)


def force_stop_publish(fc):
    """Publish STOPPED (on the caller's thread, as ``force_kill_solver`` does
    after its kill)."""
    from foamflow.services.workflow_state_service import RunState, WorkflowStateService
    WorkflowStateService.set_run_state(RunState.STOPPED)
    fc.run_state_changed.emit(RunState.STOPPED.value)


async def force_stop(fc):
    """Kill the solver process in a worker thread, then publish STOPPED."""
    await force_stop_kill(fc)
    force_stop_publish(fc)


def batch_mode_permission() -> tuple:
    """``(allowed, text template)``: batch mode makes symbolic links, which
    need an administrator on Windows. The template takes the application name
    (:func:`app_name`)."""
    import ctypes
    import platform
    if platform.system() == 'Windows' and not ctypes.windll.shell32.IsUserAnAdmin():
        return False, BATCH_NEEDS_ADMIN
    return True, ''


def app_name() -> str:
    """The application's full name, as the window shows it (read from the
    window's properties when they are loaded; never imports them)."""
    import sys
    props = getattr(sys.modules.get('app_properties'), 'flowAppProperties', None)
    return getattr(props, 'fullName', None) or 'FoamFlow'


# --------------------------------------------------------------------------- batch parameters
def user_parameters() -> dict:
    """``{name: {'value', 'usages'}}`` of the batch (user) parameters."""
    from foamflow.coredb import coredb
    return coredb.CoreDB().getBatchParameters()


def max_doe_index(names) -> int:
    """The largest n of the cases named ``case_<n>`` (-1 for none)."""
    import re
    maxDoeIndex = -1
    for name in names:
        m = re.match(r"case_(\d+)$", str(name))
        if m:
            maxDoeIndex = max(maxDoeIndex, int(m.group(1)))
    return maxDoeIndex


def write_batch_table(df, parameter_names, file) -> None:
    """Write the batch table to ``file`` (``.xlsx``: Excel, else CSV). An
    empty table is written with the parameter names as its columns."""
    import pandas as pd
    if df.empty:
        columns = ['Case Name'] + list(parameter_names)
        df = pd.DataFrame(columns=columns)
        df.set_index(columns[0], inplace=True)

    if file.endswith('xlsx'):
        df.to_excel(file, index_label='Case Name')
    else:
        df.to_csv(file, sep=',', index_label='Case Name')


def stored_batch_cases():
    """The project's batch table (``pandas.DataFrame``, empty for none)."""
    import pandas as pd
    from foamflow.coredb.filedb import FileDB
    from foamflow.coredb.project import Project
    df = Project.instance().fileDB().getDataFrame(FileDB.Key.BATCH_CASES.value)
    return pd.DataFrame() if df is None else df


def result_json(res) -> dict:
    """A ``WorkflowResult`` as a plain dict."""
    return {'success': bool(res.success), 'message': str(res.message or ''),
            'errors': [str(e) for e in (getattr(res, 'errors', None) or [])],
            'blocking': bool(getattr(res, 'blocking', False)), 'data': dict(getattr(res, 'data', None) or {})}


# --------------------------------------------------------------------------- staged runs (services/staged_run.py)
NO_STAGED_COPY = 'This case waits for no staged copy: its results are in the case folder.'


def _case_root():
    from foamflow.openfoam.file_system import FileSystem
    return FileSystem.caseRoot()


def staged_status() -> dict:
    """Where the runs of this case take place and the staged copy its results are still in (``None``: none)."""
    from foamflow.services import staged_run
    copy = staged_run.record(_case_root())
    return {'run_location': staged_run.STAGED if staged_run.wanted() else staged_run.IN_PLACE,
            'copy': None if copy is None else {'folder': copy.folder, 'machine': copy.distro, 'id': copy.id,
                                               'place': copy.place, 'problem': copy.problem}}


def staged_text(copy, running: bool) -> str:
    """The line of the Run page about a staged copy ('' when there is none)."""
    if not copy:
        return ''
    if running:
        return (f"The solver runs in {copy['place']}. Results are copied back when it ends. Copy Results Back brings "
                'the finished time folders here now.')
    if copy['problem']:
        return (f"The results are still in {copy['place']}: {copy['problem']}. Copy them back before the next run, or "
                'leave them there.')
    return f"The results are still in {copy['place']}."


async def staged_copy_back(fc) -> dict:
    """Copy the staged results into the case folder (the finished time folders while the solver runs)."""
    import asyncio
    from foamflow.services import staged_run
    root = _case_root()
    running = is_active(fc.get_case_status())
    answer = await asyncio.to_thread(staged_run.copyBack, root, running)
    if answer and answer['copied']:
        from foamflow.services.results.results_service import ResultsService
        await ResultsService.instance().ainvalidate('staged results copied back', 'LAYOUT')
    return answer


def staged_release() -> str:
    from foamflow.services import staged_run
    return staged_run.release(_case_root())
