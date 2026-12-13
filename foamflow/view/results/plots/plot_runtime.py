#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Results > Plots: work kept off the GUI thread, and small run-time helpers (R6 PLOT).

* ``warmUp`` (R5-PLOT-04, PLT-07): the first plot of a session imported
  matplotlib on the GUI thread -- its font manager scans every system font,
  3-9 s on Windows.  A daemon thread now does that once, when the editor opens.
* ``renderPreview`` (R5-PLOT-04): the preview PNG (figure build, tight layout,
  Agg draw) is made on a worker thread; only the QPixmap is set on the GUI
  thread.  Matplotlib ``Figure`` objects (no pyplot) are thread-safe on their own.
* ``magnitudeNote`` (R5-PLOT-03): series ten thousand times apart share one
  linear axis and the smaller ones draw flat; say so, and say what to do.
* ``setReaderTime`` (R5-PLOT-02): a plot that names no time reads the LATEST
  written time, in every plot kind (the reader's own default is the first).
"""
from __future__ import annotations

import asyncio
import dataclasses
import io
import logging
import threading

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

_warm = None
_warmLock = threading.Lock()
MAGNITUDE_RATIO = 1e3


def warmUp():
    """Import and exercise matplotlib's figure / Agg / font machinery on a
    daemon thread (once per process).  Returns the thread."""
    global _warm
    with _warmLock:
        if _warm is not None:
            return _warm
        _warm = threading.Thread(target=_warmBody, name='plots-matplotlib-warmup', daemon=True)
        _warm.start()
        return _warm


def _warmBody():
    try:
        from matplotlib.figure import Figure
        fig = Figure(figsize=(3, 2), dpi=50)
        ax = fig.subplots()
        ax.plot([0.0, 1.0], [0.0, 1.0], label='warm-up')
        ax.set_xlabel('x')
        ax.legend()
        fig.tight_layout()
        fig.savefig(io.BytesIO(), format='png')
    except Exception:   # a failed warm-up only costs the first plot its old delay
        logger.debug('matplotlib warm-up failed', exc_info=True)


def _png(buildFigure, frame, spec) -> bytes:
    fig = buildFigure(frame, spec)
    buf = io.BytesIO()
    fig.savefig(buf, format='png', dpi=100)
    return buf.getvalue()


async def renderPreview(editor) -> bool:
    """``editor.renderPreview`` with the figure drawn on a worker thread.  The
    GUI thread reads the widgets (the spec) and sets the pixmap; a preview that
    went stale while it was drawn (another plot, another kind) is dropped."""
    from PySide6.QtGui import QPixmap
    from foamflow.view.results.plots import plot_editor_builder as peb
    frame = editor._lastFrame
    if frame is None or getattr(editor, '_lastKind', None) != editor.kind() or frame.empty:
        return False
    pp = peb._pp()
    width = max(360, editor._preview.width())
    try:
        spec = dataclasses.replace(editor.exportSpec(), widthPx=width, heightPx=max(220, int(width * 0.5)))
        shown = peb._chartFrame(frame)                     # FF-0450: particle sizes in µm
        data = await asyncio.get_running_loop().run_in_executor(None, _png, pp._buildFigure, shown, spec)
    except Exception as exc:
        logger.warning('plot preview failed: %s', exc)
        editor._preview.setText(str(exc))
        return False
    if editor._lastFrame is not frame:
        return False
    pixmap = QPixmap()
    pixmap.loadFromData(data, 'PNG')
    editor._preview.setPixmap(pixmap)
    peb._p4().updateStats(editor, frame)                      # P4 PLOT-25
    return True


def magnitudeNote(frame) -> list:
    """R5-PLOT-03: a note when the series of one linear axis differ in size by
    more than ``MAGNITUDE_RATIO`` (the small ones draw as flat lines)."""
    if frame is None or len(frame.columns) < 2:
        return []
    peaks = {}
    for c in frame.columns:
        v = pd.to_numeric(frame[c], errors='coerce').to_numpy(dtype=float)
        v = np.abs(v[np.isfinite(v)])
        if v.size and v.max() > 0:
            peaks[str(c)] = float(v.max())
    if len(peaks) < 2:
        return []
    hi, lo = max(peaks, key=peaks.get), min(peaks, key=peaks.get)
    if peaks[hi] / peaks[lo] < MAGNITUDE_RATIO:
        return []
    return [f'{lo} (up to {peaks[lo]:.3g}) and {hi} (up to {peaks[hi]:.3g}) share one linear Y axis, so '
            f'{lo} looks flat: set Scale to "divide by the largest value", or plot them separately.']


def setReaderTime(reader, time=None):
    """Point ``reader`` at ``time`` (a time-directory name), or at the latest
    written time when ``time`` is None.  Returns the value set (None: the
    reader reports no times)."""
    value = max(reader.timeValues(), default=None) if time is None else float(time)
    if value is not None:
        reader.setTimeValue(value)
    return value
