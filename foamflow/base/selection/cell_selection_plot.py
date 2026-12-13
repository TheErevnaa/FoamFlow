#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Time history of a cell-selection quantity as chart data.

Pure module (numpy only): no Qt, no CoreDB, no files.  It turns a series of
``(time, value, status, reason)`` points -- one per written time, as the Volume
report over a cell selection gives them -- into what a chart draws:

- ``segments``: runs of consecutive points that have a number.  The line
  breaks at every time where the quantity is not known: an ``unavailable``
  time (field missing, mesh unreadable, ...) and a time whose value is None
  (the mean of an empty selection).  An unknown value is never drawn as 0.
- ``emptyMarkers``: the ``empty`` times that have a number (a selected volume
  of 0 lies on the line); ``emptyTimes``: every ``empty`` time, for a marker
  series of its own when the chart code wants one.
- ``gaps``: ``(time, reason)`` of every time the line breaks at.

``lineArrays`` gives the same as two float arrays with NaN at the breaks, the
form a NaN-breaking line plot (pyqtgraph ``connect='finite'``, matplotlib)
takes directly.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Optional

import numpy as np

STATUSES = ('ok', 'empty', 'unavailable')


@dataclass(frozen=True)
class SeriesPoint:
    time: float
    value: Optional[float]
    status: str = 'ok'              # 'ok' | 'empty' | 'unavailable'
    reason: str = ''


@dataclass(frozen=True)
class ChartSeries:
    name: str
    unit: str
    segments: tuple                 # ((t, y), ...) per unbroken run
    emptyMarkers: tuple             # (t, y) of empty times that have a number
    emptyTimes: tuple               # t of every empty time
    gaps: tuple                     # (t, reason) of every time the line breaks at
    xUnit: str = 's'

    @property
    def points(self) -> tuple:
        """Every drawn point in time order."""
        return tuple(p for seg in self.segments for p in seg)

    @property
    def label(self) -> str:
        return f'{self.name} [{self.unit}]' if self.unit else self.name


def _number(value) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _point(p) -> SeriesPoint:
    if isinstance(p, SeriesPoint):
        return p
    if isinstance(p, dict):
        return SeriesPoint(float(p['time']), p.get('value'), str(p.get('status') or 'ok'), str(p.get('reason') or ''))
    items = tuple(p)
    if len(items) < 2:
        raise ValueError(f'a series point needs at least a time and a value: {p!r}')
    status = str(items[2]) if len(items) > 2 and items[2] else 'ok'
    reason = str(items[3]) if len(items) > 3 and items[3] else ''
    return SeriesPoint(float(items[0]), items[1], status, reason)


def chartData(points: Iterable, *, name: str = '', unit: str = '') -> ChartSeries:
    """Chart data of ``points`` (SeriesPoint, ``(t, value[, status[, reason]])``
    tuples or dicts with those keys), sorted by time."""
    pts = sorted((_point(p) for p in points), key=lambda p: p.time)
    segments, current, gaps = [], [], []
    emptyMarkers, emptyTimes = [], []
    for p in pts:
        if p.status not in STATUSES:
            raise ValueError(f'unknown status {p.status!r} at t = {p.time:g}')
        y = None if p.status == 'unavailable' else _number(p.value)
        if p.status == 'empty':
            emptyTimes.append(p.time)
            if y is not None:
                emptyMarkers.append((p.time, y))
        if y is None:
            if current:
                segments.append(tuple(current))
                current = []
            why = p.reason or ('no cell selected' if p.status == 'empty' else 'no value at this time')
            gaps.append((p.time, why))
            continue
        current.append((p.time, y))
    if current:
        segments.append(tuple(current))
    return ChartSeries(name=name, unit=unit, segments=tuple(segments), emptyMarkers=tuple(emptyMarkers),
                       emptyTimes=tuple(emptyTimes), gaps=tuple(gaps))


def lineArrays(chart: ChartSeries):
    """(x, y) float arrays of every point in time order, with one NaN y at each
    break, so a NaN-breaking line plot draws the same segments."""
    breaks = {t for t, _why in chart.gaps}
    events = [(t, y) for seg in chart.segments for t, y in seg] + [(t, math.nan) for t in breaks]
    events.sort(key=lambda e: e[0])
    xs = np.array([e[0] for e in events], dtype=np.float64)
    ys = np.array([e[1] for e in events], dtype=np.float64)
    return xs, ys


def seriesPoints(headers, rows, column: str, *, timeColumn: str = 'Time', statusColumn: str = 'Status',
                 reasonColumn: str = 'Reason') -> list:
    """SeriesPoints of ``column`` from a report's over-time table (the series of
    a Volume report over a cell selection: Time, Status, Reason, ...)."""
    headers = list(headers)
    try:
        it, iv = headers.index(timeColumn), headers.index(column)
    except ValueError as e:
        raise KeyError(f'column not in the series: {e}') from None
    js = headers.index(statusColumn) if statusColumn in headers else None
    jr = headers.index(reasonColumn) if reasonColumn in headers else None
    out = []
    for row in rows:
        status = str(row[js]) if js is not None and row[js] else 'ok'
        reason = str(row[jr]) if jr is not None and row[jr] else ''
        out.append(SeriesPoint(float(row[it]), row[iv], status, reason))
    return out


def resultChart(result, column: str) -> ChartSeries:
    """Chart data of ``column`` of a computed QuantityResult's series (the
    unit is the series unit of that column)."""
    headers = list(result.seriesHeaders)
    units = list(result.seriesUnits)
    unit = units[headers.index(column)] if column in headers and headers.index(column) < len(units) else ''
    return chartData(seriesPoints(headers, result.series, column), name=column, unit=unit)
