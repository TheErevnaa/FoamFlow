# -*- coding: utf-8 -*-
"""Less detail while the camera moves, full detail at rest (GH S10c).

Ported from FoamMesh ``src/foammesh/rendering/interaction_lod.py`` (same
owner, same licence), adapted to FoamFlow: the reduced copies are built on
FoamFlow's shared VTK worker (``foamflow_core.vtk_threads.vtk_run_in_thread``)
and swapped in by mapper, not by a second actor.

What it does
------------
A still frame draws everything.  While the camera is dragged, a scene whose
full-detail frames are slow draws a reduced stand-in of each large part, and
the full parts come back the moment the mouse is let go.

* **Built off the GUI thread.**  A part's stand-in is made by
  ``vtkQuadricClustering`` in a job run through ``vtk_run_in_thread`` (one job
  per part, so other VTK work is not locked out for long).  The job reads a
  new ``vtkPolyData`` that *shares* the part's points and cells
  (:func:`shared_view`): nothing is copied, and the data on screen is never
  touched by the worker.  The part's bounds are computed on the GUI thread
  before the job, so the worker never writes the shared points' bounds cache.
  ``vtk_run_in_thread`` takes ``vtkThreadLock`` and sets ``holdRendering()``
  for each job, like every other VTK worker job; nothing here bypasses them.
* **Swapped by mapper.**  At interaction start each swapped part's actor gets
  the stand-in's mapper (``actor.SetMapper``); at the end its own mapper goes
  back.  The part's own mapper is never modified, so its GPU buffers are kept
  and nothing is re-uploaded on release (measured: the first full frame after
  a swap back costs the same as a steady one).  Because the *actor* is the
  same object, everything set on it while the stand-in is shown applies to
  what is drawn and stays after the swap back: visibility, property (colour,
  opacity, representation), transform, pickability.  Colouring set on the
  mapper (scalar visibility, lookup table, range, array, clipping planes) is
  copied onto the stand-in at swap time; if something changes the stand-in's
  mapper while it is shown (a colour-by, a clip plane, new input data), that
  change is copied back onto the part's own mapper at the swap back.
* **Only while it matches.**  A stand-in remembers the input it was made
  from (by address) and that input's modification time.  A filter, a reload or
  a new time step changes the input; the stand-in is then stale and the part
  is drawn in full until a new one is ready.  Mapper clipping planes do not
  make it stale: the stand-in is clipped by the same plane objects.  Up to
  :data:`VARIANTS_KEPT` stand-ins per part are kept, so taking a cut off
  brings the previous one back without another build.
* **Engaged on frame time.**  The view (or :meth:`InteractionDetail.attach`)
  reports how long each full-detail frame took.  When the last
  :data:`FRAMES_AVERAGED` averaged more than ``frame_budget`` seconds, the
  scene wants stand-ins; they are built in the background and used from the
  next drag.  A scene with more than ``interactive_faces`` faces wants them
  whatever the frame time; ``forced`` reduces any scene bigger than the
  target.
* **Actors added, removed or hidden while active.**  An actor added during a
  drag is drawn in full.  An actor removed during a drag gets its own mapper
  back at the swap back and its stand-ins are dropped.  A hidden part is not
  swapped; hiding a swapped part hides it at once (same actor).

``vtkQuadricLODActor`` / ``vtkLODActor`` / ``vtkLODProp3D`` manage their own
detail and are skipped unless ``include_lod_actors`` is set; ``exclude`` skips
any other actor (for example one whose owner swaps its own proxy).

Thresholds (defaults are the source project's values for a GPU it has not
measured, its ``UNKNOWN`` display budget, and its module constants):

====================  ==========  ==========================================
parameter             default     meaning
====================  ==========  ==========================================
``frame_budget``      0.033 s     slower full-detail frames stutter (30 fps)
``frames_averaged``   3           frames averaged before deciding
``target_triangles``  500 000     triangles the whole scene's stand-ins keep
``interactive_faces`` 1 000 000   above this a drag always reduces (None: off)
``min_part_cells``    50 000      smaller parts are drawn in full while moving
``max_divisions``     2048        clustering divisions along one axis
====================  ==========  ==========================================

On a scene of many small patches (FoamFlow's usual boundary set) the part
floor of 50 000 leaves every patch in full; pass a lower ``min_part_cells``
(the GH bench uses 2 000).

Pure VTK plus asyncio; no Qt.
"""
from __future__ import annotations

import asyncio
import logging
import math
import time
from collections import deque
from dataclasses import dataclass

from foamflow.core_utils import tasks

logger = logging.getLogger(__name__)

#: A full-detail frame slower than this (33 ms, 30 fps) is a stuttering one.
FRAME_BUDGET_SECONDS = 0.033
#: How many full-detail frames are averaged to decide a scene is too slow.
FRAMES_AVERAGED = 3
#: Triangles the whole scene's stand-ins are reduced to.
TARGET_TRIANGLES = 500_000
#: Faces above which a drag reduces detail whatever the frame time.
INTERACTIVE_FACES = 1_000_000
#: A part with fewer cells than this is drawn in full while moving.
MIN_PART_CELLS = 50_000
#: The most clustering divisions along one axis.
MAX_DIVISIONS = 2048
#: Stand-ins kept per part: the one for what it shows now and the one for
#: what it showed before a cut.
VARIANTS_KEPT = 2

_LOD_CLASSES = ('vtkQuadricLODActor', 'vtkLODActor', 'vtkLODProp3D')


def _cells(data) -> int:
    try:
        return int(data.GetNumberOfPolys() + data.GetNumberOfStrips()
                   + data.GetNumberOfLines())
    except AttributeError:
        return int(data.GetNumberOfCells())


def _address(data) -> str:
    try:
        return str(data.__this__)
    except AttributeError:
        return str(id(data))


def _polydata_of(mapper):
    if mapper is None or not hasattr(mapper, 'GetInput'):
        return None
    data = mapper.GetInput()
    if data is None or not data.IsA('vtkPolyData'):
        return None
    return data


def _colours_by_points(mapper, data) -> bool:
    """True when the mapper colours by point data, which the stand-in lacks
    (clustering keeps cell data only)."""
    if not mapper.GetScalarVisibility():
        return False
    mode = mapper.GetScalarMode()
    # VTK_SCALAR_MODE_DEFAULT 0, USE_POINT_DATA 1, USE_CELL_DATA 2,
    # USE_POINT_FIELD_DATA 3, USE_CELL_FIELD_DATA 4, USE_FIELD_DATA 5.
    if mode in (1, 3):
        return True
    if mode == 0:
        return (data.GetPointData().GetScalars() is not None
                and data.GetCellData().GetScalars() is None)
    return False


def divisions_for(bounds, target_triangles: int,
                  max_divisions: int = MAX_DIVISIONS) -> tuple[int, int, int]:
    """Clustering divisions that leave about ``target_triangles``.

    A surface clustered into cells of size ``h`` keeps about one vertex per
    occupied cell and two triangles per vertex; the occupied cells are
    estimated from the bounding box's surface area.
    """
    sizes = [max(0.0, float(bounds[2 * i + 1]) - float(bounds[2 * i]))
             for i in range(3)]
    a, b, c = sizes
    area = 2.0 * (a * b + b * c + c * a)
    vertices = max(1.0, target_triangles / 2.0)
    if area <= 0.0:
        longest = max(sizes) or 1.0
        h = longest / max(1.0, vertices)
    else:
        h = math.sqrt(area / vertices)
    if h <= 0.0:
        return (1, 1, 1)
    return tuple(max(1, min(max_divisions, int(math.ceil(size / h))))
                 for size in sizes)


def reduce(source, target_triangles: int, bounds=None,
           max_divisions: int = MAX_DIVISIONS):
    """A reduced copy of the polydata ``source`` (safe in a worker thread).

    ``source`` must be a ``vtkPolyData`` no other thread modifies; the caller
    hands one that shares the part's arrays (:func:`shared_view`).  Cell data
    is carried over so a cell-coloured part keeps its colours.
    """
    from vtkmodules.vtkFiltersCore import vtkQuadricClustering

    if bounds is None:
        bounds = source.GetBounds()
    clustering = vtkQuadricClustering()
    clustering.SetInputData(source)
    clustering.AutoAdjustNumberOfDivisionsOff()
    clustering.SetNumberOfDivisions(
        *divisions_for(bounds, target_triangles, max_divisions))
    clustering.CopyCellDataOn()
    clustering.UseInputPointsOff()
    clustering.Update()
    output = clustering.GetOutput()
    clustering.SetInputData(None)
    return output


def shared_view(data):
    """A new polydata over ``data``'s points and cells: nothing is copied.

    Each cell list is a new ``vtkCellArray`` over the part's own offset and
    connectivity arrays, so the traversal cursor the clustering moves is not
    the part's.
    """
    from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData

    def cells(source):
        copy = vtkCellArray()
        if source is not None and source.GetNumberOfCells():
            copy.SetData(source.GetOffsetsArray(),
                         source.GetConnectivityArray())
        return copy

    view = vtkPolyData()
    view.SetPoints(data.GetPoints())
    view.SetPolys(cells(data.GetPolys()))
    view.SetStrips(cells(data.GetStrips()))
    view.SetLines(cells(data.GetLines()))
    view.GetCellData().ShallowCopy(data.GetCellData())
    return view


@dataclass
class Job:
    """One part's stand-in to make: :meth:`run` is safe in a worker thread."""
    actor: object
    mapper: object
    data: object
    mtime: int
    view: object
    target: int
    bounds: tuple
    max_divisions: int = MAX_DIVISIONS

    def run(self):
        return reduce(self.view, self.target, self.bounds, self.max_divisions)


class _Record:
    __slots__ = ('actor', 'mapper', 'key', 'mtime', 'lodMapper', 'swapped',
                 'setupMTime', 'reduced')

    def __init__(self, actor, mapper, data, mtime, lodMapper, reduced):
        self.actor = actor
        #: The part's own mapper the stand-in was made for.
        self.mapper = mapper
        #: Which data object it was made from, by address, so a cut's old
        #: output is not kept alive.  A freed address can only come back with
        #: a newer modification time, so the pair never matches wrongly.
        self.key = _address(data)
        self.mtime = mtime
        self.lodMapper = lodMapper
        self.reduced = reduced
        self.swapped = False
        self.setupMTime = 0


def _copyMapperState(target, source) -> None:
    """Colour ``target`` the way ``source`` colours now; share its planes."""
    planes = source.GetClippingPlanes()
    count = planes.GetNumberOfItems() if planes is not None else 0
    held = target.GetClippingPlanes()
    same = (held is not None and held.GetNumberOfItems() == count
            and all(held.GetItem(i) is planes.GetItem(i) for i in range(count)))
    if not same:
        target.RemoveAllClippingPlanes()
        for index in range(count):
            target.AddClippingPlane(planes.GetItem(index))
    target.SetScalarVisibility(source.GetScalarVisibility())
    target.SetScalarMode(source.GetScalarMode())
    target.SetColorMode(source.GetColorMode())
    # GetLookupTable() creates a default table (and modifies the mapper)
    # when there is none; a mapper that does not colour by scalars is not
    # asked, so the part's own mapper stays unmodified and keeps its buffers.
    if source.GetScalarVisibility():
        table = source.GetLookupTable()
        if not target.GetScalarVisibility() or                 target.GetLookupTable() is not table:
            target.SetLookupTable(table)
    target.SetScalarRange(source.GetScalarRange())
    target.SetUseLookupTableScalarRange(source.GetUseLookupTableScalarRange())
    target.SetInterpolateScalarsBeforeMapping(
        source.GetInterpolateScalarsBeforeMapping())
    target.SetArrayAccessMode(source.GetArrayAccessMode())
    name = source.GetArrayName()
    if name:
        target.SetArrayName(name)
    target.SetArrayId(source.GetArrayId())
    target.SetArrayComponent(source.GetArrayComponent())
    target.SetResolveCoincidentTopology(source.GetResolveCoincidentTopology())
    from vtkmodules.vtkCommonCore import reference
    for kind in ('Polygon', 'Line'):
        factor, units = reference(0.0), reference(0.0)
        getattr(source, f'GetRelativeCoincidentTopology{kind}'
                        'OffsetParameters')(factor, units)
        getattr(target, f'SetRelativeCoincidentTopology{kind}'
                        'OffsetParameters')(factor.get(), units.get())


class InteractionDetail:
    """Reduced stand-ins of one renderer's large parts, and the swap."""

    def __init__(self, renderer, *,
                 frame_budget: float = FRAME_BUDGET_SECONDS,
                 frames_averaged: int = FRAMES_AVERAGED,
                 target_triangles: int = TARGET_TRIANGLES,
                 interactive_faces: int | None = INTERACTIVE_FACES,
                 min_part_cells: int = MIN_PART_CELLS,
                 max_divisions: int = MAX_DIVISIONS,
                 include_lod_actors: bool = False,
                 exclude=None,
                 runner=None):
        self._renderer = renderer
        self.frame_budget = float(frame_budget)
        self.target_triangles = int(target_triangles)
        self.interactive_faces = interactive_faces
        self.min_part_cells = int(min_part_cells)
        self.max_divisions = int(max_divisions)
        self.include_lod_actors = include_lod_actors
        #: ``exclude(actor) -> bool``: parts never reduced (for example an
        #: actor whose owner already swaps its own interaction proxy).
        self.exclude = exclude
        #: ``async runner(func, *args)``; default ``vtk_run_in_thread``.
        self._runner = runner
        #: Per part (by ``id(actor)``): its stand-ins, newest last.
        self._records: dict[int, list[_Record]] = {}
        self._active = False
        self._frames: deque = deque(maxlen=max(1, int(frames_averaged)))
        #: Reduce any scene bigger than the target, whatever its frame time.
        self.forced = False
        self._building = None
        self._observers = []
        self._frameStart = None
        self._renderAfterBuild = None

    # -- the scene --------------------------------------------------------

    def renderer(self):
        return self._renderer

    def _skipped(self, actor) -> bool:
        if self.exclude is not None and self.exclude(actor):
            return True
        if self.include_lod_actors:
            return False
        return any(actor.IsA(name) for name in _LOD_CLASSES)

    def fullMapper(self, actor):
        """The part's own mapper (the one it has outside a drag)."""
        for record in self._records.get(id(actor), ()):
            if record.swapped:
                return record.mapper
        return actor.GetMapper() if hasattr(actor, 'GetMapper') else None

    def parts(self):
        """``[(actor, mapper, polydata, cells)]`` for every visible part."""
        found = []
        actors = self._renderer.GetActors()
        actors.InitTraversal()
        actor = actors.GetNextActor()
        while actor is not None:
            if actor.GetVisibility() and not self._skipped(actor):
                mapper = self.fullMapper(actor)
                data = _polydata_of(mapper)
                if data is not None:
                    found.append((actor, mapper, data, _cells(data)))
            actor = actors.GetNextActor()
        return found

    def sceneCells(self) -> int:
        return sum(part[3] for part in self.parts())

    # -- frame time -------------------------------------------------------

    def noteFrame(self, seconds: float) -> None:
        """Record how long a full-detail frame took (stand-in frames say
        nothing about what the full parts cost and are ignored)."""
        if self._active:
            return
        try:
            seconds = float(seconds)
        except (TypeError, ValueError):
            return
        if seconds > 0.0 and math.isfinite(seconds):
            self._frames.append(seconds)

    def frameSeconds(self):
        """Mean of the last full-detail frames, or None before enough."""
        if len(self._frames) < self._frames.maxlen:
            return None
        return sum(self._frames) / len(self._frames)

    def worthTiming(self) -> bool:
        """True when the scene is bigger than its stand-ins would be."""
        return self.sceneCells() > self.target_triangles

    def slow(self) -> bool:
        mean = self.frameSeconds()
        return mean is not None and mean > self.frame_budget

    def wanted(self) -> bool:
        """True when a drag of this scene should draw stand-ins."""
        cells = self.sceneCells()
        if cells <= self.target_triangles:
            return False
        if self.forced:
            return True
        if self.interactive_faces is not None and cells > self.interactive_faces:
            return True
        return self.slow()

    # -- records ----------------------------------------------------------

    def _all(self):
        for records in self._records.values():
            yield from records

    @staticmethod
    def _current(record) -> bool:
        data = _polydata_of(record.mapper)
        return (data is not None and _address(data) == record.key
                and int(data.GetMTime()) == record.mtime)

    def _currentFor(self, actor):
        mapper = self.fullMapper(actor)
        for record in reversed(self._records.get(id(actor), ())):
            if record.mapper is mapper and self._current(record):
                return record
        return None

    def standIn(self, actor):
        """The stand-in mapper drawn for ``actor`` now, or None."""
        for record in self._records.get(id(actor), ()):
            if record.swapped:
                return record.lodMapper
        return None

    def ready(self) -> int:
        """Parts that have a stand-in matching what they show now."""
        return sum(1 for records in self._records.values()
                   if records and self._currentFor(records[0].actor) is not None)

    def jobs(self) -> list[Job]:
        """The stand-ins this scene still lacks, sized to share the target."""
        self.prune()
        if not self.wanted():
            return []
        parts = self.parts()
        total = sum(part[3] for part in parts) or 1
        wanted = []
        for actor, mapper, data, cells in parts:
            share = max(1, int(self.target_triangles * cells / total))
            if cells < self.min_part_cells or cells < 2 * share:
                continue
            if self._currentFor(actor) is not None:
                continue
            if _colours_by_points(mapper, data):
                continue
            # Bounds on this thread, so the worker never writes the shared
            # points' cached bounds.
            bounds = tuple(data.GetBounds())
            wanted.append(Job(actor, mapper, data, int(data.GetMTime()),
                              shared_view(data), share, bounds,
                              self.max_divisions))
        return wanted

    def install(self, job: Job, reduced) -> bool:
        """Keep the stand-in ``reduced`` for ``job`` (GUI thread).

        False when the part changed or left the scene while it was made.
        """
        from vtkmodules.vtkRenderingCore import vtkPolyDataMapper

        actor = job.actor
        if reduced is None or not self._renderer.HasViewProp(actor):
            return False
        if self.fullMapper(actor) is not job.mapper:
            return False
        if _polydata_of(job.mapper) is not job.data or \
                int(job.data.GetMTime()) != job.mtime:
            return False
        records = self._records.setdefault(id(actor), [])
        for old in [r for r in records
                    if r.key == _address(job.data) and not r.swapped]:
            records.remove(old)
        lodMapper = vtkPolyDataMapper()
        lodMapper.SetInputData(reduced)
        lodMapper.SetStatic(True)
        records.append(_Record(actor, job.mapper, job.data, job.mtime,
                               lodMapper, reduced))
        while len(records) > VARIANTS_KEPT:
            victim = next((r for r in records if not r.swapped), None)
            if victim is None:
                break
            records.remove(victim)
        return True

    def prune(self) -> None:
        """Forget stand-ins whose part left the scene, whose input changed
        in place, or whose part now has another mapper."""
        for key, records in list(self._records.items()):
            for record in list(records):
                if record.swapped:
                    continue
                gone = not self._renderer.HasViewProp(record.actor)
                data = _polydata_of(record.mapper)
                changed = (data is not None and _address(data) == record.key
                           and int(data.GetMTime()) != record.mtime)
                remapped = record.actor.GetMapper() is not record.mapper
                if gone or changed or remapped or data is None:
                    records.remove(record)
            if not records:
                del self._records[key]

    def clear(self) -> None:
        self.end()
        self._records.clear()
        self._frames.clear()

    # -- building ---------------------------------------------------------

    async def build(self) -> int:
        """Make the missing stand-ins on the VTK worker; the number installed.

        Run from the GUI thread's event loop.  Each part is one worker job.
        """
        runner = self._runner
        if runner is None:
            from foamflow_core.vtk_threads import vtk_run_in_thread
            runner = vtk_run_in_thread
        installed = 0
        for job in self.jobs():
            try:
                reduced = await runner(job.run)
            except Exception:
                logger.warning('interaction detail build failed for a part',
                               exc_info=True)
                continue
            if self.install(job, reduced):
                installed += 1
        return installed

    def buildSync(self) -> int:
        """Make the missing stand-ins on this thread (tests, tools)."""
        installed = 0
        for job in self.jobs():
            if self.install(job, job.run()):
                installed += 1
        return installed

    def requestBuild(self) -> bool:
        """Start :meth:`build` on the running event loop unless one runs."""
        if self._building is not None and not self._building.done():
            return False
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            try:
                loop = asyncio.get_event_loop()
            except RuntimeError:
                return False
            if not loop.is_running():
                return False
        if not self.jobs():
            return False
        self._building = tasks.spawn(self.build(), name='interaction detail build')
        return True

    # -- the swap ---------------------------------------------------------

    def begin(self) -> int:
        """Draw the stand-ins instead of their parts; the number swapped."""
        if self._active:
            return sum(1 for r in self._all() if r.swapped)
        if not self.wanted():
            return 0
        swapped = 0
        for key in list(self._records):
            records = self._records[key]
            record = self._currentFor(records[0].actor) if records else None
            if record is None:
                continue
            actor = record.actor
            if not actor.GetVisibility() or actor.GetMapper() is not record.mapper:
                continue
            if not self._renderer.HasViewProp(actor):
                continue
            _copyMapperState(record.lodMapper, record.mapper)
            record.setupMTime = record.lodMapper.GetMTime()
            actor.SetMapper(record.lodMapper)
            record.swapped = True
            swapped += 1
        self._active = swapped > 0
        return swapped

    def end(self) -> bool:
        """Every part back in full; True if anything was swapped."""
        if not self._active:
            return False
        for record in self._all():
            if not record.swapped:
                continue
            record.swapped = False
            actor = record.actor
            if actor.GetMapper() is not record.lodMapper:
                # Someone gave the actor another mapper meanwhile: keep it.
                record.mapper = None
                continue
            lod = record.lodMapper
            if lod.GetMTime() > record.setupMTime:
                self._carryBack(record)
            actor.SetMapper(record.mapper)
        self._active = False
        self.prune()
        return True

    @staticmethod
    def _carryBack(record) -> None:
        """Copy changes made to the shown stand-in onto the part's mapper."""
        lod, full = record.lodMapper, record.mapper
        if lod.GetInputDataObject(0, 0) is not record.reduced:
            connection = lod.GetInputConnection(0, 0)
            if connection is not None:
                full.SetInputConnection(connection)
        _copyMapperState(full, lod)

    def active(self) -> bool:
        return self._active

    # -- wiring -----------------------------------------------------------

    def attach(self, interactor, render_window=None, *, time_frames=True,
               auto_build=True) -> None:
        """Swap on the interactor's Start/EndInteractionEvent and time
        still frames on the render window.

        On EndInteraction the parts are put back before the style's own
        final render (observer priority above the style's).
        """
        from vtkmodules.vtkCommonCore import vtkCommand

        self.detach()
        window = render_window or interactor.GetRenderWindow()

        def started(*_):
            if self.begin() == 0 and auto_build and self.wanted():
                self.requestBuild()

        def ended(*_):
            self.end()

        self._observers.append((interactor, interactor.AddObserver(
            vtkCommand.StartInteractionEvent, started, 1.0)))
        self._observers.append((interactor, interactor.AddObserver(
            vtkCommand.EndInteractionEvent, ended, 1.0)))
        if time_frames and window is not None:
            def frameStart(*_):
                self._frameStart = time.perf_counter()

            def frameEnd(caller, *_):
                start, self._frameStart = self._frameStart, None
                if start is None or self._active:
                    return
                if not self.worthTiming():
                    return
                # The GPU finishes the frame before it is timed: the call
                # returns long before the frame is drawn otherwise.
                finish = getattr(caller, 'WaitForCompletion', None)
                if finish is not None:
                    finish()
                self.noteFrame(time.perf_counter() - start)
                if auto_build and self.slow():
                    self.requestBuild()

            self._observers.append((window, window.AddObserver(
                vtkCommand.StartEvent, frameStart)))
            self._observers.append((window, window.AddObserver(
                vtkCommand.EndEvent, frameEnd)))

    def detach(self) -> None:
        for obj, tag in self._observers:
            obj.RemoveObserver(tag)
        self._observers.clear()


__all__ = ['FRAME_BUDGET_SECONDS', 'FRAMES_AVERAGED', 'INTERACTIVE_FACES',
           'InteractionDetail', 'Job', 'MAX_DIVISIONS', 'MIN_PART_CELLS',
           'TARGET_TRIANGLES', 'VARIANTS_KEPT', 'divisions_for', 'reduce',
           'shared_view']


# ==== R11.14 A2.5 (FF-1115i): stand-ins by triangles, built early, in pieces ==
# Appended so no register-cited line above moves (FF-H712).
#
# Measured on a test PC (RTX 3050, probe of R11.14 A2.5): with ``interactive_faces``
# a 1.3 M-face boundary (the 100 M-cell box) got stand-ins although it rotates
# at 60 frames/s in full, and every scene built them at its first drag, one
# clustering job per part: the job holds the GIL for its whole run, so the
# first drag froze 0.23-0.35 s.  Three opt-in changes (the canvas turns them on;
# a detail made with the defaults behaves as before):
#
# * ``by_triangles``: a drag wants stand-ins when the scene's triangles pass
#   draw_staging.lodWanted (10 M drawn with edges, 20 M without) or its frames
#   are slow; ``interactive_faces`` is not used.
# * ``build_when_drawn``: the stand-ins are built after a frame of a scene that
#   wants them, not at the first drag.
# * a part above draw_staging.BLOCK_TRIANGLES is reduced in pieces, one worker
#   job each, on one shared bin grid (the pieces meet), so no job holds the
#   window long.
from foamflow.base.render import draw_staging as _ds  # noqa: E402


def _sceneTriangles(detail) -> tuple:
    triangles, edges = 0, False
    for actor, _mapper, data, _cells in detail.parts():
        triangles += _ds.triangleCount(data)
        edges = edges or _ds.edgesShown(actor)
    return triangles, edges


_wantedByFaces = InteractionDetail.wanted


def _wantedA25(self) -> bool:
    if not getattr(self, 'by_triangles', False):
        return _wantedByFaces(self)
    if self.sceneCells() <= self.target_triangles:
        return False
    if self.forced:
        return True
    triangles, edges = _sceneTriangles(self)
    if _ds.lodWanted(triangles, edges):
        return True
    return self.slow()


_wantedA25.__wrapped__ = _wantedByFaces
_wantedA25.__name__ = 'wanted'
_wantedA25.__qualname__ = 'InteractionDetail.wanted'
InteractionDetail.wanted = _wantedA25
InteractionDetail.by_triangles = False
InteractionDetail.build_when_drawn = False


def _pieceJobs(job: Job, block: int):
    """Worker callables that each reduce one piece of ``job``'s part, or None
    when the part is one piece."""
    ranges = _ds.blockRanges(job.view, block)
    if len(ranges) <= 1:
        return None
    divisions = divisions_for(job.bounds, job.target, job.max_divisions)
    return [(lambda a=a, b=b: _ds.reduceBlock(_ds.extractBlock(job.view, a, b),
                                              divisions, job.bounds))
            for a, b in ranges]


def _joined(parts):
    parts = [part for part in parts if part is not None and part.GetNumberOfCells()]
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


async def _buildA25(self) -> int:
    runner = self._runner
    if runner is None:
        from foamflow_core.vtk_threads import vtk_run_in_thread
        runner = vtk_run_in_thread
    installed = 0
    for job in self.jobs():
        try:
            pieces = _pieceJobs(job, _ds.BLOCK_TRIANGLES)
            if pieces is None:
                reduced = await runner(job.run)
            else:
                outputs = []
                for piece in pieces:
                    outputs.append(await runner(piece))
                reduced = _joined(outputs)
        except Exception:
            logger.warning('interaction detail build failed for a part', exc_info=True)
            continue
        if self.install(job, reduced):
            installed += 1
    return installed


_buildA25.__wrapped__ = InteractionDetail.build
_buildA25.__name__ = 'build'
_buildA25.__qualname__ = 'InteractionDetail.build'
InteractionDetail.build = _buildA25

_attachLocal = InteractionDetail.attach


def _attachA25(self, interactor, render_window=None, *, time_frames=True, auto_build=True) -> None:
    _attachLocal(self, interactor, render_window, time_frames=time_frames, auto_build=auto_build)
    window = render_window or interactor.GetRenderWindow()
    if not (auto_build and window is not None):
        return
    from vtkmodules.vtkCommonCore import vtkCommand

    def drawn(*_):
        if not self.build_when_drawn or self._active:
            return
        if self._building is not None and not self._building.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return      # no running loop (a test window, a tool): build on demand
        # after the frame, never inside it
        loop.call_soon(lambda: self.wanted() and self.requestBuild())

    self._observers.append((window, window.AddObserver(vtkCommand.EndEvent, drawn, -1.0)))


_attachA25.__wrapped__ = _attachLocal
_attachA25.__name__ = 'attach'
_attachA25.__qualname__ = 'InteractionDetail.attach'
InteractionDetail.attach = _attachA25
# ==== end of the R11.14 A2.5 block ==========================================

