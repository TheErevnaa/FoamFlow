#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
import copy
import math
import sys
import typing

import numpy as np
import pandas as pd
import pyqtgraph as pg
import qasync

from PySide6.QtCore import Signal, Qt, QPointF
from PySide6.QtGui import QWheelEvent, QFont, QMouseEvent
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QMenu
from pyqtgraph import AxisItem
from pyqtgraph.graphicsItems.PlotDataItem import PlotDataItem

from widgets.simple_sheet_dialog import SimpleSheetDialog
from foamflow.view.theming import chart_style, themeManager

SIDE_MARGIN = 0.05  # 5% margin between line end and right axis

# Series line styles / markers / legend corners offered by the properties panel and
# stored (by key) in the saved plot definition.
LINE_STYLES = {'solid': Qt.PenStyle.SolidLine, 'dash': Qt.PenStyle.DashLine,
               'dot': Qt.PenStyle.DotLine, 'dashdot': Qt.PenStyle.DashDotLine}
MARKERS = {'none': None, 'circle': 'o', 'square': 's', 'triangle': 't', 'diamond': 'd', 'plus': '+'}
# corner -> (item anchor, parent anchor, offset). 'top-left' keeps today's (80, 40).
LEGEND_CORNERS = {'top-left': ((0, 0), (0, 0), (80, 40)), 'top-right': ((1, 0), (1, 0), (-10, 40)),
                  'bottom-left': ((0, 1), (0, 1), (80, -40)), 'bottom-right': ((1, 1), (1, 1), (-10, -40))}
HIT_PIXELS = 6.0


def _chartColor(key: str) -> str:
    return chart_style.chartColor(key)


def _finite(data: pd.DataFrame) -> pd.DataFrame:
    """`data` with +-inf as NaN; the frame itself when it has no inf (FRZ-17:
    no full-frame copy on every update)."""
    try:
        values = data.to_numpy(dtype=float, copy=False)
    except (TypeError, ValueError):
        return data.replace([np.inf, -np.inf], np.nan)
    if np.isinf(values).any():
        return data.replace([np.inf, -np.inf], np.nan)
    return data


class MajorOnlyAxisItem(AxisItem):
    def tickValues(self, minVal, maxVal, size):
        tickLevels = super().tickValues(minVal, maxVal, size)
        return tickLevels[:1]  # Leave major tick only


class WheelPlotWidget(pg.PlotWidget):
    onScroll = Signal(QWheelEvent)
    doubleClicked = Signal(QPointF)

    def mouseDoubleClickEvent(self, ev: QMouseEvent):
        self.doubleClicked.emit(ev.position())
        ev.accept()

    def wheelEvent(self, ev: QWheelEvent):
        self.onScroll.emit(ev)
        ev.accept()


def _polylineDistance(px, py, x, y) -> float:
    """Smallest distance (pixels) from (x, y) to the polyline through scene points px, py."""
    if px.size == 1:
        return float(math.hypot(px[0] - x, py[0] - y))
    ax, ay, bx, by = px[:-1], py[:-1], px[1:], py[1:]
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    t = np.where(length2 > 0, ((x - ax) * dx + (y - ay) * dy) / np.where(length2 > 0, length2, 1), 0)
    t = np.clip(t, 0, 1)
    return float(np.min(np.hypot(ax + t * dx - x, ay + t * dy - y)))


class ChartWidget(QWidget):
    styleChanged = Signal()            # a user-editable chart property changed
    focusRequested = Signal(str, str)  # (object kind 'axis-x'|'axis-y'|'curve'|'legend', series name)

    def __init__(self, width=10):
        super().__init__()

        # User-set chart properties only; an empty dict is today's look.
        self._style: dict = {}
        self._panel = None

        self._data = None

        self._chart = None
        self._title = None
        self._lines: typing.Dict[str, PlotDataItem] = {}

        self._logScale = False
        self._width = width

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._chartHost = QWidget(self)
        layout = QVBoxLayout(self._chartHost)
        layout.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._chartHost, 1)

        self.clear()

        themeManager.themeChanged.connect(self._onThemeChanged)

    def _onThemeChanged(self, *_):
        # Rebuild the plot with the new theme colors, preserving current data.
        data = self._data
        self.clear()
        if data is not None and not data.empty:
            self.dataUpdated(data)
            self.fitChart()

    def setTitle(self, title):
        self._title = title
        self._showTitle()

    def _showTitle(self):
        title = self._style.get('title')
        self._chart.setTitle(self._title if title is None else title,
                             color=_chartColor('chart.fg'), size=chart_style.TITLE_SIZE)

    def logScaleOn(self):
        self._logScale = True
        self._chart.setLogMode(False, True)

    # --- user-editable properties (properties panel, context menu, saved definition) ----
    def chartStyle(self) -> dict:
        """The user-set properties as plain JSON-able data ({} = untouched)."""
        return copy.deepcopy(self._style)

    def applyStyle(self, style: dict) -> None:
        """Load a saved style (old definitions pass {} = today's defaults)."""
        self._style = copy.deepcopy(style) if isinstance(style, dict) else {}
        if 'logY' in self._style:
            self._logScale = bool(self._style['logY'])
            self._chart.setLogMode(False, self._logScale)
        for name, line in self._lines.items():
            self._styleLine(name, line)
        self._applyChartStyle()
        self._refreshLegend()
        self._updateChart(1.0)
        self.styleChanged.emit()

    def _touch(self):
        self._applyChartStyle()
        self.styleChanged.emit()

    def setUserTitle(self, title):
        if title is None:
            self._style.pop('title', None)
        else:
            self._style['title'] = str(title)
        self._touch()

    def setAxisLabel(self, axis: str, text):
        key = axis + 'Label'
        if text:
            self._style[key] = str(text)
        else:
            self._style.pop(key, None)
        self._touch()

    def setAxisRange(self, axis: str, lo=None, hi=None):
        """Fixed range for 'x' or 'y' (data units); lo=None -> automatic."""
        key = axis + 'Range'
        if lo is None or hi is None or not lo < hi:
            self._style.pop(key, None)
        else:
            self._style[key] = [float(lo), float(hi)]
        self._touch()
        self._updateChart(1.0)

    def setLogY(self, on: bool):
        self._style['logY'] = bool(on)
        self._logScale = bool(on)
        self._chart.setLogMode(False, self._logScale)
        self._touch()
        self._updateChart(1.0)

    def setLegend(self, visible=None, position=None, orientation=None):
        legend = self._style.setdefault('legend', {})
        if visible is not None:
            legend['visible'] = bool(visible)
        if position in LEGEND_CORNERS:
            legend['position'] = position
        if orientation in ('vertical', 'horizontal'):
            legend['orientation'] = orientation
        self._refreshLegend()
        self._touch()

    def setSeriesProps(self, name: str, **props):
        """color (hex), width (px), style (LINE_STYLES key), marker (MARKERS key), visible."""
        entry = self._style.setdefault('series', {}).setdefault(name, {})
        entry.update({k: v for k, v in props.items() if v is not None})
        line = self._lines.get(name)
        if line is not None:
            self._styleLine(name, line)
        self._refreshLegend()
        self._touch()

    def currentRange(self, axis: str):
        """Visible range of 'x' or 'y' in data units."""
        lo, hi = self._chart.viewRange()[0 if axis == 'x' else 1]
        if axis == 'y' and self._logScale:
            lo, hi = 10 ** lo, 10 ** hi
        return float(lo), float(hi)

    def seriesNames(self) -> list:
        return list(self._lines)

    def seriesProps(self, name: str) -> dict:
        """Effective properties of one series (user override over today's defaults)."""
        index = list(self._lines).index(name) if name in self._lines else 0
        out = {'color': chart_style.seriesColor(index), 'width': chart_style.LINE_WIDTH,
               'style': chart_style.seriesStyle(index), 'marker': 'none', 'visible': True}
        out.update(self._style.get('series', {}).get(name, {}))
        return out

    def _styleLine(self, name, line):
        props = self.seriesProps(name)
        line.setPen(pg.mkPen(color=props['color'], width=props['width'],
                             style=LINE_STYLES.get(props['style'], Qt.PenStyle.SolidLine)))
        symbol = MARKERS.get(props['marker'])
        line.setSymbol(symbol)
        if symbol:
            line.setSymbolSize(chart_style.MARKER_SIZE)
            line.setSymbolBrush(props['color'])
            line.setSymbolPen(props['color'])
        line.setVisible(bool(props['visible']))

    def _refreshLegend(self):
        legend = self._chart.getPlotItem().legend
        settings = self._style.get('legend', {})
        legend.clear()
        for name, line in self._lines.items():
            if self.seriesProps(name)['visible']:
                legend.addItem(line, name)
        horizontal = settings.get('orientation') == 'horizontal'
        legend.setColumnCount(max(1, len(self._lines)) if horizontal else 1)
        item, parent, offset = LEGEND_CORNERS.get(settings.get('position'), LEGEND_CORNERS['top-left'])
        legend.anchor(item, parent, offset)
        legend.setVisible(bool(settings.get('visible', True)))

    def _applyChartStyle(self):
        """Title and axis labels from the style (idempotent)."""
        self._showTitle()
        plotItem = self._chart.getPlotItem()
        for axis, name in (('x', 'bottom'), ('y', 'left')):
            label = self._style.get(axis + 'Label')
            item = plotItem.getAxis(name)
            if label:
                item.setLabel(label, color=_chartColor('chart.fg'))
                item.showLabel(True)
            else:
                item.setLabel('')
                item.showLabel(False)

    # --- object picking: axis / curve / legend ---------------------------------------
    def hitTest(self, widgetPos):
        """(kind, series name) of what is under a point of the chart widget, else (None, '')."""
        plotItem = self._chart.getPlotItem()
        scene = self._chart.mapToScene(int(widgetPos.x()), int(widgetPos.y()))
        legend = plotItem.legend
        if legend.isVisible() and legend.sceneBoundingRect().contains(scene):
            return 'legend', ''
        for kind, name in (('axis-x', 'bottom'), ('axis-y', 'left')):
            axis = plotItem.getAxis(name)   # its own cell, not the grid lines it draws over the plot
            if axis.mapRectToScene(axis.rect()).contains(scene):
                return kind, ''
        best, bestDist = '', HIT_PIXELS
        for name, line in self._lines.items():
            if not line.isVisible():
                continue
            xs, ys = line.getData()
            if xs is None or len(xs) == 0:
                continue
            xs, ys = np.asarray(xs, float), np.asarray(ys, float)
            m = line.curve.sceneTransform()
            px = m.m11() * xs + m.m21() * ys + m.dx()
            py = m.m12() * xs + m.m22() * ys + m.dy()
            ok = np.isfinite(px) & np.isfinite(py)
            if not ok.any():
                continue
            dist = _polylineDistance(px[ok], py[ok], scene.x(), scene.y())
            if dist < bestDist:
                best, bestDist = name, dist
        if best:
            return 'curve', best
        return None, ''

    def _edit(self, kind: str, name: str = ''):
        self.focusRequested.emit(kind, name)
        self.showProperties(True)
        self._panel.focusOn(kind, name)

    def _onDoubleClick(self, position):
        kind, name = self.hitTest(position)
        if kind:
            self._edit(kind, name)

    def propertiesPanel(self):
        if self._panel is None:
            from foamflow.view.results.plots.chart_properties import ChartPropertiesPanel
            self._panel = ChartPropertiesPanel(self)
            self._panel.setVisible(False)
            self.layout().addWidget(self._panel)
        return self._panel

    def showProperties(self, on: bool = True):
        self.propertiesPanel().setVisible(on)
        if on:
            self._panel.refresh()

    def propertiesVisible(self) -> bool:
        return self._panel is not None and not self._panel.isHidden()

    def fitChart(self):
        if self._data is None:
            return

        first, last = self._data.first_valid_index(), self._data.last_valid_index()
        if first is None or last is None:      # FF-1114d: no finite value yet
            return
        minX = float(first)
        maxX = float(last)

        if maxX <= minX:
            maxX = minX + 1

        dataWidth = maxX - minX
        margin = dataWidth * SIDE_MARGIN / (1 - 2 * SIDE_MARGIN)

        self._chart.setXRange(minX-margin, maxX+margin)
        # To update Y range
        self._updateChart(1.0)

    def dataAppended(self, data: pd.DataFrame):
        if self._data is None:
            self._data = data
        else:
            start = data.first_valid_index()
            if start is None:                  # FF-1114d: an all-NaN chunk still replaces from its first time
                if data.empty:
                    return
                start = data.index[0]
            self._data = pd.concat([self._data[self._data.index < start], data])

        self._drawLines()

    def _drawLines(self):
        if self._data is None or self._data.empty:
            return

        self._data = _finite(self._data)
        times = self._data.index.to_numpy()

        created = False
        for c in self._data.columns.values.tolist():
            if not self._data[c].notna().any():
                continue
            if c not in self._lines:
                self._lines[c] = self._chart.plot(
                    times, self._data[c].to_numpy(), name=c, pen=chart_style.seriesPen(len(self._lines)))
                # FRZ-17: draw only what is in view, peak-downsampled to the
                # pixel width; the data (and Export Data) keep every point.
                self._lines[c].setClipToView(True)
                self._lines[c].setDownsampling(auto=True, method='peak')
                created = True
                if c in self._style.get('series', {}):
                    self._styleLine(c, self._lines[c])
            else:
                self._lines[c].setData(times, self._data[c].to_numpy())

        if created and self._style.get('series', self._style.get('legend')):
            self._refreshLegend()
        self._updateChart(1.0)
        if created and self.propertiesVisible():
            self._panel.refresh()

    def dataUpdated(self, data: pd.DataFrame):
        if data is None or data.empty:
            return
        self._data = data
        self._drawLines()

    def _onScroll(self, ev: QWheelEvent):
        angle = ev.angleDelta().y() / 8.0
        scale = np.power(1.05, -angle/15)  # 15 degree is usually one step on mouse wheel

        self._updateChart(scale)

    @qasync.asyncSlot()
    async def _onExportData(self):
        if self._data is None or self._data.empty:
            return

        # FA-RL9-6: the data is written to a file; the first column carries the
        # x axis' own name (a scatter plot or a histogram has no time step).
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getSaveFileName(
            self, self.tr('Export Chart Data'), 'chart_data.csv', self.tr('CSV (*.csv)'))
        if path:
            self._exportFrame().to_csv(path, index=False)

    def _exportFrame(self) -> 'pd.DataFrame':
        label = self._style.get('xLabel') or self._data.index.name or 'Time step'
        frame = self._data.reset_index()
        frame.columns = [label] + list(frame.columns[1:])
        return frame

    def _showContextMenu(self, position):
        menu = QMenu(self._chart)
        # Styling comes from the global themed QSS (QMenu rules).
        kind, name = self.hitTest(position)

        if kind in ('axis-x', 'axis-y'):
            axis = 'x' if kind == 'axis-x' else 'y'
            menu.addAction(self.tr('Edit axis...'), lambda: self._edit(kind))
            if axis == 'y':
                log = menu.addAction(self.tr('Log scale'))
                log.setCheckable(True)
                log.setChecked(self._logScale)
                log.toggled.connect(self.setLogY)
            menu.addAction(self.tr('Automatic range'), lambda: self.setAxisRange(axis))
            menu.addSeparator()
        elif kind == 'curve':
            menu.addAction(self.tr('Edit curve "{0}"...').format(name), lambda: self._edit(kind, name))
            menu.addAction(self.tr('Hide curve'), lambda: self.setSeriesProps(name, visible=False))
            menu.addSeparator()
        elif kind == 'legend':
            menu.addAction(self.tr('Edit legend...'), lambda: self._edit(kind))
            menu.addAction(self.tr('Hide legend'), lambda: self.setLegend(visible=False))
            menu.addSeparator()
        menu.addAction(self.tr('Properties...'), lambda: self.showProperties(not self.propertiesVisible()))
        menu.addSeparator()

        action = menu.addAction(self.tr('Export Data'))
        action.triggered.connect(self._onExportData)

        menu.exec(self._chart.mapToGlobal(position))

    def _updateChart(self, scale: float):
        if self._data is None or self._data.empty:
            return

        data = _finite(self._data)

        # FF-1114d: rows with no finite value at all (all NaN after _finite, e.g. the first update of a VoF
        # local-time-stepping case) have no valid index; there is nothing to place on the axis yet.
        first, last = data.first_valid_index(), data.last_valid_index()
        if first is None or last is None:
            return
        minTime = float(first)
        maxTime = float(last)

        dataWidth = maxTime - minTime

        # chartWidth is effective width for lines excluding side margins
        xRange, _ = self._chart.viewRange()
        margin = (xRange[1] - xRange[0]) * SIDE_MARGIN
        chartWidth = ((xRange[1] - xRange[0]) - 2 * margin)

        margin *= scale
        chartWidth *= scale

        if dataWidth < chartWidth:
            minX = minTime
            maxX = minX + chartWidth
        else:
            maxX = maxTime
            minX = maxTime - chartWidth

        left = minX - margin
        right = maxX + margin

        d = data[(data.index >= minX) & (data.index <= maxX)]
        if d.empty:
            return

        if self._logScale:
            positive = d[d > 0]
            minY = positive.min().min()
            maxY = positive.max().max()
            if pd.isna(minY) or pd.isna(maxY) or minY <= 0 or maxY <= 0:
                return

            # 10x margin in log scale. PLT-02: in float64, since a float32
            # denormal minimum (1e-45) divided by 10 is 0.0 in float32.
            bottom = float(minY) / 10
            top    = float(maxY) * 10
            if not (0 < bottom < math.inf and 0 < top < math.inf):
                return

            bottom = math.log10(bottom)
            top    = math.log10(top)
        else:
            minY = d.min().min()
            maxY = d.max().max()
            if pd.isna(minY) or pd.isna(maxY):
                return
            margin = (maxY - minY) * SIDE_MARGIN
            if margin < sys.float_info.epsilon:  # minY and maxY are almost same
                if minY == 0:
                    margin = 1
                else:
                    exponent = math.floor(math.log10(abs(minY)))
                    margin = 10**exponent

            bottom = minY - margin
            top = maxY + margin

        # A fixed range (properties panel) replaces the automatic one for that axis.
        fixedX, fixedY = self._style.get('xRange'), self._style.get('yRange')
        if fixedX:
            left, right = fixedX
        if fixedY:
            if self._logScale:
                bottom, top = (math.log10(max(v, sys.float_info.min)) for v in fixedY)
            else:
                bottom, top = fixedY

        self._chart.setRange(xRange=[left, right], yRange=[bottom, top])

    def clear(self):
        if self._chart:
            self._chart.onScroll.disconnect(self._onScroll)
            self._chartHost.layout().removeWidget(self._chart)
            self._chart.deleteLater()

        self._data = None
        self._lines = {}

        bg = _chartColor('chart.bg')
        fg = _chartColor('chart.fg')
        grid = _chartColor('chart.grid')

        self._chart = WheelPlotWidget(enableMenu=False, background=bg)

        self._chart.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._chart.customContextMenuRequested.connect(self._showContextMenu)

        plotItem: pg.PlotItem = self._chart.getPlotItem()

        plotItem.setAxisItems({
            'left': MajorOnlyAxisItem('left', textPen=fg, tickPen={'style': Qt.PenStyle.DashLine}),
            'bottom': MajorOnlyAxisItem('bottom', textPen=fg, tickPen={'style': Qt.PenStyle.DashLine})
        })
        font = QFont()
        font.setPointSize(chart_style.TICK_POINT_SIZE)
        plotItem.getAxis('left').setTickFont(font)
        plotItem.getAxis('bottom').setTickFont(font)

        plotItem.setMouseEnabled(False, False)
        plotItem.setDefaultPadding(0)  # Padding is handled manually to set it asymmetrically
        plotItem.getViewBox().setBorder(grid)
        plotItem.showGrid(True, True)
        plotItem.hideButtons()

        legend = pg.LegendItem(offset=(80, 10+30), horSpacing=5, **chart_style.legendKwargs())  # Chart Title has a height of 30
        legend.setZValue(1)  # Raise LegendItem over Grid (Z-Value of Grid is 0.5)
        legend.setParentItem(plotItem)

        plotItem.legend = legend

        self._chart.setLogMode(False, self._logScale)
        self._chart.setXRange(0, self._width)
        self._chart.onScroll.connect(self._onScroll)
        self._chart.doubleClicked.connect(self._onDoubleClick)

        self._chartHost.layout().addWidget(self._chart)
        self._applyChartStyle()
        if self._style.get('legend'):
            self._refreshLegend()


# --- App API (agent WID): every chart's context menu, wheel, double-click and Export Data
# as the widgets.chart operations. Each ChartWidget gets a serial id; the provider below
# (part ``chart_widgets``) acts on the live ones.
import itertools as _itertools
import logging as _logging
import weakref as _weakref

_chartLog = _logging.getLogger(__name__)
_charts: '_weakref.WeakValueDictionary[int, ChartWidget]' = _weakref.WeakValueDictionary()
_chartSerial = _itertools.count(1)


def _validChart(chart) -> bool:
    try:
        import shiboken6
        return shiboken6.isValid(chart)
    except Exception:  # noqa: BLE001 - not a Qt object: valid while referenced
        return True


class ChartWidgetsCommandHost:
    """The charts of the window, for the widgets.chart operations. Plain values in and
    out; refusals are command errors."""

    def alive(self) -> bool:
        return True

    def owns(self, obj) -> bool:
        cid = getattr(obj, '_commandChartId', None)
        return cid is not None and _charts.get(cid) is obj and _validChart(obj)

    def _get(self, chart: int) -> 'ChartWidget':
        w = _charts.get(chart)
        if w is None or not _validChart(w):
            from foamflow.commands.errors import NotFound
            raise NotFound(f'no chart {chart} (widgets.chart.list)', field='chart')
        return w

    @staticmethod
    def _hasData(w) -> bool:
        return w._data is not None and not w._data.empty

    def _summary(self, cid, w) -> dict:
        return {'chart': cid, 'title': w._style.get('title', w._title), 'shown': bool(w.isVisible()),
                'series': w.seriesNames(), 'has_data': self._hasData(w), 'log_y': bool(w._logScale),
                'properties_open': w.propertiesVisible()}

    def charts(self) -> list:
        return [self._summary(cid, w) for cid, w in sorted(_charts.items()) if _validChart(w)]

    def state(self, chart: int) -> dict:
        w = self._get(chart)
        out = self._summary(chart, w)
        legend = {'visible': True, 'position': 'top-left', 'orientation': 'vertical'}
        legend.update(w._style.get('legend', {}))
        has = self._hasData(w)
        out.update({'style': w.chartStyle(), 'series_props': {n: w.seriesProps(n) for n in w.seriesNames()},
                    'x_range': list(w.currentRange('x')) if has else None,
                    'y_range': list(w.currentRange('y')) if has else None, 'legend': legend})
        return out

    def setAxis(self, chart: int, axis: str, label=None, automatic=False, lo=None, hi=None) -> dict:
        w = self._get(chart)
        if label is not None:
            w.setAxisLabel(axis, label)
        if automatic:
            w.setAxisRange(axis)
        elif lo is not None:
            w.setAxisRange(axis, lo, hi)
        return self.state(chart)

    def setLogY(self, chart: int, on: bool) -> dict:
        self._get(chart).setLogY(bool(on))
        return self.state(chart)

    def setLegend(self, chart: int, visible=None, position=None, orientation=None) -> dict:
        self._get(chart).setLegend(visible=visible, position=position, orientation=orientation)
        return self.state(chart)

    @staticmethod
    def _series(w, name):
        if name not in w.seriesNames():
            from foamflow.commands.errors import NotFound
            raise NotFound(f'the chart has no series {name!r}', field='name')

    def setSeries(self, chart: int, name: str, **props) -> dict:
        w = self._get(chart)
        self._series(w, name)
        w.setSeriesProps(name, **props)
        return self.state(chart)

    def showProperties(self, chart: int, visible: bool, focus=None, series=None) -> dict:
        w = self._get(chart)
        if visible and focus:
            if focus == 'curve':
                self._series(w, series)
            w._editLocal(focus, series if focus == 'curve' else '')
        else:
            w.showProperties(bool(visible))
        return self.state(chart)

    def zoom(self, chart: int, notches: int) -> dict:
        w = self._get(chart)
        if not self._hasData(w):
            from foamflow.commands.errors import PreconditionFailed
            raise PreconditionFailed('the chart has no data yet', reason='no_data')
        w._updateChart(float(np.power(1.05, -float(notches))))
        return self.state(chart)

    def export(self, chart: int, path: str) -> dict:
        w = self._get(chart)
        if not self._hasData(w):
            from foamflow.commands.errors import PreconditionFailed
            raise PreconditionFailed('the chart has no data yet', reason='no_data')
        frame = w._exportFrame()
        frame.to_csv(path, index=False)
        return {'path': str(path), 'rows': int(len(frame)), 'columns': [str(c) for c in frame.columns]}


_chartHost = ChartWidgetsCommandHost()


def _viaChart(chart, op, params, local):
    from foamflow.commands.shell import host
    if host.attached('chart_widgets') is None:
        host.attach('chart_widgets', _chartHost)
    return host.via('chart_widgets', op, params, local, owner=chart, log=_chartLog)


def _chartInit(self, *args, **kwargs):
    _chartInitOld(self, *args, **kwargs)
    self._commandChartId = next(_chartSerial)
    _charts[self._commandChartId] = self


def _edit(self, kind: str, name: str = ''):
    _viaChart(self, 'widgets.chart.properties.show',
              {'chart': self._commandChartId, 'visible': True, 'focus': kind, 'series': name or None},
              lambda: self._editLocal(kind, name))


def _onScroll(self, ev: QWheelEvent):
    delta = ev.angleDelta().y()
    if delta == 0 or delta % 120:      # a touchpad's fraction of a notch: as before
        return self._onScrollLocal(ev)
    _viaChart(self, 'widgets.chart.zoom', {'chart': self._commandChartId, 'notches': delta // 120},
              lambda: self._onScrollLocal(ev))


async def _exportData(self):
    if self._data is None or self._data.empty:
        return
    from PySide6.QtWidgets import QFileDialog
    path, _ = QFileDialog.getSaveFileName(
        self, self.tr('Export Chart Data'), 'chart_data.csv', self.tr('CSV (*.csv)'))
    if path:
        _viaChart(self, 'widgets.chart.export', {'chart': self._commandChartId, 'path': path},
                  lambda: self._exportFrame().to_csv(path, index=False))


def _showContextMenu(self, position):
    """The context menu as before; each item runs its widgets.chart operation."""
    menu = QMenu(self._chart)
    kind, name = self.hitTest(position)
    cid = self._commandChartId

    def run(op, params, local):
        return lambda *_: _viaChart(self, op, dict(params, chart=cid), local)

    if kind in ('axis-x', 'axis-y'):
        axis = 'x' if kind == 'axis-x' else 'y'
        menu.addAction(self.tr('Edit axis...'), lambda: self._edit(kind))
        if axis == 'y':
            log = menu.addAction(self.tr('Log scale'))
            log.setCheckable(True)
            log.setChecked(self._logScale)
            log.toggled.connect(lambda on: _viaChart(self, 'widgets.chart.log.set', {'chart': cid, 'on': bool(on)},
                                                     lambda: self.setLogY(on)))
        menu.addAction(self.tr('Automatic range'),
                       run('widgets.chart.axis.set', {'axis': axis, 'automatic': True},
                           lambda: self.setAxisRange(axis)))
        menu.addSeparator()
    elif kind == 'curve':
        menu.addAction(self.tr('Edit curve "{0}"...').format(name), lambda: self._edit(kind, name))
        menu.addAction(self.tr('Hide curve'),
                       run('widgets.chart.series.set', {'name': name, 'visible': False},
                           lambda: self.setSeriesProps(name, visible=False)))
        menu.addSeparator()
    elif kind == 'legend':
        menu.addAction(self.tr('Edit legend...'), lambda: self._edit(kind))
        menu.addAction(self.tr('Hide legend'),
                       run('widgets.chart.legend.set', {'visible': False}, lambda: self.setLegend(visible=False)))
        menu.addSeparator()
    menu.addAction(self.tr('Properties...'),
                   lambda: _viaChart(self, 'widgets.chart.properties.show',
                                     {'chart': cid, 'visible': not self.propertiesVisible()},
                                     lambda: self.showProperties(not self.propertiesVisible())))
    menu.addSeparator()

    action = menu.addAction(self.tr('Export Data'))
    action.triggered.connect(self._onExportData)

    menu.exec(self._chart.mapToGlobal(position))


_chartInitOld = ChartWidget.__init__
_exportData.__name__ = '_onExportData'
_exportData.__qualname__ = 'ChartWidget._onExportData'
for _slot, _new in (('_edit', _edit), ('_onScroll', _onScroll), ('_onExportData', qasync.asyncSlot()(_exportData)),
                    ('_showContextMenu', _showContextMenu)):
    _old = getattr(ChartWidget, _slot)
    setattr(ChartWidget, _slot + 'Local', _old)
    if _slot != '_onExportData':
        _new.__name__ = _slot
        _new.__qualname__ = 'ChartWidget.' + _slot
        _new.__wrapped__ = _old
    setattr(ChartWidget, _slot, _new)
_chartInit.__name__ = '__init__'
_chartInit.__qualname__ = 'ChartWidget.__init__'
_chartInit.__wrapped__ = _chartInitOld
ChartWidget.__init__ = _chartInit
del _slot, _new, _old


def _attachChartHost():
    from foamflow.commands.shell import host
    host.attach('chart_widgets', _chartHost)


_attachChartHost()


# FF-0259 (owner's decision 2026-11-19): every chart has a stable id, given once and
# never again (foamflow/base/plot/chart_ids.py), shown in its properties panel and
# used by the API to name it. The owner of a chart that shows a stored thing names
# it (``setChartKey``: residuals, a monitor, a Results plot); the same thing has the
# same id after a reopen. ``_commandChartId`` (the serial of this window) is kept:
# a recorded call that names a chart by its serial still reaches it.
def _projectToken():
    from foamflow.coredb import coredb
    return id(coredb.CoreDB()) if coredb.loaded() else None


def chartId(self) -> str:
    """The stable id of this chart (``chart-<n>``)."""
    from foamflow.base.plot import chart_ids
    key = getattr(self, '_chartKey', None)
    token = _projectToken()
    cached = getattr(self, '_chartIdCache', None)
    if cached is not None and cached[0] == token and cached[1] == key:
        return cached[2]
    cid = chart_ids.id_for(key)
    self._chartIdCache = (token, key, cid)
    panel = getattr(self, '_panel', None)
    label = getattr(panel, 'chartIdLabel', None)
    if label is not None:
        label.setText(cid)
    return cid


def setChartKey(self, key) -> str:
    """Name what this chart shows (its id follows the key); answers the id."""
    self._chartKey = str(key) if key else None
    return chartId(self)


ChartWidget.chartId = chartId
ChartWidget.setChartKey = setChartKey
_propertiesPanelWithoutId = ChartWidget.propertiesPanel


def propertiesPanel(self):
    """The properties panel, with the "Chart id" row at its top (FF-0259)."""
    panel = _propertiesPanelWithoutId(self)
    if getattr(panel, 'chartIdLabel', None) is None:
        from foamflow.view.results.plots.chart_properties import addChartIdRow
        addChartIdRow(panel, self)
    return panel


propertiesPanel.__wrapped__ = _propertiesPanelWithoutId
ChartWidget.propertiesPanel = propertiesPanel


def _resolveChart(chart):
    """The live chart named ``chart``: its stable id, or its serial in this window."""
    if isinstance(chart, str) and chart.isdigit():           # an old serial, passed on as text
        return _charts.get(int(chart))
    if isinstance(chart, str):
        found = [(cid, w) for cid, w in sorted(_charts.items()) if _validChart(w) and w.chartId() == chart]
        return found[-1][1] if found else None
    return _charts.get(chart)


_hostGetSerial = ChartWidgetsCommandHost._get
_hostSummarySerial = ChartWidgetsCommandHost._summary


def _hostGet(self, chart):
    w = _resolveChart(chart)
    if w is None or not _validChart(w):
        from foamflow.commands.errors import NotFound
        raise NotFound(f'no chart {chart} (widgets.chart.list)', field='chart')
    return w


def _hostSummary(self, cid, w) -> dict:
    out = _hostSummarySerial(self, cid, w)
    out['serial'] = out['chart']
    out['chart'] = w.chartId()
    return out


def _hostState(self, chart) -> dict:
    w = self._get(chart)
    return _hostStateSerial(self, w._commandChartId)


_hostStateSerial = ChartWidgetsCommandHost.state
for _name, _fn in (('_get', _hostGet), ('_summary', _hostSummary), ('state', _hostState)):
    _fn.__name__ = _name
    _fn.__qualname__ = 'ChartWidgetsCommandHost.' + _name
    _fn.__wrapped__ = getattr(ChartWidgetsCommandHost, _name)
    setattr(ChartWidgetsCommandHost, _name, _fn)
del _name, _fn


# ==== step 4 S5 tail block (FF-0415, FF-0418, FF-0419) ===================================================
# Appended so no register-cited line above moves. Each slot keeps the one it replaces as ``__wrapped__``.
from PySide6.QtWidgets import QMenu as _QtMenu, QMessageBox as _QMessageBox  # noqa: E402

NO_DATA_TO_EXPORT = 'The chart has no data to export yet.'


def _noDataToExport(self) -> bool:
    """FF-0415: Export Data on a chart with no data says so (it returned silently)."""
    if self._data is not None and not self._data.empty:
        return False
    _QMessageBox.information(self, self.tr('Export Data'), self.tr(NO_DATA_TO_EXPORT))
    return True


def _exportGuarded(raw):
    """The Export Data coroutine *raw*, after the no-data message."""
    async def onExportData(self):
        if _noDataToExport(self):
            return None
        return await raw(self)
    onExportData.__name__ = '_onExportData'
    onExportData.__qualname__ = 'ChartWidget._onExportData'
    onExportData.__wrapped__ = raw
    return onExportData


ChartWidget._onExportData = qasync.asyncSlot()(_exportGuarded(ChartWidget._onExportData.__wrapped__))
ChartWidget._onExportDataLocal = qasync.asyncSlot()(_exportGuarded(ChartWidget._onExportDataLocal.__wrapped__))

WHEEL_NOTCH = 120          # angleDelta units of one mouse-wheel notch (Qt: 15 degrees, 1/8 degree units)


def _onScrollAccumulated(self, ev: QWheelEvent):
    """FF-0418: a touchpad's fractions of a notch add up; every whole notch reached runs
    widgets.chart.zoom and the remainder waits for the next event (a turn the other way
    starts afresh). A mouse wheel's whole notches zoom at once, as before."""
    delta = ev.angleDelta().y()
    if delta == 0:
        return None
    rest = getattr(self, '_wheelRemainder', 0)
    if rest and (rest > 0) != (delta > 0):
        rest = 0
    rest += delta
    notches = int(rest / WHEEL_NOTCH)              # toward zero: -150 is one notch out, 30 left over
    self._wheelRemainder = rest - notches * WHEEL_NOTCH
    if not notches:
        return None
    return _viaChart(self, 'widgets.chart.zoom', {'chart': self._commandChartId, 'notches': notches},
                     lambda: self._updateChart(float(np.power(1.05, -float(notches)))))


_onScrollAccumulated.__name__ = '_onScroll'
_onScrollAccumulated.__qualname__ = 'ChartWidget._onScroll'
_onScrollAccumulated.__wrapped__ = ChartWidget._onScroll
ChartWidget._onScroll = _onScrollAccumulated


def _cppIds(widget) -> set:
    import shiboken6
    return {shiboken6.getCppPointer(m)[0]
            for m in widget.findChildren(_QtMenu, options=Qt.FindChildOption.FindDirectChildrenOnly)}


def _menuDeletedAfter(old):
    """FF-0419: the context menu *old* builds (a QMenu parented to the chart) is deleted once it
    closes, with its actions and the lambdas they hold; it was kept alive with the chart."""
    def showContextMenu(self, position):
        import shiboken6
        before = _cppIds(self._chart)
        try:
            return old(self, position)
        finally:
            for menu in self._chart.findChildren(_QtMenu, options=Qt.FindChildOption.FindDirectChildrenOnly):
                if shiboken6.getCppPointer(menu)[0] not in before:
                    menu.deleteLater()
    showContextMenu.__name__ = old.__name__
    showContextMenu.__qualname__ = old.__qualname__
    showContextMenu.__wrapped__ = old
    return showContextMenu


ChartWidget._showContextMenu = _menuDeletedAfter(ChartWidget._showContextMenu)
ChartWidget._showContextMenuLocal = _menuDeletedAfter(ChartWidget._showContextMenuLocal)
# ==== end of the step 4 S5 tail block ====================================================================


# ==== R11.26 plots (RG-44, RG-48, RG-75): what a plot says about its own chart ===========================
# ``setLook`` gives the chart the axis titles, the bars and the log axis its plot has. They are not user
# edits: they are not in ``chartStyle()``, so they are not saved, and a title typed in the properties
# panel (or saved with the plot) wins. A chart that is given no look is drawn as before.
def _setLook(self, **look) -> None:
    """``xLabel`` / ``yLabel`` (axis titles), ``bars``, ``logX``, ``reverseX``, ``grid``, ``picture``."""
    self._look = {k: v for k, v in look.items() if v not in (None, '')}
    self._applyChartStyle()
    if self._data is not None and not self._data.empty:
        self._drawLines()


def _lookOf(self) -> dict:
    return dict(getattr(self, '_look', None) or {})


def _axisTitle(self, axis: str) -> str:
    """The title of ``axis`` as drawn: the user's own, else the plot's."""
    return str(self._style.get(axis + 'Label') or _lookOf(self).get(axis + 'Label') or '')


_applyChartStyleTyped = ChartWidget._applyChartStyle


def _applyChartStyleWithLook(self):
    _applyChartStyleTyped(self)
    for axis, name in (('x', 'bottom'), ('y', 'left')):
        if not self._style.get(axis + 'Label') and _lookOf(self).get(axis + 'Label'):
            item = self._chart.getPlotItem().getAxis(name)
            item.setLabel(_lookOf(self)[axis + 'Label'], color=_chartColor('chart.fg'))
            item.showLabel(True)


_applyChartStyleWithLook.__wrapped__ = _applyChartStyleTyped
ChartWidget._applyChartStyle = _applyChartStyleWithLook
_drawLinesOnly = ChartWidget._drawLines


def _drawLinesOrBars(self):
    _drawLinesOnly(self)
    if not _lookOf(self).get('bars') or self._data is None:
        return
    x = self._data.index.to_numpy()
    for name, line in self._lines.items():
        if name in self._data.columns:
            line.setData(*chart_style.barOutline(x, self._data[name].to_numpy()))
            fill = pg.mkColor(self.seriesProps(name)['color'])
            fill.setAlpha(90)
            line.setFillLevel(0.0)
            line.setFillBrush(fill)
    self._updateChart(1.0)


_drawLinesOrBars.__wrapped__ = _drawLinesOnly
ChartWidget._drawLines = _drawLinesOrBars
_updateChartLines = ChartWidget._updateChart


def _updateChartWithBars(self, scale: float):
    """Bars stand on zero: the Y range that fits the values alone cut their feet off."""
    _updateChartLines(self, scale)
    if not _lookOf(self).get('bars') or self._logScale or self._style.get('yRange'):
        return
    lo, hi = self._chart.viewRange()[1]
    if lo > 0 or hi < 0:
        self._chart.setYRange(min(lo, 0.0), max(hi, 0.0))


_updateChartWithBars.__wrapped__ = _updateChartLines
ChartWidget._updateChart = _updateChartWithBars
ChartWidget.setLook = _setLook
ChartWidget.look = _lookOf
ChartWidget.axisTitle = _axisTitle
# ==== end of the R11.26 plots block ======================================================================
