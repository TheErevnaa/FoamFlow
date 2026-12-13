# -*- coding: utf-8 -*-
"""Run state without loading Qt widgets.

The workflow facade (``foamflow.services.workflow_api_facade``) imports
``qasync``, which loads PySide6.QtWidgets and QtGui. This module never imports
it: it reads the facade instance only when the window has already made one
(``sys.modules``). When no facade exists, nothing in this process can have
started a solver, so the answers are "not running".

The solver and workflow probes are the ones the Results layer uses
(``foamflow.services.results_api._base``), so the two layers refuse on the
same rule.
"""
from __future__ import annotations

import sys
from typing import Optional

FACADE_MODULE = 'foamflow.services.workflow_api_facade'


def facade():
    """The facade instance if the window made one; never constructs it."""
    mod = sys.modules.get(FACADE_MODULE)
    if mod is None:
        return None
    return getattr(getattr(mod, 'WorkflowAPIFacade', None), '_instance', None)


def _ask(name: str, default=False):
    inst = facade()
    if inst is None:
        return default
    try:
        return bool(getattr(inst, name)())
    except Exception:                       # noqa: BLE001 - a probe never raises
        return default


def solver_running() -> bool:
    """A solver process runs now (any case)."""
    from foamflow.services.results_api._base import solver_running as probe
    return bool(probe(None))


def solver_active() -> bool:
    """A solver is running or still starting (what the window disables on)."""
    return _ask('is_solver_active')


def batch_running() -> bool:
    return _ask('is_batch_running')


STATE_MODULE = 'foamflow.services.workflow_state_service'


def _state_service():
    """The workflow state service if something already imported it. Importing
    it here would load QtGui (it imports the project, which imports graphics);
    and if nothing imported it, nothing can have locked it."""
    mod = sys.modules.get(STATE_MODULE)
    return None if mod is None else getattr(mod, 'WorkflowStateService', None)


def workflow_busy() -> bool:
    if facade() is None and _state_service() is None:
        return False
    from foamflow.services.results_api._base import workflow_busy as probe
    return bool(probe())


def solver_busy() -> bool:
    """The rule behind ``refused_while_solver_runs``."""
    return solver_running() or solver_active() or batch_running()


def run_state() -> Optional[str]:
    """The workflow run state (``RunState`` value), or None when unknown."""
    inst = facade()
    try:
        if inst is not None:
            return inst.get_run_state().value
        service = _state_service()
        return None if service is None else service.get_run_state().value
    except Exception:                       # noqa: BLE001
        return None


def snapshot() -> dict:
    return {'solver_running': solver_running(), 'solver_active': solver_active(),
            'batch_running': batch_running(), 'workflow_busy': workflow_busy(),
            'run_state': run_state(), 'window_workflow': facade() is not None}


__all__ = ['facade', 'solver_running', 'solver_active', 'batch_running', 'workflow_busy', 'solver_busy',
           'run_state', 'snapshot']
