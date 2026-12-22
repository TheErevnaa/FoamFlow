#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Results > Plots: chart kinds and axis controls on the matplotlib figure (P4).

``build(data, spec, xyBuilder)`` draws ``data`` as ``spec.extra['chart']``:

    xy     ``xyBuilder`` (the existing line / marker figure), then the axis
           controls (PLOT-10 / PLOT-11)
    bar    grouped bars, one group per X value (PLOT-22)
    pie    the first series: one wedge per X value, the smallest grouped as
           "other" past 12 wedges; negative values refused (PLOT-22)
    box    one box per series: the spread of its values (PLOT-22)
    polar  X is the angle in degrees, the series value the radius; the radial
           origin, zero direction and sense come from the options (PLOT-23)

Keys this module reads from ``extra`` (``plot_chart_options.chartExtra``):
logX, xTitle, xFormat, yFormat, decimals, font, tickSize, ticks, tickDir,
minorTicks, chart, polarR0, polarZero, polarClockwise.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from foamflow.base.plot import chart_palette

PIE_MAX_WEDGES = 12
COLOURS = chart_palette.seriesColours('light')   # LOOK-18: the shared series cycle


def _colours():
    return COLOURS


LEGEND_INSIDE_MAX = 4      # more series than this: the legend would sit on the curves
DASHES = ('-', '--', '-.', ':')


def lineStyle(i: int, ncolours: int = len(COLOURS)) -> str:
    """R5-PLOT-03: the colours repeat after ``ncolours`` series; the next round
    is dashed, then dash-dot, then dotted, so no two series look alike."""
    return DASHES[(int(i) // max(1, int(ncolours))) % len(DASHES)]


def legendWhere(where, nSeries: int) -> str:
    """R5-PLOT-03: 'inside' with many series covers the curves (``loc='best'``
    has nowhere free); draw it outside then.  An explicit choice is kept."""
    where = where or 'inside'
    if where == 'inside' and nSeries > LEGEND_INSIDE_MAX:
        return 'outside'
    return where


def autoYLabel(data, extra=None) -> str:
    """R5-PLOT-03: the Y axis title when the user typed none.  One series: its
    name.  Several: the quantity they share (names without the `` @ t=...``
    suffix), else the first few names, else a count; ``extra['yUnits']`` is
    appended as ``[units]`` when it is known."""
    extra = extra or {}
    names = [str(c) for c in data.columns]
    bases = list(dict.fromkeys(n.split(' @ ')[0] for n in names))
    if len(names) == 1:
        text = names[0]
    elif len(bases) == 1:
        text = bases[0]
    elif len(bases) <= 3 and len(', '.join(bases)) <= 44:
        text = ', '.join(bases)
    else:
        text = f'{bases[0]}, {bases[1]} and {len(bases) - 2} more'     # RG-77: "5 series" names nothing
    units = str(extra.get('yUnits') or '').strip()
    return f'{text} [{units}]' if units and units != '-' else text


def numberFormatter(kind: str, decimals: int):
    """A matplotlib tick formatter for ``kind`` (auto -> None, keep the default)."""
    from matplotlib.ticker import EngFormatter, FuncFormatter
    n = max(0, int(decimals))
    if kind == 'fixed':
        return FuncFormatter(lambda v, _pos: f'{v:.{n}f}')
    if kind == 'sci':
        return FuncFormatter(lambda v, _pos: f'{v:.{n}e}')
    if kind == 'eng':
        return EngFormatter(places=n)
    return None


def _fontSize(spec):
    return (spec.extra or {}).get('fontSize', 11)


_LOG_SCALES = ('log', 'symlog')     # axes whose own locator a MaxNLocator / AutoMinorLocator would replace


def applyAxes(ax, extra: dict, size: int = 11, polar: bool = False):
    """Log X, X title, number formats, font family and tick control on ``ax``.
    A polar axis (or a box plot's category axis, ``extra['_categoryX']``) keeps
    its own X axis."""
    from matplotlib.ticker import AutoMinorLocator, MaxNLocator
    polar = polar or bool(extra.get('_categoryX'))
    if extra.get('logX') and not polar:
        xs = [x for line in ax.get_lines() for x in np.asarray(line.get_xdata(), dtype=float)]
        # T3-34: bars are patches, not lines; check each bar's centre too
        xs += [p.get_x() + p.get_width() / 2.0 for p in ax.patches if hasattr(p, 'get_width')]
        if xs and min(xs) <= 0:
            raise ValueError('Log X needs every X value to be positive '
                             f'(the smallest is {min(xs):g})')
        ax.set_xscale('log')
    if extra.get('xTitle') and not polar:
        ax.set_xlabel(extra['xTitle'])
    fmtX = numberFormatter(extra.get('xFormat', 'auto'), extra.get('decimals', 3))
    fmtY = numberFormatter(extra.get('yFormat', 'auto'), extra.get('decimals', 3))
    if fmtX is not None and not polar:
        ax.xaxis.set_major_formatter(fmtX)
    if fmtY is not None:
        ax.yaxis.set_major_formatter(fmtY)
    ticks = int(extra.get('ticks', 0) or 0)
    if ticks > 0:
        if not (extra.get('logX') or polar):
            ax.xaxis.set_major_locator(MaxNLocator(nbins=ticks))
        if ax.get_yscale() not in _LOG_SCALES:      # FF-0822: a symlog axis keeps its own locator too
            ax.yaxis.set_major_locator(MaxNLocator(nbins=ticks))
    if extra.get('minorTicks') and not polar:
        if ax.get_xscale() not in _LOG_SCALES:
            ax.xaxis.set_minor_locator(AutoMinorLocator())
        if ax.get_yscale() not in _LOG_SCALES:
            ax.yaxis.set_minor_locator(AutoMinorLocator())
    tickSize = int(extra.get('tickSize', 0) or 0) or size
    ax.tick_params(axis='both', which='both', direction=extra.get('tickDir', 'out') or 'out',
                   labelsize=tickSize)
    family = extra.get('font') or ''
    if family:
        texts = [ax.xaxis.label, ax.yaxis.label, ax.title]
        texts += ax.get_xticklabels() + ax.get_yticklabels()
        if ax.get_legend() is not None:
            texts += ax.get_legend().get_texts()
        for text in texts:
            text.set_family(family)
    return ax


def _finite(series):
    ys = pd.to_numeric(series, errors='coerce')
    return ys[np.isfinite(ys.to_numpy(dtype=float))]


def _figure(spec, polar=False):
    from matplotlib.figure import Figure
    dpi = 100
    fig = Figure(figsize=(spec.widthPx / dpi, spec.heightPx / dpi), dpi=dpi)
    ax = fig.add_subplot(projection='polar' if polar else None)
    return fig, ax


def _decorate(fig, ax, data, spec, xLabel=True):
    extra = spec.extra or {}
    size = _fontSize(spec)
    if xLabel:
        ax.set_xlabel(str(extra.get('xLabel') or data.index.name or ''), fontsize=size)
    if extra.get('yLabel') or len(data.columns) > 0:
        ax.set_ylabel(str(extra.get('yLabel') or autoYLabel(data, extra)), fontsize=size)
    if spec.title:
        ax.set_title(spec.title, fontsize=size)
    ax.grid(bool(extra.get('grid', True)))
    where = legendWhere(extra.get('legendLoc', 'inside'), len(data.columns))
    if spec.legend and where != 'off' and len(data.columns) > 0:
        if where == 'outside':
            ax.legend(loc='upper left', bbox_to_anchor=(1.02, 1.0), borderaxespad=0.0, fontsize=size)
        else:
            ax.legend(loc='best', fontsize=size)
    chart_palette.styleMplAxes(ax)   # LOOK-18: axis, grid and legend colours from the chart tokens


def barFigure(data: pd.DataFrame, spec):
    fig, ax = _figure(spec)
    colours = _colours()
    x = pd.to_numeric(pd.Series(data.index), errors='coerce').to_numpy(dtype=float)
    numeric = np.isfinite(x).all() and len(x) > 0
    positions = x if numeric else np.arange(len(data.index), dtype=float)
    gaps = np.diff(np.unique(positions))
    step = float(gaps.min()) if gaps.size else 1.0
    n = max(1, len(data.columns))
    width = 0.8 * step / n
    for i, column in enumerate(data.columns):
        ys = pd.to_numeric(data[column], errors='coerce').to_numpy(dtype=float)
        ok = np.isfinite(ys)
        ax.bar(positions[ok] + (i - (n - 1) / 2) * width, ys[ok], width=width,
               color=colours[i % len(colours)], label=str(column))
    if not numeric:
        ax.set_xticks(positions, [str(v) for v in data.index])
        ax._ffCategoryX = True
    _decorate(fig, ax, data, spec)
    return fig, ax


def pieFigure(data: pd.DataFrame, spec):
    if len(data.columns) == 0:
        raise ValueError('Nothing to draw: the plot has no series')
    column = data.columns[0]
    ys = _finite(data[column])
    if ys.empty:
        raise ValueError(f'Pie: "{column}" has no finite values')
    if (ys < 0).any():
        raise ValueError(f'Pie: "{column}" has negative values; a pie needs values ≥ 0')
    if float(ys.sum()) <= 0:
        raise ValueError(f'Pie: "{column}" adds up to zero')
    labels = [f'{v:g}' if isinstance(v, (int, float, np.floating)) else str(v) for v in ys.index]
    values = ys.to_numpy(dtype=float)
    if len(values) > PIE_MAX_WEDGES:
        order = np.argsort(values)[::-1]
        keep = order[:PIE_MAX_WEDGES - 1]
        rest = float(values[order[PIE_MAX_WEDGES - 1:]].sum())
        labels = [labels[i] for i in keep] + ['other']
        values = np.append(values[keep], rest)
    fig, ax = _figure(spec)
    colours = _colours()
    ax.pie(values, labels=labels, autopct='%1.1f%%',
           colors=[colours[i % len(colours)] for i in range(len(values))],
           textprops={'fontsize': _fontSize(spec)})
    ax.set_title(spec.title or str(column), fontsize=_fontSize(spec))
    ax.axis('equal')
    return fig, ax


def boxFigure(data: pd.DataFrame, spec):
    fig, ax = _figure(spec)
    values = [_finite(data[c]).to_numpy(dtype=float) for c in data.columns]
    keep = [(str(c), v) for c, v in zip(data.columns, values) if v.size]
    if not keep:
        raise ValueError('Box plot: no series has a finite value')
    parts = ax.boxplot([v for _c, v in keep], patch_artist=True, showmeans=True)
    ax.set_xticks(range(1, len(keep) + 1), [c for c, _v in keep])
    if len(keep) > 4:   # R5-PLOT-03: long series names overprint each other flat
        ax.tick_params(axis='x', labelrotation=60)
        for lab in ax.get_xticklabels():
            lab.set_horizontalalignment('right')
        ax.figure.subplots_adjust(bottom=0.34, left=0.14)
    colours = _colours()
    for i, patch in enumerate(parts['boxes']):
        patch.set_facecolor(colours[i % len(colours)])
        patch.set_alpha(0.45)
    extra = spec.extra or {}
    ax.set_ylabel(str(extra.get('yLabel') or autoYLabel(data, extra)), fontsize=_fontSize(spec))
    if not ax.get_xlabel():
        ax.set_xlabel(str(extra.get('xTitle') or 'series'), fontsize=_fontSize(spec))
    if spec.title:
        ax.set_title(spec.title, fontsize=_fontSize(spec))
    ax.grid(bool(extra.get('grid', True)), axis='y')
    return fig, ax


def polarFigure(data: pd.DataFrame, spec):
    extra = spec.extra or {}
    fig, ax = _figure(spec, polar=True)
    colours = _colours()
    theta = np.deg2rad(pd.to_numeric(pd.Series(data.index), errors='coerce').to_numpy(dtype=float))
    if not np.isfinite(theta).any():
        raise ValueError('Polar: the X values are not numbers (the angle in degrees)')
    for i, column in enumerate(data.columns):
        r = pd.to_numeric(data[column], errors='coerce').to_numpy(dtype=float)
        ok = np.isfinite(r) & np.isfinite(theta)
        order = np.argsort(theta[ok], kind='stable')
        ax.plot(theta[ok][order], r[ok][order], color=colours[i % len(colours)],
                linestyle=lineStyle(i, len(colours)),
                linewidth=extra.get('lineWidth', 1.5), marker=extra.get('marker') or None,
                label=str(column))
    ax.set_theta_zero_location(extra.get('polarZero', 'E') or 'E')
    ax.set_theta_direction(-1 if extra.get('polarClockwise') else 1)
    if extra.get('polarR0') is not None:
        ax.set_rorigin(float(extra['polarR0']))
        ax.set_rmin(float(extra['polarR0']))
    yr = extra.get('yRange')
    if yr:
        ax.set_ylim(bottom=yr[0], top=yr[1])
    if extra.get('logY'):
        ax.set_rscale('symlog')
    _decorate(fig, ax, data, spec, xLabel=False)
    return fig, ax


_BUILDERS = {'bar': barFigure, 'pie': pieFigure, 'box': boxFigure, 'polar': polarFigure}


def build(data: pd.DataFrame, spec, xyBuilder):
    """The figure for ``spec.extra['chart']`` (see the module docstring)."""
    extra = spec.extra or {}
    chart = extra.get('chart', 'xy') or 'xy'
    size = _fontSize(spec)
    if chart == 'xy' or chart not in _BUILDERS:
        fig = xyBuilder(data, spec)
        if fig.axes:
            applyAxes(fig.axes[0], extra, size)
            fig.tight_layout()
        return fig
    fig, ax = _BUILDERS[chart](data, spec)
    if chart == 'box':
        # T3-35: a box plot follows the manual Y range and Log Y like the other charts
        values = [_finite(data[c]).to_numpy(dtype=float) for c in data.columns]
        if extra.get('logY'):
            low = min((float(v.min()) for v in values if v.size), default=1.0)
            if low <= 0:
                raise ValueError('Log Y needs every value to be positive '
                                 f'(the smallest is {low:g})')
            ax.set_yscale('log')
        yr = extra.get('yRange')
        if yr:
            ax.set_ylim(bottom=yr[0], top=yr[1])
    if chart == 'bar':
        xr = extra.get('xRange')
        yr = extra.get('yRange')
        if xr:
            ax.set_xlim(left=xr[0], right=xr[1])
        if yr:
            ax.set_ylim(bottom=yr[0], top=yr[1])
        if extra.get('logY'):
            ax.set_yscale('log')
        if extra.get('reverseX'):
            ax.invert_xaxis()
    if chart in ('bar', 'box', 'polar'):
        categoryX = chart == 'box' or getattr(ax, '_ffCategoryX', False)
        applyAxes(ax, dict(extra, logX=chart == 'bar' and extra.get('logX'), _categoryX=categoryX),
                  size, polar=chart == 'polar')
    fig.tight_layout()
    return fig
