#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""ShellFrame: the always-present central widget of the viewport-first shell
(WP-11, plan §0.3 / S-03 candidate 2).

It owns no feature. It
- computes `Regions` (`geometry.compute`) from the layout state and its own size,
  on `resizeEvent` and on every `apply(state)`;
- hands them to the hosts it was given (`outlineHost`, `sheetHost`, `chrome`,
  `outputHost`, `overlayHost`) through `applyRegions(regions)`; hosts are
  duck-typed and every call is guarded, so a missing or failing host never
  blocks the others;
- in Classic hosts today's splitter (navigator container | formView | dockView)
  unchanged, the SAME widget instances (I-02);
- outside Classic places the widgets of a host that was not injected itself
  (navigator container at NAV, formView at SHEET, dockView over VP plus a docked
  output area), so the frame is usable before the hosts exist.

`apply(state)` is idempotent: applying the same state twice produces the same
regions, the same splitter sizes and one `regionsChanged`.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Optional

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtWidgets import QSplitter, QWidget

from foamflow.view.shell import geometry, interfaces as I
from foamflow.view.shell.interfaces import Rect, Regions

_log = logging.getLogger(__name__)

_HOST_ORDER = ('outlineHost', 'sheetHost', 'chrome', 'outputHost', 'overlayHost')

#: False (2026-10-19, the user: "Classic included", "rework the layout"): the
#: Classic preset is the mockup's Classic -- outline, docked sheet and viewport
#: chrome like Setup, with the output as tabs beside Mesh -- laid out by the
#: hosts, not today's splitter. True (or FOAMFLOW_LEGACY_CLASSIC=1, which the
#: legacy-window tests set) restores today's window.
LEGACY_CLASSIC = os.environ.get('FOAMFLOW_LEGACY_CLASSIC') == '1'


class _FallbackOverlayHost:
    """Used until the real OverlayHost (WP-14) is injected."""

    def __init__(self):
        self._items: dict = {}
        self._route = 'B'
        self.lastRegions: Optional[Regions] = None

    def add(self, widget: Any, anchor: str) -> None:
        self._items[widget] = anchor

    def remove(self, widget: Any) -> None:
        self._items.pop(widget, None)

    def setRoute(self, route: str) -> None:
        if route in I.OVERLAY_ROUTES:
            self._route = route

    def route(self) -> str:
        return self._route

    def applyRegions(self, regions: Regions) -> None:
        self.lastRegions = regions


def _defaultState():
    try:                                    # WP-10, imported lazily
        from foamflow.view.shell.layout_state import LayoutState
        return LayoutState()
    except Exception:                       # pragma: no cover - until WP-10 lands
        return geometry.stateFromPreset('classic', sw=420)


def _copyOf(state):
    copier = getattr(state, 'copy', None)
    return copier() if callable(copier) else state


def _qrect(r: Rect) -> QRect:
    return QRect(r.x, r.y, r.w, r.h)


class ShellFrame(QWidget):
    """See the module docstring. Satisfies `interfaces.ShellFrameLike`."""

    regionsChanged = Signal(object)

    def __init__(self, parent, navigatorContainer, formView, dockView, statusBar=None, *,
                 outlineHost=None, sheetHost=None, chrome=None, outputHost=None,
                 overlayHost=None, splitter=None):
        super().__init__(parent)
        self.setObjectName('shell.frame')
        self._nav = navigatorContainer
        self._form = formView
        self._dock = dockView
        self._statusBar = statusBar
        self._hosts = {'outlineHost': outlineHost, 'sheetHost': sheetHost, 'chrome': chrome,
                       'outputHost': outputHost,
                       'overlayHost': overlayHost if overlayHost is not None else _FallbackOverlayHost()}
        self._state = _defaultState()
        self._regions = Regions()
        self._classicMode: Optional[bool] = None
        self._classicKey = None
        self._applying = False
        self._noBars: tuple = ()
        self._rightBar: tuple = ()

        if splitter is None:
            splitter = QSplitter(Qt.Horizontal, self)
            splitter.setObjectName('shell.classicSplitter')
        self._splitter = splitter
        self._splitter.setParent(self)
        for index, widget in enumerate(self._columns()):
            if self._splitter.indexOf(widget) < 0:
                self._splitter.insertWidget(index, widget)
        # setParent above can already relayout (free) and the loop just put the
        # columns back in the splitter: the next relayout must place them again
        self._classicMode = None
        self._splitter.setChildrenCollapsible(True)
        for index, stretch in enumerate((0, 0, 1)):
            self._splitter.setStretchFactor(index, stretch)

    # ---- ShellFrameLike -------------------------------------------------

    def apply(self, state) -> None:
        """One layout transition (I-11). Idempotent."""
        self._state = _copyOf(state)
        self._relayout(force=True)

    def state(self):
        return self._state

    def setNoBars(self, edges) -> None:
        """Edge bars with nothing to show: the viewport's clear area takes their room."""
        edges = tuple(edges)
        if edges != self._noBars:
            self._noBars = edges
            self._relayout(force=True)

    def setRightBar(self, bar) -> None:
        """(width, top offset, covered width) of the right bar while it carries a graphic's options; () otherwise."""
        bar = tuple(bar)
        if bar != self._rightBar:
            self._rightBar = bar
            self._relayout(force=True)

    def regions(self) -> Regions:
        return self._regions

    def regionsWithoutOptions(self) -> Regions:
        """The regions as if the options of a graphic covered nothing."""
        if not self._rightBar:
            return self._regions
        return geometry.compute(self._state, self.width(), self.height(), self._noBars, (*self._rightBar[:2], 0))

    def overlayHost(self):
        return self._hosts['overlayHost']

    # ---- extras ---------------------------------------------------------

    def classicSplitter(self) -> QSplitter:
        """Today's splitter; its children are the injected instances."""
        return self._splitter

    def statusBar(self):
        return self._statusBar

    def host(self, name: str):
        return self._hosts.get(name)

    def setHosts(self, relayout: bool = True, **hosts) -> None:
        """Late injection (WP-19). Unknown names raise `KeyError`. A None
        overlayHost restores the fallback one."""
        for name, value in hosts.items():
            if name not in self._hosts:
                raise KeyError(name)
            if name == 'overlayHost' and value is None:
                value = _FallbackOverlayHost()
            self._hosts[name] = value
        if relayout:
            self._relayout(force=True)

    def syncFromSplitter(self) -> None:
        """Classic: adopt the splitter's current column widths (a user drag or
        a restored session) into the state without moving the splitter."""
        if not self.isClassic():
            return
        sizes = self._splitter.sizes()
        if len(sizes) < 2:
            return
        state = _copyOf(self._state)
        for key, value in (('navW', sizes[0]), ('sw', sizes[1])):
            if hasattr(state, key) and value > 0:
                setattr(state, key, int(value))
        self._state = state
        regions = geometry.compute(state, self.width(), self.height(), self._noBars, self._rightBar)
        self._classicKey = (regions.nav.w, regions.sheet.w)
        changed = regions != self._regions
        self._regions = regions
        if changed:
            self.regionsChanged.emit(regions)

    def isClassic(self) -> bool:
        """Today's splitter window (only while LEGACY_CLASSIC)."""
        return LEGACY_CLASSIC and getattr(self._state, 'preset', 'classic') == 'classic'

    # ---- internals ------------------------------------------------------

    def _columns(self):
        return (self._nav, self._form, self._dock)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._relayout(force=False)

    def _relayout(self, force: bool) -> None:
        if self._applying:
            return
        self._applying = True
        try:
            w, h = self.width(), self.height()
            regions = geometry.compute(self._state, w, h, self._noBars, self._rightBar)
            classic = self.isClassic()
            self._place(classic, regions, w, h, force)
            changed = regions != self._regions
            self._regions = regions
            if changed or force:
                self._notifyHosts(regions)
            if changed:
                self.regionsChanged.emit(regions)
        finally:
            self._applying = False

    def _notifyHosts(self, regions: Regions) -> None:
        for name in _HOST_ORDER:
            host = self._hosts.get(name)
            fn = getattr(host, 'applyRegions', None) if host is not None else None
            if not callable(fn):
                continue
            try:
                fn(regions)
            except Exception:
                _log.exception('ShellFrame: %s.applyRegions failed', name)

    def _place(self, classic: bool, regions: Regions, w: int, h: int, force: bool) -> None:
        if classic:
            self._placeClassic(regions, w, h, force)
        else:
            self._placeFree(regions)

    def _placeClassic(self, regions: Regions, w: int, h: int, force: bool) -> None:
        if self._classicMode is not True:
            for index, widget in enumerate(self._columns()):
                if self._splitter.indexOf(widget) < 0:
                    self._splitter.insertWidget(index, widget)
                widget.show()
            self._classicMode = True
            self._classicKey = None
        self._splitter.setGeometry(0, 0, w, h)
        self._splitter.show()
        key = (regions.nav.w, regions.sheet.w)
        # a resize alone keeps the user's drag; an apply() is a layout transition
        if force or key != self._classicKey:
            nav, sheet = key
            self._splitter.setSizes([nav, sheet, max(0, w - nav - sheet)])
            self._classicKey = key

    def _placeFree(self, regions: Regions) -> None:
        if self._classicMode is not False:
            for widget in self._columns():
                widget.setParent(self)
            self._splitter.hide()
            self._classicMode = False
            self._classicKey = None
        if self._hosts['outlineHost'] is None:
            self._put(self._nav, regions.nav)
        if self._hosts['sheetHost'] is None:
            self._put(self._form, regions.sheet)
        self._put(self._dock, geometry.dockAreaRect(regions, self._state), hideEmpty=False)
        if not regions.sheet.isEmpty() and self._hosts['sheetHost'] is None:
            self._form.raise_()

    @staticmethod
    def _put(widget, rect: Rect, hideEmpty: bool = True) -> None:
        if rect.isEmpty() and hideEmpty:
            widget.hide()
            return
        widget.setGeometry(_qrect(rect))
        widget.show()
