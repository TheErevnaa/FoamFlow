# -*- coding: utf-8 -*-
"""The cell selection editor (S6-5 part d,
``foamflow/view/results/workspace/cell_selection_editor.py``) through the
command layer.

The editor already talks to the Results API's ``cell_selections`` sub-API
only (create, rename, set, get, validate, describe, condition_sources,
evaluate, report, export_cells, export_quantities, list). Those methods are
the adapter operations ``results.cell_selections.<method>``
(``commands/adapters/options_api.py``), so the editor is routed by handing it
:class:`CommandApi` in place of the sub-API: every method call becomes
``session.call('results.cell_selections.<method>', params, raw=True)``. The
operation calls the same method on the same case, so the editor receives the
same objects (records, Results jobs, receipts) and, for a refusal, the same
exception the method raised (the command error is unwrapped to its cause), so
the editor shows the same texts. With no project open the sub-API is called
directly (the session's rule for the window: commands only with a store).

The editor's window actions are operations on the live editor (provider
``cell_selection``, attached by the editor):

* ``workspace.cell_selection.editor.state`` -- what the editor shows;
* ``workspace.cell_selection.show_in_graphic`` -- "Show in a graphic" (a
  contour graphic on the saved selection, the editor's showRequested);
* ``workspace.cell_selection.editor.cancel`` -- Cancel (pending jobs
  cancelled, the surface editor closed).
"""
from __future__ import annotations

from ..shell import kit

PREFIX = 'results.cell_selections.'
PART = 'cell_selection'


def store_open() -> bool:
    """A project is open (the operations run only then; else the sub-API itself)."""
    from foamflow.coredb import coredb
    return coredb.loaded()


def _registered(op_id: str) -> bool:
    from ..session import current
    return op_id in current().registry.operations


def run(op_id: str, params: dict):
    """Run ``op_id`` in-process and return the method's own value; a refusal
    is raised as the exception the method raised."""
    from ..errors import CommandError
    from ..session import current
    try:
        return current().call(op_id, params, raw=True)
    except CommandError as exc:
        cause = exc.__cause__
        if cause is not None and cause is not exc:
            raise cause from None
        raise


class CommandApi:
    """The ``cell_selections`` sub-API, called through its operations."""

    def __init__(self, inner):
        self._inner = inner

    @property
    def inner(self):
        return self._inner

    def __getattr__(self, name):
        value = getattr(self._inner, name)
        op_id = PREFIX + name
        if name.startswith('_') or not callable(value) or not _registered(op_id):
            return value

        def call(*args, **kwargs):
            if not store_open():
                return value(*args, **kwargs)
            from ..session import current
            names = [p.name for p in current().registry.operation(op_id).params]
            params = dict(zip(names, args))
            params.update(kwargs)
            return run(op_id, params)
        call.__name__ = name
        call.op_id = op_id
        return call


STATE_SCHEMA = ('{id: string|null, name: string, definition: string (encoded, or "" when the form does not '
                'read), readout: string, error: string, use: string, conditions: integer, '
                'buttons: object (key -> enabled)}')


def operations() -> list:
    return [
        kit.live('workspace.cell_selection.editor.state', PART, 'state', result=STATE_SCHEMA,
                 description='query: what the open cell selection editor shows (name, the definition its form '
                             'reads, readout, error and use texts, the Use buttons). No editor open: '
                             'precondition_failed.'),
        kit.live('workspace.cell_selection.show_in_graphic', PART, 'showInGraphic',
                 result='{shown: boolean, id: string|null}',
                 description='"Show in a graphic": a contour graphic on the saved selection the editor shows '
                             '(the editor\'s showRequested). A selection not saved yet: precondition_failed '
                             'not_saved.'),
        kit.live('workspace.cell_selection.editor.cancel', PART, 'cancel', result='{cancelled: boolean}',
                 description='Cancel: the editor\'s pending jobs are cancelled and the surface editor closes.'),
    ]
