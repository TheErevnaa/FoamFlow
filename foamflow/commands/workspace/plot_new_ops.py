# -*- coding: utf-8 -*-
"""The Plots editor's "Duplicate" beside "+ New plot" (owner question 18, yes
2026-11-19).

"+ New plot" (``workspace.plot_editor.new``) gives a clean plot with the
default settings of the kind shown, whatever plot is current. "Duplicate"
(``workspace.plot_editor.duplicate_current``) copies the plot being edited:
a new definition from the editor's current values, named as the window names
a new plot -- what "+ New plot" did before. The window's buttons run these
operations (``plots_page`` tail, D-PLOT2 one code path).
"""
from __future__ import annotations

from .plot_ops import _kind, _w

#: the editor's Duplicate button, beside "+ New plot" in the plot list bar
DUPLICATE_BUTTON = 'results.plots.duplicateCurrent'
_PS = 's:foamflow/view/results/plots/plot_sections.py:'

#: the claim for the Duplicate button, joined once control_coverage.json lists the
#: button (the inventory is rebuilt by its owner, not by this stream)
PENDING = {
    'workspace.plot_editor.duplicate_current': [_PS + 'PlotListBar:widget:QToolButton:duplicateCurrent'],
}
COVERS: dict = {}
NOT_COVERED: dict = {}


def operations() -> list:
    write = dict(writes=True, transaction='layer', needs_case=True)
    return [
        _w('workspace.plot_editor.duplicate_current', 'duplicateCurrent', (_kind(),), **write,
           description='"Duplicate" beside "+ New plot": a new definition of the kind shown (or kind) from the '
                       'editor\'s current values (a copy of the plot being edited, its region cleared and the '
                       'line from the model as for a new plot), named as the window names a new plot, loaded in '
                       'the editor. Result {plot, name, kind}',
           source='view.results.plots.plots_page.PlotEditor.duplicateCurrentPlot'),
    ]


def join(covers, not_covered):
    """Merge these claims into the family's ``COVERS`` / ``NOT_COVERED``."""
    for op, ids in COVERS.items():
        have = covers.setdefault(op, [])
        have.extend(i for i in ids if i not in have)
        for i in ids:
            not_covered.pop(i, None)
    not_covered.update(NOT_COVERED)


__all__ = ['COVERS', 'NOT_COVERED', 'PENDING', 'DUPLICATE_BUTTON', 'operations', 'join']
