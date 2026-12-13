# -*- coding: utf-8 -*-
"""Schemas the ``run`` family closes on adapter operations of the workflow
facade that the Run page uses (their result could not be derived from the
code). Attached by ``registry.build()``."""

SCHEMAS = {
    # WorkflowAPIFacade.stop_solver: writes stopAt to controlDict; nothing is returned. A failed write
    # raises (the run state is put back) and the page shows "Could not stop the solver: ...".
    'run.stop': {'result': {'type': 'null'}},
    # WorkflowAPIFacade.force_kill_solver: kills the process and marks the run stopped.
    'run.kill': {'result': {'type': 'null'}},
    # WorkflowAPIFacade.stop_batch_run: null when the stop was requested; its failure text raises
    # execution_failed (FF-0870, owner decision 2026-12-02).
    'batch.stop': {'result': {'type': 'null'}},
}
