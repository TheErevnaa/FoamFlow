# -*- coding: utf-8 -*-
"""Performance helpers (R7-T1/T3).

- interaction LOD: lower the desired update rate during interaction so VTK
  falls back to coarser rendering while rotating, full quality on release
- memory guard: cells×bytes heuristic before heavy filters
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

# heuristic bytes per cell for an unstructured grid with a handful of
# point/cell arrays (geometry + topology + fields)
BYTES_PER_CELL = 400
DEFAULT_WARN_BYTES = 2 * 1024 ** 3        # 2 GiB


def enableInteractionLOD(interactor, interactiveFps: float = 20.0,
                         stillFps: float = 0.5):
    """R7-T1: render at reduced quality while interacting (>= interactiveFps),
    full quality when still. Uses VTK's built-in desired-update-rate LOD."""
    try:
        interactor.SetDesiredUpdateRate(float(interactiveFps))
        interactor.SetStillUpdateRate(float(stillFps))
    except Exception:
        logger.exception('enableInteractionLOD failed')


def estimateFilterBytes(numberOfCells: int, copies: int = 1) -> int:
    """Rough memory estimate for running a heavy filter over a dataset."""
    return int(max(0, numberOfCells)) * BYTES_PER_CELL * max(1, copies)


def memoryWarning(numberOfCells: int, copies: int = 1,
                  threshold: int = DEFAULT_WARN_BYTES):
    """R7-T3: returns a human-readable warning string when the estimated
    footprint exceeds the threshold, else None."""
    estimate = estimateFilterBytes(numberOfCells, copies)
    if estimate < threshold:
        return None
    gib = estimate / 1024 ** 3
    return (f'This operation may require about {gib:.1f} GiB of memory '
            f'({numberOfCells:,} cells). Continue?')
