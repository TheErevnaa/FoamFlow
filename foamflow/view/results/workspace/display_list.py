#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Display list DISP (WP-22): a collapsible viewport overlay listing the shown
graphics and surfaces, with eyes and a pin.

Plan: planning/GUI_VIEWPORT_LAYOUT_IMPLEMENTATION_PLAN.md (WP-22, N-16, 5.2).
Mockup: planning/mockups/gui-viewport-20261016/foamflow-layout.html (renderDisp).

One model, three views: this widget CONSUMES a `VisibilityModel`
(`foamflow.view.shell.interfaces`) and keeps NO visibility state. Every eye is
painted from `model.isVisible(ref)`, re-read on each `model.changed`; a click
only calls `model.setVisible` / `model.isolate`. What it does hold is
presentation only: the row list handed in by the owner, the open/collapsed
state and the pin.

The OverlayHost has no rectangle for the 'DISP' anchor (viewport_chrome
`_place` skips it), so the owner calls `applyRegions(regions)` itself.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional, Sequence

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QScrollArea, QToolButton,
                               QVBoxLayout, QWidget)

from foamflow.view.shell import interfaces as I
from foamflow.view.theming.live import bindStyleSheet

MARGIN = 10
MAX_HEIGHT_FRACTION = 0.6
EYE_ON = '●'    # filled circle
EYE_OFF = '○'   # empty circle
EYE_PART = '◐'  # half circle (mixed group)
PIN_TEXT = '◆'


@dataclass
class DispItem:
    """One row. `ref` is the Results tree's object reference (what the model keys on)."""
    ref: Any
    name: str
    colour: Optional[str] = None


@dataclass
class DispGroup:
    """A heading with rows. `category` is 'Graphics' or 'Surfaces'; `boundary`
    marks a boundary-patch group (the only kind listed on Setup pages)."""
    title: str
    category: str = 'Graphics'
    items: list = field(default_factory=list)
    boundary: bool = False


def _tokenHex(key: str, fallback: str) -> str:
    try:
        from foamflow.view.theming import themeManager
        if themeManager.tokens() is not None:
            return themeManager.colorHex(key)
    except Exception:
        logging.getLogger(__name__).debug('_tokenHex: ignored', exc_info=True)
    return fallback


def _style() -> str:
    # the mockup's .disp: --ov card, --ovb hairline, 10 px radius; the head is
    # .dc (6 px 12 px, 600); groups .dg (10.5 px caps, muted); rows .dr
    bg = _tokenHex('toolbar.bg', 'palette(window)')
    tx = _tokenHex('text.primary', 'palette(window-text)')
    mu = _tokenHex('text.muted', 'palette(mid)')
    ac = _tokenHex('accent', 'palette(highlight)')
    try:
        from foamflow.view.shell.viewport_chrome import mixHex
    except Exception:  # noqa: BLE001
        def mixHex(a, _b, _t):
            return a
    ovb = mixHex(bg, tx, 0.09)
    hv = mixHex(bg, tx, 0.08)
    return (
        # owner spec 2026-12-07 (GW.6 chrome points 3-4): square fill, no edge
        # line; smooth_corners cuts the one 6 px corner (resizeEvent)
        f'QFrame[dispChrome="true"] {{ background: {bg}; border: 0; border-radius: 0; color: {tx}; }}'
        f'QFrame[dispChrome="true"] QLabel {{ border: none; background: transparent; }}'
        f'QWidget#results\\.disp\\.headrow[dispOpen="true"] {{ border-bottom: 1px solid {ovb}; }}'
        f'QLabel[dispGroup="true"] {{ color: {mu}; font-size: 10.5px; letter-spacing: 0.5px; }}'
        f'QFrame[dispRow="true"] {{ border: none; border-radius: 5px; background: transparent; }}'
        f'QFrame[dispRow="true"][dispOff="true"] QLabel {{ color: {mu}; }}'
        f'QFrame[dispRow="true"]:hover {{ background: {hv}; }}'
        f'QToolButton[dispEye="true"], QToolButton[dispPin="true"], QToolButton[dispHead="true"] '
        f'{{ border: none; background: transparent; color: {tx}; }}'
        f'QToolButton[dispEye="true"] {{ min-width: 20px; max-width: 20px; padding: 0; }}'
        f'QToolButton[dispPin="true"]:checked {{ color: {ac}; }}'
        f'QToolButton[dispHead="true"] {{ font-weight: 600; text-align: left; padding: 6px 12px; }}'
        f'QScrollArea {{ border: none; background: transparent; }}'
        f'QScrollArea > QWidget > QWidget {{ background: transparent; }}'
    )


class _EyeButton(QToolButton):
    """An eye that reports whether Alt was held (Alt+click isolates)."""
    eyeClicked = Signal(bool)   # alt

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setProperty('dispEye', True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAutoRaise(True)

    def mouseReleaseEvent(self, event) -> None:
        inside = self.rect().contains(event.position().toPoint())
        alt = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
        super().mouseReleaseEvent(event)
        if inside and event.button() == Qt.MouseButton.LeftButton:
            self.eyeClicked.emit(alt)


class DisplayList(QFrame):
    """The DISP overlay. Construct with a VisibilityModel and a source of rows."""

    pinChanged = Signal(bool)
    openChanged = Signal(bool)

    def __init__(self, model: I.VisibilityModel,
                 source: Optional[Callable[[], Iterable[DispGroup]]] = None,
                 parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName('results.disp')
        self.setProperty('dispChrome', True)
        self._model = model
        self._source = source
        self._groups: list[DispGroup] = []
        self._setupPage = False
        self._open = False
        self._pinned = False
        self._maxH = 0
        self._regions = None
        self._anchor = None   # (right edge, top) in the parent: the pill grows leftwards
        self._corner = None
        self._overBar = False
        self._leftOfBar = None
        self._groupEyes: list[tuple[DispGroup, _EyeButton]] = []
        self._rowEyes: list[tuple[DispItem, _EyeButton, QFrame]] = []
        # GH WB2: the row widgets are built when the list is first shown open; a
        # closed pill over a mesh with hundreds of patches only counts them.
        self._rowsBuilt = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        head = QWidget(self)
        head.setObjectName('results.disp.headrow')
        head.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._headRow = head
        hl = QHBoxLayout(head)
        hl.setContentsMargins(0, 0, 6, 0)
        hl.setSpacing(0)
        self._head = QToolButton(head)
        self._head.setObjectName('results.disp.head')
        self._head.setProperty('dispHead', True)
        self._head.setAutoRaise(True)
        self._head.setFocusPolicy(Qt.FocusPolicy.NoFocus)   # showing the pill must not take the caret
        self._head.setCursor(Qt.CursorShape.PointingHandCursor)
        self._head.clicked.connect(self.toggleOpen)
        self._pin = QToolButton(head)
        self._pin.setObjectName('results.disp.pin')
        self._pin.setProperty('dispPin', True)
        self._pin.setCheckable(True)
        self._pin.setAutoRaise(True)
        self._pin.setText(PIN_TEXT)
        self._pin.setToolTip(self.tr('Pin the list open'))
        self._pin.clicked.connect(self.setPinned)
        hl.addWidget(self._head)
        hl.addStretch(1)
        hl.addWidget(self._pin)
        outer.addWidget(head)

        self._scroll = QScrollArea(self)
        self._scroll.setObjectName('results.disp.scroll')
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._body = QWidget()
        self._bodyLayout = QVBoxLayout(self._body)
        self._bodyLayout.setContentsMargins(6, 0, 6, 8)
        self._bodyLayout.setSpacing(0)
        self._scroll.setWidget(self._body)
        outer.addWidget(self._scroll)

        bindStyleSheet(self, _style)   # rebuilt on every theme change
        model.changed.connect(self._onModelChanged)
        self.refresh()

    # -- host wiring ---------------------------------------------------------
    def attach(self, overlayHost: I.OverlayHost) -> None:
        """Place through the OverlayHost under the 'DISP' anchor (opaque sibling, route B)."""
        overlayHost.add(self, 'DISP')

    def detach(self, overlayHost: I.OverlayHost) -> None:
        overlayHost.remove(self)

    def applyRegions(self, regions: I.Regions) -> None:
        """Top-right of the model's clear area, 10 px in (mockup `#disp`: right
        = clear's right + 10, top = clear's top + 10). The host skips the DISP
        anchor, so call this with every `Regions` the frame computes."""
        self._regions = regions
        vp = regions.vp
        if vp.isEmpty() or (self._setupPage and not self.rowCount()):
            self.hide()   # nothing to list yet on Setup: no mesh, no patches
            return
        area = vp if regions.clear.isEmpty() else regions.clear
        self._maxH = max(60, int(area.h * MAX_HEIGHT_FRACTION))
        # R11.26 B7: the closed button keeps the corner, above the options bar; the open list lies left of
        # the bar and its group, never on them
        bar = regions.tbRight
        self._corner = (bar.right - MARGIN, area.y + MARGIN) if self._overBar and not bar.isEmpty() else None
        self._anchor = (area.right - MARGIN, area.y + MARGIN)
        self._fit()
        if self.isWindow():   # route C: never take the caret from the main window
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.show()
        self.raise_()

    def setOverBar(self, on: bool, leftOfBar=None) -> None:
        """The options bar is under this button; ``leftOfBar()`` gives the left end of the bar and its group."""
        self._overBar, self._leftOfBar = bool(on), leftOfBar
        if self._regions is not None:
            self.applyRegions(self._regions)

    # -- state (presentation only) -------------------------------------------
    def isOpen(self) -> bool:
        return self._open or self._pinned

    def setOpen(self, on: bool) -> None:
        before = self.isOpen()
        self._open = bool(on)
        self._syncOpen()
        if before != self.isOpen():
            self.openChanged.emit(self.isOpen())

    def toggleOpen(self) -> None:
        if not self._pinned:
            self.setOpen(not self._open)

    def isPinned(self) -> bool:
        return self._pinned

    def setPinned(self, pinned: bool) -> None:
        pinned = bool(pinned)
        if pinned == self._pinned:
            self._pin.setChecked(pinned)
            return
        self._pinned = pinned
        self._pin.setChecked(pinned)
        self._open = pinned
        self._syncOpen()
        self.pinChanged.emit(pinned)

    def setSetupPage(self, on: bool) -> None:
        """On Setup pages only boundary groups are listed (mockup `isRes()`)."""
        if bool(on) != self._setupPage:
            self._setupPage = bool(on)
            self.refresh()

    def setSource(self, source: Optional[Callable[[], Iterable[DispGroup]]]) -> None:
        self._source = source
        self.refresh()

    def setGroups(self, groups: Iterable[DispGroup]) -> None:
        """Push rows directly (alternative to a pull source)."""
        self._source = None
        self._groups = list(groups)
        self._rebuild()

    # -- rebuild / refresh -----------------------------------------------------
    def refresh(self) -> None:
        """Re-read the row list from the source (call when the tree gains/loses rows)."""
        if self._source is not None:
            self._groups = list(self._source())
        self._rebuild()

    def rowCount(self) -> int:
        return sum(len(g.items) for g in self._visibleGroups())

    def _items(self) -> list[DispItem]:
        return [item for g in self._visibleGroups() for item in g.items]

    def shownCount(self) -> int:
        return sum(1 for item in self._items() if self._model.isVisible(item.ref))

    def headText(self) -> str:
        return self._head.text()

    def eyeFor(self, ref: Any) -> Optional[QToolButton]:
        self._ensureRows()
        for item, btn, _row in self._rowEyes:
            if item.ref is ref or item.ref == ref:
                return btn
        return None

    def toggleRow(self, ref: Any, isolate: bool = False) -> None:
        """What an eye click does: isolate (Alt) or flip through the model."""
        if isolate:
            self._model.isolate(ref)
        else:
            self._model.setVisible(ref, not self._model.isVisible(ref))

    def toggleGroup(self, group: DispGroup) -> None:
        refs = [i.ref for i in group.items]
        on = not (refs and all(self._model.isVisible(r) for r in refs))
        for r in refs:
            self._model.setVisible(r, on)

    def _visibleGroups(self) -> list[DispGroup]:
        if self._setupPage:
            return [g for g in self._groups if g.boundary]
        return list(self._groups)

    def _rebuild(self) -> None:
        self._clearRows()
        if self.isOpen():
            self._buildRows()
        self._syncOpen()

    def _ensureRows(self) -> None:
        if not self._rowsBuilt:
            self._clearRows()
            self._buildRows()
            self._paint()

    def _clearRows(self) -> None:
        while self._bodyLayout.count():
            it = self._bodyLayout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._groupEyes = []
        self._rowEyes = []
        self._rowsBuilt = False

    def _buildRows(self) -> None:
        n = 0
        for gi, group in enumerate(self._visibleGroups()):
            hdr = QWidget(self._body)
            hl = QHBoxLayout(hdr)
            hl.setContentsMargins(6, 6, 6, 2)
            lab = QLabel(group.title.upper(), hdr)
            lab.setProperty('dispGroup', True)
            lab.setObjectName(f'results.disp.group.{gi}')
            hl.addWidget(lab)
            hl.addStretch(1)
            geye = _EyeButton(hdr)
            geye.setObjectName(f'results.disp.groupeye.{gi}')
            geye.eyeClicked.connect(lambda _alt, g=group: self.toggleGroup(g))
            hl.addWidget(geye)
            self._bodyLayout.addWidget(hdr)
            self._groupEyes.append((group, geye))
            for item in group.items:
                row = QFrame(self._body)
                row.setObjectName(f'results.disp.row.{n}')
                row.setProperty('dispRow', True)
                rl = QHBoxLayout(row)
                rl.setContentsMargins(6, 3, 6, 3)
                rl.setSpacing(6)
                if item.colour:
                    sw = QLabel(row)
                    sw.setFixedSize(9, 9)
                    sw.setStyleSheet(f'background: {item.colour}; border-radius: 2px;')
                    rl.addWidget(sw)
                nm = QLabel(item.name, row)
                rl.addWidget(nm)
                rl.addStretch(1)
                eye = _EyeButton(row)
                eye.setObjectName(f'results.disp.eye.{n}')
                eye.eyeClicked.connect(lambda alt, r=item.ref: self.toggleRow(r, alt))
                rl.addWidget(eye)
                self._bodyLayout.addWidget(row)
                self._rowEyes.append((item, eye, row))
                n += 1
        self._bodyLayout.addStretch(1)
        self._rowsBuilt = True

    def _onModelChanged(self, *_ref) -> None:
        self._paint()

    def _paint(self) -> None:
        """Repaint every eye from the model; nothing is remembered between calls."""
        m = self._model
        shown = 0
        for item, btn, row in self._rowEyes:
            on = bool(m.isVisible(item.ref))
            shown += on
            btn.setText(EYE_ON if on else EYE_OFF)
            btn.setProperty('dispOn', on)
            # GH WB2: re-polish only a row whose state changed (a polish of every
            # row on every paint cost 250 ms with 300 patches).
            if row.property('dispOff') != (not on):
                row.setProperty('dispOff', not on)
                row.style().unpolish(row)
                row.style().polish(row)
        if not self._rowsBuilt:
            shown = self.shownCount()
        for group, btn in self._groupEyes:
            states = [bool(m.isVisible(i.ref)) for i in group.items]
            if states and all(states):
                btn.setText(EYE_ON)
            elif any(states):
                btn.setText(EYE_PART)
            else:
                btn.setText(EYE_OFF)
        total = self.rowCount()
        self._head.setText(self.tr('Display') if self.isOpen()
                           else f'👁 {self.tr("Display")} · {shown} of {total}')
        if self._headRow.property('dispOpen') != self.isOpen():
            self._headRow.setProperty('dispOpen', self.isOpen())
            self._headRow.style().unpolish(self._headRow)
            self._headRow.style().polish(self._headRow)
        self._fit()

    def _syncOpen(self) -> None:
        op = self.isOpen()
        if op and not self._rowsBuilt:
            self._clearRows()
            self._buildRows()
        self._scroll.setVisible(op)
        self._pin.setVisible(op)
        self._paint()

    def refit(self) -> None:
        """Place again at the anchor (the overlay host calls it when the main
        window moves and this list is its own tool window, GW.6 point 7)."""
        self._fit()

    def _fit(self) -> None:
        if self._scroll.isVisibleTo(self):
            want = self._body.sizeHint().height() + 4
            hh = self._head.sizeHint().height()
            cap = (self._maxH - hh) if self._maxH else want
            self._scroll.setFixedHeight(max(20, min(want, cap)))
        # closed: the pill is as wide as its text (mockup .dc); open: the list
        self.setFixedWidth(self._head.sizeHint().width() + 8
                           if not self.isOpen() else max(200, self._body.sizeHint().width() + 30))
        self.adjustSize()
        if self._anchor is not None:
            edge, y = self._anchor
            if self._corner is not None and not self.isOpen():
                edge, y = self._corner
            elif self._corner is not None and callable(self._leftOfBar):
                edge = min(edge, self._leftOfBar())
            x = edge - self.width()
            parent = self.parentWidget()
            if self.isWindow() and parent is not None:   # route C: a Tool window
                g = parent.mapToGlobal(QPoint(x, y))
                x, y = g.x(), g.y()
            self.move(x, y)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # over the native canvas a sibling is native and cannot paint
        # transparent corners: smooth rounded edges, as the toolbar has
        try:
            from foamflow.view.shell.backdrop import smoothRoundedEdges
            smoothRoundedEdges(self, lambda w: 1, fill='toolbar.bg')
        except Exception:  # noqa: BLE001
            logging.getLogger(__name__).debug('resizeEvent: ignored', exc_info=True)

    def closeEvent(self, event) -> None:
        self._disconnect()
        super().closeEvent(event)

    def _disconnect(self) -> None:
        try:
            self._model.changed.disconnect(self._onModelChanged)
        except Exception:
            logging.getLogger(__name__).debug('_disconnect: ignored', exc_info=True)
