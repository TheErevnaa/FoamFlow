# -*- coding: utf-8 -*-
"""The command layer: every change and every read the window offers, as a
named field or operation that any caller runs the same way.

    from foamflow.commands import session
    session().execute('fields.set', {'values': {'reference.area': '2.5'}})

Pieces (developer guide: planning/app_api/COMMAND_LAYER.md):

* ``fields`` / ``operations`` -- the entry types; ``registry`` -- every entry
  by id, filled by the family sub-packages (``foamflow/commands/<family>/``,
  each with ``register(registry)``);
* ``errors`` -- the one error taxonomy (extends the Results API's);
* ``transaction`` -- one store transaction per command, rollback detected;
* ``session`` -- runs a command: checks, transaction, jobs, events;
* ``events`` -- a widget-free publisher; ``run_state`` -- run state
  without Qt widgets; ``catalogue`` -- the sorted export and its hash;
* ``route_coverage`` -- which controls of the window have a route
  (``coverage_route_ids``, read by tests/test_app_api_coverage.py).

Nothing under this package imports ``foamflow.view``, PySide6.QtWidgets or
PySide6.QtGui (tests/test_app_cmd_guard.py). Registering the existing layers
reads their source; it does not import them.
"""
from __future__ import annotations

from .catalogue import catalogue, catalogue_hash, catalogue_json  # noqa: F401
from .errors import (CODES, Busy, Cancelled, CommandError, Conflict, ConfirmRequired,  # noqa: F401
                     ExecutionFailed, FieldError, InternalError, NoCase, NotApplicable, NotFound, NotReady,
                     PersistenceFailed, PreconditionFailed, Timeout, ValidationFailed)
from .events import publisher  # noqa: F401
from .registry import default_registry  # noqa: F401
from .route_coverage import coverage_route_ids  # noqa: F401
from .session import Session, current, session  # noqa: F401


def execute(op_id: str, params: dict = None) -> dict:
    """``session().execute``: ``{'ok', 'op', 'result' | 'error'}``."""
    return session().execute(op_id, params)
