#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""GH S16 (LOOK-18): the one series palette and line rules for every chart.

Qt-free, so the headless plot export (``services/results_api/_plot_frames``)
and the GUI charts (``foamflow.view.theming.chart_style``) draw the same
colours.

The cycle is Okabe-Ito (colour-blind safe), with one variant per theme so
every colour keeps at least 3:1 contrast against that theme's ``chart.bg``
(WCAG 1.4.11 for graphics) and the colours stay apart under a deuteranopia
simulation.  The light variant swaps the pale Okabe-Ito members (orange, sky
blue, yellow) for dark shades of the same hues; the dark variant swaps black
for a light grey.  After the cycle the colours repeat with a dashed line
(``plot_charts.lineStyle``).

Axis, grid, legend and title colours are not here: they are the theme's
``chart.fg`` / ``chart.grid`` / ``chart.bg`` tokens.
"""
from __future__ import annotations

import json
import logging

logger = logging.getLogger(__name__)

# Okabe-Ito order: blue, vermillion, bluish green, reddish purple, then the rest.
# The light cycle is shorter: on white only these six stay both dark enough for
# 3:1 and far enough apart; more series repeat them dashed.
SERIES_LIGHT = ('#0072B2', '#D55E00', '#009E73', '#CC79A7', '#000000', '#5C5300')
SERIES_DARK = ('#56B4E9', '#E69F00', '#009E73', '#CC79A7', '#F0E442', '#D55E00', '#E0E0E0')
_SERIES = {'light': SERIES_LIGHT, 'dark': SERIES_DARK}
# line style of each round of the cycle (keys of chart_wigdet.LINE_STYLES)
ROUND_STYLES = ('solid', 'dash', 'dashdot', 'dot')

LINE_WIDTH = 2          # px, GUI charts
MARKER_SIZE = 6         # px, GUI charts
MPL_LINE_WIDTH = 1.5    # pt, exported / previewed matplotlib figures


def seriesColours(theme: str = 'light') -> tuple:
    """The series cycle for ``theme`` ('light' or 'dark'; anything else: light)."""
    return _SERIES.get(theme, SERIES_LIGHT)


def seriesColour(index: int, theme: str = 'light') -> str:
    colours = seriesColours(theme)
    return colours[int(index) % len(colours)]


def seriesStyle(index: int, theme: str = 'light') -> str:
    """'solid' for the first round of the cycle, then 'dash', 'dashdot', 'dot',
    so no two series look alike (the colours repeat, the line style does not)."""
    rounds = int(index) // len(seriesColours(theme))
    return ROUND_STYLES[rounds % len(ROUND_STYLES)]


def themeColours(theme: str = 'light') -> dict:
    """``chart.bg`` / ``chart.fg`` / ``chart.grid`` of a theme file, read without Qt."""
    fallback = {'chart.bg': '#ffffff', 'chart.fg': '#1c1e21', 'chart.grid': '#dfe3e8'}
    try:
        from resources import resource
        with open(resource.file(f'theme/{theme}.json'), encoding='utf-8') as f:
            colours = json.load(f).get('color', {})
    except (OSError, ValueError):
        logger.warning('theme %r unreadable: default chart colours', theme, exc_info=True)
        return fallback
    return {key: colours.get(key, value) for key, value in fallback.items()}


def styleMplAxes(ax, theme: str = 'light') -> None:
    """Axis, tick, grid and legend colours of a matplotlib ``ax`` from ``theme``'s
    chart tokens (figures are drawn on white paper, hence the light default)."""
    c = themeColours(theme)
    ax.set_facecolor(c['chart.bg'])
    ax.figure.set_facecolor(c['chart.bg'])
    for spine in ax.spines.values():
        spine.set_color(c['chart.fg'])
    # grid_color reaches ticks made later too, and does not switch the grid on
    ax.tick_params(which='both', colors=c['chart.fg'], grid_color=c['chart.grid'])
    ax.xaxis.label.set_color(c['chart.fg'])
    ax.yaxis.label.set_color(c['chart.fg'])
    ax.title.set_color(c['chart.fg'])
    legend = ax.get_legend()
    if legend is not None:
        legend.get_frame().set_edgecolor(c['chart.grid'])
        legend.get_frame().set_facecolor(c['chart.bg'])
        for text in legend.get_texts():
            text.set_color(c['chart.fg'])
