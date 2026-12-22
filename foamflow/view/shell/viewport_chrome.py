#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Viewport chrome (WP-14): edge bars TB-TOP / TB-RIGHT / TB-BOT and the overlay
host that stacks them above the VTK canvas. (R11.26: the floating toolbox is gone, owner 2026-12-21.)

Plan: planning/GUI_VIEWPORT_LAYOUT_IMPLEMENTATION_PLAN.md (WP-14, N-11, 5.2, D-8).
Mockup: planning/mockups/gui-viewport-20261016/foamflow-layout.html (renderEdges,
the `.edge.auto` rules around line 116).

Rules kept here:
- I-02: the RenderingView controls are RE-HOUSED (same instances); `release()`
  puts each back at its original parent and layout index.
- I-04: the VTK canvas (`view`) is never re-parented, and the chrome widgets are
  siblings stacked above the dock area, never children of the canvas.
- Route B (opaque siblings) is the default; A and C are switchable later.
"""
from __future__ import annotations

import logging

from typing import Any, Callable, Optional

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPainterPath, QRegion
from PySide6.QtWidgets import (QApplication, QBoxLayout, QFrame, QGraphicsOpacityEffect,
                               QHBoxLayout, QLabel, QPushButton, QToolButton, QVBoxLayout,
                               QWidget)

from foamflow.view.shell import interfaces as I
from foamflow.view.shell import metrics as M

#: objectNames of the 12 RenderingView controls the chrome knows about.
CONTROL_NAMES = ('fit', 'perspective', 'alignAxis', 'rotate', 'rotationCenter',
                 'axis', 'cubeAxis', 'ruler', 'renderingMode', 'bg1', 'bg2', 'view')
#: `view` is the VTK canvas: found, counted, never moved (I-04).
CANVAS_NAME = 'view'


# ---------------------------------------------------------------------------
# Qt virtual overrides never let an exception escape
# ---------------------------------------------------------------------------
#: An exception escaping a Python override of a Qt virtual (an app-wide event
#: filter above all) leaves PySide's error state set inside the C++ call that
#: triggered it; PySide then caches a self-calling MetaFunction under the
#: receiver's slot name and every later toggle recurses without bound.
_GUARD_SEEN: set = set()


def qtGuard(default: Any = None) -> Callable:
    """Decorate a Qt virtual override: an exception is logged (once per
    override and exception type) and `default` returned instead."""
    import functools

    def wrap(fn):
        @functools.wraps(fn)
        def inner(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001
                key = (fn.__qualname__, type(exc))
                if key not in _GUARD_SEEN:
                    _GUARD_SEEN.add(key)
                    logging.getLogger(fn.__module__).exception('%s raised; ignored', fn.__qualname__)
                return default
        return inner
    return wrap

#: group -> controls (mockup renderEdges: Show, Camera, Measure, Display, BG).
GROUPS = (
    ('Show', ('axis', 'cubeAxis')),
    ('Camera', ('fit', 'perspective', 'alignAxis', 'rotate', 'rotationCenter')),
    ('Measure', ('ruler',)),
    ('Display', ('renderingMode',)),
    ('BG', ('bg2', 'bg1')),        # top colour first (VTK background2 is the top), as the mockup
)

#: New-tool slots, built hidden; `registerTool` makes one visible.
TOOL_SLOTS = ('view', 'split', 'select', 'probe', 'display', 'charts', 'clip')
_SLOT_TEXT = {'view': 'View ▾', 'split': 'Split ▾', 'select': 'Select',
              'probe': 'Probe', 'display': 'Display', 'charts': 'Charts',
              'clip': 'Clip plane'}
#: the mockup's glyphs (renderEdges B(...)): text, not icons, so they read
#: exactly as the render; slots without one keep a flat icon
_SLOT_GLYPH = {'select': '➚', 'probe': '⊕', 'display': '👁', 'clip': '✂',
               'charts': '📈'}
#: the same for the RenderingView's own buttons while the shell holds them
_CONTROL_GLYPH = {'axis': '⊹', 'cubeAxis': '⬚', 'fit': '⤢', 'perspective': '◇',
                  'alignAxis': '⊥', 'rotate': '⟳', 'rotationCenter': '◎', 'ruler': '📏'}
#: glyphs the mockup shows as colour emoji
_EMOJI = frozenset({'📈', '📏', '👁'})
_CONTROL_TIP = {'axis': 'Origin axes', 'cubeAxis': 'Cube axes', 'fit': 'Fit',
                'perspective': 'Perspective / orthographic', 'alignAxis': 'Snap to the closest axis',
                'rotate': 'Rotate 90°', 'rotationCenter': 'Rotation centre', 'ruler': 'Ruler'}
#: icon-only slots on the bars (mockup: ➚ ⊕ ☰ 📈 📷 ⛶); the name stays the tooltip
_SLOT_ICON = {'select': 'navigate-outline', 'probe': 'locate-outline',
              'display': 'list-outline', 'charts': 'analytics-outline'}
# FA-A15-8: no Snapshot / Focus slots: no tool ever registered them
#: where a slot sits in edges and float mode (mockup: Split in Show, View in Camera)
_SLOT_GROUP = {'clip': 'Show', 'split': 'Show', 'view': 'Camera'}
#: TB-RIGHT order, a separator after Probe (mockup tbRight)
_RIGHT_SLOTS = (('select', 'probe'), ('display', 'charts'))

PEEK_ZONE_PX = 24
HIDE_DELAY_MS = 600
NUB_THICKNESS = 3
#: TB-TOP / TB-RIGHT: corner radius and the gap that floats them off the edge
BAR_RADIUS = M.RADIUS_BAR
BAR_GAP = 6

_ANCHOR_RECT = {'TB_TOP': 'tbTop', 'TB_RIGHT': 'tbRight', 'TB_BOT': 'tbBot'}
_EDGE_ANCHOR = {'top': 'TB_TOP', 'right': 'TB_RIGHT', 'bot': 'TB_BOT'}


def _tokenHex(key: str, fallback: str) -> str:
    """Token colour, or a palette() keyword when the theme manager is not set up."""
    try:
        from foamflow.view.theming import themeManager
        if themeManager.tokens() is not None:
            return themeManager.colorHex(key)
    except Exception:
        logging.getLogger(__name__).debug('_tokenHex: ignored', exc_info=True)
    return fallback


def mixHex(a: str, b: str, t: float) -> str:
    """`a` blended toward `b` by `t` (CSS color-mix(in srgb, b t, a)); palette()
    keywords (no theme) come back as `a`."""
    ca, cb = QColor(a), QColor(b)
    if not (a.startswith('#') and b.startswith('#') and ca.isValid() and cb.isValid()):
        return a
    m = [round(x + (y - x) * t) for x, y in ((ca.red(), cb.red()), (ca.green(), cb.green()),
                                               (ca.blue(), cb.blue()))]
    return '#{:02x}{:02x}{:02x}'.format(*m)


#: the mockup's buttons are 12.5 px "Segoe UI Variable" text; the browser takes
#: each glyph it lacks (⊹ ⤢ ◇ ⊥ ⟳ ◎ ⌖ ▢) from Cambria Math and the dingbats
#: (✂ ⬚) from Segoe UI Symbol. Qt's own fallback picks other faces, smaller and
#: thinner, so the chain is spelled out (ink boxes measured against the render).
#: QSS takes one family name, and a font set in code loses to the app's sheet,
#: so the chain is a font substitution under one name the chrome's QSS uses.
GLYPH_FAMILIES = ('Segoe UI Variable Text', 'Segoe UI', 'Cambria Math', 'Segoe UI Symbol')
GLYPH_FAMILY = 'FoamFlow Glyph'
#: the mockup's 📏 📈 📷 are colour emoji
EMOJI_FAMILY = 'Segoe UI Emoji'
#: the mockup's PIN svg (viewBox 0 0 16 16), drawn at 13 px in a 24 px cell
_PIN_PATH = ((10.5, 1.5), (14.5, 5.5), (12.6, 6.2), (9.8, 9), (10.3, 12.3), (9.4, 13.2),
             (6.5, 10.3), (2.6, 14.2), (1.8, 13.4), (5.7, 9.5), (2.8, 6.6), (3.7, 5.7),
             (7, 6.2), (9.8, 3.4))


def _registerGlyphFamily() -> None:
    """`GLYPH_FAMILY` resolves to GLYPH_FAMILIES in order, glyph by glyph."""
    if not QFont.substitutes(GLYPH_FAMILY):
        QFont.insertSubstitutions(GLYPH_FAMILY, list(GLYPH_FAMILIES))


_registerGlyphFamily()


def _chromeColors() -> dict:
    bg = _tokenHex('toolbar.bg', 'palette(window)')
    tx = _tokenHex('text.primary', 'palette(window-text)')
    ac = _tokenHex('accent', 'palette(highlight)')
    return dict(bg=bg, tx=tx, ac=ac, hv=_tokenHex('bg.hover', 'palette(midlight)'),
                mu=_tokenHex('text.muted', 'palette(mid)'), bd=_tokenHex('border', 'palette(mid)'),
                inp=_tokenHex('bg.input', 'palette(base)'), ovb=mixHex(bg, tx, 0.09),
                on=mixHex(bg, ac, 0.26), onBd=mixHex(bg, ac, 0.6))


def _chromeStyle() -> str:
    # the mockup's .edge .tb: --ov over the model, a hairline (--ovb) on the
    # inner edge only, 26 px cells (.b), 6 px radius, accent 26 % when on
    c = _chromeColors()
    bg, tx, hv, ac, mu, bd, inp = c['bg'], c['tx'], c['hv'], c['ac'], c['mu'], c['bd'], c['inp']
    ovb, on, onBd = c['ovb'], c['on'], c['onBd']
    fam = GLYPH_FAMILY
    return (
        # owner spec 2026-12-07 points 3 and 4: a floating bar or box fills
        # its rectangle square (radius 0) with no edge line; smooth_corners
        # cuts the one 6 px corner. TB-TOP / TB-RIGHT hug their tools (user,
        # 2026-10-21); TB-BOT stays a flush strip with a hairline on top.
        f'QFrame[shellChrome="true"] {{ background: {bg}; border: 0; color: {tx}; }}'
        f'QFrame#shell\\.bar\\.top\\.content, QFrame#shell\\.bar\\.right\\.content {{'
        f' border-radius: 0; }}'
        f'QFrame#shell\\.bar\\.bot\\.content {{ border: 0; border-top: 1px solid {ovb}; }}'
        f'QFrame[shellChrome="true"] QFrame {{ border: none; background: transparent; }}'
        # .b: 26 px tall, 0 6px padding; a QToolButton already adds ~11 px round its
        # text and the 1 px border is inside the box, so no padding of its own
        f'QFrame[shellChrome="true"] QToolButton {{ background: transparent; border: 1px solid transparent;'
        f' border-radius: {M.RADIUS_CONTROL}px; padding: 0; min-width: 14px; min-height: 24px; max-height: 24px;'
        f' color: {tx}; font-family: "{fam}"; font-size: 12.5px; qproperty-iconSize: 16px 16px; }}'
        f'QFrame[shellChrome="true"] QToolButton:hover {{ background: {hv}; }}'
        f'QFrame[shellChrome="true"] QToolButton:checked {{ background: {on}; border-color: {onBd}; }}'
        f'QFrame[shellChrome="true"] QToolButton::menu-indicator {{ image: none; width: 0; }}'
        # .pin: 24 px, muted, accent when on (the icon carries the colour)
        f'QFrame[shellChrome="true"] QToolButton[shellPin="true"] {{ min-width: 22px; max-width: 22px;'
        f' min-height: 22px; max-height: 22px; padding: 0; color: {mu}; font-size: 14px;'
        f' qproperty-iconSize: 13px 13px; }}'
        f'QFrame[shellChrome="true"] QToolButton[shellPin="true"]:checked {{ background: transparent;'
        f' border-color: transparent; color: {ac}; }}'
        f'QFrame[shellChrome="true"] QToolButton[shellPin="true"]:hover {{ background: {hv}; color: {tx}; }}'
        # the mockup's text glyphs (⊹ ⬚ ✂ ⤢ ◇ ⊥ ⟳ ◎ ➚ ⊕ ☰ ⛶) in its 26 px cells
        f'QFrame[shellChrome="true"] QToolButton[shellGlyph="true"] {{ min-width: 24px; max-width: 24px;'
        f' padding: 0; font-size: 13px; }}'
        f'QFrame[shellChrome="true"] QPushButton[shellGlyph="true"] {{ font-family: "{fam}"; font-size: 13px;'
        f' color: {tx}; }}'
        f'QFrame[shellChrome="true"] QToolButton[shellEmoji="true"],'
        f' QFrame[shellChrome="true"] QPushButton[shellEmoji="true"] {{ font-family: "{EMOJI_FAMILY}";'
        f' font-size: 13px; }}'
        f'QWidget[shellNub="true"] {{ background: {ac}; border-radius: 2px; }}'
        # the RenderingView's own buttons, re-housed here: the mockup's 26 px
        # cells (24 + the 1 px border); `_ButtonPainter` paints hover and on
        f'QFrame[shellChrome="true"] QPushButton {{ background: transparent; border: 1px solid transparent;'
        f' border-radius: {M.RADIUS_CONTROL}px; padding: 0; min-width: 24px; max-width: 24px; min-height: 24px;'
        f' max-height: 24px; qproperty-iconSize: 16px 16px; }}'
        f'QFrame[shellChrome="true"] QPushButton:hover {{ background: {hv}; }}'
        f'QFrame[shellChrome="true"] QPushButton:checked {{ background: {on}; border-color: {onBd}; }}'
        # a button with words on it (the mesh strip's Repair...): as wide as
        # its text, not one 24 px glyph cell (it read "epair"). A5-09: the max is
        # QWIDGETSIZE_MAX less the 2 x 8 px padding and 2 x 1 px border, which Qt
        # adds back; 16777215px itself warned on every re-polish
        f'QFrame[shellChrome="true"] QPushButton[shellText="true"] {{ min-width: 5em; max-width: 16777197px;'
        f' padding: 0 8px; border-color: {bd}; font-size: 12px; color: {tx}; }}'
        # the mockup's <select id="rmode">: 24 px, 12 px text, 6 px radius; the
        # chevron is painted (`_ButtonPainter`), as the browser draws it
        f'QFrame[shellChrome="true"] QComboBox {{ background: {inp}; color: {tx}; border: 1px solid {bd};'
        f' border-radius: {M.RADIUS_CONTROL}px; padding: 0 0 0 3px; min-height: 22px; max-height: 22px; font-size: 12px; }}'
        f'QFrame[shellChrome="true"] QComboBox::drop-down {{ border: none; width: 20px; }}'
        f'QFrame[shellChrome="true"] QComboBox::down-arrow {{ image: none; width: 0; height: 0; }}'
        f'QLabel#shell\\.group\\.BG\\.label {{ color: {mu}; font-size: 11.5px; border: none; padding: 0 4px; }}'
        f'QFrame[shellChrome="true"] QToolButton[shellIb="true"] {{ min-width: 24px; max-width: 24px;'
        f' padding: 0; color: {mu}; font-size: 13px; }}'
        f'QFrame[shellChrome="true"] QToolButton[shellIb="true"]:hover {{ color: {tx}; }}'
        # .tgt: muted, 10.5 px, upper case (the font carries case and tracking)
        f'QLabel#shell\\.group\\.title {{ color: {mu}; font-size: 7.875pt; font-weight: 400;'
        f' border: none; padding: 6px 0 2px 0; }}'
        # R11.26 B1: the options bar's buttons, an icon over its word
        f'QFrame[shellChrome="true"] QToolButton[optionsButton="true"] {{ min-width: 52px; max-width: 52px;'
        f' min-height: 44px; max-height: 44px; font-size: 10.5px; padding: 0; qproperty-iconSize: 20px 20px; }}'
        f'QFrame[shellChrome="true"] QToolButton[optionsButton="true"][optionsCompact="true"] {{'
        f' min-height: 24px; max-height: 24px; qproperty-iconSize: 16px 16px; }}'
        f'QWidget#results\\.optionsBar {{ background: transparent; }}'
    )


# ---------------------------------------------------------------------------
# Overlay host
# ---------------------------------------------------------------------------

PIN_TIPS = {False: 'Pin: keep this bar visible', True: 'Unpin: let this bar hide when the pointer leaves'}


class OverlayHostImpl(QObject):
    """Satisfies `interfaces.OverlayHost`.

    Widgets are added as children of `parent` (the ShellFrame), stacked above
    the dock area; never children of the VTK canvas (I-04). Routes:
    'B' opaque siblings (default, D-8); 'A' siblings with translucent
    backgrounds; 'C' frameless tool windows positioned over the frame.
    """

    def __init__(self, parent: QWidget, route: str = 'B'):
        super().__init__(parent)
        self._parent = parent
        self._items: list[tuple[QWidget, str]] = []
        self._route = 'B'
        self._regions: Optional[I.Regions] = None
        self._followed = None
        self.setRoute(route)

    # -- OverlayHost ------------------------------------------------------
    def add(self, widget: Any, anchor: str) -> None:
        for i, (w, _a) in enumerate(self._items):
            if w is widget:
                self._items[i] = (widget, anchor)
                break
        else:
            self._items.append((widget, anchor))
        self._adopt(widget)
        if self._regions is not None:
            self._place(widget, anchor, self._regions)

    def remove(self, widget: Any) -> None:
        self._items = [(w, a) for (w, a) in self._items if w is not widget]
        widget.hide()

    def setRoute(self, route: str) -> None:
        if route not in I.OVERLAY_ROUTES:
            raise ValueError(f'unknown overlay route {route!r}')
        self._route = route
        for w, _a in self._items:
            self._adopt(w)
        if self._regions is not None:
            self.applyRegions(self._regions)

    def route(self) -> str:
        return self._route

    def applyRegions(self, regions: I.Regions) -> None:
        self._regions = regions
        if self._route == 'C':
            self._followWindow()   # the frame may have joined the main window since
        for w, anchor in self._items:
            self._place(w, anchor, regions)
        self._restack()

    def _restack(self) -> None:
        """Raise the shown overlays in order -- unless they already are the
        top of the stack in that order (each raise of a native overlay costs
        ~10 ms, and a pass that moves nothing used to raise them all)."""
        shown = [w for w, _a in self._items if w.isVisible() and not w.isWindow()]
        parent = self._parent
        if parent is not None and shown:
            stack = [c for c in parent.children() if isinstance(c, QWidget) and c.isVisible()]
            if stack[-len(shown):] == shown:
                return
        for w in shown:
            w.raise_()

    # -- internals --------------------------------------------------------
    def anchors(self) -> list[tuple[Any, str]]:
        return list(self._items)

    def _adopt(self, widget: QWidget) -> None:
        if self._route == 'C':
            widget.setParent(self._parent, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                             | Qt.WindowType.WindowDoesNotAcceptFocus)
            widget.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)  # keep the caret
            _squareSystemCorners(widget)
            self._followWindow()
        else:
            if widget.parentWidget() is not self._parent or widget.isWindow():
                widget.setParent(self._parent)
            widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, self._route == 'A')
        widget.raise_()

    def _followWindow(self) -> None:
        """Route C (GW.6 point 7, live check 2026-12-07): a tool window is
        placed in screen coordinates, so it is placed again whenever the main
        window moves (title-row drag, Aero Snap, maximise); it was left behind."""
        try:
            win = self._parent.window()
        except RuntimeError:
            return
        if win is None or win is self._followed:
            return
        old = self._followed
        if old is not None:
            try:
                old.removeEventFilter(self)
            except RuntimeError:
                pass
        win.installEventFilter(self)
        self._followed = win

    def eventFilter(self, obj, event) -> bool:
        try:
            if (obj is self._followed and self._route == 'C'
                    and event.type() in (QEvent.Type.Move, QEvent.Type.WindowStateChange)):
                self.followMove()
        except Exception:  # noqa: BLE001  a Qt virtual must not raise
            logging.getLogger(__name__).debug('route C overlays not moved', exc_info=True)
        return False

    def followMove(self) -> None:
        """Place every route C overlay again: a region overlay from the last
        regions, one its owner places (READOUT, DISP, LEG) by its ``refit``."""
        for w, anchor in list(self._items):
            if _ANCHOR_RECT.get(anchor) is not None:
                if self._regions is not None and w.isVisible():
                    self._place(w, anchor, self._regions)
            else:
                refit = getattr(w, 'refit', None)
                if callable(refit) and w.isVisible():
                    refit()

    def _place(self, widget: QWidget, anchor: str, regions: I.Regions) -> None:
        attr = _ANCHOR_RECT.get(anchor)
        if attr is None:
            return  # READOUT / DISP / LEG have no rectangle in Regions: their owner places them
        r = getattr(regions, attr)
        wants = getattr(widget, 'chromeWantsShown', None)
        wanted = True if wants is None else bool(wants())
        if r.isEmpty() or not wanted:
            widget.hide()
            return
        if self._route == 'C':
            top = self._parent.mapToGlobal(QPoint(r.x, r.y))
            widget.setGeometry(top.x(), top.y(), r.w, r.h)
            widget.show()
            widget.raise_()        # a top-level tool window: not in the stack
        else:
            if widget.geometry() != QRect(r.x, r.y, r.w, r.h):
                widget.setGeometry(r.x, r.y, r.w, r.h)
            if not widget.isVisible():
                widget.show()


# ---------------------------------------------------------------------------
# Edge bar
# ---------------------------------------------------------------------------

class EdgeBar(QWidget):
    """One edge bar: transparent hit area + opaque content + accent nub.

    Unpinned and not peeked: the content has opacity 0 and the whole bar is
    `WA_TransparentForMouseEvents`, so clicks reach the model beneath.
    """

    def __init__(self, edge: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.edge = edge
        self.setObjectName(f'shell.bar.{edge}')
        self._pinned = False
        self._peeked = False
        self._wanted = True
        self._held = False
        self._span = None
        self._content = QFrame(self)
        self._content.setObjectName(f'shell.bar.{edge}.content')
        self._content.setProperty('shellChrome', True)
        horizontal = edge != 'right'
        self._layout = QBoxLayout(QBoxLayout.Direction.LeftToRight if horizontal
                                  else QBoxLayout.Direction.TopToBottom, self._content)
        self._layout.setContentsMargins(6, 0, 6, 0) if horizontal else self._layout.setContentsMargins(0, 6, 0, 6)
        self._layout.setSpacing(2)
        self._nub = QWidget(self)
        self._nub.setObjectName(f'shell.bar.{edge}.nub')
        self._nub.setProperty('shellNub', True)
        self.setStyleSheet(_chromeStyle())
        self._syncState()

    # -- state --------------------------------------------------------------
    def contentLayout(self) -> QBoxLayout:
        return self._layout

    def isPinned(self) -> bool:
        return self._pinned

    def setPinned(self, pinned: bool) -> None:
        self._pinned = bool(pinned)
        self._syncState()

    def isPeeked(self) -> bool:
        return self._peeked

    def setPeeked(self, peeked: bool) -> None:
        self._peeked = bool(peeked)
        self._syncState()

    def isRevealed(self) -> bool:
        """True when the bar content is visible and clickable."""
        return self._pinned or self._peeked

    def setHeld(self, held: bool) -> None:
        """Held: something the bar opened is still open, so it does not hide (R11.26 B3)."""
        self._held = bool(held)
        if held and not self._peeked:
            self.setPeeked(True)

    def isHeld(self) -> bool:
        return self._held

    def setSpan(self, x: int, right: int) -> None:
        """TB-TOP: centre the tools between ``x`` and ``right`` (the free view), where they fit."""
        self._span = (x, right)

    def contentOpacity(self) -> float:
        eff = self._content.graphicsEffect()
        return 1.0 if eff is None else float(eff.opacity())

    def setWanted(self, wanted: bool) -> None:
        self._wanted = bool(wanted)

    def chromeWantsShown(self) -> bool:
        return self._wanted

    def nub(self) -> QWidget:
        return self._nub

    def setGeometry(self, *args) -> None:
        # the overlay host hands TB-TOP the viewport's width and TB-RIGHT its
        # height; the bars hug their tools instead (user, 2026-10-21: a long
        # empty bar over the model), from the top-left corner of the rectangle.
        # TB-BOT keeps the full width: the mesh / time strip fills it.
        # Both float BAR_GAP px off the viewport's edges, rounded.
        r = args[0] if len(args) == 1 else QRect(*args)
        if self.edge in ('top', 'right'):
            lay = self._layout
            lay.invalidate()
            hint = lay.sizeHint()
            g = BAR_GAP
            if self.edge == 'top':
                w = max(0, min(r.width() - 2 * g, hint.width() + 2))
                # centred on the room between the panels, so it follows them
                x0, x1 = self._span if self._span is not None else (r.x(), r.x() + r.width())
                x = min(max(x0 + (x1 - x0 - w) // 2, r.x() + g), r.x() + r.width() - g - w)
                r = QRect(x, r.y() + g, w, r.height())
            else:
                r = QRect(r.x() - g, r.y() + g, r.width(),
                          max(0, min(r.height() - 2 * g, hint.height() + 2)))
        if r != self.geometry():
            super().setGeometry(r)

    def _syncState(self) -> None:
        revealed = self.isRevealed()
        if revealed:
            if self._content.graphicsEffect() is not None:
                self._content.setGraphicsEffect(None)
        else:
            eff = QGraphicsOpacityEffect(self._content)
            eff.setOpacity(0.0)
            self._content.setGraphicsEffect(eff)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, not revealed)
        self._nub.setVisible(not self._pinned and not self._peeked)
        self._nub.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._layoutParts()

    def _layoutParts(self) -> None:
        self._content.setGeometry(self.rect())
        w, h = self.width(), self.height()
        t = NUB_THICKNESS
        if self.edge == 'top':
            self._nub.setGeometry((w - 46) // 2, 2, 46, t)
        elif self.edge == 'bot':
            self._nub.setGeometry((w - 46) // 2, h - t - 2, 46, t)
        else:
            self._nub.setGeometry(w - t - 2, (h - 46) // 2, t, 46)
        self._nub.raise_()
        # The VTK canvas is a native window, so Qt makes this sibling native too,
        # and a native window cannot be see-through: a hidden bar painted as a
        # solid black strip over the model. Clip it to its nub until revealed.
        from foamflow.view.theming import smooth_corners
        handle = smooth_corners.handle_of(self)
        if self.isRevealed():
            if self.edge in ('top', 'right'):
                # owner spec 2026-12-07 point 3: the one smooth 6 px corner
                # over the native canvas (a 6 px bar, not a pill)
                from foamflow.view.shell.backdrop import smoothRoundedEdges
                smoothRoundedEdges(self, lambda w: BAR_RADIUS if w.isRevealed() else 0,
                                   fill='toolbar.bg')
            else:
                if handle is not None:
                    handle.remove()
                self.clearMask()
        else:
            if handle is not None:
                handle.remove()      # its patches and its mask go with it
            self.setMask(QRegion(self._nub.geometry()))

    @qtGuard()
    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._layoutParts()


# ---------------------------------------------------------------------------
# Chrome
# ---------------------------------------------------------------------------

def roundedRegion(rect: QRect, radius: int) -> QRegion:
    """A rounded-rect mask. Over the native VTK canvas a widget is native too
    and cannot paint transparent corners, so rounding is a mask, not QSS."""
    path = QPainterPath()
    path.addRoundedRect(QRectF(rect), radius, radius)
    return QRegion(path.toFillPolygon().toPolygon())


class _Sep(QWidget):
    """The mockup's `.edge .sep`: a 1 px rule, 18 long, 4 px clear each side."""

    def __init__(self, vertical: bool = True, parent: Optional[QWidget] = None,
                 object_name: str = 'shell.sep'):
        super().__init__(parent)
        self.setObjectName(object_name)
        self._vertical = vertical
        self.setFixedSize(9, 18) if vertical else self.setFixedSize(22, 9)

    def setVertical(self, vertical: bool) -> None:
        self._vertical = bool(vertical)
        self.setFixedSize(9, 18) if vertical else self.setFixedSize(22, 9)
        self.update()

    @qtGuard()
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.fillRect(QRect(4, 0, 1, 18) if self._vertical else QRect(0, 4, 22, 1),
                   QColor(_tokenHex('border', '#888888')))
        p.end()


def _pinIcon() -> QIcon:
    """The mockup's PIN glyph: muted when off, accent when on (.pin / .pin.on).
    Drawn from the token colours, so it is rebuilt on a theme change; drawn
    at the screen's scale (a 1x/2x pixmap pair blurred at 125 / 150 %)."""
    from PySide6.QtGui import QPolygonF
    from PySide6.QtCore import QPointF
    from widgets.themed_icon import PaintedIconEngine
    c = _chromeColors()
    colours = {QIcon.State.Off: c['mu'], QIcon.State.On: c['ac']}

    def draw(p, rect, _mode, state):
        colour = colours[state]
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(colour if colour.startswith('#') else '#8e96a1'))
        side = min(rect.width(), rect.height())
        k = side / 16.0
        x0 = rect.x() + (rect.width() - side) / 2
        y0 = rect.y() + (rect.height() - side) / 2
        p.drawPolygon(QPolygonF([QPointF(x0 + x * k, y0 + y * k) for x, y in _PIN_PATH]))

    return QIcon(PaintedIconEngine(draw))


def paintedGlyphIcon(ch: str, off: str, on: str, px: int = 16) -> QIcon:
    """`ch` in the chrome's glyph face, `off` unchecked and `on` checked or
    hovered. The glyph's tight ink box is fitted inside the icon rectangle
    (never more than `px` tall), so tall glyphs are not clipped."""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QFontMetricsF
    from widgets.themed_icon import PaintedIconEngine

    def draw(p, rect, mode, state):
        colour = off if (mode == QIcon.Mode.Normal and state == QIcon.State.Off) else on
        side = min(rect.width(), rect.height())
        f = QFont(GLYPH_FAMILY)
        f.setPixelSize(max(1, round(px * side / (px + 2))))
        ink = QFontMetricsF(f).tightBoundingRect(ch)
        room = side - 2 * side / (px + 2)
        if ink.height() > room or ink.width() > room:
            k = room / max(ink.height(), ink.width())
            f.setPixelSize(max(1, int(f.pixelSize() * k)))
            ink = QFontMetricsF(f).tightBoundingRect(ch)
        p.setFont(f)
        p.setPen(QColor(colour))
        # centre the INK (tight box) on the rectangle, not the line box
        p.drawText(QPointF(rect.center().x() - ink.center().x(),
                           rect.center().y() - ink.center().y()), ch)

    return QIcon(PaintedIconEngine(draw))


class _ButtonPainter(QObject):
    """Paints the re-housed RenderingView controls as the mockup draws them.

    FlatPushButton paints its own checked box (palette highlight at alpha 100,
    radius 4, no outline) over any style sheet, and the BG swatches carry their
    own sheet (a 16 px box), so neither can be reached from the chrome's QSS:
    - a checkable button: `.b.on`, accent 26 % with a 60 % inset outline, 6 px
      radius; hover is `.b:hover`;
    - a BG swatch: the browser's <input type=color>, a 24 px box (--in, --bd,
      6 px radius) holding a 16 x 12 colour well with a grey rim;
    - the rendering-mode combo: the browser's select chevron.
    Installed in `adopt`, removed in `release`."""

    _RGB = None

    @qtGuard(False)
    def eventFilter(self, obj, event) -> bool:
        et = event.type()
        if et == QEvent.Type.Paint:
            kind = obj.property('shellPaint')
            if kind == 'button':
                return self._paintButton(obj)
            if kind == 'swatch':
                return self._paintSwatch(obj)
            if kind == 'combo':
                from PySide6.QtWidgets import QComboBox
                QComboBox.paintEvent(obj, event)
                self._paintChevron(obj)
                return True
        elif et in (QEvent.Type.StyleChange, QEvent.Type.Polish) and obj.property('shellPaint') == 'swatch':
            # the swatch's own sheet re-sets its 16 px limits on every colour change
            QTimer.singleShot(0, lambda w=obj: _fixSwatch(w))
        return False

    @staticmethod
    def _paintButton(w) -> bool:
        from PySide6.QtWidgets import QStyle, QStyleOptionButton, QStylePainter
        c = _chromeColors()
        opt = QStyleOptionButton()
        w.initStyleOption(opt)
        p = QPainter(w)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(w.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if w.isChecked():
            p.setPen(QColor(c['onBd']))
            p.setBrush(QColor(c['on']))
            p.drawRoundedRect(r, 6, 6)
        elif opt.state & (QStyle.StateFlag.State_MouseOver | QStyle.StateFlag.State_Sunken):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(c['hv']))
            p.drawRoundedRect(r, 6, 6)
        p.end()
        sp = QStylePainter(w)
        sp.drawControl(QStyle.ControlElement.CE_PushButtonLabel, opt)
        sp.end()
        return True

    @classmethod
    def _swatchColour(cls, w) -> QColor:
        import re
        m = re.search(r'background:\s*rgb\((\d+),\s*(\d+),\s*(\d+)\)', w.styleSheet() or '')
        if m:
            return QColor(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return w.palette().button().color()

    @classmethod
    def _paintSwatch(cls, w) -> bool:
        c = _chromeColors()
        p = QPainter(w)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        outer = QRectF(w.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QColor(c['ac'] if w.underMouse() else c['bd']))
        p.setBrush(QColor(c['inp']))
        p.drawRoundedRect(outer, 6, 6)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        well = QRect((w.width() - 16) // 2, (w.height() - 12) // 2, 16, 12)
        p.setPen(QColor(119, 119, 119))
        p.setBrush(cls._swatchColour(w))
        p.drawRect(well.adjusted(0, 0, -1, -1))
        p.end()
        return True

    @staticmethod
    def _paintChevron(w) -> None:
        c = _chromeColors()
        p = QPainter(w)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        from PySide6.QtGui import QPen
        pen = QPen(QColor(c['tx']), 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        cx, cy = w.width() - 11.5, w.height() / 2.0
        path = QPainterPath()
        path.moveTo(cx - 4, cy - 2)
        path.lineTo(cx, cy + 2)
        path.lineTo(cx + 4, cy - 2)
        p.drawPath(path)
        p.end()


def _squareSystemCorners(window: QWidget) -> None:
    """Owner spec 2026-12-07 point 4: no system rounding and no system
    shadow on an overlay that is its own window (Windows 11 gives a frameless
    tool window both); smooth_corners draws the one corner."""
    try:
        from foamflow.view.shell.output_host import _roundWindowCorners
        _roundWindowCorners(window, False)
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).debug('system corners not squared', exc_info=True)


def _fixSwatch(w) -> None:
    try:
        if w.property('shellPaint') == 'swatch':
            w.setFixedSize(24, 24)
            w.update()
    except RuntimeError:
        pass


def _icon(name: str) -> QIcon:
    try:
        from foamflow.view.theming.icons import themedIcon
        return themedIcon(name)
    except Exception:  # noqa: BLE001
        return QIcon()


class _Group(QFrame):
    def __init__(self, name: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName(f'shell.group.{name}')
        self.groupName = name
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.title = QLabel(name, self)
        self.title.setObjectName(f'shell.group.title.{name}')
        # .tgt: 10.5 px, upper case, .05em tracking (QSS has no text-transform)
        f = self.title.font()
        f.setPointSizeF(10.5 * 72 / 96)
        f.setWeight(f.Weight.Normal)
        f.setCapitalization(f.Capitalization.AllUppercase)
        f.setLetterSpacing(f.SpacingType.AbsoluteSpacing, 0.525)
        self.title.setFont(f)
        self.title.setVisible(False)       # titles only show in the floating toolbox
        self.row = QHBoxLayout()
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(2)
        lay.addWidget(self.title)
        lay.addLayout(self.row)


class ViewportChrome(QObject):
    """TB-TOP / TB-RIGHT / TB-BOT and the re-housed RenderingView controls."""

    pinToggled = Signal(str, bool)
    shownChanged = Signal(str, bool)
    railMergedChanged = Signal(bool)

    def __init__(self, host: OverlayHostImpl, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._host = host
        frame = host._parent
        self._frame = frame
        self._vp = I.Rect()
        self._regions: Optional[I.Regions] = None
        self._renderingView: Optional[QWidget] = None
        self._origins: dict[str, tuple] = {}
        self._hiddenStrip: Optional[tuple] = None
        self._moved: list[QWidget] = []
        self._botWidget: Optional[QWidget] = None
        self._rightWidget: Optional[QWidget] = None
        self._rightAllowed = False
        self._painter = _ButtonPainter(self)

        self._bars = {e: EdgeBar(e, frame) for e in I.EDGES}
        self._timers: dict[str, QTimer] = {}
        for e, bar in self._bars.items():
            t = QTimer(self)
            t.setSingleShot(True)
            t.setInterval(HIDE_DELAY_MS)
            t.timeout.connect(lambda e=e: self._hideNow(e))
            self._timers[e] = t
        self._groups = {name: _Group(name) for name, _c in GROUPS}
        self._slotHost = _Group('More')
        self._slotLayout = self._slotHost.row
        self._slots: dict[str, QToolButton] = {}
        for slot in TOOL_SLOTS:
            b = QToolButton(self._slotHost)
            b.setObjectName(f'shell.tool.{slot}')
            b.setText(_SLOT_TEXT[slot])
            b.setToolTip(_SLOT_TEXT[slot])
            if slot in _SLOT_GLYPH:
                b.setText(_SLOT_GLYPH[slot])
                b.setProperty('shellGlyph', True)
                b.setProperty('shellEmoji', _SLOT_GLYPH[slot] in _EMOJI)
                b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
            elif slot in _SLOT_ICON:
                b.setIcon(_icon(_SLOT_ICON[slot]))
                b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            b.setVisible(False)
            self._slotLayout.addWidget(b)
            self._slots[slot] = b

        # top bar extra: the pin
        self._seps = {k: _Sep(object_name=f'shell.sep.{k}') for k in ('show', 'camera', 'measure', 'right', 'slots')}
        self._merged = True        # the side rail's tools sit on the top bar
        self._botAllowed = True
        self._pinBtns: dict[str, QToolButton] = {}
        for e in I.EDGES:
            p = QToolButton()
            p.setObjectName(f'shell.pin.{e}')
            p.setText('\U0001f4cc')
            p.setProperty('shellPin', True)
            p.setIcon(_pinIcon())
            p.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            p.setCheckable(True)
            p.setToolTip(PIN_TIPS[False])
            p.toggled.connect(lambda on, e=e: _viaCommand(self, 'viewport.chrome.pin.set', {'edge': e, 'pinned': bool(on)}, lambda: self.setPinned(e, on)))  # noqa: E501
            self._pinBtns[e] = p

        for e, anchor in _EDGE_ANCHOR.items():
            host.add(self._bars[e], anchor)
        self._shown = {e: True for e in I.EDGES}
        self._buildLayouts()
        self._applyLayouts()
        self._dead = False
        # The app-wide pointer filter (edge peek) is held only while a free layout
        # has adopted the canvas: Classic gets no filter, as today (R3).
        self._filtering = False
        # The frame (and every bar) can die before this object: stop listening
        # then, or the app-wide filter and the theme hook touch deleted widgets.
        frame.destroyed.connect(self._onFrameDestroyed)
        try:
            from foamflow.view.theming import themeManager
            # Bound, not a lambda: a lambda pins this chrome to the singleton forever.
            themeManager.themeChanged.connect(self._onThemeChanged)
        except Exception:
            logging.getLogger(__name__).debug('__init__: ignored', exc_info=True)

    def setActive(self, on: bool) -> None:
        """The controller's free-layout switch: listen for edge peeks only then."""
        self._setFiltering(on)

    def _setFiltering(self, on: bool) -> None:
        app = QApplication.instance()
        if app is None or on == self._filtering or (on and self._dead):
            return
        if on:
            app.installEventFilter(self)
        else:
            app.removeEventFilter(self)
        self._filtering = on

    # -- accessors ----------------------------------------------------------
    def bar(self, edge: str) -> EdgeBar:
        return self._bars[edge]

    def toolButton(self, slot: str) -> QToolButton:
        return self._slots[slot]

    def isShown(self, edge: str) -> bool:
        return self._shown[edge]

    def isPinned(self, edge: str) -> bool:
        return self._bars[edge].isPinned()

    def isAdopted(self) -> bool:
        return self._renderingView is not None

    def group(self, name: str) -> QWidget:
        return self._groups[name]

    def widgets(self) -> list[QWidget]:
        """Every widget the chrome owns at the frame level (for ShellFrame tests)."""
        return list(self._bars.values())

    # -- the 12 controls ------------------------------------------------------
    def adopt(self, renderingView: QWidget) -> None:
        """Re-house the RenderingView controls (same instances) into the groups."""
        if self._renderingView is renderingView:
            return
        if self._renderingView is not None:
            self.release()
        self._renderingView = renderingView
        self._origins = {}
        for name in CONTROL_NAMES:
            w = renderingView.findChild(QWidget, name)
            if w is None or name == CANVAS_NAME:
                continue
            parent = w.parentWidget()
            lay = parent.layout() if parent is not None else None
            index = lay.indexOf(w) if lay is not None else -1
            self._origins[name] = (w, parent, lay, index, w.isVisibleTo(parent) if parent else True)
        strip = renderingView.findChild(QWidget, 'widget')
        if strip is not None:
            self._hiddenStrip = (strip, strip.isVisibleTo(strip.parentWidget()) if strip.parentWidget() else True)
        for gname, names in GROUPS:
            g = self._groups[gname]
            if gname == 'BG':
                lbl = QLabel('BG', g)
                lbl.setObjectName('shell.group.BG.label')
                g.row.addWidget(lbl)
                lbl.show()      # in both modes (a child made after its parent is shown starts hidden)
            for n in names:
                if n in self._origins:
                    g.row.addWidget(self._origins[n][0])
                    if n == 'renderingMode':
                        self._origins[n][0].show()   # hidden in Classic (VisualReportView)
                        self._shrinkCombo(self._origins[n][0])
        if self._hiddenStrip is not None:
            self._hiddenStrip[0].hide()
        for name, origin in self._origins.items():
            w = origin[0]
            kind = ('swatch' if name in ('bg1', 'bg2') else 'combo' if name == 'renderingMode'
                    else 'button' if isinstance(w, QPushButton) else None)
            if kind is None:
                continue
            w.setProperty('shellPaint', kind)
            w.installEventFilter(self._painter)
            if kind == 'swatch':
                _fixSwatch(w)
        self._glyphs = {}
        self._applyGlyphs()
        self._buildLayouts()
        self._applyLayouts()
        self._reassertButtonSizes()

    def _shrinkCombo(self, combo) -> None:
        """UI-F-019: the display-style combo may shrink in a narrow window
        (it read 'Surface With Edg'); the whole name stays in the tip and the
        opened list keeps its full width."""
        from PySide6.QtWidgets import QComboBox
        if not isinstance(combo, QComboBox):
            return
        self._comboOrigin = (combo.sizeAdjustPolicy(), combo.minimumContentsLength(),
                             combo.toolTip())
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(8)
        widest = max((combo.fontMetrics().horizontalAdvance(combo.itemText(i))
                      for i in range(combo.count())), default=0)
        combo.view().setMinimumWidth(widest + 40)
        combo.setToolTip(combo.currentText())
        combo.currentTextChanged.connect(combo.setToolTip)

    def _unshrinkCombo(self) -> None:
        origin = getattr(self, '_comboOrigin', None)
        combo = self._origins.get('renderingMode', (None,))[0]
        if origin is None or combo is None:
            return
        try:
            combo.currentTextChanged.disconnect(combo.setToolTip)
            combo.setSizeAdjustPolicy(origin[0])
            combo.setMinimumContentsLength(origin[1])
            combo.setToolTip(origin[2])
        except (RuntimeError, TypeError):
            pass
        self._comboOrigin = None

    def _applyGlyphs(self) -> None:
        """The mockup's glyph on each re-housed button; the Classic icon,
        text and tip are kept to give back in `release`. The RenderingView
        re-sets its icons on a theme change, so this runs after `_restyle`."""
        glyphs = getattr(self, '_glyphs', None)
        if glyphs is None:
            return
        for name, glyph in _CONTROL_GLYPH.items():
            origin = self._origins.get(name)
            if origin is None:
                continue
            w = origin[0]
            if name not in glyphs:
                glyphs[name] = (w.text(), w.icon(), w.toolTip())
            w.setIcon(QIcon())
            w.setText(glyph)
            w.setToolTip(_CONTROL_TIP.get(name, w.toolTip()))
            w.setProperty('shellGlyph', True)
            w.setProperty('shellEmoji', glyph in _EMOJI)
            w.style().unpolish(w)
            w.style().polish(w)

    def _releaseGlyphs(self) -> None:
        for name, (text, icon, tip) in (getattr(self, '_glyphs', None) or {}).items():
            origin = self._origins.get(name)
            if origin is None:
                continue
            w = origin[0]
            w.setText(text)
            w.setIcon(icon)
            w.setToolTip(tip)
            w.setProperty('shellGlyph', False)
            w.setProperty('shellEmoji', False)
        self._glyphs = None
        for name, origin in self._origins.items():
            w = origin[0]
            kind = w.property('shellPaint')
            if not kind:
                continue
            w.removeEventFilter(self._painter)
            w.setProperty('shellPaint', None)
            if kind == 'swatch':
                # its own sheet sets its size again on the re-polish
                w.setMinimumSize(0, 0)
                w.setMaximumSize(24, 24)
                w.setStyleSheet(w.styleSheet())

    def release(self) -> None:
        """Put every control back: same parent, same layout index (Classic)."""
        if self._renderingView is None:
            return
        self._releaseGlyphs()
        self._unshrinkCombo()
        # reinsert in ascending original index per layout so indices stay valid
        for name, (w, parent, lay, index, vis) in sorted(
                self._origins.items(), key=lambda kv: kv[1][3]):
            if parent is None:
                continue
            if lay is not None and index >= 0:
                lay.insertWidget(index, w)
            else:
                w.setParent(parent)
            w.setVisible(vis)
        for g in self._groups.values():
            lbl = g.findChild(QLabel, 'shell.group.BG.label')
            if lbl is not None:
                lbl.setParent(None)
                lbl.deleteLater()
        if self._hiddenStrip is not None:
            strip, vis = self._hiddenStrip
            strip.setVisible(vis)
        self._hiddenStrip = None
        self._origins = {}
        self._renderingView = None
        self._buildLayouts()
        self._applyLayouts()

    # -- tools ------------------------------------------------------------------
    def registerTool(self, slot: str, action: QAction) -> QToolButton:
        """Make a new-tool slot visible and bound to `action` (M2/M3 use this)."""
        if slot not in self._slots:
            raise KeyError(f'unknown tool slot {slot!r}; known: {TOOL_SLOTS}')
        b = self._slots[slot]
        # the button shows the action's iconText and icon, and re-reads them on
        # every action change: carry the mockup glyph / flat icon there (menus
        # keep the full text()), or the button falls back to an elided name
        if slot in _SLOT_GLYPH:
            action.setIconText(_SLOT_GLYPH[slot])
        elif slot in _SLOT_ICON and action.icon().isNull():
            action.setIcon(_icon(_SLOT_ICON[slot]))
        if not action.toolTip() or action.toolTip() == action.text().replace('&', ''):
            action.setToolTip(_SLOT_TEXT.get(slot, action.text()))
        b.setDefaultAction(action)
        b.setVisible(True)
        return b

    def setSlotWidget(self, slot: str, widget: QWidget) -> QWidget:
        """Seat `widget` (a menu button such as the split menu) in a tool slot in
        place of the plain slot button."""
        if slot not in self._slots:
            raise KeyError(f'unknown tool slot {slot!r}; known: {TOOL_SLOTS}')
        old = self._slots[slot]
        index = self._slotLayout.indexOf(old)
        self._slotLayout.removeWidget(old)
        old.hide()
        old.setParent(None)
        widget.setParent(self._slotHost)
        self._slotLayout.insertWidget(max(index, 0), widget)
        widget.setVisible(True)
        self._slots[slot] = widget
        self._buildLayouts()
        return widget

    def _seatSlots(self) -> None:
        """Split at the end of Show, View at the end of Camera (mockup), the
        rest on TB-RIGHT in the mockup's order."""
        for slot, gname in _SLOT_GROUP.items():
            w = self._slots[slot]
            for lay in (self._slotLayout, self._groups[gname].row):
                lay.removeWidget(w)
            w.setParent(self._groups[gname])
            self._groups[gname].row.addWidget(w)
        for lay_item in range(self._slotLayout.count() - 1, -1, -1):
            self._slotLayout.takeAt(lay_item)
        sep = self._seps['right']
        sep.setParent(self._slotHost)
        for i, names in enumerate(_RIGHT_SLOTS):
            if i:
                self._slotLayout.addWidget(sep, 0, Qt.AlignmentFlag.AlignHCenter)
            for slot in names:
                self._slotLayout.addWidget(self._slots[slot], 0, Qt.AlignmentFlag.AlignHCenter)
        sep.setVisible(True)

    def setBottomWidget(self, widget: Optional[QWidget]) -> None:
        """TB-BOT content left of the pin: the Results time strip or the Setup
        mesh strip (one at a time; None empties it)."""
        lay = self._bars['bot'].contentLayout()
        if self._botWidget is not None and self._botWidget is not widget:
            lay.removeWidget(self._botWidget)
            self._botWidget.hide()
        self._botWidget = widget
        self._buildLayouts()
        self._refresh()

    def bottomWidget(self) -> Optional[QWidget]:
        return self._botWidget

    def setBottomAllowed(self, allowed: bool) -> None:
        """False: the page has nothing for TB-BOT, so the bar is not there at all."""
        if bool(allowed) != self._botAllowed:
            self._botAllowed = bool(allowed)
            self._refresh()

    # R11.26 B1: the right edge carries the options bar of the selected graphic
    def setRightWidget(self, widget: Optional[QWidget]) -> None:
        """TB-RIGHT content above the pin."""
        old = self._rightWidget
        if old is not None and old is not widget:
            self._bars['right'].contentLayout().removeWidget(old)
            old.hide()
        self._rightWidget = widget
        self._buildLayouts()
        self._refresh()

    def rightWidget(self) -> Optional[QWidget]:
        return self._rightWidget

    def setRightAllowed(self, allowed: bool) -> None:
        """False: nothing to show there (another page, no graphic): no bar and no blue mark."""
        if bool(allowed) != self._rightAllowed:
            self._rightAllowed = bool(allowed)
            if self._rightWidget is not None:
                self._rightWidget.setVisible(self._rightAllowed)
            self._refresh()

    def setHeld(self, edge: str, held: bool) -> None:
        """Keep ``edge``'s bar out while what it opened is open; let go, it hides like any unpinned bar."""
        bar = self._bars[edge]
        if bool(held) == bar.isHeld():
            return
        bar.setHeld(held)
        if held:
            self._timers[edge].stop()
        elif bar.isPeeked() and not bar.isPinned():
            self._timers[edge].start()

    def railMerged(self) -> bool:
        return self._merged

    def styleStrip(self, strip: QWidget) -> None:
        """Chrome look for a strip that lives outside the bars (the status bar)."""
        self._strips = [*self.__dict__.get('_strips', ()), strip]
        self._styleStrips()

    def _styleStrips(self) -> None:
        for strip in self.__dict__.get('_strips', ()):
            strip.setProperty('shellChrome', True)
            name = strip.objectName().replace('.', '\\.')
            strip.setStyleSheet(_chromeStyle() + f'QFrame#{name} {{ background: transparent; border: none; }}'
                                f'QFrame#{name} QPushButton, QFrame#{name} QComboBox {{ min-height: 0; padding-top: 0;'
                                ' padding-bottom: 0; }')

    # -- bars ----------------------------------------------------------------------
    def setShown(self, edge: str, shown: bool) -> None:
        self._shown[edge] = bool(shown)
        self._bars[edge].setWanted(shown and self._edgeAllowed(edge))
        if not shown:
            self._bars[edge].setPeeked(False)
            self._timers[edge].stop()
        self._refresh()
        self.shownChanged.emit(edge, bool(shown))

    def setPinned(self, edge: str, pinned: bool) -> None:
        bar = self._bars[edge]
        changed = bar.isPinned() != bool(pinned)
        bar.setPinned(pinned)
        btn = self._pinBtns[edge]
        if btn.isChecked() != bool(pinned):
            btn.blockSignals(True)
            btn.setChecked(bool(pinned))
            btn.blockSignals(False)
        btn.setToolTip(PIN_TIPS[bool(pinned)])   # RG-211: the tip says what a click does now
        if pinned:
            self._timers[edge].stop()
        if changed:
            self.pinToggled.emit(edge, bool(pinned))

    def applyRegions(self, regions: I.Regions) -> None:
        self._regions = regions
        self._vp = regions.vp
        if regions.clear.w > 0:
            self._bars['top'].setSpan(regions.clear.x, regions.clear.right)
        self._syncMerged(regions)
        self._host.applyRegions(regions)

    def _syncMerged(self, regions: I.Regions) -> None:
        """One bar while its tools fit between the panels; the side rail takes the
        rail's tools back when they do not, so no tool is ever cut off."""
        room = regions.tbTop.w - 2 * BAR_GAP
        if room <= 0:
            return
        lay = self._bars['top']._layout
        lay.invalidate()
        need = lay.sizeHint().width() + 2
        if not self._merged:
            # as a row: the rail's own hint is one tool wide
            need += self._seps['slots'].width() + self._seps['right'].height() + sum(
                self._slots[s].sizeHint().width() + 2 for names in _RIGHT_SLOTS for s in names
                if not self._slots[s].isHidden())
        merged = need <= room
        if merged != self._merged:
            self._merged = merged
            self._applyLayouts()
            self.railMergedChanged.emit(merged)

    # -- peek -------------------------------------------------------------------------
    def pointerMoved(self, pos: QPoint) -> None:
        """Pointer position in ShellFrame coordinates; drives peek and hide."""
        for e, bar in self._bars.items():
            if not self._shown[e] or not self._edgeAllowed(e) or bar.isPinned():
                continue
            inZone = self._zone(e).contains(pos)
            overBar = bar.isPeeked() and bar.geometry().contains(pos)
            if inZone or overBar:
                self._timers[e].stop()
                if not bar.isPeeked():
                    bar.setPeeked(True)
            elif bar.isPeeked() and not bar.isHeld() and not self._timers[e].isActive():
                self._timers[e].start()

    def pointerLeft(self) -> None:
        for e, bar in self._bars.items():
            if bar.isPeeked() and not bar.isPinned() and not bar.isHeld() and not self._timers[e].isActive():
                self._timers[e].start()

    def _onFrameDestroyed(self, *_):
        self._setFiltering(False)
        self._dead = True
        try:
            from foamflow.view.theming import themeManager
            themeManager.themeChanged.disconnect(self._onThemeChanged)
        except (RuntimeError, TypeError):
            pass  # never connected, or already gone
        for t in self._timers.values():
            t.stop()

    @qtGuard(False)
    def eventFilter(self, obj, event) -> bool:
        if self._dead or not _bothAlive(obj, self._frame):  # a window closing (CFloatingDockContainer) is gone
            return False
        et = event.type()
        if et == QEvent.Type.MouseMove and isinstance(obj, QWidget) and self._frame.isVisible():
            if obj is self._frame or self._frame.isAncestorOf(obj):
                gp = event.globalPosition().toPoint()
                self.pointerMoved(self._frame.mapFromGlobal(gp))
        elif et == QEvent.Type.Leave and obj is self._frame:
            self.pointerLeft()
        return False

    # -- internals ------------------------------------------------------------------------
    def _zone(self, edge: str) -> QRect:
        vp = self._vp
        r = QRect(vp.x, vp.y, vp.w, vp.h) if not vp.isEmpty() else self._frame.rect()
        z = PEEK_ZONE_PX
        if edge == 'top':
            return QRect(r.x(), r.y(), r.width(), z)
        if edge == 'bot':
            bar = self._bars['bot'].geometry()       # the output chip covers the viewport's own last pixels
            bottom = bar.y() + bar.height() if bar.height() > 0 and self._regions is not None else r.y() + r.height()
            return QRect(r.x(), bottom - z, r.width(), r.y() + r.height() - bottom + z)
        return QRect(r.x() + r.width() - z, r.y(), z, r.height())

    def _hideNow(self, edge: str) -> None:
        bar = self._bars[edge]
        popup = QApplication.activePopupWidget()
        owner = popup.parentWidget() if popup is not None else None
        if owner is not None and (bar.isAncestorOf(owner) or any(
                w is not None and w.isAncestorOf(owner) for w in ((self._botWidget if edge == 'bot' else None),))):
            self._timers[edge].start()          # RG-203: not while a list of the bar is open
            return
        if not bar.isPinned() and not bar.isHeld():
            bar.setPeeked(False)

    def _edgeAllowed(self, edge: str) -> bool:
        if edge == 'bot':
            return self._botAllowed
        if edge == 'right' and self._merged:
            return self._rightWidget is not None and self._rightAllowed
        return True

    def _refresh(self) -> None:
        for e, bar in self._bars.items():
            bar.setWanted(self._shown[e] and self._edgeAllowed(e))
        if self._regions is not None:
            self._host.applyRegions(self._regions)
        else:
            for e, bar in self._bars.items():
                if not bar.chromeWantsShown():
                    bar.hide()

    def _buildLayouts(self) -> None:
        """(Re)seat the groups on the bars."""
        for e in I.EDGES:
            lay = self._bars[e].contentLayout()
            while lay.count():
                lay.takeAt(0)
        self._seatSlots()
        top = self._bars['top'].contentLayout()
        right = self._bars['right'].contentLayout()
        self._groups['BG'].layout().setContentsMargins(0, 0, 0, 0)
        # mockup tbTop: show | cam | ruler | rmode BG  (no rule before BG)
        rules = {'Camera': 'show', 'Measure': 'camera', 'Display': 'measure'}
        for gname, _c in GROUPS:
            if gname in rules:
                sep = self._seps[rules[gname]]
                sep.setParent(self._bars['top']._content)
                top.addWidget(sep)
                sep.show()
            top.addWidget(self._groups[gname])
        sep = self._seps['slots']
        sep.setParent(self._bars['top']._content)
        sep.setVisible(self._merged)
        if self._merged:
            top.addWidget(sep)
            top.addWidget(self._slotHost)
        else:
            right.addWidget(self._slotHost)
        if self._rightWidget is not None:
            self._rightWidget.setParent(self._bars['right']._content)
            right.addWidget(self._rightWidget)
            self._rightWidget.setVisible(self._rightAllowed)
        if not self._merged or self._rightWidget is not None:
            right.addStretch(1)
            right.addWidget(self._pinBtns['right'], 0, Qt.AlignmentFlag.AlignHCenter)
        top.addStretch(1)
        top.addWidget(self._pinBtns['top'])
        bot = self._bars['bot'].contentLayout()
        if self._botWidget is not None:
            self._botWidget.setParent(self._bars['bot']._content)
            bot.addWidget(self._botWidget, 1)
            self._botWidget.show()
        else:
            bot.addStretch(1)
        bot.addWidget(self._pinBtns['bot'])
        row = self._merged
        self._seps['right'].setVertical(row)
        self._slotLayout.setDirection(QBoxLayout.Direction.LeftToRight
                                      if row else QBoxLayout.Direction.TopToBottom)

    def _applyLayouts(self) -> None:
        self._buildLayouts()
        for g in [*self._groups.values(), self._slotHost]:
            g.show()
        self._refresh()

    def _onThemeChanged(self, *_) -> None:
        if not self._dead:
            self._restyle()

    def _restyle(self) -> None:
        self._applyGlyphs()
        pin = _pinIcon()
        for p in self._pinBtns.values():
            p.setIcon(pin)
        css = _chromeStyle()
        for w in self._bars.values():
            w.setStyleSheet(css)
        self._styleStrips()
        # owner spec 2026-12-07 point 6: a live theme switch re-applies the
        # sheets; the buttons keep the size they were built with, hidden
        # ones included (now, and once the re-polish has settled)
        self._reassertButtonSizes()
        QTimer.singleShot(0, self._reassertButtonSizes)

    def _chromeButtons(self) -> list:
        from PySide6.QtWidgets import QAbstractButton
        out = []
        for host in self._bars.values():
            try:
                out.extend(host.findChildren(QAbstractButton))
            except RuntimeError:     # a bar already deleted
                continue
        return out

    def _reassertButtonSizes(self) -> None:
        """Owner spec 2026-12-07 point 6 (FoamMesh ViewportRail's
        _reassertButtonSizes): every tool-bar button keeps the
        fixed size it first settled at, visible or hidden. A dimension is
        held only where the button was fixed in it (min == max); a button
        whose text sets its width keeps a free width."""
        if getattr(self, '_dead', False):
            return
        for b in self._chromeButtons():
            try:
                if b.property('shellPaint') == 'swatch':
                    _fixSwatch(b)          # a swatch's size is _fixSwatch's (24 x 24)
                    continue
                want = b.property('shellFixedSize')
                if want is None:
                    lo, hi = b.minimumSize(), b.maximumSize()
                    want = (lo.width() if lo.width() == hi.width() else -1,
                            lo.height() if lo.height() == hi.height() else -1)
                    b.setProperty('shellFixedSize', list(want))
                w, h = int(want[0]), int(want[1])
                if w >= 0 and (b.minimumWidth() != w or b.maximumWidth() != w):
                    b.setFixedWidth(w)
                if h >= 0 and (b.minimumHeight() != h or b.maximumHeight() != h):
                    b.setFixedHeight(h)
            except RuntimeError:     # deleted meanwhile
                continue


def _viaCommand(chrome, op: str, params: dict, local):
    """App API (S6-6): a chrome button's action as the viewport operation ``op``
    when this chrome is the live window's; ``local()`` otherwise (a chrome
    built on its own, as the shell tests do)."""
    from foamflow.view.shell.viewport_tools import viaCommand
    return viaCommand(op, params, local, owner=chrome)


def _bothAlive(obj, frame) -> bool:
    """False when ``obj`` or ``frame`` is a Qt object whose C++ side is already deleted. The application-wide
    filter sees the events of windows being torn down at close (an ADS CFloatingDockContainer); touching them
    raised "Internal C++ object ... already deleted" (hosted-window handover, log of 2026-12-18)."""
    try:
        import shiboken6
        return bool(shiboken6.isValid(obj)) and (frame is None or bool(shiboken6.isValid(frame)))
    except TypeError:          # not a shiboken object (tests)
        return True


# RG-46 (R11.26): the canvas is a native window, and so is a bar above it. When a bar is moved,
# hidden or clipped to its nub, Windows uncovers a piece of the canvas, but nothing asked the canvas
# to draw again: the last picture of the bar stayed there ("atest ime." beside the Output card).
class _CanvasUncovered(QObject):
    """Asks for ONE new picture of the canvas after bars moved, closed or were clipped."""

    def __init__(self, chrome):
        super().__init__(chrome)
        self._chrome = chrome
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self.draw)
        for bar in chrome._bars.values():
            bar.installEventFilter(self)

    @qtGuard(False)
    def eventFilter(self, obj, event) -> bool:
        if event.type() in (QEvent.Type.Hide, QEvent.Type.Move, QEvent.Type.Resize):
            self.ask()
        return False

    def ask(self) -> None:
        if not getattr(self._chrome, '_dead', False) and self._chrome._renderingView is not None:
            self._timer.start()

    def draw(self) -> None:
        view = self._chrome._renderingView
        if getattr(self._chrome, '_dead', False) or view is None or not _bothAlive(view, self._chrome._frame):
            return
        refresh = getattr(view, 'refresh', None)
        if callable(refresh) and view.isVisible():
            refresh()
        for child in view.findChildren(QWidget):    # a readout or button the bar stood on
            if child.isVisible() and child.height() < 60:
                child.update()


_chromeInitLocal, _hideNowLocal = ViewportChrome.__init__, ViewportChrome._hideNow


def _chromeInit(self, *args, **kwargs):
    _chromeInitLocal(self, *args, **kwargs)
    self._uncovered = _CanvasUncovered(self)


def _hideNowUncovers(self, edge):
    _hideNowLocal(self, edge)                # a mask change sends no event of its own
    self._uncovered.ask()


_chromeInit.__wrapped__, _hideNowUncovers.__wrapped__ = _chromeInitLocal, _hideNowLocal
ViewportChrome.__init__, ViewportChrome._hideNow = _chromeInit, _hideNowUncovers
