# -*- coding: utf-8 -*-
"""No lag on screen (R11.14 A2.5, FF-1115f..h): how much the window draws per frame.

Pure VTK plus numpy; no Qt (the view passes its own "render again" callable).

The window only draws surfaces that are already made.  Three rules keep it
responsive however large they are (numbers measured on a test PC, RTX 3050, V1 Q6):

* **First draw in blocks** (:class:`FirstDrawStager`).  Uploading a surface to
  the GPU happens inside the first frame that draws it: 0.37 s for 20 M
  triangles in one frame, 30 ms per 1 M-triangle block.  When the actors that
  were never drawn add up to more than :data:`STAGE_ABOVE_TRIANGLES`, each frame
  draws only about :data:`BLOCK_TRIANGLES` more of them and asks for the next
  frame at once.  Actors already on screen are never held back (a time change
  keeps its picture), and a surface whose input changed is drawn at once.
* **Level of detail** (:func:`lodWanted`, :func:`reducedCopy`).  A plain
  coloured surface rotates at 60 frames/s up to 20 M triangles; drawn with
  edges, 20 frames/s is lost just below 20 M (35 at 10 M).  A reduced copy is
  drawn while the camera moves only above :data:`LOD_EDGES_ABOVE_TRIANGLES`
  with edges, or :data:`LOD_PLAIN_ABOVE_TRIANGLES` without.  It is built in
  pieces of at most :data:`BLOCK_TRIANGLES` (:func:`reducedCopyJobs`), so no
  single VTK call holds the window for long.
* **Blocks for the hand-back** (:func:`splitPolyData`).  A source that hands the
  window one very large surface splits it into blocks of about 1 M triangles
  (compacted copies), each drawn as its own part.

The interface a dataset source (today the local reader path, later the data
server of A2.3) uses to hand surfaces to the screen is :class:`ScreenSurface`.
"""
from __future__ import annotations

import logging
import weakref
from dataclasses import dataclass
from typing import Callable

logger = logging.getLogger(__name__)

#: Triangles uploaded per frame while a large set of new surfaces is staged.
BLOCK_TRIANGLES = 1_000_000
#: New (never drawn) triangles above which the first draw is staged.
STAGE_ABOVE_TRIANGLES = 5_000_000
#: A surface drawn with edges gets a reduced copy while moving above this.
LOD_EDGES_ABOVE_TRIANGLES = 10_000_000
#: A plain surface gets a reduced copy while moving above this.
LOD_PLAIN_ABOVE_TRIANGLES = 20_000_000
#: Triangles a reduced copy keeps (V1 Q6: ~0.75 M from 20 M holds 60 frames/s).
LOD_TARGET_TRIANGLES = 750_000


# --------------------------------------------------------------------------- #
# sizes
# --------------------------------------------------------------------------- #
def _cellArrayTriangles(cells) -> int:
    """Triangles a polygon or strip list draws: connectivity - 2 per cell."""
    if cells is None:
        return 0
    n = cells.GetNumberOfCells()
    if not n:
        return 0
    return max(0, int(cells.GetNumberOfConnectivityIds()) - 2 * int(n))


def triangleCount(data) -> int:
    """Triangles ``data`` puts on screen (O(1) for polydata, no traversal).

    Polygons and strips count ``n - 2`` triangles each; lines and vertices
    count one each.  A composite data set adds its leaves; any other data set
    counts two per cell (a rough surface estimate)."""
    if data is None:
        return 0
    try:
        if data.IsA('vtkPolyData'):
            return (_cellArrayTriangles(data.GetPolys())
                    + _cellArrayTriangles(data.GetStrips())
                    + int(data.GetNumberOfLines()) + int(data.GetNumberOfVerts()))
        if data.IsA('vtkCompositeDataSet'):
            total = 0
            it = data.NewIterator()
            it.InitTraversal()
            while not it.IsDoneWithTraversal():
                total += triangleCount(it.GetCurrentDataObject())
                it.GoToNextItem()
            return total
        if hasattr(data, 'GetNumberOfCells'):
            return 2 * int(data.GetNumberOfCells())
    except Exception:   # noqa: BLE001 - a size is only a budget hint
        logger.debug('triangleCount failed', exc_info=True)
    return 0


def lodWanted(triangles: int, edges: bool) -> bool:
    """True when a surface of ``triangles`` needs a reduced copy while moving."""
    limit = LOD_EDGES_ABOVE_TRIANGLES if edges else LOD_PLAIN_ABOVE_TRIANGLES
    return int(triangles) > limit


def edgesShown(actor) -> bool:
    """True when ``actor`` draws cell edges (surface with edges, or wireframe)."""
    try:
        prop = actor.GetProperty()
        return bool(prop.GetEdgeVisibility()) or prop.GetRepresentation() == 1
    except Exception:   # noqa: BLE001
        return False


# --------------------------------------------------------------------------- #
# blocks
# --------------------------------------------------------------------------- #
def blockRanges(data, maxTriangles: int = BLOCK_TRIANGLES) -> list:
    """``[(first cell, end cell)]`` of ``data``'s polygons in runs of about
    ``maxTriangles`` triangles (offsets only: cheap).  One range for a surface
    at or under the limit, and for a surface with strips, lines or vertices
    (only polygons are split)."""
    import numpy as np
    from vtkmodules.util.numpy_support import vtk_to_numpy

    ncells = int(data.GetNumberOfPolys())
    if triangleCount(data) <= maxTriangles or data.GetNumberOfStrips() \
            or data.GetNumberOfLines() or data.GetNumberOfVerts() or ncells < 2:
        return [(0, ncells)]
    offsets = vtk_to_numpy(data.GetPolys().GetOffsetsArray()).astype(np.int64, copy=False)
    cum = np.cumsum(np.diff(offsets) - 2)
    ends = np.searchsorted(cum, np.arange(maxTriangles, int(cum[-1]) + maxTriangles, maxTriangles),
                           side='right')
    bounds = [0] + sorted(set(int(min(max(e, 1), ncells)) for e in ends))
    if bounds[-1] != ncells:
        bounds.append(ncells)
    return [(a, b) for a, b in zip(bounds[:-1], bounds[1:]) if b > a]


def extractBlock(data, first: int, end: int):
    """Polygons ``first:end`` of ``data`` as a new polydata with only the points
    they use, and the point and cell data of those points and cells."""
    import numpy as np
    from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray, vtk_to_numpy
    from vtkmodules.vtkCommonCore import vtkPoints
    from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData

    polys = data.GetPolys()
    offsets = vtk_to_numpy(polys.GetOffsetsArray())
    conn = vtk_to_numpy(polys.GetConnectivityArray())
    o0, o1 = int(offsets[first]), int(offsets[end])
    ids = conn[o0:o1].astype(np.int64, copy=False)
    points = vtk_to_numpy(data.GetPoints().GetData())
    npts = len(points)
    used = np.zeros(npts, dtype=bool)
    used[ids] = True
    keep = np.flatnonzero(used)
    remap = np.empty(npts, dtype=np.int64)
    remap[keep] = np.arange(len(keep), dtype=np.int64)
    block = vtkPolyData()
    pts = vtkPoints()
    pts.SetData(numpy_to_vtk(np.ascontiguousarray(points[keep]), deep=1))
    block.SetPoints(pts)
    cells = vtkCellArray()
    cells.SetData(numpy_to_vtkIdTypeArray(offsets[first:end + 1].astype(np.int64) - o0, deep=1),
                  numpy_to_vtkIdTypeArray(remap[ids], deep=1))
    block.SetPolys(cells)
    if data.GetPointData().GetNumberOfArrays():
        _copyTuples(data.GetPointData(), block.GetPointData(), keep)
    if data.GetCellData().GetNumberOfArrays():
        _copyTuples(data.GetCellData(), block.GetCellData(), np.arange(first, end))
    return block


def splitPolyData(data, maxTriangles: int = BLOCK_TRIANGLES) -> list:
    """``data``'s polygons in blocks of about ``maxTriangles`` triangles.

    Each block is a new polydata with only the points its cells use (so the
    GPU never receives a point twice), and the point and cell data of those
    points and cells.  A surface at or under the limit comes back as
    ``[data]`` itself.  Only polygons are split; a surface with strips, lines
    or vertices comes back whole.
    """
    ranges = blockRanges(data, maxTriangles)
    if len(ranges) <= 1:
        return [data]
    return [extractBlock(data, a, b) for a, b in ranges]


def _copyTuples(source, target, rows) -> None:
    """``target`` gets every array of ``source`` restricted to ``rows`` (numpy copy)."""
    from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy
    for index in range(source.GetNumberOfArrays()):
        array = source.GetArray(index)
        if array is None:      # a string or other abstract array: not drawn
            continue
        values = vtk_to_numpy(array)
        copy = numpy_to_vtk(values[rows].copy(), deep=1, array_type=array.GetDataType())
        copy.SetName(array.GetName())
        target.AddArray(copy)
    for attr in ('Scalars', 'Vectors', 'Normals'):
        active = getattr(source, 'Get' + attr)()
        if active is not None and active.GetName():
            getattr(target, 'SetActive' + attr)(active.GetName())


# --------------------------------------------------------------------------- #
# level of detail
# --------------------------------------------------------------------------- #
def _divisions(bounds, target: int) -> tuple:
    from foamflow.base.render.interaction.interaction_lod import divisions_for
    return divisions_for(bounds, target)


def reduceBlock(block, divisions, bounds=None):
    """A reduced copy of one block (any thread; it holds the GIL while it runs).

    ``vtkQuadricClustering`` handles polygons of any size; input points are
    kept so point fields still colour the copy, and cell fields are carried."""
    from vtkmodules.vtkFiltersCore import vtkQuadricClustering

    clustering = vtkQuadricClustering()
    clustering.SetInputData(block)
    clustering.AutoAdjustNumberOfDivisionsOff()
    if bounds is not None:
        # one bin grid for every block, so the pieces meet
        clustering.SetNumberOfDivisions(*divisions)
        clustering.SetDivisionOrigin(bounds[0], bounds[2], bounds[4])
        clustering.SetDivisionSpacing(*[
            max((bounds[2 * i + 1] - bounds[2 * i]) / max(1, divisions[i]), 1e-30)
            for i in range(3)])
    else:
        clustering.SetNumberOfDivisions(*divisions)
    clustering.UseInputPointsOn()
    clustering.CopyCellDataOn()
    clustering.Update()
    output = clustering.GetOutput()
    clustering.SetInputData(None)
    return output


def reducedCopyJobs(data, target: int = LOD_TARGET_TRIANGLES,
                    block: int = BLOCK_TRIANGLES):
    """``(jobs, finish)``: callables that each cut and reduce one block (run each
    as its own VTK worker job, so the window runs between them), and
    ``finish(parts)`` that joins their outputs into one polydata (cheap: the
    parts are small).  Making the jobs reads only the offsets."""
    if not data.IsA('vtkPolyData'):
        from vtkmodules.vtkFiltersGeometry import vtkGeometryFilter
        geometry = vtkGeometryFilter()
        geometry.SetInputDataObject(data)
        geometry.Update()
        data = geometry.GetOutput()
    bounds = tuple(data.GetBounds())
    divisions = _divisions(bounds, target)
    ranges = blockRanges(data, block)
    if len(ranges) <= 1:
        jobs = [lambda: reduceBlock(data, divisions, bounds)]
    else:
        jobs = [(lambda a=a, b=b: reduceBlock(extractBlock(data, a, b), divisions, bounds))
                for a, b in ranges]

    def finish(parts):
        parts = [p for p in parts if p is not None and p.GetNumberOfCells()]
        if not parts:
            return None
        if len(parts) == 1:
            return parts[0]
        from vtkmodules.vtkFiltersCore import vtkAppendPolyData
        append = vtkAppendPolyData()
        for part in parts:
            append.AddInputData(part)
        append.Update()
        out = append.GetOutput()
        detached = out.NewInstance()
        detached.ShallowCopy(out)
        return detached

    return jobs, finish


def reducedCopy(data, target: int = LOD_TARGET_TRIANGLES):
    """The whole reduced copy on this thread (tests, tools)."""
    jobs, finish = reducedCopyJobs(data, target)
    return finish([job() for job in jobs])


# --------------------------------------------------------------------------- #
# the interface a dataset source hands surfaces through
# --------------------------------------------------------------------------- #
@dataclass
class ScreenSurface:
    """One surface handed to the screen (A2.5 <- local reader path / A2.3 data server).

    ``blocks``: window-owned ``vtkPolyData`` (copies, never views of another
    process's memory), each at most about :data:`BLOCK_TRIANGLES` triangles
    when the whole is above :data:`STAGE_ABOVE_TRIANGLES`; one block otherwise.
    ``reduced``: an optional ready-made level-of-detail copy (the server builds
    it; None lets the window build its own when :func:`lodWanted`).
    ``key``: stable across time steps (for example ``('boundary', region,
    patch)``), so a time change replaces the same part in place.
    """
    key: tuple
    blocks: list
    reduced: object = None

    @property
    def triangles(self) -> int:
        return sum(triangleCount(block) for block in self.blocks)

    @classmethod
    def fromPolyData(cls, key, data, reduced=None, block: int = BLOCK_TRIANGLES):
        """Wrap one local surface; split it when it is above the staging limit."""
        if triangleCount(data) > STAGE_ABOVE_TRIANGLES:
            return cls(tuple(key), splitPolyData(data, block), reduced)
        return cls(tuple(key), [data], reduced)


def surfacesFromBoundary(boundary, block: int = BLOCK_TRIANGLES) -> list:
    """``ScreenSurface`` list from ``{region: {patch: vtkPolyData}}``.

    That is the shape of the data server's ``readBoundary`` answer (A2.3,
    DataServerClient.readBoundary) and of the local boundary reader grouped by
    region; keys are ``('boundary', region, patch)``."""
    surfaces = []
    for region, patches in (boundary or {}).items():
        for patch, data in (patches or {}).items():
            if data is not None:
                surfaces.append(ScreenSurface.fromPolyData(('boundary', region, patch), data,
                                                           block=block))
    return surfaces


def surfacesFromComposite(data, prefix=('dataset',), block: int = BLOCK_TRIANGLES) -> list:
    """``ScreenSurface`` list from the polydata leaves of a composite (the data
    server's ``readTime`` / ``readMesh`` answers, ``vtkMultiBlockDataSet``
    copies).  A leaf's key is ``prefix`` plus its block names (or indices).
    Volume leaves are not surfaces: the graphics pipeline turns them into one."""
    surfaces = []

    def walk(node, path):
        if node is None:
            return
        if node.IsA('vtkPolyData'):
            surfaces.append(ScreenSurface.fromPolyData(tuple(prefix) + tuple(path), node, block=block))
            return
        if node.IsA('vtkMultiBlockDataSet'):
            for index in range(node.GetNumberOfBlocks()):
                meta = node.GetMetaData(index) if node.HasMetaData(index) else None
                name = meta.Get(node.NAME()) if meta is not None and meta.Has(node.NAME()) else None
                walk(node.GetBlock(index), path + (name if name else index,))

    walk(data, ())
    return surfaces


# --------------------------------------------------------------------------- #
# first draw in blocks
# --------------------------------------------------------------------------- #
def _address(obj) -> str:
    if obj is None:
        return ''
    try:
        return str(obj.__this__)
    except AttributeError:
        return str(id(obj))


def _drawState(actor):
    """(mapper, input, input MTime) of ``actor``: what its last upload was of."""
    mapper = actor.GetMapper() if hasattr(actor, 'GetMapper') else None
    if mapper is None:
        return None, None
    try:
        data = mapper.GetInputDataObject(0, 0)
    except Exception:   # noqa: BLE001 - a mapper with no input port
        data = None
    mtime = int(data.GetMTime()) if data is not None else 0
    return (_address(mapper), _address(data), mtime), data


_stagers: 'weakref.WeakSet[FirstDrawStager]' = weakref.WeakSet()


class FirstDrawStager:
    """Draw a large set of new surfaces a block per frame (renderer observers).

    At each frame start the visible actors that were never drawn are summed.
    When they exceed ``above`` triangles, actors after the first ``block``
    triangles are hidden for this frame only (their visibility is put back at
    the frame's end, so nothing outside the frame sees it) and the next frame
    is asked for through ``requestRender``.  An actor that was drawn before is
    never held back: when its input changes it is drawn at once with the new
    data (the old picture stays until the new one is ready).
    """

    def __init__(self, renderer, requestRender: Callable[[], None], *,
                 block: int = BLOCK_TRIANGLES, above: int = STAGE_ABOVE_TRIANGLES):
        self._renderer = renderer
        self._request = requestRender
        self.block = int(block)
        self.above = int(above)
        self._drawn: dict = {}
        self._held: list = []
        self._full = False
        self._staging = False
        self.stagedFrames = 0
        self._tags = [renderer.AddObserver('StartEvent', self._start, 10.0),
                      renderer.AddObserver('EndEvent', self._end, -10.0)]
        _stagers.add(self)

    def detach(self) -> None:
        self._restore()
        for tag in self._tags:
            self._renderer.RemoveObserver(tag)
        self._tags = []
        _stagers.discard(self)

    def drawAllNext(self) -> None:
        """The next frame draws everything (a capture must see the whole scene)."""
        self._full = True

    def pending(self) -> int:
        """Triangles of visible actors not drawn yet."""
        total = 0
        for actor in self._visibleActors():
            state, data = _drawState(actor)
            if id(actor) not in self._drawn and state is not None:
                total += triangleCount(data)
        return total

    def _visibleActors(self):
        actors = self._renderer.GetActors()
        actors.InitTraversal()
        actor = actors.GetNextActor()
        while actor is not None:
            if actor.GetVisibility():
                yield actor
            actor = actors.GetNextActor()

    def _start(self, *_):
        drawn = {}
        new = []
        actors = self._renderer.GetActors()
        actors.InitTraversal()
        actor = actors.GetNextActor()
        while actor is not None:
            key = id(actor)
            if not actor.GetVisibility():
                if key in self._drawn:          # hidden now, drawn before
                    drawn[key] = self._drawn[key]
            else:
                state, data = _drawState(actor)
                if state is not None:
                    if key in self._drawn:
                        drawn[key] = state      # drawn before: never held back
                    else:
                        new.append((actor, state, triangleCount(data)))
            actor = actors.GetNextActor()
        full, self._full = self._full, False
        total = sum(t for _a, _s, t in new)
        # once a staged draw has begun it goes on block by block to the end
        limit = self.block if self._staging else self.above
        if full or total <= limit:
            self._staging = False
            for actor, state, _t in new:
                drawn[id(actor)] = state
            self._drawn = drawn
            return
        budget = self.block
        for actor, state, tris in new:
            if budget > 0:
                drawn[id(actor)] = state
                budget -= tris
            else:
                actor.SetVisibility(0)
                self._held.append(actor)
        self._drawn = drawn
        self._staging = bool(self._held)
        if self._held:
            self.stagedFrames += 1

    def _restore(self) -> bool:
        held, self._held = self._held, []
        for actor in held:
            actor.SetVisibility(1)
        return bool(held)

    def _end(self, *_):
        if self._restore():
            try:
                self._request()
            except Exception:   # noqa: BLE001 - a closed view: nothing to draw
                logger.debug('staged draw: next frame not requested', exc_info=True)


def drawEverythingNext() -> None:
    """Capture settler: every stager draws the whole scene in its next frame."""
    for stager in list(_stagers):
        stager.drawAllNext()


def _registerSettler() -> None:
    from foamflow.base.render import capture_settle
    capture_settle.register(drawEverythingNext)


_registerSettler()


__all__ = ['BLOCK_TRIANGLES', 'blockRanges', 'extractBlock', 'FirstDrawStager', 'LOD_EDGES_ABOVE_TRIANGLES',
           'LOD_PLAIN_ABOVE_TRIANGLES', 'LOD_TARGET_TRIANGLES', 'STAGE_ABOVE_TRIANGLES',
           'ScreenSurface', 'drawEverythingNext', 'surfacesFromBoundary', 'surfacesFromComposite', 'edgesShown', 'lodWanted', 'reduceBlock',
           'reducedCopy', 'reducedCopyJobs', 'splitPolyData', 'triangleCount']
