#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Results > Plots: the names a chart shows (RG-77, RG-124, RG-150).

A plotted frame keeps the names its data has: ``max_T/max(T)`` is the column
``max(T)`` of the function object ``max_T``, and ``distance`` is the arc length.
Those are the keys of the data table, Export CSV and the API.  A chart and an
exported picture show the same series under a short plain name.  Every drawing
path (the chart, the large view, the exported picture, ``results().plots``) asks
this module, so they all say the same.
"""
from __future__ import annotations

import re

import pandas as pd

#: index name -> the axis title drawn when the plot gives none
X_TITLES = {
    'distance': 'Distance [m]', 'distance / L': 'Distance / line length [–]',
    's': 'Length along the path [m]', 's / L': 'Length / total length [–]', 'theta': 'Angle [°]',
    'x': 'x [m]', 'y': 'y [m]', 'z': 'z [m]', 'x / c': 'x / chord [–]',
    'f (Hz)': 'Frequency [Hz]', 'T (s)': 'Period [s]', 'St': 'Strouhal number [–]',
    'Time': 'Time [s]', 'time': 'Time [s]',
}
_PATH = re.compile(r'^(.*[^ ])/([^ ].*)$')
_AMP = re.compile(r'amp\((.+)\)')
_RESIDUAL = re.compile(r'(^|/)(solverInfo|residuals?)([^/]*)/', re.IGNORECASE)


def xTitle(name) -> str:
    """The axis title of a frame index called ``name``."""
    text = str(name or '').strip()
    return X_TITLES.get(text, text)


def _short(column: str) -> tuple[str, str]:
    """``('max_T', 'max(T)')`` for ``postProcessing/max_T/max(T)``; no folder: ``('', column)``."""
    text = str(column)
    base, at, when = text.partition(' @ ')
    m = _PATH.match(base)                # 'U / U∞' and 'p / max' are not paths
    if not m:
        return '', text
    return m.group(1).split('/')[-1], f'{m.group(2)}{at}{when}'


def seriesNames(columns) -> dict:
    """``{column: name shown}``.  The folder of a function object is left out; where
    two of them write the same quantity it follows in brackets."""
    parts = {str(c): _short(c) for c in columns}
    count: dict = {}
    for _folder, name in parts.values():
        count[name] = count.get(name, 0) + 1
    out = {}
    for column, (folder, name) in parts.items():
        m = _AMP.fullmatch(column)
        if m:
            out[column] = f'Amplitude of {_short(m.group(1))[1]}'
        else:
            out[column] = f'{name} ({folder})' if folder and count[name] > 1 else name
    if len(set(out.values())) != len(out):      # never two series under one name
        return {c: c for c in out}
    return out


def isResidual(column) -> bool:
    """A column of a residual file (``residuals/Ux``, ``solverInfo1/p_initial``)."""
    return bool(_RESIDUAL.search(str(column)))


def allResiduals(columns) -> bool:
    names = list(columns)
    return bool(names) and all(isResidual(c) for c in names)


def namedFrame(frame: pd.DataFrame) -> pd.DataFrame:
    """``frame`` as a chart draws it: series and axis under their plain names (its
    values and ``attrs`` are kept).  The frame itself when nothing changes."""
    if frame is None:
        return frame
    names = seriesNames(frame.columns)
    title = xTitle(frame.index.name)
    renamed = any(str(k) != v for k, v in names.items())
    if not renamed and title == (frame.index.name or ''):
        return frame
    out = frame.copy(deep=False)
    out.columns = [names[str(c)] for c in frame.columns]
    out.index = frame.index.rename(title or None)
    out.attrs = dict(frame.attrs)
    for key in ('shownUnits', 'shownFactors'):
        if isinstance(frame.attrs.get(key), dict):
            out.attrs[key] = {names.get(str(c), c): v for c, v in frame.attrs[key].items()}
    out.attrs['residuals'] = bool(frame.attrs.get('residuals')) or allResiduals(frame.columns)
    return out


def renamedStyle(style: dict, frame) -> dict:
    """A chart style saved before the plain names (its ``series`` entries are keyed
    by the frame's columns) with the names the chart draws now."""
    series = (style or {}).get('series')
    if not isinstance(series, dict) or frame is None:
        return style
    names = seriesNames(frame.columns)
    return dict(style, series={names.get(k, k): v for k, v in series.items()})
