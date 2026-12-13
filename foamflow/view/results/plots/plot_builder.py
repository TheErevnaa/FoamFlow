#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Shim: ``plot_builder`` moved to ``foamflow.base.plot.plot_builder`` (W4 PLOT, seam S-MOVE).

The module object itself is re-exported, so ``from foamflow.view.results.plots
import plot_builder`` and attribute patches on it act on the one implementation.
"""
import sys

from foamflow.base.plot import plot_builder as _impl

sys.modules[__name__] = _impl
