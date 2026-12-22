#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The domain behind a graphic: the outline of its walls (R11.26 A1, RG-50, RG-101, RG-144).

While a graphic is on the view, a surface is shown or a new surface is being placed, the case mesh is only the
place where it stands. It is drawn as the real feature edges of its boundary (not a box around it) and very faint
walls, all of them, on every side; mesh lines only when the Display list asks for them. No wall is taken away:
culling the near ones showed the domain inside out, and it read as deformed.

The edges are those of the whole boundary, not of each patch, so a wall split into patches shows no line at the seam.
They are found once per mesh, in the VTK worker thread.
"""
from __future__ import annotations

import asyncio
import logging

logger = logging.getLogger(__name__)

#: opacity of the walls behind a graphic
WALL_OPACITY = 0.10
#: angle between two faces from which their common edge is drawn, degrees
FEATURE_ANGLE = 30.0
LAYER = 'base:outline'
#: layers that show a surface being placed, or the sheet of a surface
SURFACE_LAYERS = ('preview:surface', 'surface:')


def domainEdges(surfaces):
    """The feature edges of all the boundary surfaces taken together (vtkPolyData)."""
    from vtkmodules.vtkCommonDataModel import vtkPolyData
    from vtkmodules.vtkFiltersCore import vtkAppendPolyData, vtkCleanPolyData, vtkFeatureEdges
    append = vtkAppendPolyData()
    for surface in surfaces:
        bare = vtkPolyData()
        bare.CopyStructure(surface)       # points and faces only: no field is copied
        append.AddInputData(bare)
    clean = vtkCleanPolyData()
    clean.SetInputConnection(append.GetOutputPort())
    clean.ToleranceIsAbsoluteOn()
    clean.SetAbsoluteTolerance(0.0)
    clean.ConvertPolysToLinesOff()
    edges = vtkFeatureEdges()
    edges.SetInputConnection(clean.GetOutputPort())
    edges.SetFeatureAngle(FEATURE_ANGLE)
    edges.BoundaryEdgesOn()
    edges.FeatureEdgesOn()
    edges.NonManifoldEdgesOff()
    edges.ManifoldEdgesOff()
    edges.ColoringOff()
    edges.Update()
    return edges.GetOutput()


def _service():
    from foamflow.services.results.viewport_service import ResultsViewportService
    return ResultsViewportService()


def isDomainContext() -> bool:
    """Something is drawn that the domain only frames: a graphic, a surface, or a surface being placed."""
    service = _service()
    canvas = service.canvas
    if canvas is None:
        return False
    if getattr(canvas, '_graphic', None) is not None:
        return True
    return any(key.startswith(SURFACE_LAYERS) for key in service.layers.keys())


class DomainOutline:
    """The one outline actor of the Results canvas."""

    def __init__(self):
        self._key = None            # the surfaces the edges belong to
        self._edges = None
        self._task = None
        self._wanted = False

    @staticmethod
    def _surfaces(actors) -> list:
        from foamflow.mesh.mesh_model import isMeshPart
        out = []
        for actor in actors:
            mapper = actor.GetMapper() if isMeshPart(actor) else None
            data = mapper.GetInput() if mapper is not None else None
            if data is not None and data.GetNumberOfPolys():
                out.append(data)
        return out

    def sync(self, wanted: bool, actors) -> None:
        self._wanted = bool(wanted)
        if not wanted:
            self._show(None)
            return
        surfaces = self._surfaces(actors)
        key = tuple((id(s), s.GetMTime()) for s in surfaces)
        if key != self._key:
            self._key, self._edges = key, None
            if surfaces:
                self._build(key, surfaces)
        self._show(self._edges)

    def _build(self, key, surfaces) -> None:
        try:
            asyncio.get_running_loop()
        except RuntimeError:                 # no event loop (tests, tools)
            self._edges = domainEdges(surfaces)
            return
        from foamflow.core_utils.tasks import spawn
        self._task = spawn(self._buildInWorker(key, surfaces), owner=self, name='domain outline')

    async def _buildInWorker(self, key, surfaces) -> None:
        from foamflow.mesh.mesh_model import _inVtkWorker
        try:
            edges = await _inVtkWorker(domainEdges, surfaces)
        except Exception:  # noqa: BLE001 - the faint walls still show the domain
            logger.exception('the outline of the domain could not be built')
            return
        if key == self._key:
            self._edges = edges
            if self._wanted:
                self._show(edges)

    def _show(self, edges) -> None:
        layers = _service().layers
        shown = layers.actors(LAYER)
        if edges is None:
            if shown:
                layers.remove(LAYER)
            return
        if shown and shown[0].GetMapper().GetInput() is edges:
            self._colour(shown[0])
            return
        from foamflow.mesh.mesh_model import actorFromSurface
        actor = actorFromSurface(edges)
        actor.SetObjectName('results-domain-outline')
        actor.PickableOff()
        prop = actor.GetProperty()
        prop.LightingOff()
        prop.SetLineWidth(1.4)
        prop.SetOpacity(0.75)
        self._colour(actor)
        layers.replace(LAYER, [actor])

    @staticmethod
    def _colour(actor) -> None:
        """The theme's text colour that reads on the background now."""
        from foamflow.view.results.graphics.legend_layout import textColourFor
        canvas = _service().canvas
        if canvas is None or not hasattr(canvas, 'view'):
            return
        view = canvas.view()
        colour = textColourFor([(a + b) / 2.0 for a, b in zip(view.background1(), view.background2())])
        if colour is not None:
            actor.GetProperty().SetColor(*colour)
        followBackground(view.renderer())


def followBackground(renderer) -> None:
    """RG-200: the outline stayed white on white paper, in pictures and in the case report. Its colour is set again
    at the start of a draw when the background is another one than at the last draw."""
    if renderer is None or getattr(renderer, '_ffOutlineFollows', False):
        return
    renderer._ffOutlineFollows = True
    seen = []

    def start(ren, _event):
        first = ren.GetBackground()
        now = (first, ren.GetBackground2() if ren.GetGradientBackground() else first)
        shown = _service().layers.actors(LAYER)
        if not shown or (seen and seen[0] == (now, id(shown[0]))):
            return
        from foamflow.view.results.graphics.legend_layout import textColourFor
        seen[:] = [(now, id(shown[0]))]
        colour = textColourFor([(a + b) / 2.0 for a, b in zip(*now)])
        if colour is not None:
            shown[0].GetProperty().SetColor(*colour)
    renderer.AddObserver('StartEvent', start)


_outline = DomainOutline()


def outline() -> DomainOutline:
    return _outline
