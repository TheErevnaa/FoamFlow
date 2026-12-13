# -*- coding: utf-8 -*-
"""The monitoring family: following and steering a running (or finished) solve
by value, from the case files, without the window.

One module per part, each with ``operations()``; ``MODULES`` lists them, one
line per module (sub-streams add their own line).
"""
from __future__ import annotations

import importlib

MODULES = (
    'residuals',    # MONa: monitoring.residuals.get
    'metrics',      # MONa: monitoring.metrics.get
    'failure',      # MONa: monitoring.failure.get, monitoring.divergence.get
    'log',          # MONb: monitoring.log.read (the solver log by byte offset)
    'live',         # MONb: monitoring.live.options, monitoring.live.set
    'growth',       # MONb: monitoring.watch.*, monitoring.solve.wait, growth events
)


def register(registry) -> None:
    for name in MODULES:
        registry.add_operations(importlib.import_module(f'{__name__}.{name}').operations())
