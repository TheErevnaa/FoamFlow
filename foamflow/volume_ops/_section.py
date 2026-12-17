"""Live plane cut engine of the section tool (Phase 1, package s2; R11.14 A2.4 P4).

Moved here from ``view/results/workspace/section_cut.py`` (which re-exports it):
it runs where the volume is held, behind the ``section.*`` requests of
``locate_ops`` (local mode: the window's VTK worker; server mode: A2.3's data
server).  No Qt.

``PlaneScaffold.getDataSet`` rebuilds a full-mesh ``vtkAppendFilter`` and a new
``vtkPlane``/``vtkCutter`` on every call.  ``LiveSectionCut`` builds that
pipeline once and, per call, only moves the plane and updates.

Thread safety: instances are used from FoamFlow's single VTK worker thread
(``foamflow_core/vtk_threads.py``) or the GUI thread, never both at once, so
there are no locks.  GH S11 (FRZ-13): on a large mesh the section tool builds
the cut with ``prepared_cut`` in the worker (merge + reduced image, on a
``snapshot_mesh`` taken on the GUI thread), then previews on the reduced image
(``preview_reduced``, GUI thread) and runs the exact cut (``cut``) in the
worker only: the exact and the reduced cutters are separate objects.

Cutter choice (measured, see the s2 report): ``vtkCutter`` is used.  On a 100k
cell hex grid ``vtkPlaneCutter`` returned a different data layout (and, on
repeated moves, its cost was not lower), so the simpler ``vtkCutter`` with a
persistent ``vtkPlane`` is the drop-in that matches today's output.  Set
``LiveSectionCut.CUTTER = 'plane_cutter'`` to use ``vtkPlaneCutter`` instead
(its output is converted to ``vtkPolyData``).
"""
from __future__ import annotations

import time

from vtkmodules.vtkCommonDataModel import (
    vtkCompositeDataSet, vtkDataSet, vtkImageData, vtkPlane,
    vtkPolyData, vtkUnstructuredGrid,
)
from vtkmodules.vtkFiltersCore import vtkAppendFilter, vtkCutter, vtkPlaneCutter
from vtkmodules.vtkFiltersCore import vtkAppendPolyData
from vtkmodules.vtkFiltersCore import vtkClipPolyData
from vtkmodules.vtkFiltersCore import vtkResampleToImage

_REDUCED_LONGEST_SIDE = 64      # cells on the longest bounding-box side


def _leaves(obj):
    """Yield (name, dataset) for every non-empty leaf of a composite dataset."""
    if obj is None:
        return
    if not obj.IsA('vtkCompositeDataSet'):
        yield None, obj
        return
    it = obj.NewIterator()
    it.SkipEmptyNodesOn()
    it.InitTraversal()
    while not it.IsDoneWithTraversal():
        name = None
        if it.HasCurrentMetaData():
            name = it.GetCurrentMetaData().Get(vtkCompositeDataSet.NAME())
        ds = it.GetCurrentDataObject()
        if ds is not None and ds.GetNumberOfCells() > 0:
            yield name, ds
        it.GoToNextItem()


def merge_mesh(mesh) -> vtkDataSet:
    """One dataset out of ``mesh``.  A plain dataset is returned as is.

    A multiblock is merged once with ``vtkAppendFilter``; when any leaf is
    named ``internalMesh`` only those leaves are used (patches are excluded,
    as ``collectInternalMesh`` does).
    """
    if mesh is None:
        raise ValueError('mesh is None')
    if not mesh.IsA('vtkCompositeDataSet'):
        return mesh
    items = list(_leaves(mesh))
    internal = [d for n, d in items if n == 'internalMesh']
    chosen = internal or [d for _, d in items]
    if not chosen:
        raise ValueError('mesh has no non-empty block')
    if len(chosen) == 1 and chosen[0].IsA('vtkUnstructuredGrid'):
        return chosen[0]
    app = vtkAppendFilter()
    for d in chosen:
        c = d.NewInstance()
        c.ShallowCopy(d)
        app.AddInputData(c)
    app.Update()
    out = vtkUnstructuredGrid()
    out.ShallowCopy(app.GetOutput())
    return out


def snapshot_mesh(mesh):
    """A shallow copy of ``mesh`` for the VTK worker (GUI thread, cheap).

    A dataset is shallow-copied; a composite becomes a flat multiblock of
    shallow copies of its non-empty leaves, names kept, so ``merge_mesh``
    picks the same leaves.  The worker then never reads an object the GUI
    thread may touch (cached bounds, cell links)."""
    if mesh is None:
        raise ValueError('mesh is None')
    if not mesh.IsA('vtkCompositeDataSet'):
        copy = mesh.NewInstance()
        copy.ShallowCopy(mesh)
        return copy
    from vtkmodules.vtkCommonDataModel import vtkMultiBlockDataSet
    flat = vtkMultiBlockDataSet()
    for name, ds in _leaves(mesh):
        copy = ds.NewInstance()
        copy.ShallowCopy(ds)
        i = flat.GetNumberOfBlocks()
        flat.SetBlock(i, copy)
        if name is not None:
            flat.GetMetaData(i).Set(vtkCompositeDataSet.NAME(), name)
    return flat


def cell_count(mesh) -> int:
    try:
        return int(mesh.GetNumberOfCells()) if mesh is not None else 0
    except (AttributeError, TypeError):
        return 0


def prepared_cut(snapshot, bounds_min=None, bounds_max=None, cutter=None):
    """A ``LiveSectionCut`` with its merged mesh and reduced image built.

    Runs in the VTK worker on a ``snapshot_mesh`` copy."""
    cut = LiveSectionCut(snapshot, cutter)
    cut.set_bounds_clip(bounds_min, bounds_max)
    cut.build_reduced()
    return cut


def _to_polydata(obj) -> vtkPolyData:
    """Flatten a filter output (polydata or composite) into a vtkPolyData."""
    if obj is not None and obj.IsA('vtkPolyData'):
        return obj
    parts = [d for _, d in _leaves(obj) if d.IsA('vtkPolyData')]
    if not parts:
        return vtkPolyData()
    if len(parts) == 1:
        return parts[0]
    app = vtkAppendPolyData()
    for p in parts:
        app.AddInputData(p)
    app.Update()
    return app.GetOutput()


def _copy_out(pd) -> vtkPolyData:
    out = vtkPolyData()
    out.ShallowCopy(pd)
    return out


class _Cutter:
    """Persistent plane + cutter (+ optional six bound clips) on one dataset."""

    def __init__(self, data, kind: str):
        self.kind = kind
        self.plane = vtkPlane()
        self.plane.SetNormal(0.0, 0.0, 1.0)
        if kind == 'plane_cutter':
            self.cutter = vtkPlaneCutter()
            self.cutter.SetPlane(self.plane)
            self.cutter.SetInputData(data)
            self.cutter.BuildTreeOn()
            self.cutter.BuildHierarchyOn()
            self.cutter.MergePointsOn()
            self.cutter.InterpolateAttributesOn()
        else:
            self.cutter = vtkCutter()
            self.cutter.SetCutFunction(self.plane)
            self.cutter.SetInputData(data)
        self.cutter.SetOutputPointsPrecision(1)   # vtkAlgorithm.DOUBLE_PRECISION
        self.clips: list[vtkClipPolyData] = []
        self.tail = self.cutter

    def set_bounds(self, bmin, bmax):
        self.clips = []
        last = self.cutter
        if bmin is not None and bmax is not None:
            for axis in range(3):
                for value, sign in ((bmin[axis], 1.0), (bmax[axis], -1.0)):
                    o, n = [0.0] * 3, [0.0] * 3
                    o[axis], n[axis] = float(value), sign
                    half = vtkPlane()
                    half.SetOrigin(*o)
                    half.SetNormal(*n)
                    clip = vtkClipPolyData()
                    clip.SetOutputPointsPrecision(1)
                    if last is self.cutter and self.kind == 'plane_cutter':
                        # vtkPlaneCutter output may be composite; flatten first
                        clip.SetInputData(_to_polydata(self._cutter_out()))
                    else:
                        clip.SetInputConnection(last.GetOutputPort())
                    clip.SetClipFunction(half)
                    self.clips.append(clip)
                    last = clip
        self.tail = last

    def _cutter_out(self):
        return self.cutter.GetOutputDataObject(0)

    def run(self, origin, normal) -> vtkPolyData:
        self.plane.SetOrigin(float(origin[0]), float(origin[1]), float(origin[2]))
        self.plane.SetNormal(float(normal[0]), float(normal[1]), float(normal[2]))
        self.cutter.Modified()
        self.cutter.Update()
        if self.kind == 'plane_cutter' and self.clips:
            # input of the first clip is a flattened copy; rebuild per call
            first = self.clips[0]
            first.SetInputData(_to_polydata(self._cutter_out()))
        if self.tail is not self.cutter:
            self.tail.Update()
            return _copy_out(self.tail.GetOutput())
        return _copy_out(_to_polydata(self._cutter_out()))


class LiveSectionCut:
    """Persistent plane cut of one mesh, with a coarse fallback while dragging."""

    CUTTER = 'cutter'   # 'cutter' (vtkCutter) | 'plane_cutter' (vtkPlaneCutter)

    def __init__(self, mesh, cutter: str | None = None):
        self._kind = cutter or self.CUTTER
        self.last_ms: float = 0.0
        self.over_budget: bool = False
        self._bmin = None
        self._bmax = None
        self._data = None
        self._exact: _Cutter | None = None
        self._reduced_data = None
        self._reduced: _Cutter | None = None
        self.set_mesh(mesh)

    # -- mesh ------------------------------------------------------------
    def set_mesh(self, mesh) -> None:
        self._data = merge_mesh(mesh)
        self._exact = _Cutter(self._data, self._kind)
        self._exact.set_bounds(self._bmin, self._bmax)
        self._reduced_data = None
        self._reduced = None

    @property
    def merged_mesh(self):
        return self._data

    @property
    def exact_filter(self):
        """The persistent cutter filter (identity is stable across cut())."""
        return self._exact.cutter

    def set_bounds_clip(self, bounds_min, bounds_max) -> None:
        if bounds_min is None or bounds_max is None:
            self._bmin = self._bmax = None
        else:
            self._bmin = tuple(float(v) for v in bounds_min)
            self._bmax = tuple(float(v) for v in bounds_max)
        self._exact.set_bounds(self._bmin, self._bmax)
        if self._reduced is not None:
            self._reduced.set_bounds(self._bmin, self._bmax)

    # -- cuts ------------------------------------------------------------
    def cut(self, origin, normal) -> vtkPolyData:
        t0 = time.perf_counter()
        out = self._exact.run(origin, normal)
        self.last_ms = (time.perf_counter() - t0) * 1000.0
        return out

    def _build_reduced(self):
        data = self._data
        b = data.GetBounds()
        spans = [max(b[2 * i + 1] - b[2 * i], 0.0) for i in range(3)]
        longest = max(spans) or 1.0
        h = longest / _REDUCED_LONGEST_SIDE
        dims = [max(2, int(round(s / h)) + 1) for s in spans]
        r = vtkResampleToImage()
        r.SetInputDataObject(data)
        r.SetSamplingDimensions(*dims)
        r.SetUseInputBounds(True)
        r.Update()
        img = vtkImageData()
        img.ShallowCopy(r.GetOutput())
        self._reduced_data = img
        self._reduced = _Cutter(img, 'cutter')
        self._reduced.set_bounds(self._bmin, self._bmax)

    def build_reduced(self) -> None:
        """Build the coarse image used while dragging (worker or GUI thread)."""
        if self._reduced is None:
            self._build_reduced()

    @property
    def reduced_ready(self) -> bool:
        return self._reduced is not None

    def preview_reduced(self, origin, normal) -> vtkPolyData:
        """Cut of the reduced image only (it must be built)."""
        t0 = time.perf_counter()
        out = self._reduced.run(origin, normal)
        self.last_ms = (time.perf_counter() - t0) * 1000.0
        return out

    def preview(self, origin, normal, budget_ms: float = 50.0):
        """Return ``(polydata, exact)``; see the module notes on the latch."""
        if not self.over_budget:
            out = self.cut(origin, normal)
            if self.last_ms > budget_ms:
                self.over_budget = True
            return out, True
        t0 = time.perf_counter()
        if self._reduced is None:
            self._build_reduced()
        out = self._reduced.run(origin, normal)
        self.last_ms = (time.perf_counter() - t0) * 1000.0
        return out, False

    # -- drag ------------------------------------------------------------
    def begin_drag(self) -> None:
        self.over_budget = False

    def end_drag(self) -> None:
        self.over_budget = False


# ---------------------------------------------------------------------- #
# cap of a plane clip (moved from view/results/workspace/section_cap.py, A2.4 P4)
def capPolyData(dataSet, origin, normal) -> vtkPolyData:
    """Filled polygons where the plane cuts ``dataSet``.

    Surfaces (polydata) are cut into loops which ``vtkContourTriangulator``
    fills; a volume is cut into its section face directly.  Every point and
    cell array of the input exists on the cap with the same name, so the cap
    can be appended to the clipped surface without losing a field."""
    from vtkmodules.vtkFiltersCore import (vtkCellDataToPointData, vtkCleanPolyData,
                                           vtkPointDataToCellData)
    from vtkmodules.vtkFiltersGeneral import vtkContourTriangulator
    plane = vtkPlane()
    plane.SetOrigin(*[float(v) for v in origin])
    plane.SetNormal(*[float(v) for v in normal])

    toPoints = vtkCellDataToPointData()
    toPoints.PassCellDataOff()
    toPoints.SetInputDataObject(dataSet)
    cutter = vtkCutter()
    cutter.SetCutFunction(plane)
    cutter.SetInputConnection(toPoints.GetOutputPort())
    cutter.Update()
    cut = cutter.GetOutput()
    if cut.GetNumberOfCells() == 0:
        return vtkPolyData()

    if cut.GetNumberOfPolys() == 0:          # a surface: fill the loops
        clean = vtkCleanPolyData()
        clean.SetInputData(cut)
        tri = vtkContourTriangulator()
        tri.SetInputConnection(clean.GetOutputPort())
        tri.Update()
        faces = tri.GetOutput()
    else:                                    # a volume: the cut is the face
        faces = cut
    if faces.GetNumberOfCells() == 0:
        return vtkPolyData()

    toCells = vtkPointDataToCellData()
    toCells.PassPointDataOn()
    toCells.SetInputData(faces)
    toCells.Update()
    out = vtkPolyData()
    out.DeepCopy(toCells.GetOutput())
    _matchArrays(out, dataSet)
    return out


def _matchArrays(cap, source) -> None:
    """Give the cap a cell array for every cell array of the source that it
    lacks (a point array of the same name is averaged onto cells already, so
    this only covers arrays the cutter could not interpolate)."""
    cells = cap.GetCellData()
    for i in range(source.GetCellData().GetNumberOfArrays()):
        arr = source.GetCellData().GetArray(i)
        if arr is None or cells.GetArray(arr.GetName()) is not None:
            continue
        filler = arr.NewInstance()
        filler.SetName(arr.GetName())
        filler.SetNumberOfComponents(arr.GetNumberOfComponents())
        filler.SetNumberOfTuples(cap.GetNumberOfCells())
        filler.Fill(0)
        cells.AddArray(filler)


def capSource(data):
    """The surface a cap is cut from: ``data`` itself when it is polydata; for a
    volume or a composite, its outer surface (FF-1115p: the faces two processor
    pieces share are not part of it, so the cut loops close on the real wall)."""
    if isinstance(data, vtkPolyData):
        return data
    from foamflow.volume_ops import rules
    if data.IsA('vtkCompositeDataSet'):
        pieces = [d for _n, d in _leaves(data)]
        if pieces and all(p.IsA('vtkPolyData') for p in pieces):
            return _to_polydata(data)
        return rules.outerSurface(pieces)
    return rules.outerSurface([data])
