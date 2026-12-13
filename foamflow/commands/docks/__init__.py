# -*- coding: utf-8 -*-
"""The docks family: the output area of the window, by value.

* ``docks.residuals.*`` -- the Residuals chart: log axis, the iteration
  window (whole run / last N), hidden fields, the 1e-5 convergence line, and
  its data as plotted.
* ``docks.output.*`` -- the output area: minimise / restore, which view each
  pane shows (the pane pickers), the Arrange menu (tabs, split, tiles; bottom,
  right, floating; open when a run starts).
* ``docks.charts.*`` -- the chart cards (Tiles): the list, a chart's data,
  hide / show a card, a click on it (opens the chart viewer there), Open as
  tab, Export data to a CSV file.
* ``docks.viewer.*`` -- the chart viewer: open (at a chart), close, step,
  jump, select, compare, overlay, pop out, export.

Every operation acts on the window that is open, through the providers the
window attaches (``foamflow/view/dock_widgets/chart_dock.py:
ResidualsCommandHost``, ``foamflow/view/shell/output_strip.py:
OutputCommandHost``); without a window it answers ``precondition_failed``
with reason ``no_window``. Nothing here writes the store; the exports write
the CSV file named by their ``path`` (kind ``path_out``).
"""
from __future__ import annotations


def register(registry) -> None:
    from . import ops
    from .._conform import conform
    registry.add_operations(conform(ops.operations()))
