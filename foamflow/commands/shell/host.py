# -*- coding: utf-8 -*-
"""The live window, as seen by the commands of the presentation families.

The viewport, the shell, the docks and the console hold no store state: an
operation of these families acts on the window that is open. The command layer
never imports the window (``tests/test_app_cmd_guard.py``), so the window hands
itself over: when the main window builds its shell it calls

    from foamflow.commands.shell import host
    host.attach('window', provider)

``provider`` is a plain object of the view layer whose methods take and return
plain JSON values (``foamflow/view/shell/controller.py: ShellCommandHost``).
It answers ``part(name)`` with the provider of one part of the window:
``'viewport'``, ``'console'``, ``'docks'``, ``'scenes'``, ``'images'``.

No window (a script, a test without the GUI): every operation of these
families answers ``precondition_failed`` with reason ``no_window``.
"""
from __future__ import annotations

import threading
from typing import Any, Optional

from ..errors import InternalError, PreconditionFailed

_lock = threading.Lock()
_providers: dict = {}


def attach(kind: str, provider: Any) -> None:
    """Register ``provider`` as the live ``kind`` (the last one wins)."""
    with _lock:
        _providers[kind] = provider


def detach(kind: str, provider: Any = None) -> None:
    """Forget ``kind`` (only if it is still ``provider`` when one is given)."""
    with _lock:
        if provider is None or _providers.get(kind) is provider:
            _providers.pop(kind, None)


def attached(kind: str = 'window') -> Optional[Any]:
    with _lock:
        p = _providers.get(kind)
    alive = getattr(p, 'alive', None)
    if p is not None and callable(alive) and not alive():
        detach(kind, p)
        return None
    return p


def window():
    p = attached('window')
    if p is None:
        raise PreconditionFailed('no FoamFlow window is open', reason='no_window')
    return p


def part(name: str):
    """The provider of one part of the window; ``precondition_failed`` when the
    window or that part does not exist now (reason says which)."""
    p = attached(name)
    if p is not None:
        return p
    w = window()
    got = w.part(name)
    if got is None:
        raise PreconditionFailed(f'the window has no {name} now', reason=f'no_{name}')
    return got


def call(part_name: str, method: str, **kwargs):
    """``part(part_name).method(**kwargs)``. Refusals are the provider's own
    command errors; anything else is mapped by the session."""
    target = part(part_name)
    fn = getattr(target, method, None)
    if fn is None:
        raise InternalError(f'the {part_name} provider has no {method}', method=method)
    return fn(**kwargs)


def via(part_name: str, op: str, params: dict, local, owner=None, log=None):
    """How a control of the window runs its action: as the operation ``op``
    when ``owner`` belongs to the live ``part_name`` provider (its ``owns``),
    otherwise (a widget built on its own by a test, a second window) by
    calling ``local()`` as before. A refusal is logged at debug level (the
    controls ignored the same cases silently); the value is the operation's
    result, or None when refused."""
    prov = attached(part_name)
    owns = getattr(prov, 'owns', None)
    if prov is None or (owner is not None and (owns is None or not owns(owner))):
        return local()
    from .. import execute
    res = execute(op, params)
    if not res['ok']:
        if log is not None:
            log.debug('%s refused: %s', op, res['error'])
        return None
    return res['result']


__all__ = ['attach', 'detach', 'attached', 'window', 'part', 'call', 'via']


# FF-0294 (owner's yes 2026-11-18): "no window" answers ONE code everywhere,
# ``not_ready`` with reason ``no_window`` (API_CONVENTIONS.md). ``part`` and
# ``call`` reach the window through this name, so they answer it too.
_window_precondition_failed = window


def window():      # noqa: F811
    p = attached('window')
    if p is None:
        from ..errors import NotReady
        raise NotReady('no FoamFlow window is open', reason='no_window')
    return p


window.__wrapped__ = _window_precondition_failed


# ---------------------------------------------------------------------------
# FF-0468 (owner's yes 2026-11-20): a refused routed control is TOLD, not only
# logged.  Every control that runs its action as an operation (``via`` here, and
# the routed slots that call ``execute`` or ``call_async`` themselves) hands the
# refusal to ``refused``; the main window attaches one ``refusal_notice``
# provider (foamflow/view/shell/refusal_notice.py) whose ``tell(op, error)``
# shows it in the window's toast and Notifications list.  No window: the log
# only, as before.  Appended at the tail: the lines above are register-cited
# (FF-H712).
def _error_json(error) -> dict:
    to_json = getattr(error, 'to_json', None)
    if callable(to_json):
        return to_json()
    if isinstance(error, dict):
        return dict(error)
    return {'code': 'internal_error', 'message': str(error)}


def refused(op: str, error, log=None) -> bool:
    """Tell the user that ``op`` was refused (``error``: the result's error
    object or a command error). Returns True when a notice was shown."""
    err = _error_json(error)
    if log is not None:
        log.debug('%s refused: %s', op, err)
    notice = attached('refusal_notice')
    tell = getattr(notice, 'tell', None)
    if not callable(tell):
        return False
    try:
        return bool(tell(op, err))
    except Exception:   # noqa: BLE001 - the refusal is in the log; a notice must not break the control
        import logging
        logging.getLogger(__name__).debug('refusal notice not shown', exc_info=True)
        return False


_via_logged_only = via


def via(part_name: str, op: str, params: dict, local, owner=None, log=None):      # noqa: F811
    """As before (the operation when ``owner`` belongs to the live provider,
    else ``local()``); a refusal is told through ``refused``."""
    prov = attached(part_name)
    owns = getattr(prov, 'owns', None)
    if prov is None or (owner is not None and (owns is None or not owns(owner))):
        return local()
    from .. import execute
    res = execute(op, params)
    if not res['ok']:
        refused(op, res['error'], log)
        return None
    return res['result']


via.__wrapped__ = _via_logged_only
__all__ = __all__ + ['refused']


# ---------------------------------------------------------------------------
# R11.8 F6 (MCP pass on 1.1.0, 2026-12-13): a part the open window has not built yet is named as such.
# Several parts are attached by the page that holds them when it is first built (the Results workspace
# when a Results page is first shown; the Plots editor; the Initialization and Numerical Conditions
# editors). No provider attaches 'window', so ``part`` answered every such part with the no-window
# sentence ('no FoamFlow window is open') while the window was open. When the window is open (its
# project_window or shell part is attached) a missing part now answers not_ready with reason
# ``no_<part>``, the page that builds it (details ``page``, a window.page.open choice) and what to do.
# No window at all: no_window, as before. Appended so no register-cited line moves (FF-H712).
PART_PAGES = {
    'workspace': 'MENU_RESULTS_GRAPHICS', 'results_graphic': 'MENU_RESULTS_GRAPHICS',
    'results_section': 'MENU_RESULTS_GRAPHICS', 'surface_editor': 'MENU_RESULTS_GRAPHICS',
    'cell_selection': 'MENU_RESULTS_GRAPHICS', 'results_scenes': 'MENU_RESULTS_SCENES',
    'images': 'MENU_RESULTS_IMAGES', 'quantities': 'MENU_RESULTS_REPORTS',
    'plot_editor': 'MENU_RESULTS_PLOTS', 'chart_properties': 'MENU_RESULTS_PLOTS',
    'animations': 'MENU_RESULTS_ANIMATIONS',
    'initialization_sections': 'MENU_SOLUTION_INITIALIZATION',
    'numerical_conditions_editors': 'MENU_SOLUTION_NUMERICAL_CONDITIONS',
}
_WINDOW_PARTS = ('project_window', 'shell')


def window_open() -> bool:
    """True when a FoamFlow main window is open (it attaches these parts when it is built)."""
    return any(attached(kind) is not None for kind in _WINDOW_PARTS)


def part_not_built_text(name: str) -> str:
    page = PART_PAGES.get(name)
    if page is None:
        return (f'the window has no {name} now: the page or panel that provides it has not been shown yet; '
                'show it, then call again')
    where = ('the Results workspace is built when a Results page is first shown'
             if page.startswith('MENU_RESULTS_') else f'it is built when the page {page} is first shown')
    return (f'the window is open but has no {name} yet: {where}. Open the page with window.page.open '
            f'(page {page}), then call again')


_part_window_attached = part


def part(name: str):      # noqa: F811
    """As before; a part the open window has not built yet answers not_ready ``no_<name>`` (not no_window)."""
    p = attached(name)
    if p is not None:
        return p
    if attached('window') is None and window_open():
        from ..errors import NotReady
        details = {'reason': f'no_{name}'}
        if name in PART_PAGES:
            details['page'] = PART_PAGES[name]
        raise NotReady(part_not_built_text(name), **details)
    return _part_window_attached(name)


part.__wrapped__ = _part_window_attached
__all__ = __all__ + ['window_open', 'part_not_built_text']
