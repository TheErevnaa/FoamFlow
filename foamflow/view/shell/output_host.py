#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""WP-15 / WP-15b: the output host (plan 5.3: tabs, split and Tiles).

The Console / Residuals / Monitor / plot docks are placed with QtAds. Only the
docks move between dock areas; no inner widget is ever taken out of its dock
(`dock.widget()` is never None, plan R-1, I-10).

`placeDocks` is the pure QtAds construction (one row per line of the 5.3
table). `OutputHostImpl` holds the state around it: minimised or not, the last
arrangement, the plot docks admitted later, the restore chip (CCHIP) and the
"open when a run starts" hook (N-07).

Tiles (WP-15b): the Console dock in one area plus the `regionC.cards` dock that
hosts the WP-16a `ChartCardGrid`. Residuals, Monitor and the plot docks are
CLOSED (never destroyed, never emptied) and stay reachable from the View menu
(a dock opened while in Tiles is tabbed into the Console area) and from each
card's "Open as tab". The host remembers which docks were open when Tiles was
entered and reopens exactly those on leaving, so the same dock instances come
back (I-02).
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Iterable, Mapping, Optional

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, QSize, QTimer, Qt, Signal
from PySide6.QtWidgets import QPushButton, QSplitter, QWidget
from PySide6QtAds import CDockWidget, DockWidgetArea

from foamflow.view.shell.interfaces import (
    DOCK_CARDS, DOCK_CONSOLE, DOCK_MESH, OUT_MODES, OUT_PLACES,
    OUTPUT_DOCK_NAMES, Regions,
)

logger = logging.getLogger(__name__)

_BOTTOM = DockWidgetArea.BottomDockWidgetArea
_RIGHT = DockWidgetArea.RightDockWidgetArea
_CENTER = DockWidgetArea.CenterDockWidgetArea

#: Arrangements `placeDocks` builds.
BUILT_ARRANGEMENTS = ('classic', 'tabs', 'split', 'tiles', 'min')

DEFAULT_RATIO = 0.5
#: Share of the output area the Console gets in Tiles (mockup: 36 %).
TILES_RATIO = 0.36


def buildCardsDock(grid: Optional[QWidget] = None, title: str = 'Charts', manager: Any = None) -> CDockWidget:
    """Build the `regionC.cards` dock around a `ChartCardGrid` (made here when
    none is given). The dock is NOT added to a manager; `placeDocks` /
    `OutputHostImpl` add it when Tiles is built. Read the grid back with
    `dock.widget()`."""
    if grid is None:
        from foamflow.view.shell.chart_card import ChartCardGrid
        grid = ChartCardGrid()
    dock = CDockWidget(title) if manager is None else CDockWidget(manager, title)
    dock.setObjectName(DOCK_CARDS)
    dock.setWidget(grid)
    return dock


def _name(dock: Any) -> str:
    return dock.objectName()


def _areaOf(dock: Any) -> Any:
    try:
        return dock.dockAreaWidget()
    except Exception:
        return None


def _splitGroups(docks: list, paneA: Optional[str], paneB: Optional[str]):
    """Return (groupA, groupB, curA, curB) for a split.

    Pane B holds exactly the dock named `paneB`; pane A holds every other dock
    and shows `paneA`. Invalid or equal names fall back to the first two docks.
    """
    names = [_name(d) for d in docks]
    if len(docks) < 2:
        return list(docks), [], (docks[0] if docks else None), None
    a = paneA if paneA in names else None
    b = paneB if paneB in names else None
    if a is None:
        a = next((n for n in names if n != b), names[0])
    if b is None or b == a:
        b = next(n for n in names if n != a)
    byName = {_name(d): d for d in docks}
    groupB = [byName[b]]
    groupA = [d for d in docks if _name(d) != b]
    return groupA, groupB, byName[a], byName[b]


def _tabInto(manager: Any, dock: Any, area: Any) -> None:
    manager.addDockWidgetTabToArea(dock, area)


def _placeArea(manager: Any, first: Any, rest: Iterable, side: Any, target: Any) -> Any:
    """Put `first` in a NEW dock area on `side` of `target` (or of the root when
    `target` is None) and tab `rest` into it. Returns the area."""
    if target is None:
        area = manager.addDockWidget(side, first)
    else:
        area = manager.addDockWidget(side, first, target)
    for d in rest:
        _tabInto(manager, d, area)
    return area


def _setRatio(manager: Any, areaA: Any, ratio: float) -> None:
    r = min(0.95, max(0.05, float(ratio)))
    try:
        manager.setSplitterSizes(areaA, [int(r * 1000), int((1 - r) * 1000)])
    except Exception:  # pragma: no cover - QtAds build without the helper
        logger.debug('setSplitterSizes unavailable', exc_info=True)


def placeDocks(manager: Any, mesh: Any, docks: Iterable, arrangement: str,
               place: str, sizes: Optional[Mapping[str, Any]] = None,
               cards: Any = None, closeOthers: Optional[bool] = None) -> dict:
    """Build the plan-5.3 arrangement with QtAds and return what was built.

    `manager` is the `CDockManager`, `mesh` the RenderingDock that stays in the
    centre area, `docks` the ordered output docks (never including `mesh`).
    `sizes` may carry `paneA`, `paneB`, `ratio`, `conTab`, `cfw`, `cfh`,
    `cfx`, `cfy` (float geometry; x/y are relative to the mesh dock widget),
    `tilesRatio`. `cards` is the `regionC.cards` dock (also read from
    `sizes['cards']`); Tiles needs it, every other arrangement closes it.
    `closeOthers` (Tiles only, default True; also `sizes['closeOthers']`):
    close the non-Console docks; False keeps the ones that are open as tabs in
    the Console area.

    The result is `{'arrangement', 'place', 'areaA', 'areaB', 'floating',
    'closed'}`. `closed` lists docks the caller had closed that stay closed
    (arrangement 'min' closes all of them).
    """
    sizes = dict(sizes or {})
    if arrangement not in OUT_MODES:
        raise ValueError(f'unknown arrangement {arrangement!r}')
    if arrangement not in BUILT_ARRANGEMENTS:
        raise NotImplementedError(f'arrangement {arrangement!r} is not built here (WP-15b)')
    if place not in OUT_PLACES:
        raise ValueError(f'unknown place {place!r}')
    if cards is None:
        cards = sizes.get('cards')
    if closeOthers is None:
        closeOthers = bool(sizes.get('closeOthers', True))
    docks = [d for d in docks if d is not mesh and _name(d) != DOCK_CARDS]
    out = {'arrangement': arrangement, 'place': place, 'areaA': None,
           'areaB': None, 'floating': None, 'closed': []}
    if arrangement == 'tiles' and cards is None:
        raise ValueError('the tiles arrangement needs the regionC.cards dock')
    if cards is not None and arrangement != 'tiles' and not _isClosed(cards):
        _toggleView(cards, False)
    if not docks:
        return out

    # Non-standard (plot) docks the user closed stay closed; a move would reopen them.
    wasClosed = [d for d in docks
                 if _name(d) not in OUTPUT_DOCK_NAMES and _isClosed(d)]

    if arrangement == 'min':
        for d in docks:
            _toggleView(d, False)
        out['closed'] = list(docks)
        return out

    meshArea = _areaOf(mesh)
    if meshArea is None:
        _toggleView(mesh, True)
        meshArea = _areaOf(mesh)

    if arrangement == 'tiles':
        return _placeTiles(manager, mesh, meshArea, docks, cards, place, sizes,
                           closeOthers, out)

    if arrangement == 'classic':
        if meshArea is None:
            meshArea = manager.addDockWidget(_CENTER, mesh)
        for d in docks:
            _tabInto(manager, d, meshArea)
        # Classic is today's window: the model tab is in front, not the last
        # output dock tabbed back in (R3).
        try:
            mesh.setAsCurrentTab()
        except Exception:  # noqa: BLE001
            logger.debug('placeDocks: ignored', exc_info=True)
        out['areaA'] = meshArea
    else:
        side = _RIGHT if place == 'right' else _BOTTOM
        # Opening a closed dock first keeps addDockWidget from skipping it.
        for d in docks:
            if _isClosed(d):
                _toggleView(d, True)
        if arrangement == 'tabs':
            if place == 'float':
                out['areaA'], out['floating'] = _floatArea(manager, docks[0], docks[1:], sizes, mesh)
            else:
                out['areaA'] = _placeArea(manager, docks[0], docks[1:], side, meshArea)
        else:  # split
            groupA, groupB, curA, curB = _splitGroups(
                docks, sizes.get('paneA'), sizes.get('paneB'))
            if place == 'float':
                areaA, fl = _floatArea(manager, groupA[0], groupA[1:], sizes, mesh)
                out['floating'] = fl
            else:
                areaA = _placeArea(manager, groupA[0], groupA[1:], side, meshArea)
            out['areaA'] = areaA
            if groupB:
                inner = _BOTTOM if place == 'right' else _RIGHT
                out['areaB'] = _placeArea(manager, groupB[0], groupB[1:], inner, areaA)
                _setRatio(manager, areaA, sizes.get('ratio', DEFAULT_RATIO))
            if curB is not None:
                curB.setAsCurrentTab()
            if curA is not None:
                curA.setAsCurrentTab()
        cur = sizes.get('conTab')
        if arrangement == 'tabs' and cur:
            for d in docks:
                if _name(d) == cur:
                    d.setAsCurrentTab()

    for d in wasClosed:
        _toggleView(d, False)
    out['closed'] = wasClosed
    return out


def _open(dock: Any) -> None:
    """Open a closed dock; a dock never added to a manager is left to addDockWidget."""
    try:
        managed = dock.dockManager() is not None
    except Exception:
        managed = True
    if managed and _isClosed(dock):
        _toggleView(dock, True)


def _placeTiles(manager: Any, mesh: Any, meshArea: Any, docks: list, cards: Any,
                place: str, sizes: Mapping[str, Any], closeOthers: bool,
                out: dict) -> dict:
    """Console in one area, the cards dock in a second one beside (bottom place)
    or below (right place) it. The other output docks are closed, or, with
    `closeOthers` False, the ones already open are tabbed with the Console."""
    console = next((d for d in docks if _name(d) == DOCK_CONSOLE), docks[0])
    others = [d for d in docks if d is not console]
    side = _RIGHT if place == 'right' else _BOTTOM
    _open(console)
    for d in others:
        if closeOthers and not _isClosed(d):
            _toggleView(d, False)
    keep = [d for d in others if not _isClosed(d)]
    if place == 'float':
        area, fl = _floatArea(manager, console, keep, sizes, mesh)
        out['floating'] = fl
    else:
        area = _placeArea(manager, console, keep, side, meshArea)
    _open(cards)
    inner = _BOTTOM if place == 'right' else _RIGHT
    out['areaB'] = _placeArea(manager, cards, [], inner, area)
    out['areaA'] = area
    _setRatio(manager, area, sizes.get('tilesRatio', TILES_RATIO))
    console.setAsCurrentTab()
    out['closed'] = [d for d in others if _isClosed(d)]
    return out


def _isClosed(dock: Any) -> bool:
    try:
        return bool(dock.isClosed())
    except Exception:
        return False


def _floatArea(manager: Any, first: Any, rest: Iterable, sizes: Mapping[str, Any], mesh: Any):
    """Float `first` in its own CFloatingDockContainer and tab `rest` into it."""
    fl = manager.addDockWidgetFloating(first)
    area = _areaOf(first)
    for d in rest:
        _tabInto(manager, d, area)
    w, h = sizes.get('cfw'), sizes.get('cfh')
    if fl is not None and w and h:
        x, y = sizes.get('cfx'), sizes.get('cfy')
        try:
            if x is not None and y is not None:
                origin = mesh.mapToGlobal(mesh.rect().topLeft())
                fl.setGeometry(origin.x() + int(x), origin.y() + int(y), int(w), int(h))
            else:
                fl.resize(int(w), int(h))
        except Exception:  # pragma: no cover
            logger.debug('floating geometry not applied', exc_info=True)
    return area, fl


def _hideIfEmpty(container: Any) -> None:
    try:
        docks = container.dockWidgets()
        if container.isVisible() and all(d.isClosed() for d in docks):
            container.hide()
    except RuntimeError:          # deleted meanwhile
        pass
    except Exception:  # noqa: BLE001
        logger.debug('floating Output not checked', exc_info=True)


class _FloatCloser(QObject):
    """Turns a close of the floated Output window into "minimise Output"."""

    def __init__(self, host: 'OutputHostImpl', container: Any):
        super().__init__(container)
        self._host = host

    def eventFilter(self, obj, event) -> bool:
        try:
            if event.type() == QEvent.Type.Close and event.spontaneous():
                event.ignore()
                QTimer.singleShot(0, self._host.minimise)
                return True
            if event.type() == QEvent.Type.WindowTitleChange and obj.windowTitle() != 'Output':
                QTimer.singleShot(0, lambda o=obj: o.setWindowTitle('Output'))
            if event.type() == QEvent.Type.Show:
                # ADS re-shows a floating window it hid with the dock area (the
                # Focus preset): with every dock in it closed it came up empty
                QTimer.singleShot(0, lambda o=obj: _hideIfEmpty(o))
        except Exception:  # noqa: BLE001  a Qt virtual must not raise
            logger.debug('floating Output close not handled', exc_info=True)
        return False


# ---------------------------------------------------------------------------
# The host
# ---------------------------------------------------------------------------

class OutputHostImpl(QObject):
    """Satisfies `interfaces.OutputHost`.

    Either pass `manager` and `mesh` (this object calls `placeDocks`), or pass a
    `placer` (DockPlacer-like, WP-19's DockView) whose `placeOutput` does the
    construction; `placer.outputDocks()` then supplies the dock list.
    """

    minimisedChanged = Signal(bool)
    arrangementChanged = Signal(str, str)
    #: S-01: the user dragged the divider of the docked output area; its new
    #: height (bottom band) or width (right column) in logical px
    bandResized = Signal(int)
    #: S-03: the user resized the floating output by an edge or moved it by its
    #: title: x, y relative to the viewport, width, height (logical px)
    floatGeometryChanged = Signal(int, int, int, int)
    #: S-03: double-click on an edge of the floating output: standard size and place
    floatGeometryReset = Signal()
    #: S-04: double-click on the output area's divider: the layout's standard size
    bandResetRequested = Signal()
    #: S-05: the user dragged the divider between the two panes (split) or the
    #: Console and the cards (tiles): arrangement and pane A's share in (0, 1)
    ratioChanged = Signal(str, float)
    #: S-05: double-click on that divider: the arrangement's standard share
    ratioResetRequested = Signal(str)

    def __init__(self, placer: Any = None, manager: Any = None, mesh: Any = None,
                 docks: Iterable = (), parent: Optional[QObject] = None):
        super().__init__(parent)
        self._placer = placer
        self._manager = manager
        self._mesh = mesh
        self._docks: list = [d for d in docks if d is not mesh]
        self._arrangement = 'tabs'
        self._place = 'bottom'
        self._sizes: dict = {}
        self._minimised = False
        self._reopen: list = []
        self._autoOpen = False
        self._lastBuilt: dict = {}
        self._cards: Any = None          # the regionC.cards CDockWidget (WP-15b)
        self._grid: Any = None           # its ChartCardGrid
        self._sources: list = []         # [(dock, ChartSource)]
        self._snap: Optional[dict] = None  # dock -> was open, while in Tiles
        self._building = False
        self._closeOthers = False
        self._watched: set = set()
        self._insetWidget: Any = None    # the band now kept clear of a floating sheet
        self._bandRegions: Optional[Regions] = None
        self._bandSplitter: Any = None   # the dock splitter watched for user drags (S-01)
        self._bandFloats = False          # F-02: the band is laid over the viewport beside a floating sheet
        self._chip = _OutputChip('Output ▴')
        self._chip.setObjectName('shell.outputChip')
        self._chip.setToolTip('Restore the output area (Ctrl+`)')
        self._chip.setFlat(True)
        self._chip.clicked.connect(self.restore)
        self._chip.hide()
        self._styleChip()
        try:
            from foamflow.view.theming.theme_manager import themeManager
            themeManager.themeChanged.connect(self._styleChip)  # bound: dies with the host
        except Exception:  # noqa: BLE001
            logger.debug('__init__: ignored', exc_info=True)
        self._status = 'Idle'
        self._chipOverride: Optional[str] = None

    # -- queries -----------------------------------------------------------
    def arrangement(self) -> str:
        return self._arrangement

    def placement(self) -> str:
        return self._place

    def isMinimised(self) -> bool:
        return self._minimised

    def chipWidget(self) -> QPushButton:
        return self._chip

    def docks(self) -> tuple:
        extra = []
        if self._placer is not None:
            try:
                extra = [d for d in self._placer.outputDocks()
                         if d is not self._mesh and d not in self._docks
                         and d is not self._cards and _name(d) != DOCK_CARDS]
            except Exception:
                extra = []
        return tuple(self._docks + extra)

    def lastBuilt(self) -> dict:
        return dict(self._lastBuilt)

    # -- Tiles (WP-15b) -----------------------------------------------------
    def setCards(self, dock: Any, grid: Any = None) -> None:
        """Register the `regionC.cards` dock (see `buildCardsDock`) and its grid."""
        self._cards = dock
        self._grid = grid if grid is not None else dock.widget()

    def cardsDock(self) -> Any:
        return self._cards

    def cardGrid(self) -> Any:
        return self._grid

    def isTiles(self) -> bool:
        return self._arrangement == 'tiles'

    def registerSource(self, dock: Any, source: Any) -> Any:
        """Give `dock` a card fed by `source` (a ChartSource adapter). Returns
        the card, or None when no grid is registered. Call once per chart, for
        the Residuals dock, each Monitor chart and each plot dock."""
        if self._grid is None:
            return None
        self._sources.append((dock, source))
        self._refreshChipText()
        return self._grid.addSource(source)

    def openPlot(self, dock: Any, source: Any) -> Any:
        """`openPlotDock` hook: the new plot dock joins the output area as
        `place` does, and its chart gets a card. In Tiles the dock stays
        closed (the card's "Open as tab" and the View menu open it), so no tab
        is fronted. Returns the card."""
        self.place(dock)
        card = self.registerSource(dock, source)
        if card is not None and self._arrangement == 'tiles':
            self._grid.showCard(source)
        return card

    def forgetPlot(self, dock: Any) -> None:
        """A plot dock was closed for good (project close): drop its cards."""
        keep = []
        for d, src in self._sources:
            if d is dock:
                if self._grid is not None:
                    self._grid.removeSource(src)
                try:
                    src.close()
                except Exception:
                    logger.debug('forgetPlot: ignored', exc_info=True)
            else:
                keep.append((d, src))
        self._sources = keep
        self._refreshChipText()
        if dock in self._docks:
            self._docks.remove(dock)
        if self._snap is not None:
            self._snap.pop(dock, None)

    def _focusCard(self, dock: Any) -> bool:
        srcs = [s for d, s in self._sources if d is dock]
        if not srcs or self._grid is None:
            return False
        if self._cards is not None:
            _open(self._cards)
            self._cards.setAsCurrentTab()
        card = None
        for s in srcs:
            self._grid.showCard(s)
            card = card or self._grid.cardFor(s)
        if card is not None:
            try:
                self._grid._scroll.ensureWidgetVisible(card)
            except Exception:  # pragma: no cover
                logger.debug('_focusCard: ignored', exc_info=True)
            card.setFocus()
        return card is not None

    def _watch(self, dock: Any) -> None:
        if id(dock) in self._watched:
            return
        self._watched.add(id(dock))
        try:
            dock.viewToggled.connect(lambda on, d=dock: self._onToggled(d, on))
        except Exception:  # pragma: no cover
            logger.debug('viewToggled not connected', exc_info=True)

    def _consoleArea(self) -> Any:
        con = next((d for d in self.docks() if _name(d) == DOCK_CONSOLE), None)
        return _areaOf(con) if con is not None else None

    def _onToggled(self, dock: Any, on: bool) -> None:
        """In Tiles a docked output dock opened from the View menu or a card's
        "Open as tab" joins the Console area instead of landing anywhere."""
        if (not on or self._building or self._minimised
                or self._arrangement != 'tiles'):
            return
        if dock is self._cards or dock is self._mesh or _name(dock) == DOCK_CONSOLE:
            return
        area = self._consoleArea()
        if area is None or _areaOf(dock) is area:
            return
        self._building = True
        try:
            self._manager_().addDockWidgetTabToArea(dock, area)
            dock.setAsCurrentTab()
        finally:
            self._building = False

    # -- settings ----------------------------------------------------------
    def setAutoOpen(self, on: bool) -> None:
        self._autoOpen = bool(on)

    def autoOpen(self) -> bool:
        return self._autoOpen

    def setChipText(self, text: str) -> None:
        """Pin the chip to `text`; an empty text goes back to the status line."""
        self._chipOverride = text or None
        self._refreshChipText()

    def setStatus(self, status: str) -> None:
        """The run state the minimised chip reports (mockup: "Output · Idle")"""
        self._status = status
        self._refreshChipText()

    def chipText(self) -> str:
        if self._chipOverride:
            return self._chipOverride
        parts = ['Output', self._status]
        charts = len(self._sources)
        if charts:
            parts.append('%d chart%s' % (charts, '' if charts == 1 else 's'))
        return '● ' + ' · '.join(parts) + '  ▴'

    def _refreshChipText(self) -> None:
        self._chip.setText(self.chipText())

    def _styleChip(self) -> None:
        try:
            from foamflow.view.theming.status_colors import token
            bg, fg, hv = token('output.bg'), token('text.primary'), token('bg.hover')
        except Exception:  # noqa: BLE001
            return
        # owner spec 2026-12-07 points 3-5: the folded console is a square-
        # filled card with no edge line; smooth_corners rounds it
        self._chip.setStyleSheet(
            'QPushButton#shell\\.outputChip { background: %s; color: %s; border: 0;'
            ' border-radius: 0; padding: 5px 12px; text-align: left; font-size: 13px; }'
            'QPushButton#shell\\.outputChip:hover { background: %s; }' % (bg, fg, hv))
        self._chip.update()

    def setPanes(self, paneA: str, paneB: str) -> None:
        self._sizes['paneA'], self._sizes['paneB'] = paneA, paneB
        if self._arrangement == 'split' and not self._minimised:
            self._rebuild()

    def setRatio(self, ratio: float) -> None:
        self._sizes['ratio'] = float(ratio)
        if self._arrangement == 'split' and not self._minimised:
            self._rebuild()

    def setTilesRatio(self, ratio: float) -> None:
        """The Console's share of the output area in Tiles (S-05)."""
        self._sizes['tilesRatio'] = float(ratio)
        if self._arrangement == 'tiles' and not self._minimised:
            self._rebuild()

    # -- OutputHost --------------------------------------------------------
    def apply(self, arrangement: str, place: str, sizes: Mapping[str, Any]) -> None:
        if arrangement not in OUT_MODES:
            raise ValueError(f'unknown arrangement {arrangement!r}')
        if place not in OUT_PLACES:
            raise ValueError(f'unknown place {place!r}')
        if arrangement == 'min':
            self.minimise()
            return
        self._arrangement, self._place = arrangement, place
        if place != 'bottom' or arrangement == 'classic':
            self._bandFloats = False     # F-02 applies to a bottom band only
        self._sizes.update(dict(sizes or {}))
        if self._minimised:
            self._minimised = False
            self._reopenAll()
            self.minimisedChanged.emit(False)
        entering = arrangement == 'tiles' and self._snap is None
        leaving = arrangement != 'tiles' and self._snap is not None
        if entering:
            self._enterTiles()
        if leaving:
            self._leaveTiles()
        self._closeOthers = entering
        self._syncChip()
        try:
            self._rebuild()
        finally:
            self._closeOthers = False
        self.arrangementChanged.emit(self._arrangement, self._place)

    def minimise(self) -> None:
        if self._minimised:
            return
        self._minimised = True
        self._reopen = [d for d in self._allDocks() if not _isClosed(d)]
        self._build('min')
        self._syncChip()
        self.minimisedChanged.emit(True)

    def restore(self) -> None:
        if not self._minimised:
            return
        self._minimised = False
        self._reopenAll()
        self._rebuild()
        self._syncChip()
        self.minimisedChanged.emit(False)

    def place(self, dock: Any) -> None:
        if dock is self._mesh or dock in self._docks or dock is self._cards:
            return
        self._docks.append(dock)
        if self._arrangement == 'tiles':
            self._watch(dock)
            if self._snap is not None:
                self._snap[dock] = True      # the user opened it: back on leaving Tiles
            self._building = True
            try:
                if not _isClosed(dock):
                    _toggleView(dock, False)   # a card shows it; no tab is fronted
            finally:
                self._building = False
            return
        if self._minimised:
            if not _isClosed(dock):
                self._reopen.append(dock)
            _toggleView(dock, False)   # appears on restore
            return
        built = self._lastBuilt
        area = built.get('areaA')
        if area is not None and self._arrangement != 'classic':
            self._manager_().addDockWidgetTabToArea(dock, area)
        elif self._arrangement == 'classic' and self._mesh is not None and _areaOf(self._mesh):
            self._manager_().addDockWidgetTabToArea(dock, _areaOf(self._mesh))
        else:
            self._rebuild()

    def reveal(self, name: str) -> bool:
        target = next((d for d in self.docks() if _name(d) == name), None)
        if target is None:
            return False
        if self._minimised:
            self.restore()
        if (self._arrangement == 'tiles' and _name(target) != DOCK_CONSOLE
                and self._focusCard(target)):
            self._sizes['conTab'] = name
            return True
        _toggleView(target, True)
        target.setAsCurrentTab()
        self._sizes['conTab'] = name
        return True

    # -- extras ------------------------------------------------------------
    def applyRegions(self, regions: Regions) -> None:
        """Position the restore chip at CCHIP; show it only while minimised."""
        rect = regions.cchip
        if not rect.isEmpty():
            # owner spec 2026-12-07 point 5: folded, the console is the
            # rounded card one header high, the full CCHIP width (the open
            # card's gaps); the one smooth 6 px corner, square fill
            self._chip.setGeometry(rect.x, rect.y, rect.w, rect.h)
            try:
                from foamflow.view.shell.backdrop import smoothRoundedEdges
                smoothRoundedEdges(self._chip, lambda w: 1, fill=self._chip.fillColour)
            except Exception:  # noqa: BLE001
                logger.debug('applyRegions: ignored', exc_info=True)
        if self._chip.parent() is not None:
            self._chip.setVisible(self._minimised and not rect.isEmpty())
            if self._chip.isVisible():
                self._chip.raise_()   # a native sibling of the canvas: stack it above
        con = regions.con
        floats = bool(getattr(regions, 'conFloats', False)) and self._place == 'bottom' \
            and self._arrangement != 'classic'
        if floats != self._bandFloats:
            self._bandFloats = floats
            if not self._minimised and self._arrangement != 'classic':
                self._rebuild()
        floating = self._place == 'float' or self._bandFloats
        if (not self._minimised and not con.isEmpty() and not floating
                and self._arrangement != 'classic'):
            self._applyBand(regions)
        if not self._minimised and not con.isEmpty() and floating:
            self._floatRegions = regions
            self._pinFloating(con)

    def connectRunStart(self, signal: Any,
                        isStart: Optional[Callable[..., bool]] = None) -> None:
        """Connect the run-start signal (N-07). `isStart(*args)` filters a
        status-style signal; by default an argument whose `.name` is not
        'RUNNING' is ignored (solverStatusChanged), and a no-argument signal
        always counts."""
        self._isStart = isStart
        signal.connect(self.onRunStart)

    def onRunStart(self, *args) -> None:
        pred = getattr(self, '_isStart', None)
        if pred is not None:
            if not pred(*args):
                return
        elif args and hasattr(args[0], 'name') and args[0].name != 'RUNNING':
            return
        if self._autoOpen and self._minimised:
            self.restore()

    # -- internals ---------------------------------------------------------
    def _manager_(self):
        if self._manager is not None:
            return self._manager
        return self._placer.manager

    def _allDocks(self) -> list:
        out = list(self.docks())
        if self._cards is not None:
            out.append(self._cards)
        return out

    def _reopenAll(self) -> None:
        self._building = True
        try:
            for d in self._reopen:
                _toggleView(d, True)
        finally:
            self._building = False
        self._reopen = []

    def _enterTiles(self) -> None:
        self._snap = {d: not _isClosed(d) for d in self.docks()
                      if _name(d) != DOCK_CONSOLE}
        for d in self.docks():
            self._watch(d)

    def _leaveTiles(self) -> None:
        """Reopen what was open when Tiles was entered (plus plot docks opened
        since), so the target arrangement finds the same docks it left."""
        snap, self._snap = self._snap or {}, None
        self._building = True
        try:
            for d, wasOpen in snap.items():
                if wasOpen and _isClosed(d):
                    _toggleView(d, True)
        finally:
            self._building = False

    def addBuildHook(self, hook) -> None:
        """`hook()` runs before every rebuild: whatever lives in an Output
        area's title bar must leave it first, or ADS deletes it with the area."""
        hooks = self.__dict__.setdefault('_buildHooks', [])
        if hook not in hooks:
            hooks.append(hook)

    def _build(self, arrangement: str) -> None:
        for hook in list(self.__dict__.get('_buildHooks', ())):
            try:
                hook()
            except Exception:  # noqa: BLE001
                logger.exception('output build hook failed')
        sizes = dict(self._sizes)
        sizes['cards'] = self._cards
        sizes['closeOthers'] = self._closeOthers
        self._building = True
        try:
            if self._placer is not None and self._manager is None:
                self._placer.placeOutput(arrangement, self._place, sizes)
                self._lastBuilt = {}
                return
            if arrangement == 'tiles' and self._cards is None:
                raise ValueError('tiles needs setCards(...) first')
            place = 'float' if (self._bandFloats and self._place == 'bottom') else self._place
            if place == 'float' and self._bandFloats:
                self._clearInset()
            self._lastBuilt = placeDocks(self._manager, self._mesh, self.docks(),
                                         arrangement, place, sizes,
                                         cards=self._cards,
                                         closeOthers=self._closeOthers)
            self._adoptFloating((self._lastBuilt or {}).get('floating'))
            self._watchFloating()
            self._watchPaneSplitter()
        finally:
            self._building = False

    def _paneSplitter(self):
        """(splitter, index of pane A) of the divider between the two panes of
        split / tiles, or (None, -1)."""
        built = self._lastBuilt or {}
        a, b = built.get('areaA'), built.get('areaB')
        if a is None or b is None or self._arrangement not in ('split', 'tiles'):
            return None, -1
        try:
            splitter = b.parentWidget()
            if not isinstance(splitter, QSplitter) or splitter.indexOf(a) < 0:
                return None, -1
            return splitter, splitter.indexOf(a)
        except RuntimeError:     # deleted meanwhile
            return None, -1

    def _watchPaneSplitter(self) -> None:
        """S-05: a dragged pane divider is reported (`ratioChanged`) and kept
        for the next rebuild; S-04's look and double-click reset on it too."""
        splitter, at = self._paneSplitter()
        if splitter is None or at + 1 >= splitter.count():
            return
        arrangement = self._arrangement
        skinHandle(splitter, at + 1, lambda a=arrangement: self.ratioResetRequested.emit(a))
        if not getattr(splitter, '_lsRatioWatched', False):
            splitter.splitterMoved.connect(self._onPaneSplitterMoved)
            splitter._lsRatioWatched = True

    def paneRatio(self) -> float:
        """Pane A's share of the split / tiles divider now (0 when none)."""
        splitter, at = self._paneSplitter()
        if splitter is None or at + 1 >= splitter.count():
            return 0.0
        sizes = splitter.sizes()
        total = sizes[at] + sizes[at + 1]
        return sizes[at] / total if total > 0 else 0.0

    def _onPaneSplitterMoved(self, *_args) -> None:
        if self._building or self._minimised:
            return
        ratio = round(min(0.95, max(0.05, self.paneRatio())), 4)
        if ratio <= 0:
            return
        key = 'tilesRatio' if self._arrangement == 'tiles' else 'ratio'
        self._sizes[key] = ratio
        self.ratioChanged.emit(self._arrangement, ratio)

    def _watchFloating(self) -> None:
        """An Output dock the user drags out by hand floats in a container ADS
        makes on its own: adopt that one too."""
        if self._manager is None or getattr(self, '_floatWatched', False):
            return
        signal = getattr(self._manager, 'floatingWidgetCreated', None)
        if signal is None:
            return
        signal.connect(self._onFloatingCreated)
        self._floatWatched = True

    def _onFloatingCreated(self, container: Any) -> None:
        # the dragged dock is added to the container after it is created
        QTimer.singleShot(0, lambda c=container: self._inspectFloating(c))

    def _inspectFloating(self, container: Any) -> None:
        try:
            mine = set(map(id, self.docks()))
            if any(id(d) in mine for d in container.dockWidgets()):
                self._adoptFloating(container)
        except Exception:  # noqa: BLE001
            logger.debug('floating container not inspected', exc_info=True)

    def _adoptFloating(self, container: Any) -> None:
        """The floated Output window: titled "Output" (it read "python"), and
        its close button minimises Output to the chip. ADS refuses to close a
        floating container holding a dock that is not closable (Console), so
        the button did nothing at all."""
        if container is None:
            return
        try:
            # GW.6 2026-12-07: every bottom band is now this card; showing it
            # must not activate it and take the caret from the main window
            container.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            container.setWindowTitle(self.tr('Output'))
            if getattr(container, '_outputCloser', None) is None:
                closer = _FloatCloser(self, container)
                container._outputCloser = closer
                container.installEventFilter(closer)
        except Exception:  # noqa: BLE001
            logger.debug('floating Output not adopted', exc_info=True)

    def _rebuild(self) -> None:
        self._pinned = None   # re-pinned by the next applyRegions
        self._build(self._arrangement)
        self._insetBand()
        regions = getattr(self, '_floatRegions', None)
        if self._bandFloats and not self._minimised and regions is not None                 and not regions.con.isEmpty():
            self._pinFloating(regions.con)    # F-02: the band stays laid beside the sheet

    def _clearInset(self) -> None:
        widget, self._insetWidget, self._bandRegions = self._insetWidget, None, None
        try:
            if widget is not None:
                widget.setContentsMargins(0, 0, 0, 0)
        except RuntimeError:      # a rebuild deleted it
            logger.debug('band inset already gone')

    def _syncChip(self) -> None:
        self._refreshChipText()
        if self._chip.parent() is not None:
            self._chip.setVisible(self._minimised)
            if self._minimised:
                self._chip.raise_()

    def _pinFloating(self, con: Any) -> None:
        """Mockup `place === 'float'`: the Output panel sits INSIDE the window,
        FLOAT_MARGIN (10 px) in from the model's bottom-right corner, and moves with it. ADS
        made it a free OS window (own title bar, minimise/maximise, left
        behind when the main window moved)."""
        fl = (self._lastBuilt or {}).get('floating')
        host = self._chip.parentWidget()
        if fl is None or host is None:
            return
        self._pinned = (fl, host, con)
        try:
            if not getattr(fl, '_pinnedInside', False):
                win = host.window()
                # re-parenting hides the container, and ADS closes every dock
                # in a hidden floating container: reopen the ones that were open
                wasOpen = [d for d in fl.dockWidgets() if not d.isClosed()]
                # keep its parent (the dock manager's style sheet reaches it
                # through that); only the window kind changes
                fl.setParent(fl.parentWidget() or win,
                             Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
                fl._pinnedInside = True
                for d in wasOpen:
                    _toggleView(d, True)
                fl._floatFrame = _FloatFrame(self, fl)
                if getattr(self, '_pinWatch', None) is None:
                    self._pinWatch = _PinWatch(self)
                win.installEventFilter(self._pinWatch)
            frame = getattr(fl, '_floatFrame', None)
            if frame is not None:
                frame.setBand(self._bandFloats)
            self._placePinned()
            if frame is not None:
                frame.watchTitleBars()
            if not fl.isVisible() and not all(d.isClosed() for d in fl.dockWidgets()):
                fl.show()
        except RuntimeError:   # the container is gone
            self._pinned = None
        except Exception:  # noqa: BLE001
            logger.debug('floating Output not pinned', exc_info=True)

    def _placePinned(self) -> None:
        pinned = getattr(self, '_pinned', None)
        if not pinned:
            return
        fl, host, con = pinned
        try:
            at = host.mapToGlobal(QPoint(con.x, con.y))
            want = QRect(at.x(), at.y(), con.w, con.h)
            if fl.geometry() != want:
                fl.setGeometry(want)
        except RuntimeError:
            self._pinned = None

    def _floatBounds(self) -> Optional[QRect]:
        """The viewport of the last pinned layout, in global coordinates."""
        pinned = getattr(self, '_pinned', None)
        regions = getattr(self, '_floatRegions', None)
        if not pinned or regions is None:
            return None
        _fl, host, _con = pinned
        vp = regions.vp
        at = host.mapToGlobal(QPoint(vp.x, vp.y))
        return QRect(at.x(), at.y(), vp.w, vp.h)

    def _onFloatBandHeight(self, height: int) -> None:
        """F-02: the top edge of the band laid beside a floating sheet was
        dragged: the band height, as a divider drag (S-01)."""
        if height > 0:
            self.bandResized.emit(int(height))

    def _onFloatUserGeometry(self, rect: QRect) -> None:
        """S-03: the floating output was resized or moved by the user; `rect`
        is global. Reported relative to the viewport (cfx, cfy, cfw, cfh)."""
        pinned = getattr(self, '_pinned', None)
        regions = getattr(self, '_floatRegions', None)
        if not pinned or regions is None:
            return
        _fl, host, _con = pinned
        at = host.mapFromGlobal(rect.topLeft())
        x, y = at.x() - regions.vp.x, at.y() - regions.vp.y
        if [x, y] == [40, 40]:          # geometry.FLOAT_OUTPUT_UNMOVED means "never moved"
            x += 1
        self.floatGeometryChanged.emit(int(x), int(y), int(rect.width()), int(rect.height()))

    def _applyBand(self, regions: Regions) -> None:
        area = _areaOf(self._mesh) if self._mesh is not None else None
        if area is None or self._manager is None:
            return
        vp, con = regions.vp, regions.con
        sizes = [vp.h, con.h] if self._place == 'bottom' else [vp.w, con.w]
        try:
            self._manager.setSplitterSizes(area, sizes)
        except Exception:  # pragma: no cover
            logger.debug('band sizes not applied', exc_info=True)
        self._watchBandSplitter(area.parentWidget())
        self._bandRegions = regions
        self._insetBand()

    def _watchBandSplitter(self, splitter: Any) -> None:
        """S-01: a drag of the divider between the model and the docked output
        area is reported (`bandResized`), so the layout keeps and saves it.
        `splitterMoved` fires for a user drag only, never for setSizes, so the
        relayout that follows does not loop back."""
        if isinstance(splitter, QSplitter):
            area = _areaOf(self._mesh)
            at = splitter.indexOf(area) if area is not None else -1
            if 0 <= at < splitter.count() - 1:
                skinHandle(splitter, at + 1, self.bandResetRequested.emit)
        if not isinstance(splitter, QSplitter) or splitter is self._bandSplitter:
            return
        previous, self._bandSplitter = self._bandSplitter, splitter
        if previous is not None:
            try:
                previous.splitterMoved.disconnect(self._onBandSplitterMoved)
            except (RuntimeError, TypeError):   # deleted by a rebuild, or not connected
                pass
        splitter.splitterMoved.connect(self._onBandSplitterMoved)

    def bandFloats(self) -> bool:
        """F-02: the band is laid over the viewport beside a floating sheet."""
        return self._bandFloats

    def bandSize(self) -> int:
        """The docked output area's height (bottom) or width (right), 0 when
        there is none."""
        if self._bandFloats:
            pinned = getattr(self, '_pinned', None)
            try:
                return int(pinned[0].height()) if pinned else 0
            except RuntimeError:
                return 0
        area = _areaOf(self._mesh) if self._mesh is not None else None
        splitter = area.parentWidget() if area is not None else None
        if not isinstance(splitter, QSplitter):
            return 0
        at = splitter.indexOf(area)
        if at < 0 or at + 1 >= splitter.count():
            return 0
        return int(splitter.sizes()[at + 1])

    def _onBandSplitterMoved(self, *_args) -> None:
        if self._building or self._minimised or self._place == 'float':
            return
        size = self.bandSize()
        if size <= 0:
            return
        regions = self._bandRegions
        area = _areaOf(self._mesh)
        splitter = area.parentWidget() if area is not None else None
        if regions is not None and isinstance(splitter, QSplitter):
            # setSplitterSizes shares out [vp, con] over the room left after the
            # handle, so the request is read back the same way (no 1 px creep)
            vp, con = regions.vp, regions.con
            want = (vp.h + con.h) if self._place == 'bottom' else (vp.w + con.w)
            have = sum(splitter.sizes()[splitter.indexOf(area):splitter.indexOf(area) + 2])
            if have > 0 and want > 0:
                size = int(round(size * want / have))
        self.bandResized.emit(size)

    def _insetBand(self) -> None:
        """QtAds runs a bottom band the full width of the dock manager, under a
        floating sheet. The solver's `con` starts after the sheet, so the band's
        contents are inset to it; the viewport above still runs under the sheet."""
        regions, previous = self._bandRegions, self._insetWidget
        area = _areaOf(self._mesh) if self._mesh is not None else None
        band, margins = None, (0, 0)
        if regions is not None and area is not None and self._place == 'bottom':
            splitter = area.parentWidget()
            at = splitter.indexOf(area) if isinstance(splitter, QSplitter) else -1
            band = splitter.widget(at + 1) if 0 <= at < splitter.count() - 1 else None
            vp, con = regions.vp, regions.con
            margins = (max(0, con.x - vp.x), max(0, vp.right - con.right))
        try:
            if previous is not None and previous is not band:
                previous.setContentsMargins(0, 0, 0, 0)
        except RuntimeError:      # a rebuild deleted it
            pass
        self._insetWidget = band
        if band is not None:
            band.setContentsMargins(margins[0], 0, margins[1], 0)


# ---------------------------------------------------------------------------
# The restore chip
# ---------------------------------------------------------------------------

from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter  # noqa: E402
from foamflow.view.shell.viewport_chrome import qtGuard  # noqa: E402


def _chipToken(key: str, fallback: str) -> str:
    try:
        from foamflow.view.theming.status_colors import token
        return token(key)
    except Exception:  # noqa: BLE001
        return fallback


class _OutputChip(QPushButton):
    """The minimised output area's pill (mockup `.cchip`): padding 5 12, gap 8,
    a 7 px dot (green while running), a bold "Output", a muted "·", the run
    state and a muted "▴".  `text()` keeps the plain line (tests, a11y); an
    override text (`setChipText`) is drawn as it is."""

    PAD_X, GAP, DOT = 12, 8, 7

    def fillColour(self) -> QColor:
        """The folded card's colour: the console's (its header colour),
        the hover colour under the pointer."""
        if self.underMouse():
            return QColor(_chipToken('bg.hover', '#2a3039'))
        return QColor(_chipToken('output.bg', '#1d2025'))

    def _parts(self):
        t = self.text()
        if not (t.startswith('● ') and t.endswith('▴')):
            return None
        body = t[2:-1].rstrip()
        head, sep, rest = body.partition(' · ')
        return head, rest if sep else ''

    def _fonts(self):
        f = QFont(self.font())
        b = QFont(f)
        b.setWeight(QFont.Weight.Bold)
        return f, b

    def sizeHint(self) -> QSize:
        parts = self._parts()
        if parts is None:
            return super().sizeHint() + QSize(8, 0)
        f, b = self._fonts()
        fm, bm = QFontMetrics(f), QFontMetrics(b)
        head, rest = parts
        w = (self.DOT + self.GAP + bm.horizontalAdvance(head) + self.GAP + fm.horizontalAdvance('·')
             + self.GAP + (fm.horizontalAdvance(rest) + self.GAP if rest else 0) + fm.horizontalAdvance('▴'))
        return QSize(w + 2 * self.PAD_X + 2, fm.height() + 12)

    @qtGuard()
    def paintEvent(self, event) -> None:
        parts = self._parts()
        if parts is None:
            return super().paintEvent(event)
        head, rest = parts
        tx = _chipToken('text.primary', '#dde1e6')
        mu = _chipToken('text.muted', '#8e96a1')
        running = rest.startswith('Running')
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        # owner spec 2026-12-07 points 3-5: the folded card fills square in
        # the console's colour with no edge line; smooth_corners cuts and
        # blends the 6 px corners
        p.fillRect(self.rect(), self.fillColour())
        f, b = self._fonts()
        x = float(self.PAD_X + 1)
        cy = self.height() / 2.0
        dot = QColor(_chipToken('status.success.text', '#3fb27f') if running else mu)
        if running:
            halo = QColor(dot)
            halo.setAlphaF(.3)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(halo)
            p.drawEllipse(QRectF(x - 3, cy - self.DOT / 2 - 3, self.DOT + 6, self.DOT + 6))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(dot)
        p.drawEllipse(QRectF(x, cy - self.DOT / 2, self.DOT, self.DOT))
        x += self.DOT + self.GAP
        for text, font, colour in ((head, b, tx), ('·', f, mu), (rest, f, tx), ('▴', f, mu)):
            if not text:
                continue
            p.setFont(font)
            p.setPen(QColor(colour))
            w = QFontMetrics(font).horizontalAdvance(text)
            p.drawText(QRectF(x, 0, w + 1, self.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       text)
            x += w + self.GAP
        p.end()

    @qtGuard()
    def enterEvent(self, event) -> None:
        super().enterEvent(event)
        self._refreshCorners()

    @qtGuard()
    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        self._refreshCorners()

    def _refreshCorners(self) -> None:
        self.update()
        from foamflow.view.theming.smooth_corners import handle_of
        handle = handle_of(self)
        if handle is not None:
            handle.refresh()     # the fringe follows the hover colour


#: S-04: a divider is this wide to grab; it shows a 1 px line
HANDLE_GRAB = 6


class _HandleSkin(QObject):
    """S-04: one divider between dock areas, easy to grab: HANDLE_GRAB px
    wide, a 1 px line on the edge that faces the model (the rest is the
    output's own colour, so it reads as part of the output area), the accent
    while the pointer is on it or it is dragged, and a double-click resets.
    Painted here from theme tokens, so the dock library's sheet cannot turn it
    into a thick bar."""

    def __init__(self, handle: QWidget, onReset: Callable[[], None]):
        super().__init__(handle)
        self._handle = handle
        self._onReset = onReset
        self._hover = False
        self._down = False
        handle.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        handle.installEventFilter(self)

    def setReset(self, onReset: Callable[[], None]) -> None:
        self._onReset = onReset

    def isLit(self) -> bool:
        return self._hover or self._down

    def eventFilter(self, obj, event) -> bool:
        try:
            kind = event.type()
            if kind in (QEvent.Type.Enter, QEvent.Type.HoverEnter):
                self._hover = True
                obj.update()
            elif kind in (QEvent.Type.Leave, QEvent.Type.HoverLeave):
                self._hover = False
                obj.update()
            elif kind == QEvent.Type.MouseButtonPress:
                self._down = True
                obj.update()
            elif kind == QEvent.Type.MouseButtonRelease:
                self._down = False
                obj.update()
            elif kind == QEvent.Type.MouseButtonDblClick:
                self._down = False
                QTimer.singleShot(0, self._onReset)
                return True
            elif kind == QEvent.Type.Paint:
                self._paint(obj)
                return True
        except Exception:  # noqa: BLE001  a Qt virtual must not raise
            logger.debug('divider event not handled', exc_info=True)
        return False

    def _paint(self, handle: QWidget) -> None:
        vertical = handle.orientation() == Qt.Orientation.Vertical   # a horizontal line
        p = QPainter(handle)
        r = handle.rect()
        p.fillRect(r, QColor(_chipToken('output.bg', '#1d2025')))
        if self.isLit():
            colour, width = QColor(_chipToken('accent', '#4f8fe6')), 2
        else:
            colour, width = QColor(_chipToken('border.subtle', '#363c45')), 1
        if vertical:
            p.fillRect(QRect(0, 0, r.width(), width), colour)
        else:
            p.fillRect(QRect(0, 0, width, r.height()), colour)
        p.end()


def skinHandle(splitter: QSplitter, index: int, onReset: Callable[[], None]) -> Optional[_HandleSkin]:
    """Give the divider before widget `index` of `splitter` the S-04 look and
    a double-click reset (once; a second call only re-points the reset)."""
    try:
        handle = splitter.handle(index)
        if handle is None:
            return None
        if splitter.handleWidth() != HANDLE_GRAB:
            splitter.setHandleWidth(HANDLE_GRAB)
        skin = getattr(handle, '_lsSkin', None)
        if skin is None:
            skin = _HandleSkin(handle, onReset)
            handle._lsSkin = skin
        else:
            skin.setReset(onReset)
        return skin
    except RuntimeError:   # deleted by a rebuild
        return None


#: smallest floating output an edge drag leaves (S-03)
FLOAT_MIN_W, FLOAT_MIN_H = 320, 160


class _FloatFrame(QObject):
    """S-03: the pinned floating output is a frameless tool window, so it
    has no system edges or title bar to drag. This gives it eight edge
    handles (resize) and lets its title bar move it; every change is reported
    to the host, which reports it to the layout (kept and saved)."""

    def __init__(self, host: 'OutputHostImpl', window: QWidget):
        super().__init__(window)
        from foamflow.view.shell.sheet_host import _EdgeHandle
        self._host = host
        self._window = window
        self._start = QRect()
        self._move: Optional[QPoint] = None
        self._bars: list = []
        self._band = None
        self._handles = []
        for edges in ('l', 'r', 't', 'b', 'tl', 'tr', 'bl', 'br'):
            handle = _EdgeHandle(edges, window)
            handle.setObjectName('shell.output.float.resize.' + edges)
            handle.pressed.connect(self._onPressed)
            handle.dragged.connect(lambda dx, dy, h=handle: self._onDragged(h.edges, dx, dy))
            handle.doubleClicked.connect(lambda: self._onReset())
            handle.installEventFilter(self)       # F-02: the band's top line
            self._handles.append(handle)
        window.installEventFilter(self)
        self.setBand(False)

    def setBand(self, band: bool) -> None:
        """F-02: the band beside a floating sheet is a band, not a panel:
        square, only its top edge resizes (the band height) and it does not
        move. Otherwise a floating panel: rounded, eight edges, moved by its
        title."""
        band = bool(band)
        if band == self._band:
            return
        self._band = band
        # owner spec 2026-12-07 points 3-5: the system's own rounding is off;
        # panel and band alike get the one smooth 6 px corner (smooth_corners
        # cuts the window's mask and paints the fringe), with no ring
        _roundWindowCorners(self._window, False)
        self._masked = None
        self._place()

    def isBand(self) -> bool:
        return bool(self._band)

    def radius(self) -> int:
        """Owner spec 2026-12-07 point 5: the band is a rounded card too."""
        from foamflow.view.shell.metrics import RADIUS_PANEL
        return RADIUS_PANEL

    def ringColours(self):
        """Owner spec 2026-12-07 point 4: no ring round the Output."""
        return ()

    def _remask(self) -> None:
        from foamflow.view.theming import smooth_corners
        w = self._window
        handle = smooth_corners.handle_of(w)
        if handle is None or not handle.alive():
            smooth_corners.smooth(w, radii=lambda _w: self.radius(),
                                  fill=lambda: QColor(_chipToken('output.bg', '#1d2025')))
        else:
            handle.refresh()

    def _onReset(self) -> None:
        if self._band:
            self._host.bandResetRequested.emit()
        else:
            self._host.floatGeometryReset.emit()

    def handles(self) -> list:
        return list(self._handles)

    def _place(self) -> None:
        from foamflow.view.shell.sheet_host import CORNER_T, EDGE_T
        w, h, e, c = self._window.width(), self._window.height(), EDGE_T, CORNER_T
        # the top edge is thin: the title bar right under it moves the window
        rects = {
            'l': (0, c, e, h - 2 * c), 'r': (w - e, c, e, h - 2 * c),
            't': (c, 0, w - 2 * c, e // 2), 'b': (c, h - e, w - 2 * c, e),
            'tl': (0, 0, c, e // 2), 'tr': (w - c, 0, c, e // 2),
            'bl': (0, h - c, c, c), 'br': (w - c, h - c, c, c),
        }
        if self._band:
            rects['t'] = (0, 0, w, e)
        for handle in self._handles:
            handle.setGeometry(*rects[handle.edges])
            handle.setVisible(not self._band or handle.edges == 't')
            handle.raise_()
        self._remask()           # its corner patches go above the handles

    def watchTitleBars(self) -> None:
        """Move by the title: the dock areas' title bars (the strip with the
        tabs). A press on a tab or a button stays theirs."""
        try:
            from PySide6QtAds import CDockAreaTitleBar
            bars = self._window.findChildren(CDockAreaTitleBar)
        except Exception:  # noqa: BLE001
            logger.debug('floating Output title bars not found', exc_info=True)
            return
        for bar in bars:
            if not any(bar is b for b in self._bars):
                bar.installEventFilter(self)
                self._bars.append(bar)
        self._place()

    def _bounds(self) -> QRect:
        bounds = self._host._floatBounds()
        if bounds is None:
            screen = self._window.screen()
            bounds = screen.availableGeometry() if screen is not None else QRect(0, 0, 1 << 15, 1 << 15)
        return bounds

    def _onPressed(self) -> None:
        self._start = self._window.geometry()

    def _onDragged(self, edges: str, dx: int, dy: int) -> None:
        b, g = self._bounds(), self._start
        x0, y0, x1, y1 = g.left(), g.top(), g.left() + g.width(), g.top() + g.height()
        if 'l' in edges:
            x0 = max(b.left(), min(x0 + dx, x1 - FLOAT_MIN_W))
        if 'r' in edges:
            x1 = min(b.left() + b.width(), max(x1 + dx, x0 + FLOAT_MIN_W))
        if 't' in edges:
            y0 = max(b.top(), min(y0 + dy, y1 - FLOAT_MIN_H))
        if 'b' in edges:
            y1 = min(b.top() + b.height(), max(y1 + dy, y0 + FLOAT_MIN_H))
        rect = QRect(x0, y0, x1 - x0, y1 - y0)
        if rect != self._window.geometry():
            self._window.setGeometry(rect)
            if self._band:
                self._host._onFloatBandHeight(rect.height())
            else:
                self._host._onFloatUserGeometry(rect)

    def _moveTo(self, globalPos: QPoint) -> None:
        b, g = self._bounds(), self._start
        d = globalPos - self._move
        x = max(b.left(), min(g.left() + d.x(), b.left() + b.width() - g.width()))
        y = max(b.top(), min(g.top() + d.y(), b.top() + b.height() - g.height()))
        rect = QRect(x, y, g.width(), g.height())
        if rect != self._window.geometry():
            self._window.setGeometry(rect)
            self._host._onFloatUserGeometry(rect)

    def eventFilter(self, obj, event) -> bool:
        try:
            kind = event.type()
            if obj is self._window:
                if kind in (QEvent.Type.Resize, QEvent.Type.ChildAdded, QEvent.Type.Show):
                    QTimer.singleShot(0, self._raiseHandles)
                return False
            if obj in self._handles:
                if kind in (QEvent.Type.Enter, QEvent.Type.Leave):
                    obj.update()
                elif kind == QEvent.Type.Paint and self._band and obj.edges == 't':
                    self._paintBandLine(obj)
                    return True
                return False
            if self._band:
                return False             # the band does not move
            if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._move = event.globalPosition().toPoint()
                self._start = self._window.geometry()
                event.accept()
                return True
            if kind == QEvent.Type.MouseMove and self._move is not None:
                self._moveTo(event.globalPosition().toPoint())
                return True
            if kind == QEvent.Type.MouseButtonRelease and self._move is not None:
                self._move = None
                return True
            if kind == QEvent.Type.MouseButtonDblClick:
                return True      # QtAds would dock the floating area back
        except Exception:  # noqa: BLE001  a Qt virtual must not raise
            logger.debug('floating Output frame event not handled', exc_info=True)
        return False

    @staticmethod
    def _paintBandLine(handle: QWidget) -> None:
        """The drag strip above the open card (owner spec 2026-12-07 point
        5): the card's full width in its header colour, so it is not a
        second edge; the accent while the pointer is on it (S-04)."""
        lit = handle.underMouse()
        p = QPainter(handle)
        p.fillRect(handle.rect(), QColor(_chipToken('output.bg', '#1d2025')))
        if lit:
            p.fillRect(QRect(0, 0, handle.width(), 2), QColor(_chipToken('accent', '#4f8fe6')))
        p.end()

    def _raiseHandles(self) -> None:
        try:
            self._place()
        except RuntimeError:   # the window is gone
            logger.debug('floating Output frame already gone')


class _PinWatch(QObject):
    """Keeps the pinned floating Output on its spot when the main window moves."""

    def __init__(self, host: OutputHostImpl):
        super().__init__(host)
        self._host = host

    def eventFilter(self, obj, event) -> bool:
        try:
            if event.type() in (QEvent.Type.Move, QEvent.Type.WindowStateChange):
                self._host._placePinned()
        except Exception:  # noqa: BLE001  a Qt virtual must not raise
            logger.debug('pinned Output not moved', exc_info=True)
        return False


def _roundWindowCorners(window: QWidget, rounded: bool = True) -> None:
    """Windows 11 rounds (and shadows) a frameless window only when asked;
    `rounded=False` asks for square corners (the band, F-02)."""
    import sys
    if sys.platform != 'win32':
        return
    try:
        import ctypes
        pref = ctypes.c_int(2 if rounded else 1)   # DWMWCP_ROUND / DWMWCP_DONOTROUND
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            int(window.winId()), 33, ctypes.byref(pref), ctypes.sizeof(pref))  # DWMWA_WINDOW_CORNER_PREFERENCE
    except Exception:  # noqa: BLE001  older Windows: square corners
        logger.debug('window corners not rounded', exc_info=True)


def _toggleView(dock: Any, visible: bool) -> None:
    """`dock.toggleView(visible)` that is safe on a dock never added to a dock
    container (the `regionC.cards` dock before Tiles is first built).

    QtAds 5.0 only set the closed flag there; QtAds 5.1 dereferences the
    missing container and crashes the process (access violation). Such a dock
    gets the closed flag alone, as 5.0 did; `addDockWidget` resets it."""
    try:
        orphan = dock.dockContainer() is None
    except Exception:  # noqa: BLE001  not a CDockWidget (test double)
        orphan = False
    if orphan and hasattr(dock, 'setClosedState'):
        dock.setClosedState(not visible)
        return
    dock.toggleView(visible)
