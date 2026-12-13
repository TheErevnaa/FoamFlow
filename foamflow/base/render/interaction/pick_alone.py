# -*- coding: utf-8 -*-
"""Picks that draw only the renderer they pick in (GH S10c).

Ported from FoamMesh ``src/foammesh/rendering/pick_alone.py`` (same owner,
same licence), adapted to FoamFlow.

A hardware pick (``vtkPropPicker.PickProp``, ``vtkHardwarePicker``, an area
pick) draws the whole render window in selection mode.  Every other renderer
of the window -- FoamFlow's orientation triad and overlay renderers -- is
drawn in that pass too, which costs a full extra frame of those layers and,
as measured in the source project, can make VTK's hardware selector read a
prop number it never set ("Too many props" warnings).  The pick only reads
the renderer it was asked about, so the others sit the pass out and are
switched back on at once; the selection pass is never shown.

:func:`full_detail` is FoamFlow's addition: while the interaction detail
controller (:mod:`.interaction_lod`) has reduced stand-ins swapped in, a cell
pick would hit the reduced geometry.  The context puts full detail back for
the pick and swaps the stand-ins in again afterwards (no render in between).

Pure VTK; no Qt.
"""
from __future__ import annotations

from contextlib import contextmanager


def _renderers(window):
    renderers = window.GetRenderers()
    renderers.InitTraversal()
    for _ in range(renderers.GetNumberOfItems()):
        renderer = renderers.GetNextItem()
        if renderer is not None:
            yield renderer


@contextmanager
def drawing_only(renderer):
    """Leave every other renderer of *renderer*'s window undrawn meanwhile."""
    getWindow = getattr(renderer, 'GetRenderWindow', None)
    window = getWindow() if getWindow is not None else None
    others = []
    if window is not None:
        for other in _renderers(window):
            if other is not renderer and other.GetDraw():
                other.SetDraw(0)
                others.append(other)
    try:
        yield others
    finally:
        for other in others:
            other.SetDraw(1)


@contextmanager
def full_detail(detail):
    """Full-detail parts for the duration (``detail``: an
    :class:`~.interaction_lod.InteractionDetail` or None)."""
    swapped = detail is not None and detail.active()
    if swapped:
        detail.end()
    try:
        yield
    finally:
        if swapped:
            detail.begin()


def pick_prop(picker, x, y, renderer, props=None, detail=None):
    """``picker.PickProp`` with only *renderer* drawn in the selection pass."""
    with full_detail(detail), drawing_only(renderer):
        if props is None:
            return picker.PickProp(x, y, renderer)
        return picker.PickProp(x, y, renderer, props)


def pick(picker, x, y, renderer, detail=None):
    """``picker.Pick(x, y, 0, renderer)`` (cell, point, world-point, hardware
    pickers) with only *renderer* drawn and full detail in place."""
    with full_detail(detail), drawing_only(renderer):
        return picker.Pick(x, y, 0, renderer)


__all__ = ['drawing_only', 'full_detail', 'pick', 'pick_prop']
