# -*- coding: utf-8 -*-
"""Operations of the layout family (rewrite stream S6A, S6-7): the free
layout's own hosts -- the outline, the settings sheet, the Customise-layout
dialog and the status bar's notifications.

* ``layout.state`` -- query: the outline (mode, tree width), the settings
  sheet (mode, side, width, last and standard width), the notifications,
  whether the Customise dialog is open.
* ``layout.outline.toggle`` -- the outline's collapse / expand button
  (tree <-> icon rail; Ctrl+B is the View menu's ``outlineToggle``).
* ``layout.outline.width.set`` -- the outline's grip: drag to a width (the
  snap rules: under 24 px hidden, under 160 px the rail) or reset
  (double-click).
* ``layout.sheet.button`` -- a button of the settings sheet's header (pin:
  docked <-> floating; swap: the other side; minimise: to a tab) or its
  minimised tab (the chip: restore / minimise).
* ``layout.sheet.width.set`` -- the docked sheet's grip: drag to a width
  (under 260 px it is minimised on release, as the grip's) or reset.
* ``layout.sheet.float_size.set`` -- the floating sheet's edges: its width,
  its height, or either back to standard / automatic (double-click).
* ``layout.customise.apply`` -- the Customise-layout dialog's choices and OK
  (the open dialog's when it is open; nothing is shown otherwise).
* ``layout.notifications.clear`` -- the notifications menu's Clear all.

The View menu's own layout actions are ``shell.layout.action.trigger`` /
``shell.layout.preset.set`` (the menu runs them). Each operation here runs one
method of the provider layout_actions.py attaches as the window part
``layout``. No window: ``precondition_failed`` (reason ``no_window``); the
window without the free-layout hosts (the Classic window, or before they are
built): ``precondition_failed`` (reason ``no_outline`` / ``no_sheet``). The
layout is a setting of the window, not the case: nothing is written to the
case store. Nothing here opens a dialog or a menu.
"""
from __future__ import annotations

from ..operations import Param
from ..shell import kit

FAMILY = 'layout'
PART = 'layout'
_SHELL = 'view.shell.'

SHEET_BUTTONS = ('pin', 'swap', 'minimise', 'chip')
OUT_PLACES = ('bottom', 'right', 'float')
OUT_MODES = ('tabs', 'split', 'tiles')
NAVS = ('tree', 'rail', 'hidden')
SHEETS = ('docked', 'float', 'min')
SIDES = ('left', 'right')
TB_MODES = ('edges', 'float')
PRESETS = ('classic', 'setup', 'run', 'results', 'focus')


def _opt(name, type_, description='', **kw):
    return Param(name, type_, required=False, default=kw.pop('default', None), nullable=True,
                 description=description, **kw)


def _flag(name, description):
    return Param(name, 'boolean', required=False, default=False, description=description)


def _width_or_reset(field_max=4000):
    def check(**kw):
        width, reset = kw.get('width'), bool(kw.get('reset'))
        if reset and width is not None:
            raise _both('width', 'give width or reset, not both')
        if not reset and width is None:
            raise kit.bad('width', 'missing', 'give width (px) or reset=true')
        if width is not None and not 0 <= int(width) <= field_max:
            raise kit.bad('width', 'out_of_range', f'width must be within 0..{field_max} px')
        return None
    return check


def _float_size(**kw):
    if all(kw.get(k) in (None, False) for k in ('width', 'height', 'reset_width', 'reset_height')):
        raise kit.bad('width', 'missing', 'give width, height, reset_width or reset_height')
    if kw.get('width') is not None and kw.get('reset_width'):
        raise _both('width', 'give width or reset_width, not both', 'reset_width')
    if kw.get('height') is not None and kw.get('reset_height'):
        raise _both('height', 'give height or reset_height, not both', 'reset_height')
    for key in ('width', 'height'):
        value = kw.get(key)
        if value is not None and not 0 <= int(value) <= 8000:
            raise kit.bad(key, 'out_of_range', f'{key} must be within 0..8000 px')
    return None


def operations() -> list:
    L = kit.live
    return [
        L('layout.state', PART, 'layoutState',
          description='query: the free layout\'s hosts -- the outline {mode, width}, the settings sheet {mode, '
                      'side, width, last_width, standard_width}, the notifications {count, items (newest '
                      'first)}, customise_open; a host the window has not built is null',
          source=_SHELL + 'layout_actions (provider)'),
        L('layout.outline.toggle', PART, 'outlineToggle',
          description='The outline\'s collapse / expand button: the tree becomes the icon rail and back (from '
                      'hidden: the last tree or rail). Result: layout.state',
          source=_SHELL + 'outline_host.OutlineHost.toggleCollapsed'),
        L('layout.outline.width.set', PART, 'outlineWidth',
          (_opt('width', 'integer', 'drag the grip to this width (px): under 24 hidden, under 160 the icon '
                                    'rail, else a tree this wide'),
           _flag('reset', 'double-click: the standard width (220 px)')),
          check=_width_or_reset(),
          description='The outline\'s grip (drag, double-click). Result: layout.state',
          source=_SHELL + 'outline_host.OutlineHost.setTreeWidth'),
        L('layout.sheet.button', PART, 'sheetButton',
          (Param('button', 'string', choices=SHEET_BUTTONS,
                 description='pin: docked <-> floating; swap: the other side; minimise: to a tab; chip: the '
                             'minimised tab (restores the last mode and width; on an open sheet: minimise)'),),
          description='A button of the settings sheet\'s header, or its minimised tab. Result: layout.state',
          source=_SHELL + 'sheet_host.SheetHost._onPin / _onSwap / _onMinimise / toggleMinimised'),
        L('layout.sheet.width.set', PART, 'sheetWidth',
          (_opt('width', 'integer', 'drag the grip to this width (px); under 260 the sheet is minimised on '
                                    'release, as the grip\'s'),
           _flag('reset', 'double-click: the standard width')),
          check=_width_or_reset(),
          description='The settings sheet\'s grip (press, drag, release; double-click). Result: layout.state',
          source=_SHELL + 'sheet_host.SheetHost._onGripDragged'),
        L('layout.sheet.float_size.set', PART, 'sheetFloatSize',
          (_opt('width', 'integer', 'drag the right edge to this width (px; at least 260, inside the viewport)'),
           _opt('height', 'integer', 'drag the bottom edge to this height (px; at least 200, inside the '
                                     'viewport)'),
           _flag('reset_width', 'double-click a side: the standard width'),
           _flag('reset_height', 'double-click the bottom: the automatic height')),
          check=_float_size,
          description='The floating settings sheet\'s edges. Not floating: precondition_failed not_float. '
                      'Result: layout.state',
          source=_SHELL + 'sheet_host.SheetHost._onEdgeDragged / _onEdgeReset'),
        L('layout.customise.apply', PART, 'customiseApply',
          (_opt('preset', 'string', 'a layout card (or Standard layout = setup, Back to Classic = classic); '
                                    'applied first', choices=PRESETS),
           _opt('out_place', 'string', 'Output area', choices=OUT_PLACES),
           _opt('out_mode', 'string', 'Arrange', choices=OUT_MODES),
           _opt('nav', 'string', 'Outline', choices=NAVS),
           _opt('sheet', 'string', 'Settings sheet', choices=SHEETS),
           _opt('side', 'string', 'Sheet side', choices=SIDES),
           _opt('tb_mode', 'string', 'Viewport tools', choices=TB_MODES),
           _opt('auto_switch', 'boolean', 'Switch layout with the section'),
           _opt('auto_open', 'boolean', 'Open the output area when a run starts'),
           _opt('pin_top', 'boolean', 'Pin the top toolbar'),
           _opt('pin_right', 'boolean', 'Pin the side rail'),
           _opt('pin_bot', 'boolean', 'Pin the bottom bar')),
          description='The Customise-layout dialog: these choices, in the dialog\'s order (the card, the '
                      'segments, the ticks), then OK, applied to the layout as it is now. The open dialog '
                      'takes them and closes, as its OK does; with none open nothing is shown. Result {layout}',
          source=_SHELL + 'customise_dialog.CustomiseDialog.accept'),
        L('layout.notifications.clear', PART, 'notificationsClear',
          description='The notifications menu\'s Clear all. Result {count}',
          source=_SHELL + 'status_widgets.StatusWidgets.clear'),
    ]


def _both(field: str, message: str, other: str = 'reset'):
    """Two fields given where one is allowed: ``cross_field`` (rule ``conflict``,
    ``fields`` names both; FF-0294, owner's yes 2026-11-18)."""
    from ..errors import ValidationFailed, cross_field_error
    return ValidationFailed(errors=[cross_field_error(field, message, rule='conflict', fields=(field, other))])
