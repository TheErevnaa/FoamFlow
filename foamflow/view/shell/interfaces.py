#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Frozen contracts of the viewport-first shell (WP-05).

Every work package of `planning/GUI_VIEWPORT_LAYOUT_IMPLEMENTATION_PLAN.md`
codes against this module, so parallel work cannot drift. It imports no Qt:
the Protocols name Qt objects only in their docstrings, and the dataclasses
are plain Python.

Changing this file after the freeze needs the coordinator, and every WP that
imports the changed name is re-notified (plan §7.3, "Dependency edges").
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Optional, Protocol, Sequence, runtime_checkable


# ---------------------------------------------------------------------------
# Region ids (plan §0.3) and layout vocabulary
# ---------------------------------------------------------------------------

REGION_IDS = (
    'MB', 'RIB', 'NAV', 'SHEET', 'VP', 'CLEAR',
    'TB_TOP', 'TB_RIGHT', 'TB_BOT', 'TBOX', 'CON',
    'SCHIP', 'CCHIP', 'ST',
)

PRESETS = ('classic', 'setup', 'run', 'results', 'focus')
# Alt+1..5 in this order (plan §5.6).
PRESET_SHORTCUT_ORDER = ('classic', 'setup', 'run', 'results', 'focus')

NAV_MODES = ('tree', 'rail', 'ribbon', 'hidden')
SHEET_MODES = ('docked', 'float', 'min')
SHEET_SIDES = ('left', 'right')
OUT_MODES = ('classic', 'tabs', 'split', 'tiles', 'min')
OUT_PLACES = ('bottom', 'right', 'float')
TOOL_MODES = ('edges', 'float')
EDGES = ('top', 'bot', 'right')
OVERLAY_ROUTES = ('A', 'B', 'C')

# Standard dock names (DockView.STANDARD_NAMES plus the M2 cards dock).
DOCK_MESH = 'regionC.mesh'
DOCK_CONSOLE = 'regionC.console'
DOCK_RESIDUALS = 'regionC.residuals'
DOCK_MONITOR = 'regionC.monitor'
DOCK_CARDS = 'regionC.cards'
OUTPUT_DOCK_NAMES = (DOCK_CONSOLE, DOCK_RESIDUALS, DOCK_MONITOR)

# Sizing rule D-1 (plan §0.3.1). Logical pixels.
VIEWPORT_MIN_W = 480
VIEWPORT_MIN_H = 320
SNAP_OUTLINE = 160
SNAP_RAIL_HIDE = 24
SNAP_SHEET = 260
SNAP_BAND = 90
SNAP_RIGHT_OUTPUT = 200
OUTLINE_TREE_W = 220
OUTLINE_RAIL_W = 48
EDGE_TOP_H = 36
EDGE_BOT_H = 34
EDGE_RIGHT_W = 42
TOP_BAR_OVERFLOW_W = 240
CLEAR_MIN_W = 200
CLEAR_MIN_H = 150
RIGHT_OUTPUT_W = 510
FLOAT_OUTPUT_W = 760
FLOAT_OUTPUT_H = 300

# D-11: what shrinks first when the window is too small.
SHRINK_ORDER = ('outputRight', 'sheet', 'band', 'outline')

# Settings keys (I-05).
SETTINGS_KEY_LAYOUT = 'viewport_layout_v1'
SETTINGS_KEY_PRESET = 'viewport_layout_preset_v1'
LAYOUT_SCHEMA = 1


# ---------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Rect:
    """An axis-aligned rectangle in window logical pixels. `w`/`h` are >= 0
    for every rectangle `geometry.compute` returns (WP-11 sweep invariant)."""
    x: int = 0
    y: int = 0
    w: int = 0
    h: int = 0

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    def isEmpty(self) -> bool:
        return self.w <= 0 or self.h <= 0

    def contains(self, other: 'Rect') -> bool:
        return (other.x >= self.x and other.y >= self.y
                and other.right <= self.right and other.bottom <= self.bottom)

    def intersects(self, other: 'Rect') -> bool:
        return not (other.x >= self.right or other.right <= self.x
                    or other.y >= self.bottom or other.bottom <= self.y)

    def center(self) -> tuple[float, float]:
        return (self.x + self.w / 2.0, self.y + self.h / 2.0)


@dataclass(frozen=True)
class Regions:
    """One `Rect` per region of plan §0.3, computed by `geometry.compute`.

    Invariants (WP-11):
    - a region that is not shown is `Rect()` (empty), never negative;
    - `vp` is at least VIEWPORT_MIN_W x VIEWPORT_MIN_H unless `belowMinimum`;
    - no two DOCKED regions (nav, rib, sheet when docked, con when bottom or
      right, vp) overlap;
    - `clear` lies inside `vp`;
    - `adjusted` lists, in order, every solver rule that changed a requested
      size, as human-readable strings (empty when the mockup's `geom` holds);
    - `minimised` names the panels the solver laid out minimised because their
      request was below the snap point (`'sheet'`, `'outline'`, `'output'`);
    - `conFloats`: a bottom band beside a FLOATING sheet (F-02). The viewport
      then runs the full height, under the sheet, and the band is laid over its
      bottom right of the sheet, so nothing of the band is under or beside the
      sheet; the band is not a docked region then.
    """
    nav: Rect = Rect()
    rib: Rect = Rect()
    sheet: Rect = Rect()
    vp: Rect = Rect()
    clear: Rect = Rect()
    tbTop: Rect = Rect()
    tbRight: Rect = Rect()
    tbBot: Rect = Rect()
    tbox: Rect = Rect()
    con: Rect = Rect()
    schip: Rect = Rect()
    cchip: Rect = Rect()
    navMode: str = 'tree'
    topBarOverflow: bool = False
    clearDegraded: bool = False
    belowMinimum: bool = False
    adjusted: tuple[str, ...] = ()
    minimised: tuple[str, ...] = ()
    conFloats: bool = False


# ---------------------------------------------------------------------------
# Layout state (WP-10 implements; the field list is frozen here)
# ---------------------------------------------------------------------------

#: Every persisted key of LayoutState, with its type and the mockup meaning.
LAYOUT_STATE_FIELDS: Mapping[str, str] = {
    'schema': 'int; LAYOUT_SCHEMA',
    'preset': 'str in PRESETS',
    'mod': 'bool; True once any key changed after applyPreset',
    'nav': 'str in NAV_MODES',
    'navW': 'int; requested outline tree width',
    'sheet': 'str in SHEET_MODES',
    'side': 'str in SHEET_SIDES',
    'sw': 'int; requested sheet width',
    'sfh': 'int; floating sheet height the user dragged, 0 = automatic',
    'con': 'bool; output area shown (False = minimised to CCHIP)',
    'ch': 'int; requested bottom band height',
    'cw': 'int; requested right output width',
    'cfw': 'int; floating output width',
    'cfh': 'int; floating output height',
    'cfx': 'int; floating output x (relative to VP)',
    'cfy': 'int; floating output y (relative to VP)',
    'outMode': 'str in OUT_MODES',
    'outPlace': 'str in OUT_PLACES',
    'shown': 'dict edge->bool for EDGES',
    'pins': "dict {'top','bot','right','disp'}->bool",
    'split': 'int; viewport split count 1/2/4 (M3, WP-39)',
    'dispPin': 'bool',
    'tbMode': 'str in TOOL_MODES',
    'tbCol': 'bool; floating toolbox collapsed to one button',
    'tbPos': 'list[int,int]; floating toolbox position relative to VP',
    'legendPos': 'list[int,int] or None',
    'autoSwitch': 'bool',
    'autoOpen': 'bool',
    'legend': 'bool',
    'triad': 'bool',
    'cube': 'bool',
    'showClear': 'bool',
    'newMarks': 'bool',
    'resTree': "str in ('proposed','today')",
    'conTab': 'str; dock name current in the output area',
    'paneA': 'str; dock name of split pane A',
    'paneB': 'str; dock name of split pane B',
    'ratio': 'float in (0,1); split ratio',
    'tratio': "float in (0,1); the Console's share in Tiles",
    'sizes': 'dict preset->{navW, sw, sfh, ch, cw, cfw, cfh, ratio, tratio}; per-layout sizes',
    'focusSnapshot': 'dict or None; the full state before F11 (D-9)',
}

#: Keys kept across applyPreset (mockup applyPreset).
PRESET_KEPT_KEYS = ('outPlace', 'paneA', 'paneB')
#: Keys stored per layout in `sizes[preset]`.
PER_LAYOUT_SIZE_KEYS = ('navW', 'sw', 'sfh', 'ch', 'cw', 'cfw', 'cfh', 'ratio', 'tratio')


@runtime_checkable
class LayoutStateLike(Protocol):
    """What consumers read from WP-10's `LayoutState`.

    Attribute access by the names in LAYOUT_STATE_FIELDS; `copy()` returns an
    independent deep copy; `toDict()`/`fromDict()` round-trip and ignore
    unknown keys; `fromDict` of a corrupt dict, a missing dict or a newer
    `schema` returns the Classic state and sets `fellBack=True` (R3)."""
    preset: str
    mod: bool

    def copy(self) -> 'LayoutStateLike': ...
    def toDict(self) -> dict: ...


# ---------------------------------------------------------------------------
# Hosts
# ---------------------------------------------------------------------------

@runtime_checkable
class OverlayHost(Protocol):
    """Stacks viewport chrome above the VTK canvas without parenting it to the
    canvas (plan §5.2). Route 'B' (opaque siblings) is the decided default
    (D-8); `setRoute` switches strategy without the callers changing."""

    def add(self, widget: Any, anchor: str) -> None:
        """Add `widget`; `anchor` is a region id ('TB_TOP', 'TB_RIGHT',
        'TB_BOT', 'TBOX', 'READOUT', 'DISP', 'LEG')."""

    def remove(self, widget: Any) -> None: ...

    def setRoute(self, route: str) -> None:
        """route in OVERLAY_ROUTES."""

    def route(self) -> str: ...

    def applyRegions(self, regions: Regions) -> None:
        """Place every added widget at its anchor's rectangle."""


@runtime_checkable
class OutputHost(Protocol):
    """Places the existing output docks with QtAds (plan §5.3). Inner views
    are never taken out of their docks: `dock.widget()` is never None."""

    def place(self, dock: Any) -> None:
        """Admit a dock created later (a plot dock) into the current
        arrangement; in a minimised area it appears on restore."""

    def reveal(self, name: str) -> bool:
        """Open the output area if minimised and make `name` current (tab or
        pane). Returns False for an unknown name."""

    def apply(self, arrangement: str, place: str, sizes: Mapping[str, Any]) -> None:
        """arrangement in OUT_MODES, place in OUT_PLACES. Idempotent."""

    def minimise(self) -> None: ...
    def restore(self) -> None: ...
    def isMinimised(self) -> bool: ...
    def arrangement(self) -> str: ...
    def placement(self) -> str: ...


@runtime_checkable
class DockPlacer(Protocol):
    """The primitive WP-19 adds to DockView; OutputHost calls only this."""

    def placeOutput(self, arrangement: str, place: str, sizes: Mapping[str, Any]) -> None: ...
    def setCentralRendering(self, central: bool) -> None: ...
    def outputDocks(self) -> tuple: ...
    def focusDock(self, dock: Any) -> bool: ...


@runtime_checkable
class DockAccessors(Protocol):
    """The dock-accessor contract of plan §5.3.1 (implemented on MainWindow by
    WP-19). No new code reads `self._consoleDock.widget()` directly (I-10)."""

    def consoleView(self) -> Any: ...
    def showConsole(self) -> None: ...
    def showResiduals(self) -> None: ...
    def showRendering(self) -> None: ...
    def appendConsole(self, text: str) -> None: ...
    def outputDocks(self) -> tuple: ...


@runtime_checkable
class ShellFacade(Protocol):
    """Public MainWindow methods new Results-side code may use (I-06)."""

    def shellFrame(self) -> Any: ...
    def setLayoutPreset(self, name: str) -> None: ...
    def outputHost(self) -> OutputHost: ...


@runtime_checkable
class ShellFrameLike(Protocol):
    """WP-11's ShellFrame as its peers see it. Every layout transition is one
    `apply(state)` call (I-11): idempotent, leaves the four standard docks
    registered and their views alive."""

    def apply(self, state: LayoutStateLike) -> None: ...
    def state(self) -> LayoutStateLike: ...
    def regions(self) -> Regions: ...
    def overlayHost(self) -> OverlayHost: ...


# ---------------------------------------------------------------------------
# Charts (M2)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Series:
    name: str
    xs: Sequence[float]
    ys: Sequence[float]


@runtime_checkable
class ChartSource(Protocol):
    """A read-only adapter over ChartView / MonitorView / PlotView (WP-16a).
    `changed` is a Qt signal (or any object with connect/emit)."""
    title: str
    changed: Any

    def series(self) -> Sequence[Series]: ...
    def xLabel(self) -> str: ...
    def exportData(self) -> None:
        """Trigger the chart's EXISTING export action (no new exporter)."""
    def popOut(self) -> None:
        """Show the existing floatable dock for this chart."""


# ---------------------------------------------------------------------------
# Results (M3)
# ---------------------------------------------------------------------------

@runtime_checkable
class VisibilityModel(Protocol):
    """WP-21. `ref` is the Results tree's object reference. A surface eye
    controls only the surface's own actor (D-10). `changed` emits the ref."""
    changed: Any

    def isVisible(self, ref: Any) -> bool: ...
    def setVisible(self, ref: Any, on: bool) -> None: ...
    def isolate(self, ref: Any) -> None: ...


@runtime_checkable
class TimeController(Protocol):
    """WP-23a. Owned by GraphicView; outlives TimeToolbar dialogs. The
    dialog and the time strip are two views of it. `timeChanged` emits the
    current time; `stateChanged` emits on play/pause/loop/follow changes."""
    timeChanged: Any
    stateChanged: Any

    def times(self) -> Sequence[float]: ...
    def currentIndex(self) -> int: ...
    def setIndex(self, index: int) -> None: ...
    def first(self) -> None: ...
    def previous(self) -> None: ...
    def next(self) -> None: ...
    def latest(self) -> None: ...
    def play(self) -> None: ...
    def pause(self) -> None: ...
    def isPlaying(self) -> bool: ...
    def setFps(self, fps: float) -> None: ...
    def setLoop(self, on: bool) -> None: ...
    def setFollowLatest(self, on: bool) -> None: ...
    def shutdown(self) -> None:
        """Stop timers and drop listeners (the old closeEvent duties)."""


PageFactory = Callable[[Any], Any]


@runtime_checkable
class ResultsPageRegistry(Protocol):
    """WP-20 installs the one instance in results_workspace_page.py; WP-24..31
    add pages only through `register`."""

    def register(self, category: Any, factory: PageFactory) -> None: ...
    def factory(self, category: Any) -> Optional[PageFactory]: ...
    def categories(self) -> Sequence[Any]: ...


@dataclass
class ExportSpec:
    """WP-27b image export request (N-30)."""
    path: str = ''
    fmt: str = 'png'            # png jpg bmp tiff eps ps svg pdf
    vector: bool = False
    widthPx: int = 1920
    heightPx: int = 1080
    sizeByPrint: bool = False
    printWidthMm: float = 0.0
    printHeightMm: float = 0.0
    dpi: int = 300
    colouring: str = 'colour'   # colour grayscale mono
    crop: str = 'none'          # none tight aspect region
    cropRegion: Optional[tuple[int, int, int, int]] = None
    background: Optional[str] = None
    transparent: bool = False
    removeWhite: bool = False
    title: str = ''
    ruler: bool = False
    legend: bool = True
    annotations: bool = True
    asSeen: bool = False        # False: reset camera window centre for export (WP-34)
    multiPagePdf: bool = False
    zip: bool = False
    afterExport: str = 'none'   # none open folder copy
    jpegQuality: int = 95
    extra: dict = field(default_factory=dict)


@runtime_checkable
class FramingService(Protocol):
    """WP-34. Fits and centres the model in CLEAR via the camera window
    centre; never changes the renderer viewport."""

    def fit(self, renderer: Any, clear: Rect, viewport: Rect) -> None: ...
    def recentre(self, renderer: Any, clear: Rect, viewport: Rect) -> None:
        """Update the window centre only (no refit) after a Regions change."""
    def resetForExport(self, renderer: Any) -> Any:
        """Return a context manager that resets the window centre to (0, 0)
        and refits to the full canvas, restoring on exit (try/finally)."""


def missingMembers(obj: Any, protocol: type) -> list[str]:
    """Names a Protocol declares that `obj` lacks (for the WP tests)."""
    declared = set(getattr(protocol, '__annotations__', {}))
    declared |= {n for n, v in vars(protocol).items()
                 if callable(v) and not n.startswith('_')}
    return sorted(n for n in declared if not hasattr(obj, n))


def iterRects(regions: Regions) -> Iterable[tuple[str, Rect]]:
    for name in ('nav', 'rib', 'sheet', 'vp', 'clear', 'tbTop', 'tbRight',
                 'tbBot', 'tbox', 'con', 'schip', 'cchip'):
        yield name, getattr(regions, name)
