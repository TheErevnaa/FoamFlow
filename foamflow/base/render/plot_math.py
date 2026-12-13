# -*- coding: utf-8 -*-
"""Pure-numpy math for the Plots page (R6-T2/T4/T5/T7).

No Qt / VTK imports — unit-testable.
"""
from __future__ import annotations

from typing import Optional, Sequence, Tuple

import numpy as np


def isUniformDt(times: Sequence[float], rtol: float = 1e-3) -> bool:
    t = np.asarray(times, dtype=float)
    if len(t) < 3:
        return True
    dt = np.diff(t)
    return bool(np.all(np.abs(dt - dt.mean()) <= rtol * max(abs(dt.mean()), 1e-300)))


def resampleUniform(times: Sequence[float], values: Sequence[float],
                    n: Optional[int] = None) -> Tuple[np.ndarray, np.ndarray]:
    """Linear-interpolate onto a uniform grid (FFT pre-step, R6-T5)."""
    t = np.asarray(times, dtype=float)
    v = np.asarray(values, dtype=float)
    if n is None:
        n = len(t)
    tu = np.linspace(t[0], t[-1], n)
    return tu, np.interp(tu, t, v)


def fftAmplitude(times: Sequence[float], values: Sequence[float],
                 window: str = 'none') -> Tuple[np.ndarray, np.ndarray]:
    """One-sided amplitude spectrum. Returns (freqHz, amplitude).
    window: 'none' | 'hann'. Non-uniform input is resampled first."""
    t = np.asarray(times, dtype=float)
    v = np.asarray(values, dtype=float)
    # FF-0821: one NaN (an N/A row of a v13 monitor file) made the whole spectrum NaN; such samples are left out
    # (the gap is resampled like any uneven step), and a series without a time step has no spectrum
    keep = np.isfinite(t) & np.isfinite(v)
    t, v = t[keep], v[keep]
    if len(t) < 4 or not t[-1] > t[0]:
        return np.array([]), np.array([])
    if not isUniformDt(t):
        t, v = resampleUniform(t, v)
    v = v - v.mean()
    n = len(v)
    if window == 'hann':
        w = np.hanning(n)
        v = v * w
        scale = 2.0 / w.sum()
    else:
        scale = 2.0 / n
    dt = (t[-1] - t[0]) / (n - 1)
    spec = np.abs(np.fft.rfft(v)) * scale
    freq = np.fft.rfftfreq(n, dt)
    return freq[1:], spec[1:]          # drop DC


def cumulativeAlong(x: Sequence[float], values: Sequence[float]
                    ) -> Tuple[np.ndarray, np.ndarray]:
    """Sorted cumulative sum of values along direction coordinate x (R6-T7)."""
    x = np.asarray(x, dtype=float)
    v = np.asarray(values, dtype=float)
    order = np.argsort(x)
    return x[order], np.cumsum(v[order])


def arcLength(points: np.ndarray) -> np.ndarray:
    """Cumulative arc-length parameter for an (N,3) polyline."""
    p = np.asarray(points, dtype=float)
    if len(p) == 0:
        return np.array([])
    seg = np.linalg.norm(np.diff(p, axis=0), axis=1)
    return np.concatenate([[0.0], np.cumsum(seg)])


def histogramSeries(values: Sequence[float], bins: int = 20
                    ) -> Tuple[np.ndarray, np.ndarray]:
    """(bin centers, counts) for plotting (R6-T4)."""
    v = np.asarray(values, dtype=float)
    v = v[np.isfinite(v)]
    if v.size == 0:
        return np.array([]), np.array([])
    counts, edges = np.histogram(v, bins=max(1, int(bins)))
    centers = 0.5 * (edges[:-1] + edges[1:])
    return centers, counts


def writeOpenFoamTable(path, xs: Sequence[float], values: Sequence[float],
                       comment: str = '') -> None:
    """OpenFOAM #include-able table format (R6-T6):
        ( (x0 v0) (x1 v1) ... )
    """
    lines = []
    if comment:
        lines.append(f'// {comment}')
    lines.append('(')
    for x, v in zip(xs, values):
        lines.append(f'    ({x:.9g} {v:.9g})')
    lines.append(')')
    from foamflow.core_utils.atomic_io import atomic_path
    with atomic_path(path) as _tmp, open(_tmp, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
