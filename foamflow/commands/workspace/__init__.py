# -*- coding: utf-8 -*-
"""The workspace family: the Results workspace page's own controls, by value
(``foamflow/view/results/workspace/results_workspace_page.py``).

* ``workspace.graphic.<group>.set`` -- the graphic property panel
  (``GraphicsObjectPanel``): contour, vector, pathline and particle groups.
  Each writes the graphic (its attributes, render options and display item
  properties) and saves it (``Graphic.saveToCoreDB``, its own transaction);
  values left null keep the graphic's own.
* ``workspace.graphic.properties`` -- what that panel shows for a graphic.
* ``workspace.scene.*``, ``workspace.display_state.*``, ``workspace.plot.*``,
  ``workspace.report.*``, ``workspace.media.*``, ``workspace.graphic.delete``
  and the query ``workspace.objects.list`` -- the page's store-writing object
  actions (``page_ops.py``, rules in ``page_rules.py``).
* ``workspace.object.open`` / ``.edit``, ``workspace.graphic.settings.open`` /
  ``.add_to_window`` / ``.new``, ``workspace.surface.new``,
  ``workspace.tool.open``, ``workspace.recording.toggle``,
  ``workspace.application_docks.toggle``, ``workspace.refresh``,
  ``workspace.media.show_in_folder`` and the query ``workspace.page.state`` --
  the page's window actions (``window_ops.py``); ``workspace.toast.action``,
  ``workspace.tree.filter.set``, ``workspace.section.set`` and
  ``workspace.remesh_timeline.*`` (the event timeline panel) are there too.
* ``workspace.tree.*``, ``workspace.surface.duplicate``, ``workspace.scene.rename``,
  ``workspace.action_bar.*`` and ``workspace.graphic_editor.*`` -- the object
  tree, the grouped action bar and the graphic editor's property tools
  (``tree_ops.py``).

* ``workspace.plot_editor.*`` -- the Results > Plots editor: its plot cards,
  autosave, function object, Save as surface, and every value control and
  button by object name (``plot_ops.py``).

The rules are plain functions in ``rules.py``. The page attaches a provider
(``host.attach('workspace', ...)``) so a panel showing the edited graphic
follows a change made through the command layer.
"""
from __future__ import annotations


def register(registry) -> None:
    from . import ops, page_ops, plot_ops, tree_ops, window_ops
    registry.add_operations(ops.operations())
    registry.add_operations(page_ops.operations())
    registry.add_operations(window_ops.operations())
    registry.add_operations(window_ops.operations_2b2())
    registry.add_operations(tree_ops.operations())
    registry.add_operations(window_ops.operations_view_setting())
    registry.add_operations(plot_ops.operations())
    from . import register_s6bb  # S6-5 parts b, c, d (sub-stream S6Bb)
    register_s6bb.register(registry)
    from . import objects_vf4; registry.add_operations(objects_vf4.operations())  # noqa: E702  VF4 (D1)
    from . import plot_new_ops; registry.add_operations(plot_new_ops.operations())  # noqa: E702  D-PLOT2 q18
