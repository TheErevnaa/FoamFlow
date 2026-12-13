# -*- coding: utf-8 -*-
"""Who started the solver run that runs now or ended last: a command or the window (R11.8 F4, 2026-12-13).

A command that starts a run (run.start, run.batch, run.generate_and_run, run.existing_case, run.continue,
run.batch.start; a local API or MCP caller) runs it as a job of the command session
(``foamflow.commands.session``): the job's task is named ``job <operation id>``. The Run page of the
window awaits the same facade methods (``WorkflowAPIFacade.run_solver`` / ``run_batch``) in a task of its
own. ``install`` wraps both methods so that each run records which of the two started it.

The main window reads ``by_command()`` when the run ends: a person's run keeps the modal "Calculation
Terminated" message; a command's run reports its end through the API (the job, run.page.status) and the
window shows the message in its status bar instead of a modal that would hold every later API call
(busy, modal_dialog).
"""
from __future__ import annotations

import asyncio
import functools

JOB_TASK_PREFIX = 'job '        # commands.session.Session._start_job names each job's task so

_last = {'by_command': False}


def by_command() -> bool:
    """True when the run that runs now (or ended last) was started by a command."""
    return bool(_last['by_command'])


def in_command_job() -> bool:
    """True inside the task of a command session's job."""
    try:
        task = asyncio.current_task()
    except RuntimeError:            # no running loop: a direct call, not a job
        return False
    name = task.get_name() if task is not None else ''
    return bool(name) and name.startswith(JOB_TASK_PREFIX)


def record() -> None:
    _last['by_command'] = in_command_job()


def _recording(method):
    @functools.wraps(method)
    async def run(self, *args, **kwargs):
        record()
        return await method(self, *args, **kwargs)
    return run


def install(facade_class) -> None:
    """Wrap the facade's run_solver and run_batch (once)."""
    for name in ('run_solver', 'run_batch'):
        method = getattr(facade_class, name)
        if getattr(method, '_records_starter', False):
            continue
        wrapped = _recording(method)
        wrapped._records_starter = True
        setattr(facade_class, name, wrapped)
