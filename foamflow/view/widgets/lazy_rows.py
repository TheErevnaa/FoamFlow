# -*- coding: utf-8 -*-
"""Build a table's per-row cell widgets only for the rows in view (GH WC, FRZ-15 / S15-3).

A dialog that puts a combo box (or several) in every row of a ``QTableWidget``
spends seconds building them when a region has hundreds of patches.  With
:class:`LazyTableRows` a table of up to ``threshold`` rows is built at once, as
before (same widgets, same object names, so scripted drivers find them all); a
longer table builds the widgets of a row the first time it scrolls into view,
or when :meth:`ensure` asks for it.  Code that reads the table asks
:meth:`isBuilt` and takes the row's stored values for a row never shown: the
user cannot have changed it.
"""
from __future__ import annotations

import logging

from PySide6.QtCore import QEvent, QObject

logger = logging.getLogger(__name__)

#: tables with at most this many rows are built at once (unchanged behaviour)
LAZY_ROW_THRESHOLD = 40


class LazyTableRows(QObject):
    """``build(row)`` puts the cell widgets of ``row`` into ``table``."""

    def __init__(self, table, build, threshold: int = LAZY_ROW_THRESHOLD):
        super().__init__(table)
        self._table = table
        self._build = build
        self._threshold = int(threshold)
        self._built = set()
        self._rows = 0
        table.viewport().installEventFilter(self)
        bar = table.verticalScrollBar()
        bar.valueChanged.connect(self.buildVisible)
        bar.rangeChanged.connect(self.buildVisible)

    def reset(self, rows: int) -> None:
        """The table now has ``rows`` rows and none of their widgets."""
        self._built = set()
        self._rows = int(rows)
        if self._rows <= self._threshold:
            for row in range(self._rows):
                self.ensure(row)
        else:
            self.buildVisible()

    def isLazy(self) -> bool:
        return self._rows > self._threshold

    def isBuilt(self, row: int) -> bool:
        return row in self._built

    def builtCount(self) -> int:
        return len(self._built)

    def ensure(self, row: int) -> None:
        if row in self._built or not 0 <= row < self._rows:
            return
        self._built.add(row)
        self._build(row)

    def ensureAll(self) -> None:
        for row in range(self._rows):
            self.ensure(row)

    def buildVisible(self, *_):
        if not self._rows or not self._table.isVisible():
            return
        viewport = self._table.viewport()
        top = self._table.rowAt(0)
        if top < 0:
            top = 0
        bottom = self._table.rowAt(max(0, viewport.height() - 1))
        if bottom < 0:
            bottom = self._rows - 1
        for row in range(top, min(bottom, self._rows - 1) + 1):
            self.ensure(row)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self.buildVisible()
        return False
