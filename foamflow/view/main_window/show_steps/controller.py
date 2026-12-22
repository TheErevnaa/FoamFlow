# -*- coding: utf-8 -*-
"""Show the steps a connected program makes (planning/MCP_SHOW_STEPS_PLAN_2026-12-20.md sections 3.2-3.3;
WF2).

``foamflow/local_api/bridge.py`` hands every API call to :meth:`ShowStepsController.plan` on the GUI thread.
``plan`` answers None when nothing is shown (the hold is 0, the window is not watched, the call reads, is
refused before it runs, or is the setting itself); the call then runs exactly as without the show. Otherwise
the bridge awaits :meth:`ShowStepsController.run`, which

1. applies the window rule: a visible standalone window is brought forward without taking the keyboard; a
   window hosted in an Erevnaa.AI tab shows and holds as it is; a minimised standalone window, or an
   offscreen/minimal Qt platform, shows and holds nothing (``plan`` already said no);
2. for a change of fields: opens the place of each field (navigator page, tree item, region tab, dialog),
   reveals the field, enters the value visibly (``entry.py``), holds ``seconds``; the first 10 of a long list
   one by one, the rest together with one hold; closes the dialogs it opened, then runs the operation, which
   writes as without the show. A refused change puts the old values back into the widgets;
3. actions and graphics go to ``actions.show_action`` / ``actions.show_graphics`` (lane C); without that
   module the operation runs, then the result is held.

The show writes no store and adds no undo step: values go into widgets with their signals blocked, pages are
opened without the navigator's save-on-leave, and the one operation is the only writer. Holds are
``asyncio.sleep`` on the GUI loop, so the window keeps painting and a person can still click.
"""
from __future__ import annotations

import asyncio
import logging
import sys
import time
import weakref
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from . import entry as _entry

logger = logging.getLogger(__name__)

NEVER_SHOWN = frozenset({'window.show_steps'})
ONE_BY_ONE = 10                 # a long list: the first 10 one by one, the rest together
OPEN_SECONDS = 0.5              # the time limit allowed per shown field for opening its place
MARGIN_SECONDS = 2.0
GRAPHICS_MARGIN_SECONDS = 5.0
TRACE_LENGTH = 400

_active: Optional[weakref.ReferenceType] = None
_GAPS: set = set()


def active() -> Optional['ShowStepsController']:
    """The controller of the window, when one is installed."""
    ctl = _active() if _active is not None else None
    if ctl is None or not ctl.alive():
        return None
    return ctl


def install(window, **kwargs) -> 'ShowStepsController':
    """Make ``window``'s controller the one the local API uses."""
    global _active
    ctl = ShowStepsController(window, **kwargs)
    window._showStepsController = ctl
    _active = weakref.ref(ctl)
    return ctl


def uninstall() -> None:
    global _active
    _active = None


def gaps_seen() -> list:
    """``(op_id, param, why)`` of the fields the show could not find on screen, once each."""
    return sorted(_GAPS)


def _gap(op_id, param, why) -> None:
    key = (str(op_id), str(param), str(why))
    if key not in _GAPS:
        _GAPS.add(key)
        logger.info('show steps: %s %s has no widget on screen (%s)', op_id, param, why)


def _platform_name() -> str:
    try:
        from PySide6.QtGui import QGuiApplication
        return str(QGuiApplication.platformName() or '')
    except Exception:                       # noqa: BLE001
        return ''


def _hosted() -> bool:
    try:
        from foamflow.core_utils.hosting import isHosted
        return isHosted()
    except Exception:                       # noqa: BLE001
        return False


def _seconds_setting() -> float:
    from foamflow.coredb.app_settings import AppSettings
    return float(AppSettings.getShowSteps())


def _lazy(name):
    """``show_steps.<name>`` (lane A's locator, lane C's actions), or None while it is not there."""
    try:
        if name == 'actions':
            from foamflow.view.main_window.show_steps import actions as module
        elif name == 'locator':
            from foamflow.view.main_window.show_steps import locator as module
        else:
            return None
        return module
    except ImportError:
        return None


class _Run:
    """The real operation, run once: ``await runner`` and ``await runner()`` both run it (actions.py may use
    either form) and both answer its result."""

    def __init__(self, fn: Callable[[], Any]):
        self._fn = fn
        self._task = None
        self.done = False
        self.result = None

    async def _go(self):
        if self._task is None:
            async def once():
                value = self._fn()
                if asyncio.iscoroutine(value):
                    value = await value
                self.result, self.done = value, True
                return value
            self._task = once()
            return await self._task
        while not self.done:
            await asyncio.sleep(0.01)
        return self.result

    def __call__(self):
        return self._go()

    def __await__(self):
        return self._go().__await__()


@dataclass
class ShowPlan:
    op: Any
    params: dict
    kind: str                       # 'field' | 'action' | 'graphics'
    seconds: float
    targets: list = field(default_factory=list)
    page: Any = None
    extra_seconds: float = 0.0


def _place_key(target) -> tuple:
    item = getattr(target, 'item', None)
    item_key = tuple(sorted(item.items())) if isinstance(item, dict) else None
    return (getattr(target, 'page', None), item_key, getattr(target, 'region_tab', None),
            getattr(target, 'dialog', None))


class ShowStepsController:
    def __init__(self, window, *, seconds: Optional[Callable[[], float]] = None, locator=None, actions=None,
                 platform: Optional[Callable[[], str]] = None, hosted: Optional[Callable[[], bool]] = None,
                 sleep=None, typing: float = _entry.TYPING_SECONDS):
        self._window = weakref.ref(window) if window is not None else (lambda: None)
        self._seconds = seconds or _seconds_setting
        self._locator = locator
        self._actions = actions
        self._platform = platform or _platform_name
        self._hosted = hosted or _hosted
        self._sleep = sleep or (lambda s: asyncio.sleep(max(0.0, float(s))))
        self.typing = typing
        self.trace: list = []
        self._opened: list = []               # dialogs this show opened, closed before the call answers
        self._restores: list = []
        self._place = None
        self._dialogRoot = None
        self._itemName = ''
        self._itemKey = (None, None)
        self._flashes: list = []
        self._inClick = False; self._persons: set = set()   # ids of dialogs the person opened: never typed into

    # ---- state -------------------------------------------------------------------------------------
    def window(self):
        return self._window()

    def alive(self) -> bool:
        return _entry._alive(self._window())

    def seconds(self) -> float:
        """The hold, read live from the settings file; 0 = off."""
        try:
            value = float(self._seconds())
        except Exception:                   # noqa: BLE001 - an unreadable setting shows nothing
            return 0.0
        return value if value > 0 else 0.0

    def _note(self, event: str, detail: Any = None) -> None:
        self.trace.append((event, time.perf_counter(), detail))
        if len(self.trace) > TRACE_LENGTH:
            del self.trace[:len(self.trace) - TRACE_LENGTH]

    # ---- the window rule ---------------------------------------------------------------------------
    def windowRule(self) -> str:
        """'raise' (standalone, visible), 'show' (hosted in an Erevnaa.AI tab) or 'skip' (no window, an
        offscreen/minimal platform, a minimised or hidden standalone window)."""
        if self._platform() in ('offscreen', 'minimal'):
            return 'skip'
        w = self._window()
        if not _entry._alive(w):
            return 'skip'
        if self._hosted():
            return 'show'
        try:
            if not w.isVisible() or w.isMinimized():
                return 'skip'
        except Exception:                   # noqa: BLE001
            return 'skip'
        return 'raise'

    def bringForward(self) -> None:
        """Above the other windows, without taking the keyboard (no activateWindow, no focus)."""
        w = self._window()
        if not _entry._alive(w):
            return
        if sys.platform == 'win32':
            try:
                import ctypes
                SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_NOOWNERZORDER = 0x1, 0x2, 0x10, 0x200
                ok = ctypes.windll.user32.SetWindowPos(
                    int(w.winId()), 0, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_NOOWNERZORDER)
                if ok:
                    return
            except Exception:               # noqa: BLE001
                pass
        w.raise_()

    # ---- what the call is --------------------------------------------------------------------------
    def kindOf(self, op) -> str:
        actions = self._actions if self._actions is not None else _lazy('actions')
        fn = getattr(actions, 'kind_of', None)
        if callable(fn):
            try:
                return str(fn(op))
            except Exception:               # noqa: BLE001
                logger.exception('show steps: kind_of(%s) failed', getattr(op, 'id', op))
        return 'field' if getattr(op, 'writes', False) else 'read'

    def _locate(self, op_id, params) -> tuple:
        locator = self._locator if self._locator is not None else _lazy('locator')
        if locator is None:
            return [], None
        try:
            targets = list(locator.locate(op_id, params) or [])
        except Exception:                   # noqa: BLE001
            logger.exception('show steps: locate(%s) failed', op_id)
            targets = []
        page = None
        if not targets:
            try:
                page = locator.page_of(op_id, params)
            except Exception:               # noqa: BLE001
                page = None
        return targets, page

    @staticmethod
    def shownCount(targets) -> int:
        n = len(targets)
        return min(n, ONE_BY_ONE) + (1 if n > ONE_BY_ONE else 0)

    def estimate(self, kind: str, targets, seconds: float) -> float:
        """Seconds the show adds to the call's time limit."""
        if kind == 'field':
            holds = max(1, self.shownCount(targets))
            return holds * (seconds + self.typing + OPEN_SECONDS) + MARGIN_SECONDS
        if kind == 'graphics':
            return seconds + GRAPHICS_MARGIN_SECONDS
        return seconds + MARGIN_SECONDS

    def plan(self, registry, op_id: str, params: Optional[dict], allow_roots=None) -> Optional[ShowPlan]:
        """What to show for this API call, or None: then the call runs exactly as without the show."""
        if op_id in NEVER_SHOWN:
            return None
        seconds = self.seconds()
        if seconds <= 0 or self.windowRule() == 'skip':
            return None
        current = op_id
        params = dict(params or {})
        try:
            from foamflow.commands import aliases
            current = aliases.resolve(registry, op_id)
            if aliases.param_aliases(registry).get(current):
                params = aliases.canonical_params(registry, current, params)
        except Exception:                   # noqa: BLE001
            pass
        if current in NEVER_SHOWN:
            return None
        try:
            from foamflow.commands import person_only
            if person_only.reason(current) or person_only.reason(op_id):
                return None
        except Exception:                   # noqa: BLE001
            pass
        op = registry.operations.get(current)
        if op is None:
            return None
        kind = self.kindOf(op)
        if kind not in ('field', 'action', 'graphics'):
            return None
        if allow_roots is not None:
            try:
                allow_roots.check_operation(op, params)
            except Exception:               # noqa: BLE001 - the plain run refuses it
                return None
        targets, page = self._locate(op.id, params) if kind == 'field' else ([], None)
        return ShowPlan(op, params, kind, seconds, targets, page, self.estimate(kind, targets, seconds))

    # ---- the show ----------------------------------------------------------------------------------
    async def hold(self, seconds: Optional[float] = None) -> None:
        seconds = self.seconds() if seconds is None else seconds
        self._note('hold', seconds)
        await self._sleep(seconds)
        self._note('held', seconds)

    async def run(self, op, params, run_coro, plan: Optional[ShowPlan] = None):
        """Show the call, run it (``run_coro``: the real operation, a coroutine function or awaitable), hold;
        answers the operation's result."""
        runner = run_coro if isinstance(run_coro, _Run) else _Run(
            run_coro if callable(run_coro) else (lambda: run_coro))
        seconds = plan.seconds if plan is not None else self.seconds()
        kind = plan.kind if plan is not None else self.kindOf(op)
        rule = self.windowRule()
        if seconds <= 0 or rule == 'skip' or kind == 'read':
            return await runner
        if rule == 'raise':
            self.bringForward()
            self._note('raise')
        if kind == 'field':
            if plan is None:
                targets, page = self._locate(op.id, params)
            else:
                targets, page = plan.targets, plan.page
            return await self._runFields(op, params, runner, targets, page, seconds)
        actions = self._actions if self._actions is not None else _lazy('actions')
        show = getattr(actions, 'show_graphics' if kind == 'graphics' else 'show_action', None)
        if callable(show):
            result = await show(self.window(), op, params, runner, seconds)
            if not runner.done:
                result = await runner
            return result
        result = await self._runNoted(runner)
        await self.hold(seconds)
        return result

    async def _runNoted(self, runner):
        self._note('run')
        result = await runner
        self._note('ran', result.get('ok') if isinstance(result, dict) else None)
        return result

    async def _runFields(self, op, params, runner, targets, page, seconds):
        self._opened, self._restores, self._place, self._persons = [], [], None, set()
        shown = 0
        try:
            for target in targets[:ONE_BY_ONE]:
                if await self._showOne(op, target, self.typing):
                    await self.hold(seconds)
                    self._unflashAll()
                    shown += 1
            rest = targets[ONE_BY_ONE:]
            if rest:
                any_rest = False
                for target in rest:
                    any_rest = await self._showOne(op, target, 0.0) or any_rest
                if any_rest:
                    await self.hold(seconds)
                    shown += 1
                self._unflashAll()
            if not shown:
                if page is not None or targets:
                    self._openPlace(page if page is not None else targets[0])
                await self.hold(seconds)
        finally:
            self._unflashAll()
            self._closeOpened()
        result = await self._runNoted(runner)
        if isinstance(result, dict) and result.get('ok') is False:
            for restore in reversed(self._restores):
                try:
                    restore()
                except Exception:           # noqa: BLE001
                    logger.debug('show steps: restore failed', exc_info=True)
        self._restores = []
        return result

    async def _showOne(self, op, target, typing) -> bool:
        """Open the place of ``target``, reveal and enter its value. False when its widget is not on screen."""
        op_id = getattr(op, 'id', str(op))
        param = getattr(target, 'param', '')
        try:
            root = self._openPlace(target)
        except Exception:                   # noqa: BLE001
            logger.exception('show steps: opening the place of %s %s failed', op_id, param)
            root = None
        name = getattr(target, 'object_name', '') or ''
        if not name:
            _gap(op_id, param, 'no object name')
            return False
        widget = None if self._isPersons(root) else self._find(name, root)
        if widget is None and self._isPersons(root):
            return False
        if widget is None:
            _gap(op_id, param, f'{name} not found')
            return False
        _entry.openOptionsGroup(widget)
        _entry.reveal(widget)
        frame = _entry.flash(widget)
        if frame is not None:
            self._flashes.append(frame)
        try:
            restore = await _entry.enter(widget, getattr(target, 'value', None), typing=typing,
                                         sleep=self._sleep)
        except Exception:                   # noqa: BLE001
            logger.exception('show steps: entering %s %s failed', op_id, param)
            restore = None
        if restore is not None:
            self._restores.append(restore)
        self._note('entered', (op_id, param, name))
        return True

    def _unflashAll(self) -> None:
        for frame in self._flashes:
            _entry.unflash(frame)
        self._flashes.clear()

    # ---- opening the place -------------------------------------------------------------------------
    def _openPlace(self, target):
        """Page, tree item, region tab and dialog of ``target``. Answers the widget to search the field in
        (the dialog, else the page, else the window)."""
        w = self._window()
        key = _place_key(target)
        if key != self._place:
            self._closeOpened()
            self._place = key
            self._dialogRoot = None
        root = self._openPage(getattr(target, 'page', None)) or w
        item = getattr(target, 'item', None)
        self._itemName = str(item['name']) if isinstance(item, dict) and item.get('name') else ''
        self._itemKey = (item.get('kind'), item.get('id')) if isinstance(item, dict) else (None, None)
        if self._itemName or self._itemKey[1] is not None:
            self._selectItem(root, self._itemName)
        tab = getattr(target, 'region_tab', None)
        if tab:
            self._selectTab(root, str(tab))
        dialog = getattr(target, 'dialog', None)
        if dialog:
            if self._dialogRoot is None or not _entry._alive(self._dialogRoot):
                self._dialogRoot = self._openDialog(root, str(dialog))
            if self._dialogRoot is not None:
                return self._dialogRoot
        return root

    @staticmethod
    def _menuValue(page) -> Optional[int]:
        if page is None or page == '':
            return None
        try:
            from foamflow.view.main_window.navigator_view import MenuItem
        except Exception:                   # noqa: BLE001
            return None
        if isinstance(page, int):
            return page
        name = str(page)
        if name in MenuItem.__members__:
            return MenuItem[name].value
        upper = 'MENU_' + name.upper().replace('.', '_').replace('/', '_').replace(' ', '_')
        if upper in MenuItem.__members__:
            return MenuItem[upper].value
        return None

    def _openPage(self, page):
        """Open the navigator page without the navigator's save-on-leave (the show writes nothing).
        Answers the page widget, or None."""
        w = self._window()
        value = self._menuValue(page)
        nav = getattr(w, '_navigatorView', None)
        pages = getattr(w, '_menuPages', None)
        if value is None or nav is None or pages is None or value not in pages:
            return None
        row = getattr(nav, '_menu', {}).get(value)
        if row is None or row.isDisabled():
            return None
        current = pages[value].widget if pages[value].isCreated() else None
        content = getattr(w, '_contentView', None)
        if current is None or content is None or content.currentPage() is not current:
            nav._suppressMenuEmit = True
            try:
                nav._view.setCurrentItem(row)
            finally:
                nav._suppressMenuEmit = False
            nav._lastMenuType = value
            nav._routedMenu = value
            w._loadForm(value)
            self._note('page', page)
        return pages[value].widget

    @staticmethod
    def _visible(widget, root) -> bool:
        try:
            return widget.isVisibleTo(root.window() if root is not None else widget.window())
        except Exception:                   # noqa: BLE001
            return True

    @staticmethod
    def _attr(name: str, roots):
        """An '@attr' name (lane A: a widget with no objectName): ``getattr(view, attr)`` on the dialog, the
        page or the window, or on their ``_ui``."""
        from PySide6.QtWidgets import QWidget
        attr = name[1:]
        for r in roots:
            for holder in (r, getattr(r, '_ui', None), getattr(r, 'ui', None)):
                widget = getattr(holder, attr, None) if holder is not None else None
                if isinstance(widget, QWidget) and _entry._alive(widget):
                    return widget
        return None

    def _find(self, name: str, root):
        from PySide6.QtWidgets import QApplication, QWidget; from foamflow.view.widgets.xyz_boxes import rowWidget  # noqa: E702
        roots = [r for r in (self._dialogRoot, root, self._window()) if _entry._alive(r)]
        if name.startswith('@'):
            return rowWidget(self._attr(name, roots))       # a vector field is shown as its X, Y, Z boxes
        roots += [t for t in QApplication.topLevelWidgets() if t.isVisible() and t not in roots]
        hidden = None
        for r in roots:
            if r.objectName() == name:
                return r
            for widget in r.findChildren(QWidget, name):
                if widget.isVisible():
                    return widget
                hidden = hidden or widget
        return rowWidget(hidden)

    # item attributes that name a row whose text is empty or decorated (live check 2026-12-20): the Boundary
    # Conditions tree draws each patch on a card (BoundaryItem.bcname(), no text); a Models row reads
    # 'Turbulence / k-Epsilon' and is known by its dialog class (ModelItem.dialogClass)
    ROW_NAME_ATTRS = ('bcname', 'czname', 'name')
    ROW_ID_ATTRS = {'patch': 'bcid', 'zone': 'czid', 'material': 'mid'}

    def _rowMatches(self, row, name: str, columns: int, dialog: str = '') -> bool:
        key = getattr(self, '_itemKey', (None, None))
        if name:
            if any(row.text(c) == name for c in range(max(1, columns))):
                return True
            for attr in self.ROW_NAME_ATTRS:
                try:
                    value = getattr(row, attr, None)
                    value = value() if callable(value) else value
                except Exception:           # noqa: BLE001
                    value = None
                if isinstance(value, str) and value == name:
                    return True
        attr = self.ROW_ID_ATTRS.get(key[0])
        if attr and key[1] is not None:
            value = getattr(row, attr, None)
            if value is not None and str(value) == str(key[1]):
                return True
        if dialog:
            cls = getattr(row, 'dialogClass', None)
            if cls is not None and getattr(cls, '__name__', '') == dialog:
                return True
        return False

    def _rows(self, view, name: str, dialog: str = '') -> list:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QListWidget, QTreeWidget, QTreeWidgetItemIterator
        if isinstance(view, QTreeWidget):
            out, it = [], QTreeWidgetItemIterator(view)
            while it.value() is not None:
                if self._rowMatches(it.value(), name, view.columnCount(), dialog):
                    out.append(it.value())
                it += 1
            return out
        if isinstance(view, QListWidget):
            return [view.item(i) for i in range(view.count()) if self._rowMatches(view.item(i), name, 1, dialog)]
        return view.findItems(name, Qt.MatchFlag.MatchExactly) if name else []

    def _selectItem(self, root, name: str, signals: bool = False, dialog: str = '') -> bool:
        """Highlight the tree/list/table row named ``name`` in ``root`` (a view itself, or the views under it):
        its text, a naming attribute, the item id, or (``dialog``) the dialog class the row opens. Signals blocked
        unless ``signals`` (only a dialog opener's own view, whose selection enables its edit button)."""
        from contextlib import nullcontext
        from PySide6.QtWidgets import QListWidget, QTableWidget, QTreeWidget
        kinds = (QTreeWidget, QListWidget, QTableWidget)
        views = [root] if isinstance(root, kinds) else [v for k in kinds for v in root.findChildren(k)]
        for view in views:
            if not view.isVisible():
                continue
            found = self._rows(view, name, dialog)
            if not found:
                continue
            if signals and view.currentItem() is found[0]:
                with _entry._Blocked(view, view.selectionModel()):      # so the page hears the selection
                    view.setCurrentItem(None)
            with (nullcontext() if signals else _entry._Blocked(view, view.selectionModel())):
                view.setCurrentItem(found[0])
            view.scrollToItem(found[0])
            view.viewport().update()
            return True
        return False

    def _selectTab(self, root, text: str) -> bool:
        from PySide6.QtWidgets import QTabWidget
        wanted = text.replace('&', '').strip().lower()
        for tabs in root.findChildren(QTabWidget):
            for i in range(tabs.count()):
                if tabs.tabText(i).replace('&', '').strip().lower() == wanted:
                    with _entry._Blocked(tabs):
                        tabs.setCurrentIndex(i)
                    return True
        return False

    def _openDialog(self, root, name: str):
        """The dialog named ``name`` (class or object name): one already open (the person's, left open), else
        the one its opener button on the page opens (closed again before the call answers)."""
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QAbstractButton, QApplication, QDialog
        for top in QApplication.topLevelWidgets():
            if top.isVisible() and (type(top).__name__ == name or top.objectName() == name):
                return self._personsDialog(top)
        opener = None
        for button in root.findChildren(QAbstractButton, name):
            if button.isVisible() and button.isEnabled():
                opener = button
                break
        if opener is None:
            opener = self._openerOf(root, name)
        if opener is None:
            return None
        before = {id(t) for t in QApplication.topLevelWidgets() if t.isVisible()}
        hold_ms = int((self.seconds() + 0.5) * 1000)

        def guard():
            # an opener that runs exec() blocks the click: close its dialog after the hold
            if self._inClick:
                modal = QApplication.activeModalWidget()
                if modal is not None and id(modal) not in before and isinstance(modal, QDialog):
                    modal.reject()
        self._inClick = True
        QTimer.singleShot(hold_ms, guard)
        try:
            opener.click()
        finally:
            self._inClick = False
        opened = [t for t in QApplication.topLevelWidgets() if t.isVisible() and id(t) not in before]
        if not opened:
            return None
        self._opened.extend(opened)
        self._note('dialog', name)
        return opened[-1]

    def _openerOf(self, root, dialog: str):
        """The button a person presses to open ``dialog`` (lane A's ``locator.dialog_opener``: page,
        ``select_in`` view, ``button``). The item row is selected again in ``select_in`` with its signals on,
        since the page enables its edit button from the selection (selecting writes nothing)."""
        from PySide6.QtWidgets import QAbstractButton, QWidget
        locator = self._locator if self._locator is not None else _lazy('locator')
        how_fn = getattr(locator, 'dialog_opener', None)
        try:
            how = how_fn(dialog) if callable(how_fn) else None
        except Exception:                   # noqa: BLE001
            how = None
        if not how or not how.get('button'):
            return None
        view = None
        select_in = how.get('select_in') or ''
        if select_in:
            view = root.findChild(QWidget, select_in) or self._attr('@' + select_in, [root])
        name = self._itemName
        if view is not None and (name or getattr(self, '_itemKey', (None, None))[1] is not None):
            self._selectItem(view, name, signals=True)
        elif view is not None:                              # a Models row: known by the dialog it opens
            self._selectItem(view, '', signals=True, dialog=dialog)
        button = root.findChild(QAbstractButton, how['button']) or self._attr('@' + how['button'], [root])
        if button is None or not button.isEnabled():
            return None
        return button

    def _closeOpened(self) -> None:
        """Close the dialogs the show opened (the API's open-dialog check must not refuse the next call)."""
        from PySide6.QtWidgets import QDialog
        for dialog in reversed(self._opened):
            if not _entry._alive(dialog):
                continue
            if isinstance(dialog, QDialog):
                dialog.reject()
            else:
                dialog.close()
            self._note('dialog_closed', type(dialog).__name__)
        self._opened = []
        self._dialogRoot = None

    # ---- a dialog the person opened (owner 2026-12-20: leave it untouched) ---------------------------
    def _personsDialog(self, top):
        """A dialog already open that this show did not open is the person's: it stays as it is, nothing is
        typed into it (their unsaved input is kept). The operation itself still runs."""
        if not any(top is d for d in self._opened):
            self._persons.add(id(top))
            self._note('person_dialog', type(top).__name__)
        return top

    def _isPersons(self, root) -> bool:
        return root is not None and id(root) in self._persons and _entry._alive(root)
