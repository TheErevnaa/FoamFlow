#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The point of the model under a click.

``vtkPropPicker`` gives the nearest object and reads the position from the depth picture. In the Results view the walls
of the domain are drawn as a faint ghost: they are nearest everywhere, and a see-through surface is not in the depth
picture. So the position is taken from the faces of each object, and a ghost gives way to what is seen through it."""

import math

from vtkmodules.vtkRenderingCore import vtkCellPicker, vtkPropPicker

GHOST = 0.3         # an object fainter than this is looked through


def _size(actor) -> float:
    b = actor.GetBounds()
    return math.dist(b[0::2], b[1::2]) if b else math.inf


def pointUnder(x, y, renderer):
    """World position of the object seen at pixel ``x``, ``y`` of ``renderer``; None beside the model."""
    eye = renderer.GetActiveCamera().GetPosition()
    solid, ghosts = [], []
    for actor in renderer.GetActors():
        if not (actor.GetVisibility() and actor.GetPickable()):
            continue
        picker = vtkCellPicker()
        picker.SetTolerance(0.0005)
        picker.PickFromListOn()
        picker.AddPickList(actor)
        if not picker.Pick(x, y, 0, renderer) or picker.GetCellId() < 0:
            continue
        point = tuple(picker.GetPickPosition())
        if actor.GetProperty().GetOpacity() >= GHOST:
            solid.append((math.dist(eye, point), point))
        else:
            ghosts.append((_size(actor), point))
    if solid:
        return min(solid)[1]
    if ghosts:                      # the body inside, not the box around it
        return min(ghosts)[1]
    prop = vtkPropPicker()          # an object without faces of its own (a volume, a glyph)
    if prop.PickProp(x, y, renderer, renderer.GetActors()):
        return tuple(prop.GetPickPosition())
    return None
