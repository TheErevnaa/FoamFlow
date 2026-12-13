# -*- coding: utf-8 -*-
"""Clip what is on screen with mapper planes while a clip plane is dragged
(GH S10c).

Ported from FoamMesh ``src/foammesh/rendering/preview_clip.py`` (same owner,
same licence), adapted to FoamFlow.

On a large surface set a clip is not re-cut on every mouse move.  The props
on screen are clipped by their mappers instead: the GPU drops the fragments
on the removed side, the data is not touched and nothing is read.  It is a
picture of where the plane is, not a cell-exact result; the exact cut (a
``vtkClipPolyData`` / ``vtkTableBasedClipDataSet`` run, preferably on the VTK
worker) is made when the handle is let go, and :meth:`ClipPreview.handOver`
swaps it in.

Kept half: the normal side, as a filter clip with ``InsideOut`` off keeps it.

A mapper already clipped by as many planes has them moved in place, so the
plane collection, and with it the mapper, stays unmodified and the next frame
only updates the clip uniforms.  Replacing the planes on every move modified
the mapper, which rebuilt its vertex buffers each frame (source project,
measured live on 5 M cells: 34-52 ms a moving frame against 10-16 ms idle).

Works with :class:`~.interaction_lod.InteractionDetail`: pass it as
``detail`` and the planes go on both the stand-in a part is drawn with and
the part's full mapper, so the full-detail frame after the drag is clipped
the same way.

Pure VTK; no Qt.
"""
from __future__ import annotations

import logging

from vtkmodules.vtkCommonDataModel import vtkPlane

logger = logging.getLogger(__name__)


def _mappers(props, detail=None):
    for prop in props:
        getMapper = getattr(prop, 'GetMapper', None)
        mapper = getMapper() if getMapper is not None else None
        if mapper is not None and hasattr(mapper, 'AddClippingPlane'):
            yield prop, mapper
        if detail is not None:
            full = detail.fullMapper(prop)
            if full is not None and full is not mapper:
                yield prop, full


def _movePlane(held, plane) -> None:
    """Move a plane the mapper already holds onto ``plane``."""
    held.SetOrigin(plane.GetOrigin())
    held.SetNormal(plane.GetNormal())


def setPreviewClipping(props, planes, detail=None) -> None:
    """Clip every prop in *props* by *planes* (``vtkPlane`` objects)."""
    planes = list(planes)
    for prop, mapper in _mappers(props, detail):
        current = mapper.GetClippingPlanes()
        if (current is not None and planes
                and current.GetNumberOfItems() == len(planes)):
            for position, plane in enumerate(planes):
                _movePlane(current.GetItem(position), plane)
            continue
        mapper.RemoveAllClippingPlanes()
        for plane in planes:
            copy = vtkPlane()
            copy.SetOrigin(plane.GetOrigin())
            copy.SetNormal(plane.GetNormal())
            mapper.AddClippingPlane(copy)
        # vtkQuadricLODActor draws its own decimated copy on an interactive
        # frame; a modified actor hands it the mapper's planes.
        prop.Modified()


def clearPreviewClipping(props, detail=None) -> None:
    for prop, mapper in _mappers(props, detail):
        planes = mapper.GetClippingPlanes()
        if planes is not None and planes.GetNumberOfItems():
            mapper.RemoveAllClippingPlanes()
            prop.Modified()


def clippingPlaneCount(prop) -> int:
    getMapper = getattr(prop, 'GetMapper', None)
    mapper = getMapper() if getMapper is not None else None
    planes = mapper.GetClippingPlanes() if mapper is not None else None
    return planes.GetNumberOfItems() if planes is not None else 0


class ClipPreview:
    """A moving clip plane drawn by mapper clipping, then the exact cut.

    Typical use from a plane widget::

        preview = ClipPreview(props, detail)
        # InteractionEvent:
        preview.move(origin, normal); renderWindow.Render()
        # EndInteractionEvent: run the exact clip (worker), then
        preview.handOver(lambda: install_exact_result())
        renderWindow.Render()

    ``handOver`` calls the installer and removes the preview planes in the
    same GUI-thread step, so no frame shows both or neither.
    """

    def __init__(self, props, detail=None):
        self._props = list(props)
        self._detail = detail
        self._plane = vtkPlane()
        self._moving = False

    @property
    def props(self):
        return list(self._props)

    def moving(self) -> bool:
        return self._moving

    def move(self, origin, normal) -> None:
        self._plane.SetOrigin(*origin)
        self._plane.SetNormal(*normal)
        setPreviewClipping(self._props, [self._plane], self._detail)
        self._moving = True

    def cancel(self) -> None:
        """Drop the preview without an exact result."""
        clearPreviewClipping(self._props, self._detail)
        self._moving = False

    def handOver(self, install=None, hide=None) -> None:
        """Install the exact result and drop the preview in one step.

        ``install``: a callable that puts the exact result on screen (new
        input on a mapper, a new actor shown).  ``hide``: props of the
        preview to hide (for a clip that replaces the parts by a new actor).
        If ``install`` raises, the preview stays so the screen is not left
        unclipped, and the error is raised.
        """
        if install is not None:
            install()
        clearPreviewClipping(self._props, self._detail)
        for prop in hide or ():
            prop.SetVisibility(False)
        self._moving = False


__all__ = ['ClipPreview', 'clearPreviewClipping', 'clippingPlaneCount',
           'setPreviewClipping']
