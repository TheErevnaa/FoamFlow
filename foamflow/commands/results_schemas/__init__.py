# -*- coding: utf-8 -*-
"""Schemas of the Results operations registered with ``schema: open``
(rewrite stream S6A). No operations of its own: see ``schemas.py``."""


# Step 4 S4 (2026-11-20; APP_FAULTS G-S2): the Setup writes the solver reads are
# refused while it runs (registered by the adapters family before this one:
# families register in name order).  The descriptions come from
# foamflow/commands/adapters/results_descriptions.py (options_api).
def register(registry) -> None:
    import dataclasses
    from foamflow.services.results_api import _ops
    for op_id in _ops.REFUSED_WHILE_SOLVER_RUNS:
        op = registry.operations.get(op_id)
        if op is not None and not op.refused_while_solver_runs:
            registry.operations[op_id] = dataclasses.replace(op, refused_while_solver_runs=True)
