#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Results > Plots: statistics of plotted series (PLOT-25) and the mean / rms
of a sample over several written times (PLOT-26). Data in, data out."""
from __future__ import annotations

import numpy as np
import pandas as pd

STAT_COLUMNS = ('count', 'min', 'x at min', 'max', 'x at max', 'mean', 'rms', 'std',
                'integral mean')


def _finite(frame: pd.DataFrame, column):
    ys = pd.to_numeric(frame[column], errors='coerce')
    xs = pd.to_numeric(pd.Series(frame.index, index=frame.index), errors='coerce')
    ok = np.isfinite(ys.to_numpy(dtype=float)) & np.isfinite(xs.to_numpy(dtype=float))
    return xs.to_numpy(dtype=float)[ok], ys.to_numpy(dtype=float)[ok]


def seriesStats(frame: pd.DataFrame) -> pd.DataFrame:
    """One row per series of ``frame``: count, min / max (and the X where they
    occur), arithmetic mean, rms = sqrt(mean(y²)), standard deviation and the
    integral mean (trapezoid integral of y over X divided by the X span, the
    length-weighted average along a line). Non-finite values are left out."""
    rows = []
    for column in frame.columns:
        x, y = _finite(frame, column)
        if y.size == 0:
            rows.append([0] + [np.nan] * (len(STAT_COLUMNS) - 1))
            continue
        imin, imax = int(np.argmin(y)), int(np.argmax(y))
        order = np.argsort(x, kind='stable')
        xs, ys = x[order], y[order]
        span = xs[-1] - xs[0] if xs.size > 1 else 0.0
        integral = (float(np.trapezoid(ys, xs) / span) if span > 0 else float(np.mean(y)))
        rows.append([int(y.size), float(y[imin]), float(x[imin]), float(y[imax]), float(x[imax]),
                     float(np.mean(y)), float(np.sqrt(np.mean(y * y))), float(np.std(y)),
                     integral])
    out = pd.DataFrame(rows, columns=list(STAT_COLUMNS), index=[str(c) for c in frame.columns])
    out.index.name = 'series'
    return out


def _timeValue(t):
    try:
        return float(t)
    except (TypeError, ValueError):
        return None


def timeStatistics(frames, stat: str = 'mean', window=(None, None)) -> pd.DataFrame | None:
    """``[(time, frame), ...]`` -> the time-averaged mean and / or the rms
    fluctuation sqrt(<y²> - <y>²) of every column over the times inside
    ``window`` (from, to; None = open). Rows are joined on X; a time that
    has no value at an X does not count there. Columns are ``<q> @ mean`` and
    ``<q> @ rms``; ``frame.attrs['times']`` lists the times averaged."""
    lo, hi = window if window else (None, None)
    picked = []
    for t, f in frames:
        if f is None or f.empty:
            continue
        v = _timeValue(t)
        if v is not None and ((lo is not None and v < lo) or (hi is not None and v > hi)):
            continue
        picked.append((t, f.loc[~f.index.duplicated()]))
    if not picked:
        return None
    columns = list(dict.fromkeys(c for _t, f in picked for c in f.columns))
    index = picked[0][1].index
    for _t, f in picked[1:]:
        index = index.union(f.index)
    parts = {}
    for c in columns:
        stack = np.vstack([pd.to_numeric(f[c], errors='coerce').reindex(index).to_numpy(dtype=float)
                           if c in f.columns else np.full(len(index), np.nan)
                           for _t, f in picked])
        with np.errstate(invalid='ignore'):
            n = np.sum(np.isfinite(stack), axis=0)
            total = np.nansum(stack, axis=0)
            mean = np.where(n > 0, total / np.maximum(n, 1), np.nan)
            sq = np.where(n > 0, np.nansum(stack * stack, axis=0) / np.maximum(n, 1), np.nan)
            rms = np.sqrt(np.maximum(sq - mean * mean, 0.0))
        if stat in ('mean', 'both'):
            parts[f'{c} @ mean'] = mean
        if stat in ('rms', 'both'):
            parts[f'{c} @ rms'] = np.where(n > 0, rms, np.nan)
    out = pd.DataFrame(parts, index=index)
    out.index.name = picked[0][1].index.name
    out.attrs['times'] = [str(t) for t, _f in picked]
    return out
