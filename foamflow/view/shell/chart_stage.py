#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The large chart of the chart viewer (R11.26: RG-41, RG-44, RG-48).

A card draws a thumbnail: lines and two numbers.  The chart shown large over the
3D view is read, so it has numbered axes with their names, a grid, and a list of
the series with their colours above it.  ``StagePlot`` is that chart: a pyqtgraph
plot with the shared chart style (``theming/chart_style``), or, for a pie, box or
polar plot, the picture the Plots page draws (pyqtgraph has none of them).

A source may say how it is drawn with ``look()``: ``xLabel``, ``yLabel``,
``bars``, ``logX``, ``reverseX``, ``grid``, ``picture`` (a callable that answers a
QPixmap).  Residuals and monitors have none and are drawn as lines.
"""
from __future__ import annotations

import html
import logging
from typing import Any, List, Sequence

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QLabel, QSizePolicy, QVBoxLayout, QWidget

from foamflow.view.theming import chart_style

logger = logging.getLogger(__name__)
STAGE_POINTS = 20000        # points kept of one series: the stage can be zoomed


def lookOf(source: Any) -> dict:
    look = getattr(source, 'look', None)
    try:
        return dict(look() or {}) if callable(look) else {}
    except RuntimeError:            # the chart behind the source is gone
        return {}


class StagePlot(QWidget):
    painted = Signal(int)           # as the thumbnail's plot area; a card listens to it

    def __init__(self, parent=None, interactive: bool = True):
        super().__init__(parent)
        self.setObjectName('shell.viewer.plot')
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(160)
        self._drawn: List[tuple] = []
        self._look: dict = {}
        self._logY = False
        self._items: list = []
        self._pixmap = QPixmap()
        self._names = QLabel('', self)
        self._names.setObjectName('shell.viewer.series')
        self._names.setWordWrap(True)
        self._names.setTextFormat(Qt.TextFormat.RichText)
        self._plot = pg.PlotWidget(self, enableMenu=False)
        self._plot.setObjectName('shell.viewer.axes')
        self._plot.setFocusPolicy(Qt.FocusPolicy.NoFocus)       # Left / Right / Esc stay the viewer's
        self._plot.getPlotItem().setMouseEnabled(interactive, interactive)
        for name in ('left', 'bottom'):
            self._plot.getPlotItem().getAxis(name).enableAutoSIPrefix(False)
        self._picture = QLabel('', self)
        self._picture.setObjectName('shell.viewer.picture')
        self._picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._picture.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self._empty = QLabel(self.tr('No data yet'), self)
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        lay.addWidget(self._names)
        lay.addWidget(self._plot, 1)
        lay.addWidget(self._picture, 1)
        lay.addWidget(self._empty, 1)
        if not interactive:
            for w in (self._names, self._plot, self._picture, self._empty):
                w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.restyle()

    # -- what it shows (tests read these) -----------------------------------------
    def seriesNames(self) -> List[str]:
        return [n for n, _x, _y in self._drawn]

    def axisTitles(self) -> tuple:
        item = self._plot.getPlotItem()
        return item.getAxis('bottom').labelText, item.getAxis('left').labelText

    def showsPicture(self) -> bool:
        return not self._picture.isHidden()

    # -- data -----------------------------------------------------------------------
    def setLines(self, drawn: Sequence[tuple], xLabel: str = '', logY: bool = False, look: dict | None = None):
        """Draw ``[(name, x, y), ...]``. The view keeps the user's zoom while the same
        series only grow."""
        look = dict(look or {})
        same = (self.seriesNames(), self._logY, self._look.get('logX')) == \
            ([d[0] for d in drawn], bool(logY), look.get('logX'))
        self._drawn, self._look, self._logY = list(drawn), look, bool(logY)
        self._xLabel = str(look.get('xLabel') or xLabel or '')
        self._draw(keepView=same)

    def restyle(self, *_):
        if hasattr(self, '_xLabel'):
            self._draw(keepView=True)
        else:
            chart_style.stylePlotWidget(self._plot)

    def _yTitle(self) -> str:
        if self._look.get('yLabel'):
            return str(self._look['yLabel'])
        names = self.seriesNames()
        return names[0] if len(names) == 1 else ''

    def _draw(self, keepView: bool) -> None:
        picture = self._look.get('picture')
        self._pixmap = picture() if callable(picture) else QPixmap()
        pictured = self._pixmap is not None and not self._pixmap.isNull()
        self._picture.setVisible(pictured)
        self._empty.setVisible(not pictured and not self._drawn)
        self._plot.setVisible(not pictured and bool(self._drawn))
        self._names.setVisible(not pictured and bool(self._drawn) and self._look.get('names') is not False)
        if pictured:
            self._fitPicture()
            return
        item = self._plot.getPlotItem()
        for line in self._items:
            item.removeItem(line)
        self._items = []
        chart_style.stylePlotWidget(self._plot, xLabel=getattr(self, '_xLabel', ''), yLabel=self._yTitle(),
                                    grid=False)
        grid = bool(self._look.get('grid', True))
        item.showGrid(x=grid, y=grid)
        item.setLogMode(bool(self._look.get('logX')), self._logY)
        item.invertX(bool(self._look.get('reverseX')))
        styles = self._look.get('series') or {}
        marks = []
        for i, (name, x, y) in enumerate(self._drawn):
            user = styles.get(name) or {}
            if user.get('visible') is False:
                continue
            colour = user.get('color') or chart_style.seriesColor(i)
            marks.append(f'<span style="color:{colour}">&#9632;</span>&nbsp;'
                         f'{html.escape(name).replace(" ", "&nbsp;")}')
            pen = chart_style.seriesPen(i, width=float(user.get('width') or self._look.get('lineWidth')
                                                                or chart_style.LINE_WIDTH))
            pen.setColor(pg.mkColor(colour))
            y = np.asarray(y, dtype=float)
            if self._logY:
                y = np.where(y > 0, y, np.nan)
            if self._look.get('bars'):
                fill = pg.mkColor(colour)
                fill.setAlpha(90)
                bx, by = chart_style.barOutline(x, y)
                line = pg.PlotDataItem(bx, by, pen=pen, fillLevel=0.0, brush=fill)
            else:
                line = pg.PlotDataItem(np.asarray(x, dtype=float), y, pen=pen, connect='finite')
                symbol = self._look.get('markers')
                if symbol:
                    line.setSymbol('o')
                    line.setSymbolSize(chart_style.MARKER_SIZE)
                    line.setSymbolBrush(colour)
                    line.setSymbolPen(colour)
                    if symbol == 'only':
                        line.setPen(None)
            item.addItem(line)
            self._items.append(line)
        marks += self._drawOverlays(item)
        self._names.setText('&nbsp;&nbsp;&nbsp; '.join(marks))
        self._names.setStyleSheet('color: %s; background: transparent;' % chart_style.chartColor('chart.fg'))
        if not keepView:
            item.enableAutoRange()
        for axis, key, logged in ((0, 'xRange', bool(self._look.get('logX'))), (1, 'yRange', self._logY)):
            lo, hi = self._look.get(key) or (None, None)
            if lo is None and hi is None:
                continue
            a, b = item.getViewBox().childrenBounds()[axis] or item.viewRange()[axis]
            lo = a if lo is None else (np.log10(lo) if logged and lo > 0 else lo)
            hi = b if hi is None else (np.log10(hi) if logged and hi > 0 else hi)
            if lo < hi:
                item.setRange(**{'xRange' if axis == 0 else 'yRange': (lo, hi)}, padding=0)

    def _drawOverlays(self, item) -> list:
        """The curves the plot is compared with (measured data, another plot), in grey."""
        marks = []
        colour = chart_style.chartColor('chart.fg')
        for label, frame in self._look.get('overlays') or []:
            for column in frame.columns:
                ys = frame[column].to_numpy(dtype=float)
                xs = np.asarray(frame.index.to_numpy(), dtype=float)
                pen = pg.mkPen(colour, width=1.2, style=Qt.PenStyle.DashLine) if len(ys) > 40 else None
                line = pg.PlotDataItem(xs, ys, pen=pen, connect='finite', symbol='s', symbolSize=6,
                                       symbolBrush=None, symbolPen=colour)
                item.addItem(line)
                self._items.append(line)
                marks.append('&#9633;&nbsp;' + html.escape(f'{label}: {column}').replace(' ', '&nbsp;'))
        return marks

    def _fitPicture(self) -> None:
        if self._pixmap is not None and not self._pixmap.isNull():
            self._picture.setPixmap(self._pixmap.scaled(
                self._picture.size(), Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.showsPicture():
            self._fitPicture()
