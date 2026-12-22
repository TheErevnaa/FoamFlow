#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Publication Preset (R11.26, RG-114): a clean picture for paper, and one step back.

White paper, no cell edges, and the legends upright beside the model where the view places them itself. It used to
paint black cell edges over the contour, put one legend across the model at a fixed place and leave the others.
Every graphic on the view is set, so two legends never keep two looks.
"""
from __future__ import annotations

from foamflow.commands.results_graphics import client as _gfx

LEGEND_PLACE = ('colormap.x', 'colormap.y', 'colormap.w', 'colormap.h')


def _shown(view) -> list:
    overlays = getattr(view, '_overlayGraphics', None) or {}
    return [g for g in (getattr(view, '_graphic', None), *overlays.values()) if g is not None]


def _redraw(view) -> None:
    for control in view._controls.values():
        control._applyDisplayMode()
    view._updateLookupTable()
    view._restackScalarBars()   # a legend without a place of its own goes back where the view puts it
    view._view.refresh()


def apply(view) -> None:
    from foamflow.view.results.graphics import scene_tools
    from foamflow.view.results.workspace.property_tools import snapshot
    graphics = _shown(view)
    if not graphics:
        return
    renderer = view._view.renderer()
    background = (tuple(renderer.GetBackground()), tuple(renderer.GetBackground2()),
                  bool(renderer.GetGradientBackground()))
    view._publicationBefore = ([(g, snapshot(g)) for g in graphics], background)
    view._sceneManager.applyBackgroundPreset('white-paper')
    for graphic in graphics:
        options = graphic.renderOptions
        options.pop(scene_tools.BACKGROUND_COLORS_KEY, None)
        options['scene.background'] = 'white-paper'
        options['colormap.orientation'] = 'vertical'
        for key in LEGEND_PLACE:
            options.pop(key, None)
        for item in graphic.displayItems.values():
            item.edges = False
        _gfx.save(graphic)
    _redraw(view)


def canUndo(view) -> bool:
    kept = getattr(view, '_publicationBefore', None)
    return kept is not None and any(g is shown for g, _state in kept[0] for shown in _shown(view))


def undo(view) -> bool:
    """Everything the preset changed goes back in one step. False when there is nothing to put back."""
    from foamflow.view.results.workspace.property_tools import restore
    if not canUndo(view):
        return False
    (graphics, (low, high, gradient)), view._publicationBefore = view._publicationBefore, None
    for graphic, state in graphics:
        restore(graphic, state)
        _gfx.save(graphic)
    renderer = view._view.renderer()
    renderer.SetBackground(*low)
    renderer.SetBackground2(*high)
    renderer.SetGradientBackground(gradient)
    _redraw(view)
    return True
