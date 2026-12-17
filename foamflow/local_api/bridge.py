# -*- coding: utf-8 -*-
"""Hand each call from the server thread to the GUI thread, one at a time.

The GUI thread owns the qasync loop, the store and the case writers. The
server thread never touches Qt, the store or VTK: it wraps the work in a
coroutine and gives it to the GUI loop with ``run_coroutine_threadsafe``.
One ``asyncio.Lock`` on the GUI side makes the calls run one at a time, in
arrival order (the command layer's session serialises nothing itself).

``CommandRunner`` is the work done on the GUI thread for a route: refuse while
a modal dialog runs its own event loop, check path parameters against the
allowed folders (the operation's declared path kinds, else the parameter
names), then ``session().execute``. It answers the envelope of
``envelope.py`` and never raises.

Imports no web library and no Qt at module load.
"""
from __future__ import annotations

import asyncio
import sys
import threading
from typing import Any, Callable, Optional

from . import envelope
from .allow_roots import AllowRoots, PathNotAllowed


class GuiTimeout(Exception):
    """The GUI thread did not answer in time. ``started`` says whether the work
    had begun (it then runs to its end; a call still queued never runs)."""

    def __init__(self, started: bool):
        super().__init__('the window did not answer in time')
        self.started = started


class GuiBridge:
    def __init__(self, loop: asyncio.AbstractEventLoop, gui_ident: Optional[int] = None):
        self.loop = loop
        self.gui_ident = gui_ident if gui_ident is not None else threading.get_ident()
        self._lock: Optional[asyncio.Lock] = None        # made on the GUI loop
        self.calls = 0

    def on_gui_thread(self) -> bool:
        return threading.get_ident() == self.gui_ident

    async def _on_gui(self, fn: Callable[..., Any], args: tuple, state: dict) -> Any:
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            state['started'] = True
            self.calls += 1
            result = fn(*args)
            if asyncio.iscoroutine(result):
                result = await result
            return result

    async def call(self, fn: Callable[..., Any], *args, timeout: float = 30.0) -> Any:
        """From a coroutine on the server thread's own loop."""
        if self.on_gui_thread():
            raise RuntimeError('GuiBridge.call is for the server thread')
        state = {'started': False}
        future = asyncio.run_coroutine_threadsafe(self._on_gui(fn, args, state), self.loop)
        try:
            return await asyncio.wait_for(asyncio.wrap_future(future), timeout)
        except (TimeoutError, asyncio.TimeoutError):
            future.cancel()
            raise GuiTimeout(state['started']) from None


def _modal_dialog_open():
    """A modal dialog runs its own event loop: a call handed over now would run
    inside it (pitfall P6 of the stack trial). False when none is open, else a
    dict naming it (FF-1119h: ``progress`` True for a running progress dialog,
    such as Case Loading, which needs no answer, only time)."""
    widgets = sys.modules.get('PySide6.QtWidgets')
    if widgets is None:
        return False
    try:
        app = widgets.QApplication.instance()
        modal = widgets.QApplication.activeModalWidget() if app is not None else None
    except Exception:                    # noqa: BLE001 - never refuse on a failed probe
        return False
    if modal is None:
        return False
    try:
        return _describe_modal(modal)
    except Exception:                    # noqa: BLE001 - a modal is open; its description failed
        return {'title': '', 'progress': False, 'status': ''}


def _describe_modal(modal) -> dict:
    """FF-1119h: title, and for a running ``widgets.progress_dialog.ProgressDialog``
    (its bar still shown; ``finish``/``abort`` hide it and wait for Close) the
    label it shows."""
    title = str(modal.windowTitle() or '')
    progress_module = sys.modules.get('widgets.progress_dialog')
    kind = getattr(progress_module, 'ProgressDialog', None)
    if kind is None or not isinstance(modal, kind):
        return {'title': title, 'progress': False, 'status': ''}
    ui = getattr(modal, '_ui', None)
    bar = getattr(ui, 'progressBar', None)
    label = getattr(ui, 'label', None)
    running = bar is None or not bar.isHidden()
    return {'title': title, 'progress': bool(running),
            'status': str(label.text()) if label is not None else ''}


_UI_PLACEHOLDER = 'TextLabel'          # widgets/progress_dialog.ui's label before any setLabelText


def busy_answer(op_id: str, modal) -> dict:
    """The busy envelope for an open modal dialog. ``modal`` is the probe's answer:
    True (a dialog, not described) or its description. FF-1119h: while a progress
    dialog runs (Case Loading at project open, 20-30 s on a big project) the answer
    says to wait, not to answer a dialog nobody can answer."""
    info = modal if isinstance(modal, dict) else {}
    details = {'reason': 'modal_dialog'}
    if info.get('title'):
        details['dialog'] = info['title']
    if info.get('progress'):
        details['progress'] = True
        status = ' '.join(str(info.get('status') or '').split())
        if status == _UI_PLACEHOLDER:
            status = ''
        what = info.get('title') or 'a task'
        message = f'loading, please wait: {what} is in progress'
        if status:
            details['status'] = status
            message += f' ({status})'
        return envelope.error(op_id, 'busy', message + '; ask again when it has finished', details)
    return envelope.error(op_id, 'busy', 'a dialog is open in the window; answer it first', details)


class CommandRunner:
    """Runs on the GUI thread. ``session`` is a callable answering the command
    layer's session (the default one unless a test gives its own)."""

    def __init__(self, allow_roots: Optional[AllowRoots] = None, session: Optional[Callable] = None,
                 modal_probe: Callable[[], Any] = _modal_dialog_open):
        self.allow_roots = allow_roots or AllowRoots()
        self._session = session
        self._modal_probe = modal_probe

    def session(self):
        if self._session is not None:
            return self._session()
        from foamflow.commands import session
        return session()

    def run(self, op_id: str, params: Optional[dict]) -> tuple:
        """``(envelope, accepted)``: accepted is True when a long-running
        operation answered with a job."""
        modal = self._modal_probe()
        if modal:
            return busy_answer(op_id, modal), False
        sess = self.session()
        op = sess.registry.operations.get(op_id)
        params = dict(params or {})
        if op is not None:
            try:
                self.allow_roots.check_operation(op, params)
            except PathNotAllowed as refused:
                return envelope.error(op_id, 'path_not_allowed', str(refused),
                                      {'param': refused.param, 'reason': refused.reason},
                                      field=refused.param), False
        body = sess.execute(op_id, params)
        accepted = bool(body.get('ok') and op is not None and op.long_running
                        and isinstance(body.get('result'), dict) and 'job_id' in body['result'])
        return body, accepted

    def catalogue_hash(self) -> str:
        """``foamflow.build_info.catalogue_hash`` for the window's own commands
        (a packaged build carries it); computed for any other registry."""
        if self._session is None:
            from foamflow import build_info
            return build_info.catalogue_hash
        from foamflow.commands.catalogue import catalogue_hash
        return catalogue_hash(self.session().registry)


__all__ = ['GuiBridge', 'GuiTimeout', 'CommandRunner']


# FF-0294: aliases. The path check reads the operation's declared parameters, so
# an old operation id or an old parameter name is resolved before the check (an
# alias must never let a path past the allowed roots); the envelope keeps the id
# the caller sent. Both an old and a new parameter name given: left to the
# session, which refuses the call before anything runs.
_run_without_aliases = CommandRunner.run


def _run_resolving_aliases(self, op_id: str, params: Optional[dict]) -> tuple:
    from foamflow.commands import aliases
    try:
        reg = self.session().registry
    except Exception:                       # noqa: BLE001 - the plain run answers it
        return _run_without_aliases(self, op_id, params)
    current = aliases.resolve(reg, op_id)
    if current == op_id and not aliases.param_aliases(reg).get(op_id):
        return _run_without_aliases(self, op_id, params)
    try:
        params = aliases.canonical_params(reg, current, params)
    except Exception:                       # noqa: BLE001 - both names given: the session refuses
        params = dict(params or {})
    body, accepted = _run_without_aliases(self, current, params)
    if isinstance(body, dict) and body.get('op') == current:
        body = dict(body, op=op_id)
    return body, accepted


_run_resolving_aliases.__wrapped__ = _run_without_aliases
CommandRunner.run = _run_resolving_aliases


# Q-KRW-3 (owner 2026-11-20): the operations the window keeps for people only
# (foamflow/commands/person_only.py: its own layout and File > Load Mesh folder)
# are not offered to API clients, as FF-0290 keeps the Local API switch and
# "Disconnect clients": a call is refused with the reason (an alias resolved
# first), and the catalogue served here leaves them out. The window's own
# in-process calls (session().call) do not pass through the runner.
_run_offering_all = CommandRunner.run


def _run_person_only_refused(self, op_id: str, params: Optional[dict]) -> tuple:
    from foamflow.commands import person_only
    from foamflow.commands.catalogue import served     # T6-K4: the one filter served_catalogue_hash uses
    current = op_id
    try:
        from foamflow.commands import aliases
        current = aliases.resolve(self.session().registry, op_id)
    except Exception:                       # noqa: BLE001 - the id as sent
        pass
    why = person_only.reason(current) or person_only.reason(op_id)
    if why is not None:
        return envelope.error(op_id, person_only.CODE, why, {'reason': person_only.REASON}), False
    body, accepted = _run_offering_all(self, op_id, params)
    if current == 'catalogue.get' and isinstance(body, dict) and body.get('ok'):
        body = dict(body, result=served(body.get('result')))
    return body, accepted


_run_person_only_refused.__wrapped__ = _run_offering_all
CommandRunner.run = _run_person_only_refused


# T6-K4: /v1/health also reports ``served_catalogue_hash``: the hash of the
# catalogue GET /v1/catalogue serves (people-only operations left out), computed
# by foamflow.commands.catalogue.served_catalogue_hash over the same filter the
# runner applies above. ``catalogue_hash`` (the full registry) is unchanged.
def _served_catalogue_hash(self) -> str:
    from foamflow.commands.catalogue import served_catalogue_hash
    return served_catalogue_hash(None if self._session is None else self.session().registry)


def _catalogue_hashes(self) -> dict:
    """Both hashes health reports: ``catalogue_hash`` and ``served_catalogue_hash``."""
    return {'catalogue_hash': self.catalogue_hash(), 'served_catalogue_hash': self.served_catalogue_hash()}


CommandRunner.served_catalogue_hash = _served_catalogue_hash
CommandRunner.catalogue_hashes = _catalogue_hashes
