#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Chart viewer (WP-16b, plan N-10, mockup `openViewer` / `renderViewer` / `vNav` / `vCmp`).

A non-modal pop-up laid over its parent (CLEAR). Left: a filmstrip of
`ChartCard`s. Right: the stage with the current chart, or up to four charts
side by side (compare), or one overlay plot when every compared chart has the
same x axis.

Keys: Left / Right step (wrapping), 1-9 jump, C toggles the current chart in
the comparison (at most `MAX_COMPARE`), O toggles overlay (only when the x axes
match), Esc closes.

"Pop out" calls the CURRENT source's `popOut()` and "Export Data" its
`exportData()`; the viewer owns no exporter and no dock of its own.

Public API (wiring is the coordinator's):
    viewer = ChartViewer(parentWidget, sourcesProvider)   # provider() -> list of ChartSource
    viewer.open(index=None)      # int index, a ChartSource, or None (keep / first)
    viewer.close() / viewer.isOpen()
Signals: `opened`, `closed`, `notice(str)`.
"""
from __future__ import annotations

from typing import Any, Callable, List, Optional, Sequence

import numpy as np
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from foamflow.view.shell.chart_card import (
    ChartCard, _PlotArea, _token, decimate,
)
from foamflow.view.theming import chart_style, themeManager
from foamflow.view.widgets.layout_items import layoutEntries

MAX_COMPARE = 4
FILM_WIDTH = 270
EDGE_MARGIN = 24
OVERLAY_TIP_OK = 'Draw the compared charts on one set of axes (O)'
OVERLAY_TIP_NO = 'Overlay needs two or more charts with the same x axis'


class _OverlayPlot(QWidget):
    """All series of several sources on one set of axes (read-only)."""

    def __init__(self, parent=None, object_name='shell.viewer.overlayPlot'):
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setMinimumHeight(160)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._sources: List[Any] = []
        self._lines: List[tuple] = []

    def setSources(self, sources: Sequence[Any]) -> None:
        self._sources = list(sources)
        self.refresh()

    def lineNames(self) -> List[str]:
        return [n for n, _x, _y in self._lines]

    def refresh(self) -> None:
        budget = max(self.width() * 2, 64)
        lines = []
        for src in self._sources:
            for s in src.series():
                x, y = decimate(s.xs, s.ys, budget)
                if x.size:
                    lines.append(('%s / %s' % (src.title, s.name), x, y))
        self._lines = lines
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.refresh()

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            rect = QRectF(self.rect())
            p.fillRect(rect, QColor(_token('chart.bg')))
            fg = QColor(_token('chart.fg'))
            p.setPen(QPen(QColor(_token('chart.grid')), 1))
            p.drawRect(rect.adjusted(0, 0, -1, -1))
            if not self._lines:
                p.setPen(fg)
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.tr('No data yet'))
                return
            logY = any(bool(getattr(s, 'logY', False)) for s in self._sources)
            xmin = min(float(x[0]) for _n, x, _y in self._lines)
            xmax = max(float(x[-1]) for _n, x, _y in self._lines)
            tys = [_PlotArea._ty(y, logY) for _n, _x, y in self._lines]
            fin = [t[np.isfinite(t)] for t in tys]
            fin = [t for t in fin if t.size]
            if not fin:
                return
            ymin = min(float(t.min()) for t in fin)
            ymax = max(float(t.max()) for t in fin)
            if ymax - ymin < 1e-300:
                ymin, ymax = ymin - 1.0, ymax + 1.0
            if xmax - xmin < 1e-300:
                xmax = xmin + 1.0
            pad = 6.0
            w = max(rect.width() - 2 * pad, 1.0)
            h = max(rect.height() - 2 * pad - 14, 1.0)
            for i, ((_n, x, _y), ty) in enumerate(zip(self._lines, tys)):
                ok = np.isfinite(ty)
                if not ok.any():
                    continue
                px = pad + (x[ok] - xmin) / (xmax - xmin) * w
                py = pad + h - (ty[ok] - ymin) / (ymax - ymin) * h
                p.setPen(QPen(QColor(chart_style.seriesColor(i)), 1.5))
                p.drawPolyline(QPolygonF([QPointF(a, b) for a, b in zip(px.tolist(), py.tolist())]))
            p.setPen(fg)
            p.drawText(QRectF(rect.left(), rect.bottom() - 14, rect.width() - 4, 12),
                       Qt.AlignmentFlag.AlignRight, '%.4g .. %.4g' % (xmin, xmax))
        finally:
            p.end()


class ChartViewer(QFrame):
    opened = Signal()
    closed = Signal()
    notice = Signal(str)

    def __init__(self, parent: QWidget, sourcesProvider: Callable[[], Sequence[Any]]):
        super().__init__(parent)
        self.setObjectName('shell.chartViewer')
        self._provider = sourcesProvider
        self._sources: List[Any] = []
        self._idx = 0
        self._cmp: List[Any] = []
        self._overlay = False
        self._filmCards: List[ChartCard] = []
        self._stageCards: List[ChartCard] = []
        self._overlayPlot: Optional[_OverlayPlot] = None
        self._parent = parent
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.hide()

        self._title = QLabel('', self)
        self._title.setObjectName('shell.viewer.title')
        self._index = QLabel('', self)
        self._index.setObjectName('shell.viewer.index')
        self._prevBtn = self._tool('shell.viewer.prev', '<', self.tr('Previous (Left)'), lambda: self.step(-1))
        self._nextBtn = self._tool('shell.viewer.next', '>', self.tr('Next (Right)'), lambda: self.step(1))
        self._cmpBtn = self._push('shell.viewer.compare', self.tr('+ Compare'),
                                  self.tr('Add or remove this chart (C)'), self.toggleCompare)
        self._ovBtn = self._push('shell.viewer.overlay', self.tr('Overlay'), OVERLAY_TIP_NO, self.toggleOverlay)
        self._clearBtn = self._push('shell.viewer.clear', self.tr('Clear'),
                                    self.tr('Remove all charts from the comparison'), self.clearCompare)
        self._popBtn = self._push('shell.viewer.popOut', self.tr('Pop out'),
                                  self.tr('Float as its own window'), self.popOut)
        self._expBtn = self._push('shell.viewer.export', self.tr('Export Data'),
                                  self.tr('Export the chart data'), self.exportData)
        self._closeBtn = self._tool('shell.viewer.close', 'x', self.tr('Close (Esc)'), self.close)

        head = QHBoxLayout()
        head.setContentsMargins(10, 8, 10, 8)
        head.setSpacing(6)
        head.addWidget(self._title)
        head.addWidget(self._index)
        head.addStretch(1)
        for w in (self._prevBtn, self._nextBtn, self._cmpBtn, self._ovBtn, self._clearBtn,
                  self._popBtn, self._expBtn, self._closeBtn):
            head.addWidget(w)

        self._filmInner = QWidget()
        self._filmLay = QVBoxLayout(self._filmInner)
        self._filmLay.setContentsMargins(6, 6, 6, 6)
        self._filmLay.setSpacing(6)
        self._film = QScrollArea(self)
        self._film.setObjectName('shell.viewer.film')
        self._film.setWidgetResizable(True)
        self._film.setFrameShape(QFrame.Shape.NoFrame)
        self._film.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._film.setFixedWidth(FILM_WIDTH)
        self._film.setWidget(self._filmInner)
        self._film.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self._stage = QWidget(self)
        self._stage.setObjectName('shell.viewer.stage')
        self._stageGrid = QGridLayout(self._stage)
        self._stageGrid.setContentsMargins(8, 8, 8, 8)
        self._stageGrid.setSpacing(8)
        self._empty = QLabel(self.tr('No charts yet. Charts appear here once a run, a monitor or a plot has data.'), self)
        self._empty.setObjectName('shell.viewer.empty')
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.setWordWrap(True)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._film)
        body.addWidget(self._stage, 1)
        body.addWidget(self._empty, 1)

        self._hint = QLabel(self.tr('Left/Right step   1-9 jump   C compare   O overlay   Ctrl+click compare from the list   Esc close'), self)
        self._hint.setObjectName('shell.viewer.hint')
        self._hint.setContentsMargins(10, 4, 10, 6)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(head)
        lay.addLayout(body, 1)
        lay.addWidget(self._hint)

        self._applyTheme()
        themeManager.themeChanged.connect(self._applyTheme)
        parent.installEventFilter(self)

    # -- construction helpers ----------------------------------------------------
    def _push(self, name, text, tip, slot):
        b = QPushButton(text, self)
        b.setObjectName(name)
        b.setToolTip(tip)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.clicked.connect(lambda *_: slot())
        return b

    def _tool(self, name, text, tip, slot):
        b = QToolButton(self)
        b.setObjectName(name)
        b.setText(text)
        b.setToolTip(tip)
        b.setAutoRaise(True)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.clicked.connect(lambda *_: slot())
        return b

    def _applyTheme(self, *_):
        bg = _token('bg.elevated')
        fg = _token('text.primary')
        muted = _token('text.muted')
        # owner spec 2026-12-07 (GW.6 chrome points 3-4): square fill, no edge
        # line; smooth_corners cuts the one 6 px corner over the view
        from foamflow.view.theming.smooth_corners import smooth
        smooth(self, fill='bg.elevated')
        self.setStyleSheet(
            'QFrame#shell\\.chartViewer { background: %s; border: 0; border-radius: 0; }'
            'QFrame#shell\\.chartViewer QLabel { color: %s; background: transparent; border: none; }'
            'QLabel#shell\\.viewer\\.hint, QLabel#shell\\.viewer\\.index, QLabel#shell\\.viewer\\.empty { color: %s; }'
            'QLabel#shell\\.viewer\\.title { font-weight: 600; }'
            % (bg, fg, muted))

    # -- public API ---------------------------------------------------------------
    def isOpen(self) -> bool:
        return self.isVisible()

    def open(self, index: Any = None) -> None:
        """Show the viewer. `index` is an int, a ChartSource, or None (keep the
        last position, clamped). Works with zero charts."""
        self._reload()
        if isinstance(index, int) and not isinstance(index, bool):
            self._idx = index
        elif index is not None:
            for i, s in enumerate(self._sources):
                if s is index:
                    self._idx = i
                    break
        self._clampIdx()
        self._reposition()
        self.show()
        self.raise_()
        self.setFocus(Qt.FocusReason.PopupFocusReason)
        self._render()
        self.opened.emit()

    def close(self) -> bool:
        was = self.isVisible()
        self.hide()
        if was:
            self.closed.emit()
        return was

    def sources(self) -> List[Any]:
        return list(self._sources)

    def currentIndex(self) -> int:
        return self._idx

    def currentSource(self) -> Optional[Any]:
        return self._sources[self._idx] if self._sources else None

    def compareSources(self) -> List[Any]:
        return list(self._cmp)

    def isOverlay(self) -> bool:
        return self._overlay

    def canOverlay(self) -> bool:
        """Two or more compared charts, all with the same x axis label."""
        if len(self._cmp) < 2:
            return False
        first = self._cmp[0].xLabel()
        return all(s.xLabel() == first for s in self._cmp[1:])

    def stageSources(self) -> List[Any]:
        return [c.source() for c in self._stageCards]

    def filmstripSources(self) -> List[Any]:
        return [c.source() for c in self._filmCards]

    # -- actions --------------------------------------------------------------------
    def step(self, delta: int) -> None:
        if not self._sources:
            return
        self._idx = (self._idx + delta) % len(self._sources)
        self._render()

    def jump(self, n: int) -> None:
        """1-based, like the keys 1-9. Out-of-range is ignored."""
        if 1 <= n <= len(self._sources):
            self._idx = n - 1
            self._render()

    def toggleCompare(self) -> None:
        cur = self.currentSource()
        if cur is None:
            return
        self._toggleCompareOf(cur)

    def _toggleCompareOf(self, src: Any) -> None:
        if src in self._cmp:
            self._cmp.remove(src)
        else:
            if len(self._cmp) >= MAX_COMPARE:
                self.notice.emit(self.tr('Up to four charts side by side.'))
                return
            self._cmp.append(src)
        self._render()

    def clearCompare(self) -> None:
        self._cmp = []
        self._overlay = False
        self._render()

    def toggleOverlay(self) -> None:
        if not self.canOverlay():
            self.notice.emit(OVERLAY_TIP_NO)
            return
        self._overlay = not self._overlay
        self._render()

    def popOut(self) -> None:
        src = self.currentSource()
        if src is not None:
            src.popOut()

    def exportData(self) -> None:
        src = self.currentSource()
        if src is not None:
            src.exportData()

    # -- keys -------------------------------------------------------------------------
    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.close()
        elif key == Qt.Key.Key_Left:
            self.step(-1)
        elif key == Qt.Key.Key_Right:
            self.step(1)
        elif Qt.Key.Key_1 <= key <= Qt.Key.Key_9:
            self.jump(int(key) - int(Qt.Key.Key_0))
        elif key == Qt.Key.Key_C:
            self.toggleCompare()
        elif key == Qt.Key.Key_O:
            self.toggleOverlay()
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    # -- internals ----------------------------------------------------------------------
    def eventFilter(self, obj, event):
        if obj is self._parent and event.type() == QEvent.Type.Resize and self.isVisible():
            self._reposition()
        return False

    def _reposition(self) -> None:
        r = self._parent.rect().adjusted(EDGE_MARGIN, EDGE_MARGIN, -EDGE_MARGIN, -EDGE_MARGIN)
        if r.width() > 0 and r.height() > 0:
            self.setGeometry(r)

    def _reload(self) -> None:
        try:
            self._sources = list(self._provider() or [])
        except Exception:
            self._sources = []
        self._cmp = [s for s in self._cmp if any(s is t for t in self._sources)]
        self._clampIdx()

    def _clampIdx(self) -> None:
        self._idx = max(0, min(self._idx, len(self._sources) - 1)) if self._sources else 0

    def _dropCards(self, cards: List[ChartCard]) -> None:
        for c in cards:
            c.hide()
            c.setParent(None)
            c.deleteLater()
        cards.clear()

    def _render(self) -> None:
        self._reload()
        has = bool(self._sources)
        self._film.setVisible(has)
        self._stage.setVisible(has)
        self._empty.setVisible(not has)
        for w in (self._prevBtn, self._nextBtn, self._cmpBtn, self._ovBtn, self._clearBtn,
                  self._popBtn, self._expBtn):
            w.setEnabled(has)
        self._dropCards(self._filmCards)
        self._dropCards(self._stageCards)
        if self._overlayPlot is not None:
            self._stageGrid.removeWidget(self._overlayPlot)
            self._overlayPlot.hide()
            self._overlayPlot.setParent(None)
            self._overlayPlot.deleteLater()
            self._overlayPlot = None
        if not has:
            self._title.setText(self.tr('Chart viewer'))
            self._index.setText('')
            self._clearBtn.setVisible(False)
            self._ovBtn.setToolTip(OVERLAY_TIP_NO)
            return

        cur = self._sources[self._idx]
        comparing = len(self._cmp) >= 2
        if not self.canOverlay():
            self._overlay = False
        self._title.setText(self.tr('Comparing %1 charts').replace('%1', str(len(self._cmp)))
                            if comparing else cur.title)
        self._index.setText(self.tr('%1 of %2').replace('%1', str(self._idx + 1)).replace('%2', str(len(self._sources))))
        inCmp = cur in self._cmp
        self._cmpBtn.setText(self.tr('Remove from comparison') if inCmp else self.tr('+ Compare'))
        self._cmpBtn.setProperty('active', inCmp)
        can = self.canOverlay()
        self._ovBtn.setEnabled(can)
        self._ovBtn.setCheckable(True)
        self._ovBtn.setChecked(self._overlay)
        self._ovBtn.setToolTip(OVERLAY_TIP_OK if can else OVERLAY_TIP_NO)
        self._clearBtn.setVisible(bool(self._cmp))

        # filmstrip
        for i, s in enumerate(self._sources):
            card = ChartCard(s, self._filmInner)
            card.setMaximumHeight(190)
            if i == self._idx:
                card.setProperty('current', True)
            card.activated.connect(self._onFilmClicked)
            self._filmLay.addWidget(card)
            self._filmCards.append(card)
            card.show()
        self._filmLay.addStretch(1)
        self._trimFilmStretch()

        # stage
        if self._overlay:
            self._overlayPlot = _OverlayPlot(self._stage, 'shell.viewer.overlayPlot')
            self._overlayPlot.setSources(self._cmp)
            self._stageGrid.addWidget(self._overlayPlot, 0, 0)
            self._overlayPlot.show()
        else:
            showing = list(self._cmp) if comparing else [cur]
            cols = 1 if len(showing) == 1 else 2
            for k, s in enumerate(showing):
                card = ChartCard(s, self._stage)
                card.setMaximumHeight(16777215)
                card.activated.connect(self._onStageClicked)
                self._stageGrid.addWidget(card, k // cols, k % cols)
                self._stageCards.append(card)
                card.show()

    def _trimFilmStretch(self) -> None:
        # keep exactly one trailing stretch
        n = self._filmLay.count()
        spacers = [i for i, e in enumerate(layoutEntries(self._filmLay)[:n]) if e == (None, None)]
        for i in reversed(spacers[:-1]):
            self._filmLay.takeAt(i)

    def _onFilmClicked(self, src: Any) -> None:
        if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ControlModifier:
            self._toggleCompareOf(src)
            return
        for i, s in enumerate(self._sources):
            if s is src:
                self._idx = i
                break
        self._render()

    def _onStageClicked(self, src: Any) -> None:
        # a click on a compared chart makes it the current one (for Pop out / Export)
        for i, s in enumerate(self._sources):
            if s is src:
                self._idx = i
                break
        self._render()
        self.setFocus(Qt.FocusReason.MouseFocusReason)


# --------------------------------------------------------------------------- command layer
# App API (S6-8): the viewer's buttons, keys and card clicks run as the docks
# operations docks.viewer.* (provider: output_strip.OutputCommandHost); the
# ``...Local`` methods hold the bodies these had.

def _viaViewer(self, op, params, local):
    from foamflow.view.shell.output_strip import viaOutput
    return viaOutput(self, op, params, local)


def _step(self, delta: int) -> None:
    if not self._sources:
        return
    _viaViewer(self, 'docks.viewer.step', {'delta': int(delta)}, lambda: self.stepLocal(delta))


def _jump(self, n: int) -> None:
    if 1 <= n <= len(self._sources):
        _viaViewer(self, 'docks.viewer.jump', {'n': int(n)}, lambda: self.jumpLocal(n))


def _toggleCompare(self) -> None:
    if self.currentSource() is None:
        return
    _viaViewer(self, 'docks.viewer.compare.toggle', {}, self.toggleCompareLocal)


def _clearCompare(self) -> None:
    _viaViewer(self, 'docks.viewer.compare.clear', {}, self.clearCompareLocal)


def _toggleOverlay(self) -> None:
    _viaViewer(self, 'docks.viewer.overlay.toggle', {}, self.toggleOverlayLocal)


def _popOut(self) -> None:
    if self.currentSource() is None:
        return
    _viaViewer(self, 'docks.viewer.pop_out', {}, self.popOutLocal)


def _exportData(self) -> None:
    src = self.currentSource()
    if src is None:
        return
    chart = getattr(src, '_chart', None)
    if chart is None:
        self.exportDataLocal()
        return
    from foamflow.view.shell.output_strip import askChartCsvPath, writeChartCsv
    path = askChartCsvPath(chart)
    if path:
        _viaViewer(self, 'docks.viewer.export', {'path': path}, lambda: writeChartCsv(chart, path))


def _close(self) -> bool:
    res = _viaViewer(self, 'docks.viewer.close', {}, lambda: {'was_open': self.closeLocal()})
    return bool(res and res.get('was_open'))


def _indexOf(self, src):
    return next((i for i, s in enumerate(self._sources) if s is src), None)


def _onFilmClicked(self, src: Any) -> None:
    i = _indexOf(self, src)
    if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ControlModifier:
        if i is None:
            self._toggleCompareOf(src)
        else:
            _viaViewer(self, 'docks.viewer.compare.toggle', {'index': i}, lambda: self._toggleCompareOf(src))
        return
    if i is None:
        self._render()
        return
    _viaViewer(self, 'docks.viewer.select', {'index': i}, lambda: self._onFilmClickedLocal(src))


def _onStageClicked(self, src: Any) -> None:
    i = _indexOf(self, src)
    if i is None:
        self._onStageClickedLocal(src)
        return
    _viaViewer(self, 'docks.viewer.select', {'index': i}, lambda: self._onStageClickedLocal(src))
    self.setFocus(Qt.FocusReason.MouseFocusReason)


for _slot, _new in (('step', _step), ('jump', _jump), ('toggleCompare', _toggleCompare),
                    ('clearCompare', _clearCompare), ('toggleOverlay', _toggleOverlay), ('popOut', _popOut),
                    ('exportData', _exportData), ('close', _close), ('_onFilmClicked', _onFilmClicked),
                    ('_onStageClicked', _onStageClicked)):
    setattr(ChartViewer, _slot + 'Local', getattr(ChartViewer, _slot))
    _new.__name__ = _slot
    _new.__qualname__ = 'ChartViewer.' + _slot
    setattr(ChartViewer, _slot, _new)
del _slot, _new
