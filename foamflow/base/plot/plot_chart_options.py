#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Results > Plots: the stored options of the chart and axis controls (P4).

One table for the editor (``plot_p4_panels``) and ``results().plots``
(``services/results_api/plots`` merges it into its option schema), so a
plot made in either place stores, validates and draws the same way.

    PLOT-10  logx, xfmt, yfmt, ndec           live log X and number format
    PLOT-11  xl, font, tickfs, nticks,        X title, font, tick control
             tickdir, minor
    PLOT-22  chart = bar / pie / box          other chart kinds
    PLOT-23  chart = polar, polr0, polzero,   angle (X, degrees) against value
             polcw
    PLOT-25  stats                            the statistics panel
    PLOT-26  tavg, tw0, tw1                   mean / rms over the plotted times
"""
from __future__ import annotations

CHART_KINDS = (('xy', 'Lines (X–Y)'), ('bar', 'Bars'), ('pie', 'Pie (first series)'),
               ('box', 'Box plot (one box per series)'), ('polar', 'Polar (X is the angle in °)'))
NUMBER_FORMATS = (('auto', 'Automatic'), ('fixed', 'Fixed (0.123)'),
                  ('sci', 'Scientific (1.23e-01)'), ('eng', 'Engineering (123 m)'))
FONTS = (('', 'Default'), ('sans-serif', 'Sans serif'), ('serif', 'Serif'),
         ('monospace', 'Monospace'))
TICK_DIRECTIONS = (('out', 'Outside'), ('in', 'Inside'), ('inout', 'Across the axis'))
POLAR_ZERO = (('E', 'East (right)'), ('N', 'North (top)'), ('W', 'West (left)'),
              ('S', 'South (bottom)'))
TIME_STATS = (('off', 'Overlay each time'), ('mean', 'Time-averaged mean'),
              ('rms', 'RMS fluctuation about the mean'), ('both', 'Mean and RMS fluctuation'))

DEFAULTS = {
    'logx': 'false', 'xl': '', 'xfmt': 'auto', 'yfmt': 'auto', 'ndec': '3',
    'font': '', 'tickfs': '0', 'nticks': '0', 'tickdir': 'out', 'minor': 'false',
    'chart': 'xy', 'polr0': 'auto', 'polzero': 'E', 'polcw': 'false',
    'stats': 'false', 'tavg': 'off', 'tw0': 'auto', 'tw1': 'auto',
}
ENUMS = {
    'xfmt': tuple(k for k, _ in NUMBER_FORMATS), 'yfmt': tuple(k for k, _ in NUMBER_FORMATS),
    'font': tuple(k for k, _ in FONTS), 'tickdir': tuple(k for k, _ in TICK_DIRECTIONS),
    'chart': tuple(k for k, _ in CHART_KINDS), 'polzero': tuple(k for k, _ in POLAR_ZERO),
    'tavg': tuple(k for k, _ in TIME_STATS),
}
INT_RANGES = {'ndec': (0, 10), 'tickfs': (0, 72), 'nticks': (0, 30)}
BOOL_KEYS = ('logx', 'minor', 'polcw', 'stats')
OPEN_FLOAT_KEYS = ('polr0', 'tw0', 'tw1')
TEXT_KEYS = ('xl',)


def _open(text):
    raw = str(text if text is not None else '').strip().lower()
    if raw in ('', 'auto'):
        return None
    return float(raw)


def chartExtra(options: dict) -> dict:
    """The ``ExportSpec.extra`` entries these options draw with (defaults for
    any key that is missing)."""
    o = dict(DEFAULTS)
    o.update({k: v for k, v in (options or {}).items() if k in DEFAULTS and v is not None})
    return {
        'logX': str(o['logx']).lower() == 'true',
        'xTitle': str(o['xl']).strip(),
        'xFormat': str(o['xfmt']), 'yFormat': str(o['yfmt']), 'decimals': int(float(o['ndec'])),
        'font': str(o['font']), 'tickSize': int(float(o['tickfs'])),
        'ticks': int(float(o['nticks'])), 'tickDir': str(o['tickdir']),
        'minorTicks': str(o['minor']).lower() == 'true',
        'chart': str(o['chart']), 'polarR0': _open(o['polr0']),
        'polarZero': str(o['polzero']), 'polarClockwise': str(o['polcw']).lower() == 'true',
    }


def timeStatArgs(options: dict) -> dict:
    """``plot_builder.combineTimes`` keyword arguments of a plot's options."""
    o = options or {}
    return {'stat': str(o.get('tavg', 'off') or 'off'),
            'window': (_open(o.get('tw0')), _open(o.get('tw1')))}
