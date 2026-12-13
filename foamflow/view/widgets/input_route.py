# -*- coding: utf-8 -*-
"""R-SOL (one code path, 2026-11-18): the shared input widgets (volume fractions, user-defined
scalars, phase temperature treatment, potential patch treatment) store through the ``inputs.*.set``
operations, the operations an API client calls.

A widget that queues on its dialog's ``CoreDBWriter`` queues the operation call itself
(``CoreDBWriter.callFunction``): it runs in the writer's transaction, at the widget's place in
the dialog's order, so the dialog's commit stays one transaction and a refusal rolls it back.
A store that is not the loaded project's, a writer that cannot queue a call, or an address the
operations do not take leaves the caller on its former body (``None`` here)."""
from __future__ import annotations

import re

_REGION = r'/regions/region\[name="(?P<region>[^"]*)"\]'
_BOUNDARY = re.compile(r'.*/boundaryConditions/boundaryCondition\[@bcid="(?P<bcid>\d+)"\]$')
_INITIAL = re.compile('^' + _REGION + r'/initialization/initialValues$')
_SECTION = re.compile('^' + _REGION + r'/initialization/advanced/sections/section\[name="(?P<section>[^"]*)"\]$')


def project_open() -> bool:
    from foamflow.coredb import coredb
    return coredb.loaded()


def target_of(xpath: str, subpath: str = ''):
    """The ``inputs`` target ({'kind': 'boundary' | 'initial_values' | 'section', ...}) of the
    holder ``xpath`` (``subpath`` stripped from its end), or None."""
    if not isinstance(xpath, str):
        return None
    base = xpath[:-len(subpath)] if subpath and xpath.endswith(subpath) else xpath
    if subpath and base == xpath:
        return None
    if m := _BOUNDARY.match(base):
        return {'kind': 'boundary', 'bcid': int(m.group('bcid'))}
    if m := _INITIAL.match(base):
        return {'kind': 'initial_values', 'region': m.group('region')}
    if m := _SECTION.match(base):
        return {'kind': 'section', 'region': m.group('region'), 'section': m.group('section')}
    return None


def _call(op_id, params, db=None):
    """A queued item of the writer: the operation, through the session (``db`` is the writer's
    open transaction, which the operation's own transaction nests in)."""
    from foamflow.commands import session
    return session().call(op_id, params)


def can_queue(writer) -> bool:
    from foamflow.coredb.coredb_writer import CoreDBWriter
    return project_open() and isinstance(writer, CoreDBWriter)


def queue(writer, op_id: str, params: dict, label: str = None) -> None:
    """Queue ``op_id`` with ``params`` on ``writer`` (see the module doc)."""
    writer.callFunction(_call, (op_id, params), label or op_id)


__all__ = ['project_open', 'target_of', 'can_queue', 'queue']


# BND2 (2026-11-20; module tail): a widget's former body queued whole on a dialog's writer, so the
# widget files hold no store write of their own (test_app_cmd_inputs_commands' AST scan); the body
# runs in the writer's transaction at the widget's place, as queue() runs an operation.
def queue_function(writer, fn, label: str) -> None:
    """Queue ``fn(db=<the writer's transaction>)`` on ``writer``."""
    writer.callFunction(fn, (), label)


__all__ += ['queue_function']
