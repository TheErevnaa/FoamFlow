# -*- coding: utf-8 -*-
"""Family ``widgets``: the shared widgets of foamflow/view/widgets/ that many screens
embed (work package W1-C, the rows wave 1 left unrouted; agent WID).

A shared widget's value is stored by its host screen, so most of its controls are
reached through the host's own command (``coverage_wid.py`` names which). What has
no host command is here:

* ``widgets.function1.check`` / ``widgets.function2.check`` -- the Function1 and
  Function2 editors by value (``function_rules.py``): the object a host stores, its
  OpenFOAM entry, or OpenFOAM 13's refusal with the editor's message. Pure rules: no
  window, no case.
* ``widgets.chart.*`` -- every chart of the window (ChartWidget: residuals, monitors,
  plots, chart cards): its context menu (axis label and range, log scale, legend,
  curves, properties panel), the mouse wheel, Export Data. They act on the open
  window through the provider ``chart_wigdet.py`` attaches (``chart_widgets``).
* ``widgets.error_notice.*`` -- the notice of an unhandled error: its text, Copy
  report, Open log folder (provider ``error_notice``, attached by error_notice.py).

The presentation operations write nothing to the store.
"""
from __future__ import annotations


def register(registry) -> None:
    from . import ops
    registry.add_operations(ops.operations())


# FF-0259: the old serial numbers of the charts keep working (aliases.read_family).
from .ops import VALUE_ALIASES  # noqa: E402,F401
