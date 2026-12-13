#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Native overlays over the VTK canvas, without making everything native.

The VTK canvas is a native window. By default Qt then makes every sibling of
it, and of each of its ancestors, native too, so the overlays drawn over the
canvas (Tools box, sheet, chips, edge bars) stack above it. Native widgets
reparented elsewhere keep that, and their new siblings follow: in the running
app 33 of the Tools box's 51 widgets were their own native windows, and every
resize, move, raise or mask of the box cost ~10 ms per window (the Tools button
took ~0.5 s to open).

`keepOverlaysNative(canvas)` turns Qt's sibling rule off
(`AA_DontCreateNativeWidgetSiblings`) and applies it by hand, one level deep:
the widgets beside the canvas's ancestor chain are made native -- so an
overlay still stacks above the canvas -- while what is inside them stays
alien (painted by Qt, cheap to lay out).
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication, QWidget

logger = logging.getLogger(__name__)


def _mark(child) -> None:
    try:
        if (isinstance(child, QWidget) and not child.isWindow()
                and not child.testAttribute(Qt.WidgetAttribute.WA_NativeWindow)):
            child.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
    except RuntimeError:   # deleted before the deferred mark ran
        pass


class _ChainWatcher(QObject):
    """Keeps the siblings of `canvas`'s ancestor chain native as the chain
    changes (re-housed by the shell) and as overlays are added beside it."""

    def __init__(self, canvas: QWidget):
        super().__init__(canvas)
        self._canvas = canvas
        self._chain: list = []
        self._pending: set = set()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._rescan)
        canvas.installEventFilter(self)

    def _rescan(self) -> None:
        pending, self._pending = self._pending, set()
        for parent in pending:
            try:
                if parent not in self._chain:
                    continue
                for c in parent.children():
                    if c not in self._chain and c is not self._canvas:
                        _mark(c)
            except RuntimeError:   # the parent is gone
                pass

    def refresh(self) -> None:
        chain = []
        w = self._canvas
        while w is not None and not w.isWindow():
            p = w.parentWidget()
            if p is None:
                break
            chain.append(p)
            for c in p.children():
                if c is not w:
                    _mark(c)
            w = p
        for old in self._chain:
            if old not in chain:
                try:
                    old.removeEventFilter(self)
                except RuntimeError:
                    pass
        for new in chain:
            if new not in self._chain:
                new.installEventFilter(self)
        self._chain = chain

    def eventFilter(self, obj, event) -> bool:
        try:
            kind = event.type()
            if obj is self._canvas:
                if kind in (QEvent.Type.Show, QEvent.Type.ParentChange):
                    self.refresh()
            elif kind == QEvent.Type.ChildAdded and obj in self._chain:
                # the child may still be under construction: never wrap it
                # here (PySide would cache a wrapper of the wrong type -- an
                # ADS dock area came back as a plain QWidget); re-scan the
                # parent once, on the next pass
                self._pending.add(obj)
                if not self._timer.isActive():
                    self._timer.start()
        except Exception:  # noqa: BLE001  a Qt virtual must not raise
            logger.debug('native overlays not kept', exc_info=True)
        return False


def keepOverlaysNative(canvas: QWidget) -> None:
    """Call once per canvas (see module)."""
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_DontCreateNativeWidgetSiblings, True)
    if getattr(canvas, '_overlayWatcher', None) is None:
        canvas._overlayWatcher = _ChainWatcher(canvas)
        canvas._overlayWatcher.refresh()
