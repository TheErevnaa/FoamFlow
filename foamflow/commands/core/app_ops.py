# -*- coding: utf-8 -*-
"""``app.state`` and ``app.quit``: the application itself.

The command layer never imports the window. The window hands its part over
at start with one call (planning/app_api/W2_WIRING_TODO.md)::

    from foamflow.commands.core.app_ops import set_app_host
    set_app_host(quit=self.quitFromCommand, unsaved=lambda: self._project.isModified)

* ``quit(discard_unsaved: bool)`` closes the application **without any
  question box**: unsaved changes are dropped when ``discard_unsaved`` is
  true. ``app.quit`` only calls it after its own checks, and on the next turn
  of the event loop, so the answer to the caller goes out first.
* ``unsaved()`` answers whether the open project has changes not saved.

``app.quit`` (destructive: ``confirm=true``; plan query ``app.state``):

* no host set: ``not_ready`` (reason ``no_app_host``);
* unsaved changes and ``discard_unsaved`` false: ``precondition_failed``
  (reason ``unsaved_changes``): nothing is asked, nothing closes;
* a solver or batch running: ``busy`` (``solver_running``), unless
  ``force``; the host's quit then does what the window does on close.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Callable, Optional

from .. import run_state
from ..errors import Busy, NotReady, PreconditionFailed
from ..operations import Operation, Param

logger = logging.getLogger(__name__)

QUIT_DELAY_S = 0.2          # the answer leaves before the window starts closing

_host: dict = {}


def set_app_host(quit: Optional[Callable[[bool], object]] = None,
                 unsaved: Optional[Callable[[], bool]] = None) -> None:
    """Set (or, with no arguments, clear) the window's part of ``app.*``."""
    _host.clear()
    if quit is not None:
        _host['quit'] = quit
    if unsaved is not None:
        _host['unsaved'] = unsaved


def app_host() -> dict:
    return dict(_host)


def _case_open() -> bool:
    try:
        from foamflow.coredb import coredb
        return bool(coredb.loaded())
    except Exception:                       # noqa: BLE001 - a probe never raises
        return False


def _unsaved() -> Optional[bool]:
    probe = _host.get('unsaved')
    if probe is None:
        return None
    try:
        return bool(probe())
    except Exception:                       # noqa: BLE001
        logger.debug('app.state: the unsaved probe failed', exc_info=True)
        return None


def state() -> dict:
    from foamflow import build_info
    run = run_state.snapshot()
    busy = bool(run['solver_running'] or run['solver_active'] or run['batch_running'] or run['workflow_busy'])
    return {'version': build_info.version, 'build': build_info.build, 'commit': build_info.commit,
            'case_open': _case_open(), 'unsaved_changes': _unsaved(), 'busy': busy,
            'solver_running': bool(run['solver_running'] or run['solver_active']),
            'batch_running': bool(run['batch_running']), 'workflow_busy': bool(run['workflow_busy']),
            'quit_available': 'quit' in _host}


def _schedule(fn: Callable[[], object]) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is None:
        try:
            loop = asyncio.get_event_loop()
        except RuntimeError:
            loop = None
    if loop is not None and loop.is_running():
        loop.call_later(QUIT_DELAY_S, fn)
    else:
        fn()


def quit_app(discard_unsaved: bool = False, force: bool = False) -> dict:
    hook = _host.get('quit')
    if hook is None:
        raise NotReady('the window has not handed over its quit hook', reason='no_app_host')
    unsaved = _unsaved()
    if unsaved and not discard_unsaved:
        raise PreconditionFailed('the project has unsaved changes: save first, or call again with '
                                 'discard_unsaved=true', reason='unsaved_changes')
    if not force and run_state.solver_busy():
        raise Busy('a solver or batch is running: stop it first, or call again with force=true',
                   reason='solver_running')

    def close():
        try:
            result = hook(bool(discard_unsaved))
            if asyncio.iscoroutine(result):
                from foamflow.core_utils import tasks
                tasks.spawn(result, name='app.quit')   # held until done; a failure is reported
        except Exception:                   # noqa: BLE001 - logged; the caller already has its answer
            logger.exception('app.quit: the window could not close')

    _schedule(close)
    return {'quitting': True, 'discard_unsaved': bool(discard_unsaved), 'unsaved_changes': unsaved}


STATE_SCHEMA = {
    'type': 'object',
    'required': ['version', 'build', 'commit', 'case_open', 'unsaved_changes', 'busy', 'solver_running',
                 'batch_running', 'workflow_busy', 'quit_available'],
    'properties': {'version': {'type': ['string', 'null']}, 'build': {'type': ['integer', 'null']},
                   'commit': {'type': ['string', 'null']}, 'case_open': {'type': 'boolean'},
                   'unsaved_changes': {'type': ['boolean', 'null'],
                                       'description': 'null when the window has not said'},
                   'busy': {'type': 'boolean'}, 'solver_running': {'type': 'boolean'},
                   'batch_running': {'type': 'boolean'}, 'workflow_busy': {'type': 'boolean'},
                   'quit_available': {'type': 'boolean'}}}
QUIT_SCHEMA = {'type': 'object', 'required': ['quitting', 'discard_unsaved', 'unsaved_changes'],
               'properties': {'quitting': {'type': 'boolean'}, 'discard_unsaved': {'type': 'boolean'},
                              'unsaved_changes': {'type': ['boolean', 'null']}}}


def operations(registry) -> list:
    return [
        Operation('app.state', 'app', state, result='object', result_schema=STATE_SCHEMA, needs_case=False,
                  description='version, build, case open, unsaved changes, busy; the plan query of app.quit'),
        Operation('app.quit', 'app', quit_app,
                  (Param('discard_unsaved', 'boolean', required=False, default=False,
                         description='drop unsaved changes; never asks a question'),
                   Param('force', 'boolean', required=False, default=False,
                         description='close even while a solver or batch runs')),
                  result='object', result_schema=QUIT_SCHEMA, errors=('not_ready', 'precondition_failed', 'busy'),
                  reads=False, destructive=True, needs_case=False, plan_op='app.state',
                  description='close the application (after the answer is sent)'),
    ]


__all__ = ['set_app_host', 'app_host', 'state', 'quit_app', 'operations', 'QUIT_DELAY_S']
