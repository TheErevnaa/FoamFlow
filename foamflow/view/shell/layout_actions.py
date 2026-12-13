#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""View-menu layout actions, auto-switch rules and shortcuts (WP-17).

Every action builds a NEW `LayoutState` from the shell's current one and hands
it to `shell.apply(newState)` (I-11); nothing here touches a widget of the
shell directly. The mockup behaviour ported is `doView`, `viewMenu`,
`setPage` and the key handler of
`planning/mockups/gui-viewport-20261016/foamflow-layout.html`.

`foamflow.view.shell.layout_state` (WP-10) is imported lazily inside the
functions that need it, so this module imports without it.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional
import logging
from foamflow.view.shell import interfaces as I

ACTION_PREFIX = 'shell.action.'

PRESET_TEXT = {
    'classic': "Classic · tabbed output (option)",
    'setup': 'Setup · tree + docked page',
    'run': 'Run · console | residuals',
    'results': 'Results · big model',
    'focus': 'Focus · model only',
}
PRESET_NAME = {'classic': 'Classic', 'setup': 'Setup', 'run': 'Run',
               'results': 'Results', 'focus': 'Focus'}

TOAST_RESULTS = ('Layout switched to Results so the model gets the room. '
                 'Turn this off in Customise.')
TOAST_RUN = 'Layout switched to Run: console and residuals side by side.'


# ---------------------------------------------------------------------------
# Auto-switch (mockup setPage)
# ---------------------------------------------------------------------------

def _pageName(page: Any) -> str:
    if page is None:
        return ''
    name = getattr(page, 'name', None)
    return str(name if name is not None else page)


def pageGroup(page: Any) -> Optional[str]:
    """'Setup' / 'Solution' / 'Results' for a `MenuItem` (or its name)."""
    n = _pageName(page).upper()
    for prefix, group in (('MENU_SETUP', 'Setup'), ('MENU_SOLUTION', 'Solution'),
                          ('MENU_RESULTS', 'Results'),
                          ('SETUP', 'Setup'), ('SOLUTION', 'Solution'),
                          ('RESULTS', 'Results')):
        if n.startswith(prefix):
            return group
    return None


def isRunPage(page: Any) -> bool:
    n = _pageName(page).upper()
    return n in ('MENU_SOLUTION_RUN', 'RUN')


def autoSwitchTarget(state, fromPage, toPage) -> Optional[tuple]:
    """The mockup's setPage rules. Returns `(preset, toastOrNone)` or None.

    Ignores `state.mod`. Active only when `autoSwitch` is on and the preset is
    neither classic nor focus. Rules are tried in the mockup's order:
    1. entering Results from elsewhere -> results;
    2. leaving Results -> run if the new page is Run, else setup;
    3. the Run page while in setup -> run;
    4. leaving Solution for a non-Run, non-Results page while in run -> setup
       (the mockup shows no toast for this one, so the toast is None).
    """
    if not getattr(state, 'autoSwitch', False):
        return None
    if state.preset in ('classic', 'focus'):
        return None
    before, after = pageGroup(fromPage), pageGroup(toPage)
    run = isRunPage(toPage)
    if after == 'Results' and before != 'Results':
        return ('results', TOAST_RESULTS)
    if after != 'Results' and before == 'Results':
        return (('run', 'Layout switched back to Run.') if run
                else ('setup', 'Layout switched back to Setup.'))
    if run and state.preset == 'setup':
        return ('run', TOAST_RUN)
    if before == 'Solution' and not run and state.preset == 'run' and after != 'Results':
        return ('setup', None)
    return None


# ---------------------------------------------------------------------------
# State edits (pure: they return a new state)
# ---------------------------------------------------------------------------

def _layoutState():
    from foamflow.view.shell import layout_state
    return layout_state


def _setKey(state, key: str, value) -> None:
    setter = getattr(state, 'set', None)
    if callable(setter):
        setter(key, value)
    else:
        setattr(state, key, value)
        state.mod = True


def edit(state, **kv):
    """A copy of `state` with `kv` set (mod=True through `LayoutState.set`)."""
    new = state.copy()
    for k, v in kv.items():
        _setKey(new, k, v)
    return new


def editPin(state, edge: str):
    new = state.copy()
    pins = dict(new.pins)
    pins[edge] = not pins.get(edge, False)
    _setKey(new, 'pins', pins)
    return new


def toggleFocusState(state):
    """F11: store the full state and apply focus; again restores it (D-9)."""
    ls = _layoutState()
    if state.preset == 'focus':
        return ls.leaveFocus(state)
    return ls.enterFocus(state)


class _Memory:
    """What an apply function may remember between triggers."""
    prevSheet: Optional[str] = None


def _outShown(state, ctx):
    kv = {'con': True}
    if state.outMode in ('classic', 'min'):
        kv['outMode'] = 'tabs'
    return edit(state, **kv)


def _toolbox(state, ctx):
    if state.tbMode != 'float':
        return edit(state, tbMode='float', tbCol=False)
    return edit(state, tbCol=not state.tbCol)


def _sheetMin(state, ctx):
    if state.sheet == 'min':
        return edit(state, sheet=ctx.prevSheet or 'docked')
    ctx.prevSheet = state.sheet
    return edit(state, sheet='min')


@dataclass
class ActionSpec:
    name: str                     # objectName suffix after ACTION_PREFIX
    text: str
    section: str
    kind: str                     # 'plain' | 'radio' | 'check'
    apply: Callable[[Any, Any], Any]
    checked: Optional[Callable[[Any], bool]] = None
    shortcut: str = ''
    group: str = ''               # radios of one group are exclusive

    @property
    def objectName(self) -> str:
        return ACTION_PREFIX + self.name


def _radio(name, text, section, group, key, value, shortcut=''):
    return ActionSpec(name, text, section, 'radio',
                      lambda s, c, k=key, v=value: edit(s, **{k: v}),
                      lambda s, k=key, v=value: getattr(s, k) == v,
                      shortcut, group)


def _check(name, text, section, key, shortcut=''):
    return ActionSpec(name, text, section, 'check',
                      lambda s, c, k=key: edit(s, **{k: not getattr(s, k)}),
                      lambda s, k=key: bool(getattr(s, k)), shortcut)


#: View-menu areas shown as submenus (section -> menu title).
SUBMENUS = {'Outline': 'Outline', 'Settings sheet': 'Settings sheet',
            'Output area': 'Output area', 'Viewport': 'Viewport'}
#: Mockup review aids: real actions, not offered in the menu.
REVIEW_AIDS = frozenset({'resTree.proposed', 'resTree.today', 'showClear', 'newMarks', 'legend', 'triad'})  # FA-A15-6: no reader
PANELS_SECTION = 'Panels'


def _menuGroup(spec) -> str:
    # radios by their exclusive group; checks of one area together; a plain
    # command on its own
    return spec.group or (spec.kind if spec.kind == 'check' else spec.name)


def buildSpecs() -> list:
    """Every View action of the card, in menu order."""
    sp: list[ActionSpec] = []
    sp.append(ActionSpec('customise', 'Customise layout…', 'top', 'plain',
                         lambda s, c: s, None, 'Ctrl+Shift+L'))
    for i, p in enumerate(I.PRESET_SHORTCUT_ORDER):
        sp.append(ActionSpec(
            'preset.' + p, PRESET_TEXT[p], 'Layout', 'radio',
            lambda s, c, p=p: _layoutState().applyPreset(s, p),
            lambda s, p=p: s.preset == p, 'Alt+%d' % (i + 1), 'preset'))
    sp.append(ActionSpec('resetSizes', 'Reset sizes to standard', 'Layout', 'plain',
                         lambda s, c: _layoutState().resetSizes(s)))
    sp.append(ActionSpec('focus', 'Focus mode', 'Layout', 'plain',
                         lambda s, c: toggleFocusState(s), None, 'F11'))
    sp.append(_check('autoSwitch', 'Switch layout with the section', 'Layout', 'autoSwitch'))

    sp.append(_radio('resTree.proposed', 'New · 7 tabs', 'Results tree', 'resTree', 'resTree', 'proposed'))
    sp.append(_radio('resTree.today', 'Today · 9 tabs (compare)', 'Results tree', 'resTree', 'resTree', 'today'))

    for k, n in (('tree', 'Tree'), ('rail', 'Icon rail'), ('hidden', 'Hidden')):
        sp.append(_radio('nav.' + k, n, 'Outline', 'nav', 'nav', k))
    sp.append(ActionSpec('outlineToggle', 'Collapse or expand the outline', 'Outline', 'plain',
                         lambda s, c: edit(s, nav='rail' if s.nav == 'tree' else 'tree'),
                         None, 'Ctrl+B'))

    sp.append(_radio('sheet.docked', 'Docked', 'Settings sheet', 'sheet', 'sheet', 'docked'))
    sp.append(_radio('sheet.float', 'Floating over the model', 'Settings sheet', 'sheet', 'sheet', 'float'))
    sp.append(ActionSpec('sheet.min', 'Minimised to a tab', 'Settings sheet', 'radio',
                         _sheetMin, lambda s: s.sheet == 'min', 'Ctrl+\\', 'sheet'))
    sp.append(_radio('side.left', 'On the left', 'Settings sheet', 'side', 'side', 'left'))
    sp.append(_radio('side.right', 'On the right', 'Settings sheet', 'side', 'side', 'right'))

    sp.append(ActionSpec('output.shown', 'Shown', 'Output area', 'radio', _outShown,
                         lambda s: bool(s.con) and s.outMode not in ('classic', 'min'),
                         '', 'outshow'))
    sp.append(ActionSpec('output.classic', 'Tabs beside Mesh (today)', 'Output area', 'radio',
                         lambda s, c: edit(s, con=True, outMode='classic'),
                         lambda s: bool(s.con) and s.outMode == 'classic', '', 'outshow'))
    sp.append(ActionSpec('output.min', 'Minimised to a chip', 'Output area', 'radio',
                         lambda s, c: edit(s, con=not s.con),
                         lambda s: not s.con, 'Ctrl+`', 'outshow'))
    for k, n in (('tabs', 'Arrange: tabs'), ('split', 'Arrange: split'), ('tiles', 'Arrange: tiles')):
        sp.append(ActionSpec('outMode.' + k, n, 'Output area', 'radio',
                             lambda s, c, k=k: edit(s, outMode=k, con=True),
                             lambda s, k=k: s.outMode == k, '', 'outMode'))
    for k, n in (('bottom', 'Under the model'), ('right', 'Down the right side'), ('float', 'Floating')):
        sp.append(ActionSpec('outPlace.' + k, n, 'Output area', 'radio',
                             lambda s, c, k=k: edit(s, outPlace=k, con=True),
                             lambda s, k=k: s.outPlace == k, '', 'outPlace'))
    sp.append(_check('autoOpen', 'Open when a run starts', 'Output area', 'autoOpen'))

    sp.append(_radio('tbMode.edges', 'Tools on edge bars', 'Viewport', 'tbMode', 'tbMode', 'edges'))
    sp.append(ActionSpec('tbMode.float', 'Tools in a floating toolbox', 'Viewport', 'radio',
                         _toolbox, lambda s: s.tbMode == 'float', 'T', 'tbMode'))
    for e, n in (('top', 'Pin the top toolbar'), ('right', 'Pin the side rail'), ('bot', 'Pin the bottom bar')):
        sp.append(ActionSpec('pin.' + e, n, 'Viewport', 'check',
                             lambda s, c, e=e: editPin(s, e),
                             lambda s, e=e: bool(s.pins.get(e, False))))
    sp.append(_check('legend', 'Colour legend', 'Viewport', 'legend'))
    sp.append(_check('triad', 'Axes triad', 'Viewport', 'triad'))
    sp.append(_check('showClear', 'Show the clear area', 'Viewport', 'showClear'))
    sp.append(_check('newMarks', 'Mark new controls', 'Viewport', 'newMarks'))
    return sp


# ---------------------------------------------------------------------------
# Qt side
# ---------------------------------------------------------------------------

def _qt():
    from PySide6.QtCore import QObject
    from PySide6.QtGui import QAction, QActionGroup, QKeySequence
    return QObject, QAction, QActionGroup, QKeySequence


def _makeClass():
    QObject, QAction, QActionGroup, QKeySequence = _qt()

    class LayoutActions(QObject):
        """Owns the View-menu layout actions of one ShellFrame."""

        def __init__(self, menuView, shell, parent=None):
            super().__init__(parent if parent is not None else menuView)
            self._menu = menuView
            self._shell = shell
            self._specs = buildSpecs()
            self._actions: dict = {}
            self._groups: dict = {}
            self._memory = _Memory()
            self._toastSink: Optional[Callable[[str], None]] = None
            self._dialog = None
            self._existing = []
            self._build()
            menuView.aboutToShow.connect(self.refresh)
            self.refresh()

        # -- construction ---------------------------------------------------
        def _build(self) -> None:
            """Compact and grouped: Customise, then the layouts (used most) at
            the top level; each area's options in its own submenu, a
            separator between their radio groups; the existing dock toggles
            last under "Panels". The mockup's review aids (results-tree
            comparison, clear-area outline, new-control marks) stay actions
            for the state API but are not offered in the menu."""
            from PySide6.QtWidgets import QMenu
            menu = self._menu
            self._existing = [a for a in menu.actions()]
            for a in self._existing:
                menu.removeAction(a)
            self._submenus = {}
            target, section, group = menu, None, None
            for spec in self._specs:
                act = QAction(spec.text, menu)
                act.setObjectName(spec.objectName)
                if spec.kind != 'plain':
                    act.setCheckable(True)
                if spec.shortcut:
                    act.setShortcut(QKeySequence(spec.shortcut))
                if spec.group:
                    grp = self._groups.get(spec.group)
                    if grp is None:
                        grp = QActionGroup(menu)
                        grp.setExclusive(True)
                        self._groups[spec.group] = grp
                    grp.addAction(act)
                act.triggered.connect(lambda _c=False, s=spec: self._run(s))
                self._actions[spec.name] = act
                if spec.name in REVIEW_AIDS:
                    continue
                if spec.section != section:
                    section, group = spec.section, None
                    if section in SUBMENUS:
                        sub = QMenu(SUBMENUS[section], menu)
                        sub.setObjectName('shell.menu.' + section.replace(' ', ''))
                        sub.aboutToShow.connect(self.refresh)
                        menu.addMenu(sub)
                        self._submenus[section] = sub
                        target = sub
                    else:
                        target = menu
                        if section != 'top':
                            menu.addSection(section)
                elif target is not menu and _menuGroup(spec) != group:
                    target.addSeparator()
                group = _menuGroup(spec)
                target.addAction(act)
            menu.addSection(PANELS_SECTION)
            for a in self._existing:
                menu.addAction(a)

        def submenu(self, section: str):
            return self._submenus.get(section)

        # -- public API -----------------------------------------------------
        def action(self, name: str):
            """The QAction for `name` (with or without the prefix)."""
            return self._actions[name[len(ACTION_PREFIX):] if name.startswith(ACTION_PREFIX) else name]

        def actionNames(self) -> list:
            return [s.objectName for s in self._specs]

        def trigger(self, name: str) -> None:
            self.action(name).trigger()

        def existingActions(self) -> list:
            return list(self._existing)

        def setToastSink(self, sink: Optional[Callable[[str], None]]) -> None:
            self._toastSink = sink

        def refresh(self) -> None:
            """Sync checkmarks with `shell.state()`."""
            state = self._shell.state()
            for spec in self._specs:
                if spec.checked is None:
                    continue
                act = self._actions[spec.name]
                want = bool(spec.checked(state))
                if act.isChecked() != want:
                    grp = self._groups.get(spec.group) if spec.group else None
                    if grp is not None and not want:
                        # an exclusive group cannot uncheck its last action
                        # directly; the newly checked sibling does it.
                        grp.setExclusive(False)
                        act.setChecked(False)
                        grp.setExclusive(True)
                    else:
                        act.setChecked(want)

        def toggleFocus(self) -> None:
            self.trigger('focus')

        def showCustomise(self) -> None:
            """Open the Customise dialog, or close it when already open."""
            import shiboken6
            if self._dialog is not None and not shiboken6.isValid(self._dialog):
                self._dialog = None                 # released after it closed
            if self._dialog is not None and self._dialog.isVisible():
                self._dialog.close()
                return
            from PySide6.QtCore import Qt
            from foamflow.view.shell.customise_dialog import CustomiseDialog
            self._dialog = CustomiseDialog(self._shell, self._menu.window())
            # T3-37: a closed dialog is released, not kept under the window
            self._dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            self._dialog.show()

        def onPageChanged(self, fromPage, toPage) -> Optional[tuple]:
            """Call when the navigator page changes. Applies the auto-switch
            preset when the mockup's rules ask for one; returns
            `(preset, toast)` or None."""
            state = self._shell.state()
            hit = autoSwitchTarget(state, fromPage, toPage)
            if hit is None:
                return None
            preset, toast = hit
            self._shell.apply(_layoutState().applyPreset(state, preset))
            if toast:
                self.toast(toast)
            self.refresh()
            return hit

        def toast(self, text: str) -> None:
            if self._toastSink is not None:
                self._toastSink(text)
                return
            try:
                self._menu.window().statusBar().showMessage(text, 3000)
            except Exception:
                logging.getLogger(__name__).debug('toast: ignored', exc_info=True)

        # -- internals ------------------------------------------------------
        def _run(self, spec: ActionSpec) -> None:
            if spec.name == 'customise':
                self.showCustomise()
                return
            new = spec.apply(self._shell.state(), self._memory)
            self._shell.apply(new)
            self.refresh()

    return LayoutActions


_cls = None


def __getattr__(name):
    global _cls
    if name == 'LayoutActions':
        if _cls is None:
            _cls = _makeClass()
        return _cls
    raise AttributeError(name)


def installViewMenu(menuView, shell):
    """Add the card's View-menu sections to `menuView` (the QMenu
    `_ui.menuView`) for `shell` (the ShellFrame). WP-19 calls this once;
    the existing dock toggles stay, under 'Existing items'."""
    return __getattr__('LayoutActions')(menuView, shell)

# --------------------------------------------------------------------------- #
# S6-7: the View menu runs shell.layout.action.trigger, and the free layout's
# own hosts are the window part ``layout`` (operations layout.*).
# --------------------------------------------------------------------------- #
def _shellRoutes(actions) -> bool:
    """A View-menu action of this window runs the operation: the shell
    provider is attached for the controller that owns these actions and no
    shell operation runs now (the operation triggers the action again,
    which then runs here)."""
    from foamflow.commands.shell import host
    prov = host.attached('shell')
    ctl = prov.controller() if prov is not None and hasattr(prov, 'controller') else None
    if ctl is None or not prov.owns(ctl) or getattr(ctl, '_commandDepth', 0):
        return False
    try:
        return ctl.actions() is actions
    except Exception:  # noqa: BLE001 - a controller being torn down
        return False


def _runCommand(self, spec) -> None:
    if not _shellRoutes(self):
        return _runLocal(self, spec)
    from foamflow.commands import execute
    res = execute('shell.layout.action.trigger', {'action': spec.name})
    if not res['ok']:
        logging.getLogger(__name__).debug('shell.layout.action.trigger refused: %s', res['error'])
    return None


def _runLocal(self, spec) -> None:
    return _RUN_LOCAL[0](self, spec)


_RUN_LOCAL = []


def _routeViewMenu(cls):
    """The class's ``_run`` becomes the routed one (once); its body is kept
    as ``_runLocal`` (``__wrapped__``)."""
    if getattr(cls, '_runLocal', None) is None:
        _RUN_LOCAL.append(cls._run)
        cls._runLocal = _RUN_LOCAL[0]
        _runCommand.__name__ = '_run'
        _runCommand.__qualname__ = 'LayoutActions._run'
        _runCommand.__wrapped__ = _RUN_LOCAL[0]
        cls._run = _runCommand
    return cls


_makeClassLocal = _makeClass


def _makeClass():  # noqa: F811 - the routed class (S6-7)
    return _routeViewMenu(_makeClassLocal())


def _qtWidgets(cls):
    from PySide6.QtWidgets import QApplication
    qapp = QApplication.instance()
    if qapp is None:
        return []
    out = []
    for widget in qapp.topLevelWidgets():
        try:
            if isinstance(widget, cls):
                out.append(widget)
            out.extend(widget.findChildren(cls))
        except RuntimeError:            # a widget being deleted
            continue
    return out


class LayoutHostsProvider:
    """The free layout's hosts of the open window, by plain values."""

    @staticmethod
    def _precondition(text, reason):
        from foamflow.commands.errors import PreconditionFailed
        return PreconditionFailed(text, reason=reason)

    def _controller(self):
        from foamflow.commands.shell import host
        prov = host.attached('shell')
        ctl = prov.controller() if prov is not None and hasattr(prov, 'controller') else None
        if ctl is None:
            raise self._precondition('no FoamFlow window is open', 'no_window')
        return ctl

    def _outline(self):
        host = getattr(self._controller(), '_outline', None)
        if host is None:
            raise self._precondition('the window has no outline host (the Classic window, or not built yet)',
                                     'no_outline')
        return host

    def _sheet(self):
        host = getattr(self._controller(), '_sheet', None)
        if host is None:
            raise self._precondition('the window has no settings sheet host (the Classic window, or not built '
                                     'yet)', 'no_sheet')
        return host

    @staticmethod
    def _status():
        from foamflow.view.shell.status_widgets import StatusWidgets
        found = _qtWidgets(StatusWidgets)
        return found[0] if found else None

    def _customiseDialog(self):
        import shiboken6
        acts = self._controller().actions()
        dlg = getattr(acts, '_dialog', None) if acts is not None else None
        if dlg is not None and shiboken6.isValid(dlg) and dlg.isVisible():
            return dlg
        return None

    # -- layout.state
    def layoutState(self) -> dict:
        ctl = self._controller()
        ol, sh, sw = getattr(ctl, '_outline', None), getattr(ctl, '_sheet', None), self._status()
        out = {'outline': None, 'sheet': None, 'notifications': None,
               'customise_open': self._customiseDialog() is not None}
        if ol is not None:
            out['outline'] = {'mode': ol.mode(), 'width': ol.treeWidth()}
        if sh is not None:
            out['sheet'] = {'mode': sh.mode(), 'side': sh.side(), 'width': sh.width(),
                            'last_width': sh.lastWidth(), 'standard_width': sh.standardWidth()}
        if sw is not None:
            out['notifications'] = {'count': sw.count(), 'items': list(reversed(sw.notifications()))}
        return out

    # -- the outline
    def outlineToggle(self) -> dict:
        self._outline().toggleCollapsed()
        return self.layoutState()

    def outlineWidth(self, width=None, reset=False) -> dict:
        host = self._outline()
        if reset:
            host.resetTreeWidth()               # the grip's double-click
        else:
            host.setTreeWidth(int(width))       # the grip's drag
        return self.layoutState()

    # -- the settings sheet
    def sheetButton(self, button) -> dict:
        sh = self._sheet()
        {'pin': sh._onPin, 'swap': sh._onSwap, 'minimise': sh._onMinimise,
         'chip': sh.toggleMinimised}[button]()
        return self.layoutState()

    def sheetWidth(self, width=None, reset=False) -> dict:
        sh = self._sheet()
        if reset:
            sh._onGripReset()                   # the grip's double-click
            return self.layoutState()
        sh._onGripPressed()                     # press, drag to the width, release
        start = sh.width()
        dx = (int(width) - start) if sh.side() == 'left' else (start - int(width))
        sh._onGripDragged(int(dx))
        sh._onGripReleased()
        return self.layoutState()

    def sheetFloatSize(self, width=None, height=None, reset_width=False, reset_height=False) -> dict:
        sh = self._sheet()
        if sh.mode() != 'float':
            raise self._precondition('the settings sheet is not floating', 'not_float')
        if width is not None:                   # the right edge
            sh._onEdgePressed()
            sh._onEdgeDragged('r', int(width) - sh.width(), 0)
        if height is not None:                  # the bottom edge
            sh._onEdgePressed()
            sh._onEdgeDragged('b', 0, int(height) - sh.height())
        if reset_width:
            sh._onEdgeReset('r')
        if reset_height:
            sh._onEdgeReset('b')
        return self.layoutState()

    # -- the Customise-layout dialog
    def customiseApply(self, preset=None, out_place=None, out_mode=None, nav=None, sheet=None, side=None,
                       tb_mode=None, auto_switch=None, auto_open=None, pin_top=None, pin_right=None,
                       pin_bot=None) -> dict:
        from foamflow.view.shell.customise_dialog import CustomiseDialog
        ctl = self._controller()
        dlg = self._customiseDialog()
        hidden = dlg is None
        if hidden:
            dlg = CustomiseDialog(ctl)          # never shown
        try:
            if preset is not None:
                dlg._onPreset(preset)
            for key, value in (('outPlace', out_place), ('outMode', out_mode), ('nav', nav), ('sheet', sheet),
                               ('side', side), ('tbMode', tb_mode)):
                if value is not None:
                    dlg._onSegment(key, value)
            for key, value in (('autoSwitch', auto_switch), ('autoOpen', auto_open), ('pin.top', pin_top),
                               ('pin.right', pin_right), ('pin.bot', pin_bot)):
                if value is None:
                    continue
                st = dlg.state()
                now = bool(st.pins.get(key[4:], False)) if key.startswith('pin.') else bool(getattr(st, key))
                if now != bool(value):
                    dlg._onToggle(key)          # a tick
            dlg.accept()
        finally:
            if hidden:
                dlg.deleteLater()
        return {'layout': ctl.state().toDict()}

    # -- the notifications
    def notificationsClear(self) -> dict:
        sw = self._status()
        if sw is None:
            raise self._precondition('the window has no status bar notifications', 'no_status')
        sw.clear()
        return {'count': sw.count()}


_LAYOUT_HOSTS = LayoutHostsProvider()


def _attachLayoutHosts():
    from foamflow.commands.shell import host as _host
    _host.attach('layout', _LAYOUT_HOSTS)


_attachLayoutHosts()
