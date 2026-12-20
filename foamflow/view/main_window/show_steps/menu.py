# -*- coding: utf-8 -*-
"""View > Show steps made by a connected program (planning/MCP_SHOW_STEPS_PLAN_2026-12-20.md section 3.1).

A submenu of the hold, like View > Show resource usage: Off, 0.25, 0.5, 1, 2, 3, 5, 10 s (a value a program set
that is none of these is shown ticked as its own row). The choice goes through ``window.show_steps`` when the
window is the attached project window, else straight to the command layer's keeper
(``foamflow/commands/window/show_steps.py``); the window code writes no store itself.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

OBJECT_NAME = 'menuShowSteps'


def _presets():
    from foamflow.commands.window.show_steps import PRESETS
    return (0.0, *PRESETS)


def _objectName(seconds: float) -> str:
    return 'actionShowSteps_' + ('off' if seconds <= 0 else f'{seconds:g}'.replace('.', '_'))


def _current() -> float:
    try:
        from foamflow.commands.window.show_steps import answer
        return float(answer()['seconds'])
    except Exception:                       # noqa: BLE001
        return 1.0


def install(window):
    """Add the submenu to the View menu; answers it."""
    from PySide6.QtGui import QActionGroup
    view = window._ui.menuView
    menu = view.addMenu(window.tr('Show steps made by a connected program'))
    menu.setObjectName(OBJECT_NAME)
    menu.setToolTipsVisible(True)
    menu.menuAction().setToolTip(window.tr(
        'While a connected program (the Erevnaa.AI agent) drives this window, each page it changes opens, each '
        'field is shown with its new value and the step is held for the seconds chosen here. Your own steps '
        'are never held.'))
    group = QActionGroup(menu)
    group.setExclusive(True)
    actions = {}
    rows = ((0.0, menu.addAction(window.tr('Off'))),
            (0.25, menu.addAction(window.tr('0.25 s'))),
            (0.5, menu.addAction(window.tr('0.5 s'))),
            (1.0, menu.addAction(window.tr('1 s'))),
            (2.0, menu.addAction(window.tr('2 s'))),
            (3.0, menu.addAction(window.tr('3 s'))),
            (5.0, menu.addAction(window.tr('5 s'))),
            (10.0, menu.addAction(window.tr('10 s'))))
    for seconds, action in rows:
        action.setObjectName(_objectName(seconds))
        action.setCheckable(True)
        action.setData(seconds)
        group.addAction(action)
        action.triggered.connect(lambda _checked=False, s=seconds: _chosen(window, s))
        actions[seconds] = action
    other = menu.addAction('')
    other.setObjectName('actionShowSteps_other')
    other.setCheckable(True)
    other.setEnabled(False)
    group.addAction(other)
    window._showStepsMenu = menu
    window._showStepsActions = actions
    window._showStepsOther = other
    menu.aboutToShow.connect(lambda: tick(window))
    tick(window)
    return menu


def tick(window) -> None:
    """Tick the row of the hold now in the settings file."""
    actions = getattr(window, '_showStepsActions', None) or {}
    other = getattr(window, '_showStepsOther', None)
    seconds = _current()
    action = actions.get(seconds)
    if other is not None:
        other.setVisible(action is None)
        if action is None:
            other.setText(window.tr('{0:g} s (set by a connected program)').format(seconds))
            action = other
    if action is not None and not action.isChecked():
        # signals NOT blocked: the exclusive QActionGroup learns of the tick through the action's 'changed'
        # signal; with them blocked it kept the old row ticked too (live check 2026-12-20: '1 s' and '2 s' both
        # ticked). setChecked emits toggled, never triggered, so no choice (and no write) follows.
        action.setChecked(True)


def _chosen(window, seconds: float) -> None:
    """The View menu choice: through ``window.show_steps`` when this is the attached project window (as the
    resource meters do), else straight to the command layer's keeper."""
    try:
        from foamflow.commands import execute, session
        from foamflow.commands.shell import host
        from foamflow.coredb import coredb
        provider = host.attached('project_window')
        routed = bool(coredb.loaded()) and not session().depth and provider is not None and provider.owns(window)
    except Exception:                       # noqa: BLE001 - no command layer yet (start-up, tests)
        routed = False
    if routed:
        res = execute('window.show_steps', {'seconds': seconds})
        if res.get('ok'):
            tick(window)
            return
        logger.info('window.show_steps refused (%s); applied directly', res.get('error'))
    _chosenLocal(window, seconds)


def _chosenLocal(window, seconds: float) -> None:
    """The window body of the View menu choice, when no operation runs it."""
    from foamflow.commands.window.show_steps import apply
    apply(seconds)
    tick(window)
