# -*- coding: utf-8 -*-
"""Operations of the shell family (S6-unlisted part 4): the window layout,
the navigator page and the Panels (dock) toggles.

* ``shell.state`` -- query: the layout state, the View menu's checkmarks, the
  layout actions, the navigator page and pages, the Panels toggles.
* ``shell.layout.preset.set`` -- a layout preset (what ``setLayoutPreset``
  does: the current sizes remembered, the preset applied).
* ``shell.layout.action.trigger`` -- a View menu layout action, exactly as
  the menu runs it (Customise layout... opens its dialog, modeless).
* ``shell.region.shown.set`` / ``shell.region.pin.set`` -- an edge bar shown
  or hidden, pinned or not (the viewport chrome's own controls).
* ``shell.page.select`` -- the navigator page (as a click on its row; the
  layout may switch with the section, as the window's does).
* ``shell.output.reveal`` -- an output tab brought forward (free layouts).
* ``shell.panel.set`` -- a Panels toggle of the View menu (a dock shown or
  hidden).

Each runs one method of the shell's provider (``host.attach('shell', ...)``,
``foamflow/view/shell/controller.ShellCommandHost``); no window:
``precondition_failed`` reason ``no_window``. The layout is a setting of the
window, not the case: nothing is written to the case store.
"""
from __future__ import annotations

from ..operations import Param
from . import kit

FAMILY = 'shell'
_CTL = 'view.shell.controller.ShellController'
_ACTIONS = 'view.shell.layout_actions.LayoutActions'

#: the layout presets (foamflow/view/shell/interfaces.PRESET_SHORTCUT_ORDER)
PRESETS = ('classic', 'setup', 'run', 'results', 'focus')
#: the edges of the viewport chrome
EDGES = ('top', 'bot', 'right')
PIN_EDGES = ('top', 'bot', 'right', 'disp')


def _nonempty(field):
    def check(**kw):
        value = kw.get(field)
        if not isinstance(value, str) or not value.strip():
            raise kit.bad(field, 'empty', f'{field} is empty')
        return None
    return check


def operations() -> list:
    L = kit.live
    return [
        L('shell.state', 'shell', 'shellState',
          description='query: the window layout: the layout state (preset, outline, settings sheet, output area, '
                      'pins, shown edges, ...), the View menu\'s checked layout actions, every layout action '
                      '(name, text), the navigator page and the page keys, the Panels toggles (text, shown) and '
                      'whether the free-layout hosts are built', source=f'{_CTL}.state'),
        L('shell.layout.preset.set', 'shell', 'layoutPreset',
          (Param('preset', 'string', choices=PRESETS, description='the layout preset'),),
          description='Apply a layout preset (the current sizes are remembered for the layout left). '
                      'Result {layout}', source=f'{_CTL}.setLayoutPreset'),
        L('shell.layout.action.trigger', 'shell', 'layoutAction',
          (Param('action', 'string', description='a layout action name of shell.state (preset.run, focus, '
                                                 'resetSizes, outMode.split, pin.top, nav.rail, ...; the '
                                                 '"shell.action." prefix may be given)'),),
          check=_nonempty('action'),
          description='Run a View menu layout action, exactly as the menu runs it (a check action toggles; '
                      'Focus mode again restores the layout before it; Customise layout... opens its dialog, '
                      'modeless). An unknown action: validation_failed not_a_choice. Result {action, layout}',
          source=f'{_ACTIONS}._run'),
        L('shell.region.shown.set', 'shell', 'regionShown',
          (Param('edge', 'string', choices=EDGES, description='the edge bar'),
           Param('on', 'boolean', description='shown or hidden')),
          description='Show or hide an edge bar of the viewport (its own hide / show control). Result {layout}',
          source=f'{_CTL}._onShown'),
        L('shell.region.pin.set', 'shell', 'regionPin',
          (Param('edge', 'string', choices=PIN_EDGES, description='the edge bar (disp: the display panel)'),
           Param('on', 'boolean', description='pinned or not')),
          description='Pin or unpin an edge bar of the viewport (its own pin control). Result {layout}',
          source=f'{_CTL}._onPin'),
        L('shell.page.select', 'shell', 'pageSelect',
          (Param('page', 'string', description='the navigator page key: setup, setup_general, setup_models, ..., '
                                               'solution_run, results, results_graphics, results_scenes, ... '
                                               '(shell.state pages)'),),
          check=_nonempty('page'),
          description='Show a navigator page, as a click on its row does (with Switch layout with the section '
                      'on, the layout may switch, as the window\'s does). An unknown page: validation_failed '
                      'not_a_choice. Result {page, layout}',
          source='view.main_window.navigator_view.NavigatorView.setCurrentMenu'),
        L('shell.output.reveal', 'shell', 'outputReveal',
          (Param('name', 'string', description='the output tab (regionC.console, regionC.residuals, '
                                               'regionC.monitor, regionC.mesh, regionC.cards, ...)'),),
          check=_nonempty('name'),
          description='Bring an output tab forward (free layouts; a minimised output area is restored). '
                      'Result {name, revealed} (false in the Classic window or for a tab the output area '
                      'does not hold, as the window\'s)', source=f'{_CTL}.revealOutput'),
        L('shell.panel.set', 'shell', 'panelSet',
          (Param('panel', 'string', description='the Panels toggle text of shell.state (a dock title)'),
           Param('shown', 'boolean', description='shown or hidden')),
          check=_nonempty('panel'),
          description='Show or hide a dock through its Panels toggle in the View menu (the toggle runs only '
                      'when the state differs). An unknown panel: not_found. Result {panel, shown}',
          errors=('not_found',), source='view.main_window.dock_view (QDockWidget.toggleViewAction)'),
    ]
