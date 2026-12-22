#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""GH S16 (LOOK-18): one style for every pyqtgraph chart in the GUI.

* series colours: the colour-blind-safe cycle of ``base/plot/chart_palette``,
  in the variant of the current theme;
* background, axes, ticks, labels, title, grid and legend: the theme's
  ``chart.bg`` / ``chart.fg`` / ``chart.grid`` tokens;
* line width and marker size: ``LINE_WIDTH`` / ``MARKER_SIZE``;
* re-style on a theme change: ``bindChart(owner, restyle)``.

A chart widget asks this module for every colour it draws; none keeps its own
list.
"""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QObject

from foamflow.base.plot import chart_palette
from foamflow.base.plot.chart_palette import LINE_WIDTH, MARKER_SIZE  # noqa: F401
from foamflow.view.theming.live import onThemeChanged
from foamflow.view.theming.theme_manager import themeManager

TITLE_SIZE = '12pt'
LABEL_SIZE = '10pt'
TICK_POINT_SIZE = 10

_FALLBACK = {'chart.bg': '#ffffff', 'chart.fg': '#1c1e21', 'chart.grid': '#dfe3e8'}


def themeName() -> str:
    """'light' or 'dark' (light before the theme is set up, as in tests)."""
    tokens = themeManager.tokens()
    return 'dark' if tokens is not None and tokens.name == 'dark' else 'light'


def chartColor(key: str) -> str:
    """A theme token as hex; the light chart colours before the theme is set up."""
    tokens = themeManager.tokens()
    if tokens is not None:
        return tokens.color(key)
    return _FALLBACK.get(key) or chart_palette.themeColours('light').get(key, '#000000')


def seriesColors(theme: str | None = None) -> tuple:
    return chart_palette.seriesColours(theme or themeName())


def seriesColor(index: int, theme: str | None = None) -> str:
    return chart_palette.seriesColour(index, theme or themeName())


def seriesStyle(index: int, theme: str | None = None) -> str:
    """'solid', then 'dash', 'dashdot', 'dot' once the colours repeat."""
    return chart_palette.seriesStyle(index, theme or themeName())


PEN_STYLES = {'solid': 'SolidLine', 'dash': 'DashLine', 'dashdot': 'DashDotLine', 'dot': 'DotLine'}


def referenceColor() -> str:
    """Measured / reference points drawn under a fitted series (muted text)."""
    tokens = themeManager.tokens()
    return tokens.color('text.muted') if tokens is not None else '#525b66'


def seriesPen(index: int, width: float = LINE_WIDTH, style=None):
    """Pen of series ``index``: its cycle colour; dashed once the colours repeat."""
    import pyqtgraph as pg
    from PySide6.QtCore import Qt
    if style is None:
        style = getattr(Qt.PenStyle, PEN_STYLES[seriesStyle(index)])
    return pg.mkPen(color=seriesColor(index), width=width, style=style)


def legendKwargs() -> dict:
    """Keyword arguments for ``pg.LegendItem`` / ``PlotItem.addLegend``."""
    return {'labelTextColor': chartColor('chart.fg'), 'labelTextSize': LABEL_SIZE,
            'pen': chartColor('chart.grid'), 'brush': chartColor('chart.bg')}


def stylePlotWidget(widget, *, title: str | None = None, xLabel: str | None = None,
                    yLabel: str | None = None, grid: bool = True,
                    gridAlpha: float | None = None) -> None:
    """Background, axes, tick text, labels, title, grid and legend of a
    ``pg.PlotWidget`` from the current theme.  Safe to call again."""
    import pyqtgraph as pg
    from PySide6.QtGui import QFont
    bg, fg, gridColour = chartColor('chart.bg'), chartColor('chart.fg'), chartColor('chart.grid')
    widget.setBackground(bg)
    plotItem = widget.getPlotItem()
    font = QFont()
    font.setPointSize(TICK_POINT_SIZE)
    for name in ('left', 'bottom'):
        axis = plotItem.getAxis(name)
        axis.setPen(pg.mkPen(color=gridColour))
        axis.setTickPen(pg.mkPen(color=gridColour))
        axis.setTextPen(pg.mkPen(color=fg))
        axis.setTickFont(font)
    if title is not None:
        plotItem.setTitle(title, color=fg, size=TITLE_SIZE)
    if xLabel is not None:
        plotItem.setLabel('bottom', xLabel, color=fg)
    if yLabel is not None:
        plotItem.setLabel('left', yLabel, color=fg)
    plotItem.getViewBox().setBorder(gridColour)
    if grid:
        plotItem.showGrid(True, True, alpha=gridAlpha)
    styleLegend(plotItem.legend)


def styleLegend(legend) -> None:
    if legend is None:
        return
    import pyqtgraph as pg
    kwargs = legendKwargs()
    legend.setPen(pg.mkPen(kwargs['pen']))
    legend.setBrush(pg.mkBrush(kwargs['brush']))
    legend.setLabelTextColor(kwargs['labelTextColor'])
    legend.setLabelTextSize(kwargs['labelTextSize'])


def bindChart(owner: QObject, restyle: Callable[[], None], *, runNow: bool = True) -> None:
    """``restyle()`` now (unless ``runNow`` is False) and on every theme change
    while ``owner`` lives."""
    onThemeChanged(owner, restyle, runNow=runNow)


def barOutline(xs, ys):
    """RG-75: bars (one per finite value, centred on its x) as one polyline from zero
    up, over and down again, so a histogram is drawn as bars by whatever draws lines."""
    import numpy as np
    x, y = np.asarray(xs, dtype=float), np.asarray(ys, dtype=float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    if not x.size:
        return x, y
    order = np.argsort(x, kind='stable')
    x, y = x[order], y[order]
    gaps = np.diff(x)
    gaps = gaps[gaps > 0]
    half = 0.5 * float(gaps.min()) if gaps.size else 0.5
    zero = np.zeros_like(y)
    return (np.column_stack((x - half, x - half, x + half, x + half)).ravel(),
            np.column_stack((zero, y, y, zero)).ravel())
