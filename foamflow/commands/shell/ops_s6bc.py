# -*- coding: utf-8 -*-
"""Operations added by S6Bc: the output dock tabs, the time toolbar's steps.

* ``shell.dock.focus`` -- a click on an output dock's tab (Mesh, Console,
  Residuals, Monitor, ...): the dock becomes the current tab of its area, in
  the Classic window as in the free layouts (``shell.output.reveal`` brings a
  tab forward in the free layouts only).

The provider is the shell controller's ``ShellCommandHost.dockFocus``
(foamflow/view/shell/controller.py). Nothing is written to the case store.

* ``results.graphic_view.time_step`` -- the time toolbar's first / previous /
  next / last and Latest buttons and its slider (a time by its index): the
  clock of the view showing the graphic moves as those controls move it.
  Provider: ``GraphicViewsProvider.timeStep``
  (foamflow/view/results/graphics/graphic_view.py), the part
  ``results_graphic``; the result is that of ``results.graphic_view.playback_set``.
"""
from __future__ import annotations

from ..operations import Param
from . import kit
from .ops import _nonempty

DOCKS = ('regionC.mesh', 'regionC.console', 'regionC.residuals', 'regionC.monitor')
TIME_STEPS = ('first', 'previous', 'next', 'latest', 'index')


def _time_step(action, index=None, graphic=None):
    if action == 'index' and index is None:
        raise kit.bad('index', 'missing', 'index is required with action index', reason='required')
    if action != 'index' and index is not None:
        raise kit.bad('index', 'not_a_choice', 'index is given only with action index')
    if index is not None and index < 0:
        raise kit.bad('index', 'out_of_range', 'index is 0 or more')
    return {'action': action, 'index': index, 'graphic': graphic}


def operations() -> list:
    return [
        kit.live('shell.dock.focus', 'shell', 'dockFocus',
                 (Param('name', 'string', description='the dock (regionC.mesh, regionC.console, regionC.residuals, '
                                                      'regionC.monitor, or another dock of the window)'),),
                 check=_nonempty('name'), errors=('not_found',),
                 result='{name: string, current: boolean}',
                 description='Click an output dock\'s tab: the dock becomes the current tab of its area, as the '
                             'tab\'s own click does (in the free layouts the output tabs are brought forward by '
                             'shell.output.reveal). An unknown dock: not_found. Result {name, current}',
                 source='view.main_window.dock_view.DockView.focusDock'),
        _time_step_op(),
    ]


def _time_step_op():
    from ..results_graphics.window import _live, _opt
    return _live('results.graphic_view.time_step', 'timeStep',
                 (Param('action', 'string', choices=TIME_STEPS,
                        description='first, previous, next, latest (the last time), or index (the time at index)'),
                  _opt('index', 'integer', "the time's index (0 = the first time) with action index")),
                 check=_time_step, errors=('validation_failed',),
                 description="The time toolbar's |<, <, >, >| and Latest buttons, and its slider (action index): "
                             'the clock of the view showing the graphic moves. An index past the last time: '
                             'validation_failed out_of_range; a view with no time controller: precondition_failed '
                             'no_time. Result as results.graphic_view.playback_set (index, count, time, ...)',
                 source='view.results.graphics.time_toolbar.TimeToolbar (step buttons, slider)')
