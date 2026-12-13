# -*- coding: utf-8 -*-
"""Answers for the workflow facade's run probes when no window made the
facade. Building the facade needs the window's ``Project`` (an assertion in
``foamflow/coredb/project.py:instance``), so ``run.solver_running`` and
``case.status`` failed with ``internal_error`` without one. Both are read
from the solver process probe instead (``run_state.solver_running``: any
solver process of the machine, as the Results pages use it).

``case.status`` without a window says ``RUNNING`` (2) while a solver process
runs and ``NONE`` (0) otherwise: the ended / error states are kept by the
window's case manager and are not known here.
"""
from __future__ import annotations

from typing import Optional


def _running() -> bool:
    from .. import run_state
    return run_state.solver_running()


def _case_status():
    from foamflow.solver_status import SolverStatus
    return SolverStatus.RUNNING if _running() else SolverStatus.NONE


PROBES = {'is_solver_running': _running, 'get_case_status': _case_status}


def probe(member: str) -> Optional[object]:
    """The no-window answer for ``member``, or None when the window's facade
    exists or ``member`` has no such answer (the facade is then asked)."""
    from .. import run_state
    fn = PROBES.get(member)
    if fn is None or run_state.facade() is not None:
        return None
    return fn


__all__ = ['probe', 'PROBES']
