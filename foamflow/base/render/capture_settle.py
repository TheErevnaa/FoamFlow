#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Settle hooks run right before a render window is captured (GH S11, H2).

Results filters (glyphs, streamlines, contour lines, the exact section cut of
a large mesh) are computed in the VTK worker and put in place later on the
GUI thread.  A capture that ran in between would save a frame with a stale
overlay.  The capture functions of ``foamflow.base.render`` call
``settleBeforeCapture()`` just before ``renderWindow.Render()``; the Results
job module registers its blocking ``settle`` here (this module knows no view
code).  Async capture paths should ``await offthread_jobs.waitSettled()``
first, which also waits for the pipeline steps after a job.
"""
from __future__ import annotations

import logging
from typing import Callable

logger = logging.getLogger(__name__)

_settlers: list = []
_asyncSettlers: list = []


def register(settler: Callable[[], None]) -> None:
    """``settler()`` is called (GUI thread) before every capture."""
    if settler not in _settlers:
        _settlers.append(settler)


def unregister(settler) -> None:
    if settler in _settlers:
        _settlers.remove(settler)
    if settler in _asyncSettlers:
        _asyncSettlers.remove(settler)


def registerAsync(settler) -> None:
    """``await settler()`` is awaited by ``settled()`` (async capture paths)."""
    if settler not in _asyncSettlers:
        _asyncSettlers.append(settler)


async def settled() -> None:
    """Await every registered async settler (an async capture path calls it
    before it renders and grabs; it also waits for the steps after a job)."""
    for settler in list(_asyncSettlers):
        try:
            await settler()
        except Exception:   # noqa: BLE001 - a capture still runs on a failed settle
            logger.warning('capture settle failed', exc_info=True)


def settleBeforeCapture() -> None:
    """Put every finished or queued off-thread result in place; never raises."""
    for settler in list(_settlers):
        try:
            settler()
        except Exception:   # noqa: BLE001 - a capture still runs on a failed settle
            logger.warning('capture settle failed', exc_info=True)
