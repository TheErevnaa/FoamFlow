#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Chart cards (WP-16a, plan N-10): small live charts for the Tiles arrangement.

`ChartCard` shows a DECIMATED copy of a `ChartSource` and repaints it at most
four times a second (a coalescing timer, spacing enforced with a
QElapsedTimer). `ChartCardGrid` lays the cards out responsively.

The adapters below are READ-ONLY views over the existing ChartWidget that
ChartView (residuals), MonitorView (one per monitor chart) and PlotView keep.
None of those classes has a data-changed signal (`ChartWidget.dataUpdated`
is a plain method), so each adapter polls a cheap change token
`(id(frame), len(frame), last index)` every `POLL_MS`; nothing in the docks
is edited or wrapped.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence
import logging
import numpy as np
from PySide6.QtCore import QElapsedTimer, QObject, QPointF, QRectF, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QScrollArea, QSizePolicy,
    QToolButton, QVBoxLayout, QWidget,
)

from foamflow.view.shell.interfaces import Series
from foamflow.view.theming import chart_style, themeManager
from foamflow.view.theming.colors import tokenHex

REDRAW_INTERVAL_MS = 250      # <= 4 redraws per second per card
POLL_MS = 250                 # adapter change-token poll
CARD_MIN_W = 240
CARD_MIN_H = 170
GRID_SPACING = 8
MIN_POINTS = 64

# Same ten hues ChartWidget uses, so a card and its dock agree.
def _token(key: str) -> str:
    """The theme colour for ``key`` (LOOK-10: the light theme's value before a
    theme is applied, no literal fallback)."""
    return tokenHex(key)


# ---------------------------------------------------------------------------
# Decimation
# ---------------------------------------------------------------------------

def decimate(xs: Sequence[float], ys: Sequence[float], maxPoints: int):
    """Min/max bucket decimation: at most about `maxPoints` points, keeps the
    extremes of every bucket in x order and ALWAYS the last finite sample.
    Non-finite samples are dropped. Returns two float ndarrays."""
    x = np.asarray(xs, dtype=float)
    y = np.asarray(ys, dtype=float)
    n = min(x.size, y.size)
    x, y = x[:n], y[:n]
    ok = np.isfinite(x) & np.isfinite(y)
    if not ok.all():
        x, y = x[ok], y[ok]
    n = x.size
    maxPoints = max(int(maxPoints), 4)
    if n <= maxPoints:
        return x, y
    buckets = max(maxPoints // 2 - 1, 1)
    edges = np.linspace(0, n - 1, buckets + 1).astype(int)
    keep = [0]
    for a, b in zip(edges[:-1], edges[1:]):
        if b <= a:
            continue
        seg = y[a:b]
        lo, hi = a + int(seg.argmin()), a + int(seg.argmax())
        keep.extend(sorted({lo, hi}))
    keep.append(n - 1)
    idx = np.unique(np.asarray(keep, dtype=int))
    return x[idx], y[idx]


# ---------------------------------------------------------------------------
# Adapters (ChartSource over the existing views, read-only)
# ---------------------------------------------------------------------------

class ChartWidgetSource(QObject):
    """ChartSource over one `ChartWidget`. Reads `chart._data` (a DataFrame
    indexed by x) and never writes to it."""

    changed = Signal()

    def __init__(self, chart: Any, title: str = '', dock: Any = None,
                 logY: bool = False, xLabel: str = 'Time', parent=None):
        super().__init__(parent)
        self._chart = chart
        self._title = title
        self._dock = dock
        self.logY = logY
        self._xLabel = xLabel
        self._token = self._changeToken()
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    # -- ChartSource -------------------------------------------------------
    @property
    def title(self) -> str:
        return self._title or getattr(self._chart, '_title', None) or 'Chart'

    @title.setter
    def title(self, value: str) -> None:
        self._title = value

    def series(self) -> Sequence[Series]:
        data = getattr(self._chart, '_data', None)
        if data is None or getattr(data, 'empty', True):
            return []
        xs = np.asarray(data.index, dtype=float)
        out: List[Series] = []
        for col in data.columns:
            ys = data[col].to_numpy(dtype=float, na_value=np.nan)
            if np.isfinite(ys).any():
                out.append(Series(str(col), xs, ys))
        return out

    def xLabel(self) -> str:
        return self._xLabel

    def exportData(self) -> None:
        # The chart's own context-menu action ("Export Data").
        try:
            self._chart._onExportData()
        except Exception:
            logging.getLogger(__name__).debug('exportData: ignored', exc_info=True)

    def popOut(self) -> None:
        dock = self._dock
        if dock is None:
            dock = _owningDock(self._chart)
        if dock is None:
            return
        if hasattr(dock, 'toggleView'):
            dock.toggleView(True)
        if hasattr(dock, 'setAsCurrentTab'):
            dock.setAsCurrentTab()

    # -- change detection --------------------------------------------------
    def _changeToken(self):
        data = getattr(self._chart, '_data', None)
        if data is None:
            return None
        try:
            n = len(data)
            last = data.index[-1] if n else None
            return (id(data), n, last)
        except Exception:
            return (id(data),)

    def _poll(self):
        token = self._changeToken()
        if token != self._token:
            self._token = token
            self.changed.emit()

    def close(self) -> None:
        self._timer.stop()


def _owningDock(widget: Any) -> Any:
    w = widget
    while w is not None:
        if hasattr(w, 'toggleView'):
            return w
        w = w.parentWidget() if hasattr(w, 'parentWidget') else None
    return None


def residualSource(chartView: Any, dock: Any = None) -> ChartWidgetSource:
    """Adapter over ChartView (the Residuals dock's view)."""
    return ChartWidgetSource(chartView._chart, 'Residuals', dock, logY=True, xLabel='Time')


def plotSource(plotView: Any, title: str = '', dock: Any = None) -> ChartWidgetSource:
    """Adapter over PlotView (one Results > Plots chart)."""
    return PlotChartSource(plotView._chart, title, dock, xLabel='')      # RG-44: the plot's own X, never 'Time'


def monitorSources(monitorView: Any, dock: Any = None) -> List[ChartWidgetSource]:
    """One adapter per chart currently held by MonitorView's monitors."""
    out: List[ChartWidgetSource] = []
    for monitor in list(getattr(monitorView, '_monitors', {}).values()):
        for attr in ('_chart', '_chart1', '_chart2', '_chart3'):
            chart = getattr(monitor, attr, None)
            if chart is not None:
                out.append(ChartWidgetSource(chart, '', dock, xLabel='Time'))
    return out


# ---------------------------------------------------------------------------
# Card
# ---------------------------------------------------------------------------

class _PlotArea(QWidget):
    """Paints the decimated series. Mouse events pass to the card."""

    painted = Signal(int)   # nanoseconds spent in paintEvent

    def __init__(self, card: 'ChartCard'):
        super().__init__(card)
        self._card = card
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setMinimumHeight(70)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def paintEvent(self, event):
        timer = QElapsedTimer()
        timer.start()
        card = self._card
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            rect = QRectF(self.rect())
            p.fillRect(rect, QColor(_token('chart.bg')))
            fg = QColor(_token('chart.fg'))
            grid = QColor(_token('chart.grid'))
            p.setPen(QPen(grid, 1))
            p.drawRect(rect.adjusted(0, 0, -1, -1))
            drawn = card._decimated
            if not drawn:
                p.setPen(fg)
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, card.tr('No data yet'))
                return
            xmin = min(float(x[0]) for _, x, _y in drawn)
            xmax = max(float(x[-1]) for _, x, _y in drawn)
            logY = bool(getattr(card.source(), 'logY', False))
            ys = [self._ty(y, logY) for _, _x, y in drawn]
            ys = [y[np.isfinite(y)] for y in ys]
            ys = [y for y in ys if y.size]
            if not ys:
                return
            ymin = min(float(y.min()) for y in ys)
            ymax = max(float(y.max()) for y in ys)
            if ymax - ymin < 1e-300:
                ymin, ymax = ymin - 1.0, ymax + 1.0
            if xmax - xmin < 1e-300:
                xmax = xmin + 1.0
            pad = 4.0
            w = max(rect.width() - 2 * pad, 1.0)
            h = max(rect.height() - 2 * pad, 1.0)
            # Quarter grid lines.
            gp = QPen(grid, 1, Qt.PenStyle.DotLine)
            p.setPen(gp)
            for i in range(1, 4):
                gy = pad + h * i / 4.0
                p.drawLine(QPointF(pad, gy), QPointF(pad + w, gy))
            for i, (name, x, y) in enumerate(drawn):
                yy = self._ty(y, logY)
                ok = np.isfinite(yy)
                if not ok.any():
                    continue
                px = pad + (x[ok] - xmin) / (xmax - xmin) * w
                py = pad + h - (yy[ok] - ymin) / (ymax - ymin) * h
                poly = QPolygonF([QPointF(a, b) for a, b in zip(*_barCorners(card.source(), px, py, pad + h))])
                pen = QPen(QColor(chart_style.seriesColor(i)), 1.5)
                p.setPen(pen)
                p.drawPolyline(poly)
            font = QFont(p.font())
            font.setPointSize(max(font.pointSize() - 2, 6))
            p.setFont(font)
            p.setPen(fg)
            lo = 10 ** ymin if logY else ymin
            hi = 10 ** ymax if logY else ymax
            p.drawText(QPointF(pad + 2, pad + 10), '%.3g' % hi)
            p.drawText(QPointF(pad + 2, pad + h - 2), '%.3g' % lo)
            label = '%.4g .. %.4g  %s' % (xmin, xmax, card.source().xLabel())
            p.drawText(QRectF(rect.left(), rect.bottom() - 14, rect.width() - 4, 12),
                       Qt.AlignmentFlag.AlignRight, label)
        finally:
            p.end()
            self.painted.emit(timer.nsecsElapsed())

    @staticmethod
    def _ty(y: np.ndarray, logY: bool) -> np.ndarray:
        if not logY:
            return y
        with np.errstate(divide='ignore', invalid='ignore'):
            out = np.where(y > 0, np.log10(np.where(y > 0, y, 1.0)), np.nan)
        return out


class ChartCard(QFrame):
    """One live chart. `refreshNow()` flushes the coalescing timer (tests)."""

    activated = Signal(object)         # the source; a click on the card
    hideRequested = Signal(object)

    def __init__(self, source: Any, parent=None):
        super().__init__(parent)
        self._source = source
        self.setObjectName('shell.card.%s' % source.title)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setMinimumSize(QSize(CARD_MIN_W, CARD_MIN_H))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self._decimated: List[tuple] = []
        self._latest: Dict[str, float] = {}
        self._dirty = True
        self.redrawCount = 0
        self._lastRefresh = QElapsedTimer()
        self._haveRefreshed = False
        self.paintNs = 0
        self.paintCount = 0

        self._title = QLabel(source.title, self)
        self._title.setObjectName(f'shell.card.title.{source.title}')
        self._value = QLabel('', self)
        self._value.setObjectName(f'shell.card.value.{source.title}')
        self._value.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self._plot = self._makePlot()
        self._plot.painted.connect(self._onPainted)

        self._tabBtn = self._button('shell.card.openAsTab', self.tr('Open as tab'),
                                    self.tr('Tab'), source.popOut)
        self._exportBtn = self._button('shell.card.export', self.tr('Export data'),
                                       self.tr('Export'), source.exportData)
        self._hideBtn = self._button('shell.card.hide', self.tr('Hide card'), 'x',
                                     lambda: self.hideRequested.emit(self._source))

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(2)
        head.addWidget(self._title, 1)
        head.addWidget(self._tabBtn)
        head.addWidget(self._exportBtn)
        head.addWidget(self._hideBtn)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(4)
        lay.addLayout(head)
        lay.addWidget(self._plot, 1)
        lay.addWidget(self._value)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._flush)

        self._applyTheme()
        themeManager.themeChanged.connect(self._applyTheme)
        source.changed.connect(self._onSourceChanged)
        self.refreshNow()

    # -- construction helpers ---------------------------------------------
    def _button(self, name, tip, text, slot):
        b = QToolButton(self)
        b.setObjectName(name)
        b.setText(text)
        b.setToolTip(tip)
        b.setAutoRaise(True)
        b.setCursor(Qt.CursorShape.ArrowCursor)
        b.clicked.connect(lambda *_: slot())
        return b

    def source(self) -> Any:
        return self._source

    # -- theme ---------------------------------------------------------------
    def _applyTheme(self, *_):
        bg = _token('bg.elevated')
        border = _token('border')
        fg = _token('text.primary')
        muted = _token('text.muted')
        name = self.objectName()
        self.setStyleSheet(
            'QFrame[objectName="%s"] { background: %s; border: 1px solid %s; border-radius: 6px; }'
            % (name, bg, border))
        self._title.setStyleSheet('color: %s; font-weight: 600; border: none; background: transparent;' % fg)
        self._value.setStyleSheet('color: %s; border: none; background: transparent;' % muted)
        self._plot.update()

    # -- data path -------------------------------------------------------------
    def _onSourceChanged(self, *_):
        self._dirty = True
        if self._timer.isActive() or not self.isVisible():
            return
        wait = 0
        if self._haveRefreshed:
            wait = max(REDRAW_INTERVAL_MS - self._lastRefresh.elapsed(), 0)
        self._timer.start(wait if wait > 0 else 1)

    def _flush(self):
        if not self._dirty:
            return
        if not self.isVisible():
            return                      # refreshed by showEvent
        if self._haveRefreshed and self._lastRefresh.elapsed() < REDRAW_INTERVAL_MS:
            self._timer.start(REDRAW_INTERVAL_MS - self._lastRefresh.elapsed())
            return
        self.refreshNow()

    def refreshNow(self) -> None:
        """Rebuild the decimated copy and repaint. Always one redraw."""
        budget = max(self._plot.width() * 2, MIN_POINTS)
        drawn = []
        latest: Dict[str, float] = {}
        for s in self._source.series():
            x, y = decimate(s.xs, s.ys, budget)
            if x.size == 0:
                continue
            drawn.append((s.name, x, y))
            # The true last finite sample, not the decimated one.
            latest[s.name] = self._lastFinite(s.ys)
        self._decimated = drawn
        self._latest = latest
        self._value.setText('   '.join('%s: %.6g' % (n, v) for n, v in list(latest.items())[:3]))
        self._dirty = False; self._drawStage()
        self._haveRefreshed = True
        self._lastRefresh.restart()
        self.redrawCount += 1
        self._plot.update()

    @staticmethod
    def _lastFinite(ys: Sequence[float]) -> float:
        arr = np.asarray(ys, dtype=float)
        ok = np.nonzero(np.isfinite(arr))[0]
        return float(arr[ok[-1]]) if ok.size else math.nan

    def latestValues(self) -> Dict[str, float]:
        return dict(self._latest)

    def latestValue(self) -> Optional[float]:
        for v in self._latest.values():
            return v
        return None

    def valueText(self) -> str:
        return self._value.text()

    def drawnPoints(self) -> int:
        return sum(x.size for _, x, _ in self._decimated)

    def _onPainted(self, ns: int) -> None:
        self.paintNs += ns
        self.paintCount += 1

    # -- events ----------------------------------------------------------------
    def showEvent(self, event):
        super().showEvent(event)
        if self._dirty:
            self._onSourceChanged()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._dirty = True              # re-decimate to the new width, coalesced

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.activated.emit(self._source)
        super().mousePressEvent(event)


# ---------------------------------------------------------------------------
# Grid
# ---------------------------------------------------------------------------

class ChartCardGrid(QWidget):
    """Responsive grid of `ChartCard`s. Hidden cards stay alive (the View menu
    brings them back through `showCard`)."""

    cardActivated = Signal(object)     # the source
    cardHidden = Signal(object)
    cardShown = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('shell.cardGrid')
        self._cards: List[ChartCard] = []
        self._columns = 0

        self._inner = QWidget()
        self._grid = QGridLayout(self._inner)
        self._grid.setContentsMargins(GRID_SPACING, GRID_SPACING, GRID_SPACING, GRID_SPACING)
        self._grid.setSpacing(GRID_SPACING)
        self._scroll = QScrollArea(self)
        self._scroll.setObjectName('shell.cardGrid.scroll')
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setWidget(self._inner)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._scroll)

    # -- membership --------------------------------------------------------------
    def addSource(self, source: Any) -> ChartCard:
        existing = self.cardFor(source)
        if existing is not None:
            return existing
        card = ChartCard(source, self._inner)
        card.activated.connect(self.cardActivated)
        card.hideRequested.connect(self.hideCard)
        self._cards.append(card)
        self._relayout(force=True)
        return card

    def removeSource(self, source: Any) -> bool:
        card = self.cardFor(source)
        if card is None:
            return False
        self._cards.remove(card)
        self._grid.removeWidget(card)
        card.hide()
        card.setParent(None)
        card.deleteLater()
        self._relayout(force=True)
        return True

    def hideCard(self, source: Any) -> None:
        card = self.cardFor(source)
        if card is None or card.isHidden():
            return
        card.hide()
        self._relayout(force=True)
        self.cardHidden.emit(source)

    def showCard(self, source: Any) -> None:
        card = self.cardFor(source)
        if card is None or not card.isHidden():
            return
        card.show()
        self._relayout(force=True)
        self.cardShown.emit(source)

    def cardFor(self, source: Any) -> Optional[ChartCard]:
        for c in self._cards:
            if c.source() is source:
                return c
        return None

    def cards(self) -> List[ChartCard]:
        return list(self._cards)

    def sources(self) -> List[Any]:
        return [c.source() for c in self._cards]

    def visibleSources(self) -> List[Any]:
        return [c.source() for c in self._cards if not c.isHidden()]

    def hiddenSources(self) -> List[Any]:
        return [c.source() for c in self._cards if c.isHidden()]

    def columns(self) -> int:
        return self._columns

    # -- layout ------------------------------------------------------------------
    def _wantedColumns(self) -> int:
        w = max(self._scroll.viewport().width(), self.width()) - 2 * GRID_SPACING
        return max(1, (w + GRID_SPACING) // (CARD_MIN_W + GRID_SPACING))

    def _relayout(self, force: bool = False) -> None:
        cols = self._wantedColumns()
        if cols == self._columns and not force:
            return
        self._columns = cols
        for c in self._cards:
            self._grid.removeWidget(c)
        row = col = 0
        for c in self._cards:
            if c.isHidden():
                continue
            self._grid.addWidget(c, row, col)
            col += 1
            if col >= cols:
                col, row = 0, row + 1
        for r in range(self._grid.rowCount() + 1):
            self._grid.setRowStretch(r, 0)
        self._grid.setRowStretch(row + 1, 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._relayout()


# --------------------------------------------------------------------------- command layer
# App API (S6-8): a card of the chart grid runs its buttons and its click as
# the docks operations docks.charts.* (provider: output_strip.OutputCommandHost).
# A card outside the grid (the chart viewer's filmstrip and stage) keeps its
# own path: its click is the viewer's (docks.viewer.select / compare.toggle).

def _viaCard(card, op, params, local):
    from foamflow.view.shell.output_strip import viaOutput
    return viaOutput(card, op, params, local)


def _cardIndex(card) -> Optional[int]:
    grid = card.parentWidget()
    while grid is not None and not isinstance(grid, ChartCardGrid):
        grid = grid.parentWidget()
    if grid is None:
        return None
    return next((i for i, s in enumerate(grid.sources()) if s is card._source), None)


def _initCard(self, source: Any, parent=None):
    _cardInit(self, source, parent)
    for b, slot in ((self._tabBtn, self._tabClicked), (self._exportBtn, self._exportClicked),
                    (self._hideBtn, self._hideClicked)):
        b.clicked.disconnect()
        b.clicked.connect(lambda *_, s=slot: s())


def _tabClicked(self) -> None:
    i = _cardIndex(self)
    if i is None:
        self._source.popOut()
        return
    _viaCard(self, 'docks.charts.pop_out', {'index': i}, self._source.popOut)


def _exportClicked(self) -> None:
    i = _cardIndex(self)
    chart = getattr(self._source, '_chart', None)
    if i is None or chart is None:
        self._source.exportData()
        return
    from foamflow.view.shell.output_strip import askChartCsvPath, writeChartCsv
    path = askChartCsvPath(chart)
    if path:
        _viaCard(self, 'docks.charts.export', {'index': i, 'path': path}, lambda: writeChartCsv(chart, path))


def _hideClicked(self) -> None:
    i = _cardIndex(self)
    if i is None:
        self.hideRequested.emit(self._source)
        return
    _viaCard(self, 'docks.charts.card.set', {'index': i, 'visible': False},
             lambda: self.hideRequested.emit(self._source))


def _mousePressEvent(self, event):
    if event.button() == Qt.MouseButton.LeftButton:
        i = _cardIndex(self)
        if i is None:
            self.activated.emit(self._source)
        else:
            _viaCard(self, 'docks.charts.activate', {'index': i}, lambda: self.activated.emit(self._source))
    QFrame.mousePressEvent(self, event)


_cardInit = ChartCard.__init__
ChartCard.mousePressEventLocal = ChartCard.mousePressEvent
for _slot, _new in (('_tabClicked', _tabClicked), ('_exportClicked', _exportClicked),
                    ('_hideClicked', _hideClicked), ('mousePressEvent', _mousePressEvent)):
    _new.__name__ = _slot
    _new.__qualname__ = 'ChartCard.' + _slot
    setattr(ChartCard, _slot, _new)
_initCard.__name__ = '__init__'
_initCard.__qualname__ = 'ChartCard.__init__'
_initCard.__wrapped__ = _cardInit
ChartCard.__init__ = _initCard
del _slot, _new


# ==== R11.26 plots: the plot's own axes and the large chart (RG-41, RG-44, RG-48, RG-75) ===============
class PlotChartSource(ChartWidgetSource):
    """A Results > Plots chart. Its axis titles, log axes, bars and series colours are
    the ones the plot has (``ChartWidget.look`` / ``chartStyle``), read when asked."""

    @property
    def logY(self) -> bool:
        return bool(getattr(self._chart, '_logScale', False))

    @logY.setter
    def logY(self, _value) -> None:         # the chart knows; ChartWidgetSource sets its own default
        pass

    def xLabel(self) -> str:
        from foamflow.base.plot import plot_labels
        titled = getattr(self._chart, 'axisTitle', None)
        text = titled('x') if callable(titled) else ''
        data = getattr(self._chart, '_data', None)
        return text or (plot_labels.xTitle(data.index.name) if data is not None else '') or self._xLabel

    def look(self) -> dict:
        look = getattr(self._chart, 'look', None)
        out = dict(look()) if callable(look) else {}
        style = getattr(self._chart, '_style', None) or {}
        out.update({k: style[k] for k in ('xLabel', 'yLabel', 'series') if style.get(k)})
        return out


class StageCard(ChartCard):
    """A chart on the viewer's stage: numbered and named axes and the list of its series
    (``chart_stage.StagePlot``) in place of the thumbnail."""

    def __init__(self, source: Any, parent=None, interactive: bool = True):
        self._interactive = interactive
        super().__init__(source, parent)
        self.setMaximumHeight(16777215)
        self._value.hide()                  # the series list above the axes names them

    def _makePlot(self):
        from foamflow.view.shell.chart_stage import StagePlot
        return StagePlot(self, interactive=self._interactive)

    def _drawStage(self):
        from foamflow.view.shell.chart_stage import STAGE_POINTS, lookOf
        drawn = [(s.name, *decimate(s.xs, s.ys, STAGE_POINTS)) for s in self._source.series()]
        self._plot.setLines([d for d in drawn if d[1].size], self._source.xLabel(),
                            bool(getattr(self._source, 'logY', False)), lookOf(self._source))

    def plot(self):
        return self._plot

    def _applyTheme(self, *args):
        super()._applyTheme(*args)
        self._plot.restyle()


def _makePlotArea(self):
    return _PlotArea(self)


def _noStage(self):
    """A thumbnail paints ``_decimated`` itself."""


ChartCard._makePlot = _makePlotArea
ChartCard._drawStage = _noStage


def _barCorners(source, px, py, base):
    """The points of one thumbnail line in pixels: bars standing on ``base`` when the
    plot is drawn as bars (RG-75), else the line as it is."""
    look = getattr(source, 'look', None)
    if not callable(look) or not look().get('bars'):
        return px.tolist(), py.tolist()
    gap = float(np.diff(px).min()) if px.size > 1 else 6.0
    half = max(gap, 1.0) / 2.0
    feet = np.full_like(py, base)
    return (np.column_stack((px - half, px - half, px + half, px + half)).ravel().tolist(),
            np.column_stack((feet, py, py, feet)).ravel().tolist())
# ==== end of the R11.26 plots block ====================================================================
