#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P3's request kinds: flow pictures on the volume (R11.14 A2.4 P3).

| kind              | params (plain data)                                   | result |
|-------------------|-------------------------------------------------------|--------|
| ``stream.trace``  | ``seeds`` (n, 3), ``vector``, ``tracer`` (settings,    | blocks ``trace`` (the tracer output), |
|                   | ``tracerSettings``), ``deco`` (``decoSpec``)           | ``lines`` (decorated: line / tube / ribbon) |
| ``stream.unsteady`` | ``points`` (n, 3)                                   | numbers ``valid`` (n,) bool, ``arrays`` name -> (n, k) |
| ``pathline.trace``| ``seed``, ``field``, ``direction``, ``maxLength``,     | numbers ``points`` (n, 3) |
|                   | ``maxPoints``, ``region``, ``mode`` (region rule,      |        |
|                   | ``number_ops.regionGrid``; default ``'held'``)         |        |
| ``vector.volume`` | ``box`` (xmin, ymin, zmin, xmax, ymax, zmax),          | polydata: the grid points inside the mesh, |
|                   | ``budget``, ``vectorArray``                            | with the fields probed there |
| ``volume.image``  | ``resolution``                                         | image: the volume resampled to a voxel grid |
| ``oilflow.trace`` | ``patch``, ``region``, ``field``, ``seeds``,           | polydata: the surface-restricted lines |
|                   | ``maxSteps``, ``maxLength``, ``terminalSpeed``         | (empty with ``reason`` patch / field missing) |
| ``range.alltimes``| ``field``, ``vector``, ``component``, ``points``       | numbers ``min``, ``max``: this time's share |
|                   |                                                        | of the all-times range (the window folds the times) |

Every function here runs where the volume is: today the VTK worker of the
window (local mode), after the P1 server switch A2.3's data server.  The
window keeps what is small: seed points on a surface, glyphs on the lines and
sample points that come back, the colours, the actors.

Helpers for the window side (no Qt here either):
- ``call(kind, params, volume)``: blocking (the VTK worker, tests).  ``volume``
  is a ``VolumeRef``, a ``VolumeView`` or, in the report phase, the grid the
  window still holds (run on a view made for it, same numbers as before).
- ``requestOn(kind, params, volume)``: the awaitable form.
- ``holdTime(case, time, regions)``: another written time as a held volume
  (local: the time cache's read held here; server mode: the data server's
  ``read_time`` with ``keep``); ``releaseTime(ref)`` gives it back.
- ``Abort``: the abort flag a ``LatestJob`` sets, passed on to the filters an
  operation builds (``params['abort']``); in server mode it cancels the
  request waiting on the data server (soft cancel).
- ``isRemote(volume)``: the volume is in the data server; window code awaits
  ``requestOn`` (or computes through the VTK worker), never ``call`` on the
  window loop's thread.
- ``settingsTracer`` / ``tracerSettings`` / ``showTrace`` / ``makeDeco``: the
  window's tracer and decorator are settings holders now; they are never run
  in the window.
"""
from __future__ import annotations

import itertools
import logging
import math
import threading
import weakref

import numpy as np

from foamflow.volume_ops import result as R
from foamflow.volume_ops.ref import VolumeMeta, VolumeRef
from foamflow.volume_ops.registry import lookup, volume_op
from foamflow.volume_ops.view import LocalVolumeView, VolumeView

logger = logging.getLogger(__name__)

VALID_MASK = 'vtkValidPointMask'


# =========================================================================== #
# running an operation from the window
# =========================================================================== #
def adhocView(grid) -> LocalVolumeView:
    """A view over ``grid`` held by the caller (report phase: the window still
    has the merged grid; tests).  Not registered with the client."""
    return LocalVolumeView(VolumeRef(case='', time='', meta=VolumeMeta()), None, merged=grid)


def _view(volume):
    if isinstance(volume, VolumeView):
        return volume
    return adhocView(volume)


def _checked(kind, params):
    from foamflow.volume_ops.client import checkParams
    return checkParams(dict(params or {}))


def call(kind: str, params: dict, volume) -> R.Result:
    """Run ``kind`` on ``volume`` here and now (the VTK worker, tests, the server).

    Server mode, a ``VolumeRef``: the request goes through the window loop and
    this thread waits for the answer (``_serverFromWorker``).  Never from the
    window loop's own thread (it would wait on itself): window code awaits
    ``requestOn`` there, or runs its compute through the VTK worker
    (``isRemote`` says which volumes need that)."""
    from foamflow.volume_ops import client
    params = _checked(kind, params)
    if isinstance(volume, VolumeRef):
        if isRemote(volume):
            return _serverFromWorker(kind, params, volume)
        return client.requestBlocking(kind, params, volume)
    fn = lookup(kind)
    result = fn(_view(volume), params)
    if not isinstance(result, R.Result):
        raise TypeError(f'volume_op {kind!r} returned {type(result).__name__}, not a volume_ops Result')
    return result


async def requestOn(kind: str, params: dict, volume) -> R.Result:
    """``call`` awaited: a ref goes through ``client.request``; a grid runs on the VTK worker."""
    from foamflow.volume_ops import client
    if isinstance(volume, VolumeRef):
        try:
            return await client.request(kind, params, volume)
        except Exception as error:      # noqa: BLE001 - re-raised, as the op raised it where possible
            raise _localError(error) from error
    from foamflow_core import vtk_threads
    if vtk_threads.vtkThreadLock is None:
        return call(kind, params, volume)
    return await vtk_threads.vtk_run_in_thread(call, kind, params, volume)


def isRemote(volume) -> bool:
    """True when ``volume`` lives in the data server (server mode, a ref):
    window code must not compute on it on the window loop's thread; it awaits
    ``requestOn`` or runs its compute through the VTK worker."""
    from foamflow.volume_ops import client
    if not isinstance(volume, VolumeRef):
        return False
    return client.isRemote(volume)      # core: routing is per ref, never by MODE


#: the window's event loop, for a request made on the VTK worker in server mode
_loop = None


def bindLoop(loop) -> None:
    """Server mode: the loop that owns the data-server client (bound at app start)."""
    global _loop
    _loop = loop


def _onLoopThread(loop) -> bool:
    import asyncio
    try:
        return asyncio.get_running_loop() is loop
    except RuntimeError:
        return False


#: server error types that carry an exception the op raised, by its class name
_OP_ERRORS = {'ValueError': ValueError, 'KeyError': KeyError, 'TypeError': TypeError}


def _localError(error):
    """The exception the op raised where the volume is, as the window would
    have seen it in local mode (``pathline.trace`` raises ValueError with the
    reason shown to the user).  The server sends it as ``VolumeError``
    ``'<Class>: <text>'``; anything else is returned unchanged."""
    from foamflow.volume_ops import serving
    if getattr(error, 'kind', None) != serving.VOLUME_ERROR:
        return error
    text = str(getattr(error, 'message', '') or error)
    name, sep, rest = text.partition(': ')
    cls = _OP_ERRORS.get(name)
    return cls(rest) if cls is not None and sep else error


def _serverFromWorker(kind, params, ref):
    """Server mode from a worker thread: the request goes through the window
    loop (the pipe lives there); this thread waits for the answer.

    A superseded job's ``Abort`` (``params['abort']``) cancels the wait: the
    awaiting task is cancelled, which is the data server's soft cancel (the
    answer is dropped), and this raises ``asyncio.CancelledError``: the
    superseded ``LatestJob._job`` drops it as the newer request's (its
    generation moved on); a job that was not superseded re-raises it."""
    import asyncio
    import concurrent.futures
    from foamflow.volume_ops import client
    if _loop is None or not _loop.is_running():
        raise client.ServerModeUnavailable(
            f'{kind}: server mode from the VTK worker needs flow_ops.bindLoop(window loop)')
    if _onLoopThread(_loop):
        raise client.ServerModeUnavailable(
            f'{kind}: a blocking request on the window loop thread would wait on itself; '
            f'await flow_ops.requestOn or run it through the VTK worker')
    future = asyncio.run_coroutine_threadsafe(client.request(kind, params, ref), _loop)
    abort = _aborts.get(params.get('abort') or '')
    if abort is not None:
        abort.attach(future)
    try:
        return future.result()
    except concurrent.futures.CancelledError as error:
        raise asyncio.CancelledError(f'{kind}: superseded (the server request was cancelled)') from error
    except Exception as error:      # noqa: BLE001 - re-raised as the op raised it where possible
        raise _localError(error) from error
    finally:
        if abort is not None:
            abort.detach(future)


def isVolumeRef(volume) -> bool:
    return isinstance(volume, VolumeRef)


def diagonalOf(volume) -> float:
    """The model diagonal (``vtkDataSet.GetLength``) from the bounds (a ref: its metadata)."""
    if volume is None:
        return 0.0
    b = volume.GetBounds()
    if b[1] < b[0]:
        return 0.0
    return math.sqrt((b[1] - b[0]) ** 2 + (b[3] - b[2]) ** 2 + (b[5] - b[4]) ** 2)


def vectorAssociation(volume, name: str):
    """Where ``name`` lives on the volume: 'points' first (as the reader writes
    it), then 'cells'; None when it has no such array.  A ref answers from its
    metadata."""
    if volume is None or not name:
        return None
    if isinstance(volume, VolumeRef):
        if name in volume.meta.pointFields:
            return 'points'
        if name in volume.meta.cellFields:
            return 'cells'
        return None
    if volume.GetPointData().GetArray(name) is not None:
        return 'points'
    if volume.GetCellData().GetArray(name) is not None:
        return 'cells'
    return None


def _serverActive() -> bool:
    """A NEW case-time volume is held in the data server (core: ``client.serverActive``)."""
    from foamflow.volume_ops import client
    active = getattr(client, 'serverActive', None)
    return bool(active()) if callable(active) else False


def _sourceOf(case, time) -> str:
    try:
        from foamflow.services.results.results_service import ResultsService
        resolved = ResultsService.instance().context(case).resolve(float(time)).source
        return resolved if isinstance(resolved, str) and resolved else 'SERIAL'
    except Exception:       # noqa: BLE001 - no context (tests): one folder
        return 'SERIAL'


async def holdTime(case, time, regions=None, region: str = '', coordinates: bool = False):
    """Written time ``time`` of ``case`` as a held volume; its ``VolumeRef``.

    ``regions`` is passed to the read as before (``time_cache.readTime``),
    ``region`` names the region view, ``coordinates`` adds the coordinate
    vector (as the graphic's own read does).  The caller gives the ref back
    with ``releaseTime(ref)`` when it is done with it.

    Server mode (R11.14 A2 switch, FF-1116f): the data server reads and holds
    the time (``client.holdTime``: one ``read_time`` with ``keep``; no dataset
    crosses the pipe; the client counts holders per key); ``region`` gives the
    server's region ref; ``coordinates`` is added server-side before the hold."""
    from foamflow.base.render.time_cache import GLOBAL_TIME_CACHE
    from foamflow.volume_ops import client
    generation = getattr(GLOBAL_TIME_CACHE, 'generation', 0)
    if _serverActive():
        kw = {'coordinates': _coordinateName()} if coordinates else {}
        return await client.holdTime(str(case), time, region=region or '', source=_sourceOf(case, time),
                                     generation=generation, **kw)
    from foamflow.base.render.time_cache import readTime
    block = await (readTime(case, time) if regions is None else readTime(case, time, regions))
    if coordinates:
        from foamflow_core.openfoam.polymesh import addCoordinateVector
        block = await addCoordinateVector(block, _coordinateName())
    if region:
        from foamflow.base.graphic.graphic import regionView
        block = regionView(block, region)
    # the hold tags the block it keeps: a shallow copy, so the time cache's
    # block (shared with the graphics) is not tagged with this ref
    kept = block.NewInstance()
    kept.ShallowCopy(block)
    block = kept
    ref = await client.holdAsync(str(case), str(time), block, None, source=_sourceOf(case, time),
                                 generation=generation)
    return ref


def releaseTime(ref) -> int:
    """Give back a ref ``holdTime`` returned (``client.release``; server mode:
    the client counts holders per key, so the graphic's own time stays held)."""
    from foamflow.volume_ops import client
    return client.release(ref)


def _coordinateName() -> str:
    from foamflow.base.field import COORDINATE
    from foamflow.openfoam.solver_field import getSolverFieldName
    return getSolverFieldName(COORDINATE)


# =========================================================================== #
# abort: the window's job flag reaches the filters an operation builds
# =========================================================================== #
_aborts: 'weakref.WeakValueDictionary[str, Abort]' = weakref.WeakValueDictionary()
_abortIds = itertools.count(1)


class Abort:
    """An abortable for ``LatestJob`` (``SetAbortExecute``): the operation
    registers its filters with ``watch(params, *filters)``; a superseded job
    aborts them.  Server mode: a request waiting on the data server is
    attached (``attach``) and a superseded job cancels it: the data server's
    soft cancel (its answer is dropped, the worker is free at once)."""

    def __init__(self):
        self.key = f'abort-{next(_abortIds)}'
        self.value = 0
        self._filters = []
        self._futures = []
        self._lock = threading.Lock()
        _aborts[self.key] = self

    def SetAbortExecute(self, value) -> None:
        with self._lock:
            self.value = int(value)
            filters = list(self._filters)
            futures = list(self._futures) if value else []
            if not value:
                self._filters.clear()
        for f in filters:
            f.SetAbortExecute(int(value))
        for future in futures:
            future.cancel()

    def watch(self, *filters) -> None:
        with self._lock:
            self._filters.extend(f for f in filters if f is not None)
            value = self.value
        if value:
            for f in filters:
                if f is not None:
                    f.SetAbortExecute(value)

    def attach(self, future) -> None:
        """Server mode: ``future`` (a request on the data server) is cancelled
        when the job is superseded (at once if it already is)."""
        with self._lock:
            self._futures.append(future)
            value = self.value
        if value:
            future.cancel()

    def detach(self, future) -> None:
        with self._lock:
            if future in self._futures:
                self._futures.remove(future)


def watch(params: dict, *filters) -> None:
    """The op's filters, before their ``Update()``: the window's ``Abort``
    (local mode) and the running request's job (core ``job.current()``: a soft
    cancel in the data server) may abort them; a request already cancelled
    stops here (``job.OpCancelled``)."""
    abort = _aborts.get(params.get('abort') or '')
    if abort is not None:
        abort.watch(*filters)
    from foamflow.volume_ops import job
    running = job.current()
    running.watch(*filters)
    running.checkpoint()


# =========================================================================== #
# streamlines: the tracer and its decorator
# =========================================================================== #
_TRACER_GETTERS = (
    ('integrator', 'GetIntegratorType', 'SetIntegratorType'),
    ('stepUnit', 'GetIntegrationStepUnit', 'SetIntegrationStepUnit'),
    ('initialStep', 'GetInitialIntegrationStep', 'SetInitialIntegrationStep'),
    ('minStep', 'GetMinimumIntegrationStep', 'SetMinimumIntegrationStep'),
    ('maxStep', 'GetMaximumIntegrationStep', 'SetMaximumIntegrationStep'),
    ('maxError', 'GetMaximumError', 'SetMaximumError'),
    ('maxSteps', 'GetMaximumNumberOfSteps', 'SetMaximumNumberOfSteps'),
    ('maxPropagation', 'GetMaximumPropagation', 'SetMaximumPropagation'),
    ('terminalSpeed', 'GetTerminalSpeed', 'SetTerminalSpeed'),
    ('direction', 'GetIntegrationDirection', 'SetIntegrationDirection'),
    ('computeVorticity', 'GetComputeVorticity', 'SetComputeVorticity'),
    ('surfaceStreamlines', 'GetSurfaceStreamlines', 'SetSurfaceStreamlines'),
)


def newTracer():
    from vtkmodules.vtkFiltersFlowPaths import vtkStreamTracer
    return vtkStreamTracer()


def settingsTracer():
    """The window's streamline tracer: it holds the settings (seeds source,
    integrator, steps, direction) and shows the last trace as its output
    (``showTrace``), but it is never run in the window.  Its input is an
    empty grid so its output object exists without a run."""
    from vtkmodules.vtkCommonDataModel import vtkUnstructuredGrid
    tracer = newTracer()
    tracer.SetComputeVorticity(True)
    tracer.SetInputData(vtkUnstructuredGrid())
    return tracer


def tracerSettings(tracer) -> dict:
    """The settings of a tracer as plain data (``stream.trace`` params ``tracer``)."""
    out = {}
    for key, getter, _ in _TRACER_GETTERS:
        value = getattr(tracer, getter)()
        out[key] = float(value) if isinstance(value, float) else int(value)
    return out


def applyTracerSettings(tracer, settings: dict) -> None:
    for key, _, setter in _TRACER_GETTERS:
        if key in settings:
            getattr(tracer, setter)(settings[key])


def showTrace(tracer, traced) -> None:
    """The window tracer's output shows ``traced`` (exports, tests, the API's
    effect report read ``tracer.GetOutput()``)."""
    if tracer is None or traced is None:
        return
    tracer.GetOutput().ShallowCopy(traced)


def decoSpec(style: str, **kw) -> dict:
    """Plain description of a streamline decorator (``makeDeco``).

    style 'line': ``pattern``; 'tube': ``radius``, ``sides``, ``radiusByArray``,
    ``radiusFactor``; 'ribbon': ``width``, ``twist``."""
    spec = {'style': style}
    spec.update({k: v for k, v in kw.items() if v is not None})
    return spec


def makeDeco(spec: dict):
    """The decorator of ``spec`` (the same object the window held before)."""
    from foamflow.base.render import filters as rfilters
    style = spec.get('style', 'line')
    if style == 'tube':
        return rfilters.makeTubeFilter(rfilters.TubeConfig(
            radius=float(spec.get('radius', 0.005)), sides=int(spec.get('sides', 12)),
            radiusByArray=spec.get('radiusByArray') or None,
            radiusFactor=float(spec.get('radiusFactor', 4.0))))
    if style == 'ribbon':
        if spec.get('twist'):
            return rfilters.makeRibbonFilter(width=float(spec.get('width', 0.01)), twistByVorticity=True)
        from vtkmodules.vtkFiltersModeling import vtkRibbonFilter
        deco = vtkRibbonFilter()
        deco.SetWidth(float(spec.get('width', 0.01)))
        deco.SetAngle(0)
        deco.VaryWidthOff()
        return deco
    from foamflow.base.render.line_dash import PATTERNS, LineDashFilter
    pattern = spec.get('pattern', 'solid')
    if pattern in PATTERNS:
        return LineDashFilter(pattern)
    from vtkmodules.vtkFiltersCore import vtkPassThrough
    return vtkPassThrough()


def sizeDeco(deco, spec: dict) -> None:
    """Width / radius of ``spec`` on an existing decorator."""
    style = spec.get('style')
    if style == 'tube' and 'radius' in spec:
        deco.SetRadius(float(spec['radius']))
    elif style == 'ribbon' and 'width' in spec:
        deco.SetWidth(float(spec['width']))


def _pointsPolyData(xyz):
    from vtkmodules.util.numpy_support import numpy_to_vtk
    from vtkmodules.vtkCommonCore import vtkPoints
    from vtkmodules.vtkCommonDataModel import vtkPolyData
    xyz = np.ascontiguousarray(np.asarray(xyz, dtype=float).reshape(-1, 3))
    pd = vtkPolyData()
    points = vtkPoints()
    points.SetDataTypeToDouble()
    points.SetData(numpy_to_vtk(xyz, deep=True))
    pd.SetPoints(points)
    return pd


def _shallow(data):
    """A shallow copy of a held grid for a filter's input (the filter's
    producer goes on the copy, never on the grid the view keeps)."""
    copy = data.NewInstance()
    copy.ShallowCopy(data)
    return copy


def _detached(output):
    copy = output.NewInstance()
    copy.DeepCopy(output)
    return copy


@volume_op('stream.trace')
def streamTrace(view, params):
    """Streamlines through the volume: the tracer from ``seeds``, then the
    decorator (line pattern, tube, ribbon).  blocks: ``trace``, ``lines``."""
    from vtkmodules.vtkCommonDataModel import vtkDataObject
    from foamflow.base.render import filters as rfilters
    mesh = _shallow(view.internal())
    vector = params['vector']
    association = vectorAssociation(mesh, vector)
    if association is None:
        return R.blocks({}, reason=f'missing:{vector}')
    tracer = newTracer()
    applyTracerSettings(tracer, params.get('tracer') or {})
    tracer.SetSourceData(_pointsPolyData(params.get('seeds', np.zeros((0, 3)))))
    tracer.SetInputData(mesh)
    tracer.SetInputArrayToProcess(0, 0, 0, vtkDataObject.FIELD_ASSOCIATION_POINTS if association == 'points'
                                  else vtkDataObject.FIELD_ASSOCIATION_CELLS, vector)
    spec = dict(params.get('deco') or {'style': 'line'})
    deco = makeDeco(spec)
    sizeDeco(deco, spec)
    deco.SetInputConnection(rfilters.ribbonInput(deco, tracer.GetOutputPort()))   # FA-A58-2
    radiusBy = spec.get('radiusByArray') or ''
    calc = None
    if spec.get('style') == 'tube' and rfilters.isVectorArray(mesh, radiusBy):
        calc = rfilters.magnitudeCalculator(radiusBy)    # the radius follows |vector|
        calc.SetInputConnection(tracer.GetOutputPort())
        deco.SetInputConnection(calc.GetOutputPort())
        deco.SetInputArrayToProcess(0, 0, 0, 0, f'{radiusBy}_mag')
    watch(params, tracer, deco, calc)
    deco.Update()
    return R.blocks({'trace': _detached(tracer.GetOutput()), 'lines': _detached(deco.GetOutput())})


# =========================================================================== #
# unsteady pathlines / streaklines: one snapshot sampled at points
# =========================================================================== #
def _flowCache(view) -> dict:
    cache = getattr(view, '_flowOpsCache', None)
    if cache is None:
        cache = {}
        try:
            view._flowOpsCache = cache
        except AttributeError:      # a view with slots: no cache
            pass
    return cache


def _snapshotProbe(view):
    from vtkmodules.vtkFiltersCore import vtkProbeFilter
    cache = _flowCache(view)
    probe = cache.get('unsteadyProbe')
    if probe is None:
        probe = vtkProbeFilter()
        probe.SetSourceData(_shallow(view.internal()))
        probe.PassPointArraysOff()
        cache['unsteadyProbe'] = probe
    return probe


def sampleAt(view, xyz):
    """(valid, arrays) of the volume at points ``xyz`` (the unsteady trace's sample)."""
    from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy
    from vtkmodules.vtkCommonCore import vtkPoints
    from vtkmodules.vtkCommonDataModel import vtkPolyData
    xyz = np.asarray(xyz, dtype=float).reshape(-1, 3)
    probe = _snapshotProbe(view)
    pts = vtkPoints()
    pts.SetData(numpy_to_vtk(np.ascontiguousarray(xyz, dtype=float), deep=True))
    pd = vtkPolyData()
    pd.SetPoints(pts)
    probe.SetInputData(pd)
    probe.Update()
    out = probe.GetOutput().GetPointData()
    maskName = probe.GetValidPointMaskArrayName()
    mask = out.GetArray(maskName)
    valid = vtk_to_numpy(mask).astype(bool) if mask is not None else np.ones(len(xyz), bool)
    arrays = {}
    for i in range(out.GetNumberOfArrays()):
        arr = out.GetArray(i)
        name = arr.GetName() if arr is not None else None
        if not name or name == maskName:
            continue
        arrays[name] = vtk_to_numpy(arr).astype(float).reshape(len(xyz), -1)
    return valid, arrays


@volume_op('stream.unsteady')
def streamUnsteady(view, params):
    """One written time sampled at ``points``: numbers ``valid``, ``arrays``."""
    valid, arrays = sampleAt(view, params['points'])
    return R.numbers({'valid': valid, 'arrays': arrays})


# =========================================================================== #
# pathline for a plot (one seed, one time)
# =========================================================================== #
def _withPointField(view, field: str, params=None):
    """The volume with ``field`` as point data (the point-field rule: the
    reader's point array, or one cell-to-point on that field only).

    ``params`` ``region`` / ``mode``: the plot region rule
    (``number_ops.regionGrid``).  Mode ``'held'`` (the default) is the held
    volume as before; any other mode merges the region's pieces and builds the
    point field on that grid (``rules.pointFieldArray``)."""
    from foamflow.volume_ops import number_ops, rules
    params = params or {}
    mode = str(params.get('mode') or number_ops.HELD)
    mesh = number_ops.regionGrid(view, str(params.get('region') or ''), mode)
    if mesh.GetPointData().GetArray(field) is not None:
        return _shallow(mesh)
    if mesh.GetCellData().GetArray(field) is None:
        raise ValueError(f'Field "{field}" is not in the data at this time')
    array = (view.pointField(field) if mode == number_ops.HELD
             else rules.pointFieldArray(mesh, field, view.layout))
    data = mesh.NewInstance()
    data.ShallowCopy(mesh)
    data.GetPointData().AddArray(array)
    return data


def _thin(points: np.ndarray, maxPoints: int) -> np.ndarray:
    if len(points) <= maxPoints:
        return points
    index = np.unique(np.round(np.linspace(0, len(points) - 1, maxPoints)).astype(int))
    return points[index]


@volume_op('pathline.trace')
def pathlineTrace(view, params):
    """The trajectory of a massless particle from ``seed`` (PLOT-20): numbers ``points``.

    Raises ValueError (the reason is shown) for a seed outside the mesh or a
    trajectory of no length."""
    from vtkmodules.util.numpy_support import vtk_to_numpy
    from vtkmodules.vtkCommonCore import vtkIdList
    from vtkmodules.vtkCommonDataModel import vtkStaticCellLocator
    from vtkmodules.vtkFiltersFlowPaths import vtkStreamTracer
    field = params.get('field', 'U')
    direction = params.get('direction', 'forward')
    if direction not in ('forward', 'backward', 'both'):
        raise ValueError(f'direction must be forward, backward or both, got {direction!r}')
    seed = np.asarray(params['seed'], dtype=float).reshape(3)
    data = _withPointField(view, field, params)
    locator = vtkStaticCellLocator()
    locator.SetDataSet(data)
    locator.BuildLocator()
    if locator.FindCell(list(seed)) < 0:
        b = data.GetBounds()
        raise ValueError('The seed point {0} is outside the mesh (x {1:g}..{2:g}, y {3:g}..{4:g}, '
                         'z {5:g}..{6:g})'.format(tuple(float(v) for v in seed), *b))
    tracer = newTracer()
    tracer.SetInputData(data)
    tracer.SetInputArrayToProcess(0, 0, 0, 0, field)
    tracer.SetStartPosition(*seed)
    tracer.SetIntegratorTypeToRungeKutta45()
    tracer.SetIntegrationDirection({'forward': 0, 'backward': 1, 'both': 2}[direction])
    maxLength = params.get('maxLength')
    length = maxLength if maxLength and maxLength > 0 else 4.0 * diagonalOf(data)
    tracer.SetMaximumPropagation(length)
    tracer.SetInitialIntegrationStep(0.2)
    tracer.SetMinimumIntegrationStep(0.01)
    tracer.SetMaximumIntegrationStep(0.5)
    tracer.SetIntegrationStepUnit(vtkStreamTracer.CELL_LENGTH_UNIT)
    tracer.SetMaximumNumberOfSteps(20000)
    tracer.SetTerminalSpeed(1e-12)
    watch(params, tracer)
    tracer.Update()
    out = tracer.GetOutput()
    lines = out.GetLines()
    if out.GetNumberOfPoints() < 2 or lines is None or lines.GetNumberOfCells() == 0:
        raise ValueError('The trajectory from this seed has no length: the velocity there is '
                         'zero or it leaves the mesh at once')
    pts = vtk_to_numpy(out.GetPoints().GetData()).astype(float)
    polylines = []
    lines.InitTraversal()
    ids = vtkIdList()
    while lines.GetNextCell(ids):
        polylines.append(np.array([ids.GetId(i) for i in range(ids.GetNumberOfIds())], dtype=int))
    if direction == 'both' and len(polylines) == 2:
        # the tracer writes the forward part, then the backward part, each from the seed
        back, fwd = (polylines[1], polylines[0])
        order = np.concatenate([back[::-1], fwd[1:]])
    else:
        order = np.concatenate(polylines)
    path = pts[order]
    keep = np.ones(len(path), dtype=bool)
    keep[1:] = np.linalg.norm(np.diff(path, axis=0), axis=1) > 0
    path = path[keep]
    if len(path) < 2:
        raise ValueError('The trajectory from this seed has no length')
    return R.numbers({'points': _thin(path, max(2, int(params.get('maxPoints', 200))))})


# =========================================================================== #
# vectors on a grid through the volume (GH R4V V-P10)
# =========================================================================== #
def _probeSource(mesh, vectorArray):
    """A shallow copy of ``mesh`` with one association only: its point data
    when that carries ``vectorArray`` (interpolated in the cell), else its
    cell data (the value of the cell).  vtkProbeFilter writes both into the
    output point data, and the OpenFOAM reader names them alike."""
    source = mesh.NewInstance()
    source.ShallowCopy(mesh)
    if vectorArray and source.GetPointData().GetArray(vectorArray) is not None:
        source.GetCellData().Initialize()
    elif vectorArray and source.GetCellData().GetArray(vectorArray) is not None:
        source.GetPointData().Initialize()
    else:
        source.GetCellData().Initialize()
    return source


@volume_op('vector.volume')
def vectorVolume(view, params):
    """The grid points of ``box`` inside the mesh, with the fields probed there."""
    from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy
    from vtkmodules.vtkCommonCore import vtkIdList, vtkPoints
    from vtkmodules.vtkCommonDataModel import vtkPolyData, vtkStaticCellLocator
    from vtkmodules.vtkFiltersCore import vtkProbeFilter
    from foamflow.base.render.vector_volume import gridPoints, gridShape, validBox
    mesh = view.internal()
    box = params.get('box')
    if mesh is None or mesh.GetNumberOfCells() == 0 or box is None or not validBox(box):
        return R.emptyPolydata('no mesh or no box')
    xyz = gridPoints(box, gridShape(box, int(params.get('budget', 1))))
    grid = vtkPolyData()
    points = vtkPoints()
    points.SetDataTypeToDouble()
    points.SetData(numpy_to_vtk(np.ascontiguousarray(xyz), deep=True))
    grid.SetPoints(points)

    probe = vtkProbeFilter()
    probe.SetInputData(grid)
    probe.SetSourceData(_probeSource(mesh, params.get('vectorArray')))
    probe.SetCellLocatorPrototype(vtkStaticCellLocator())
    probe.PassPointArraysOff()
    probe.PassCellArraysOff()
    probe.PassFieldArraysOff()
    watch(params, probe)
    probe.Update()
    probed = probe.GetOutput()

    mask = probed.GetPointData().GetArray(VALID_MASK)
    inside = (np.flatnonzero(vtk_to_numpy(mask)) if mask is not None
              else np.arange(probed.GetNumberOfPoints()))
    probed.GetPointData().RemoveArray(VALID_MASK)

    out = vtkPolyData()
    kept = vtkPoints()
    kept.SetDataTypeToDouble()
    kept.SetData(numpy_to_vtk(np.ascontiguousarray(xyz[inside]), deep=True))
    out.SetPoints(kept)
    ids = vtkIdList()
    ids.SetNumberOfIds(len(inside))
    for j, i in enumerate(inside.tolist()):
        ids.SetId(j, i)
    out.GetPointData().CopyAllocate(probed.GetPointData(), len(inside))
    out.GetPointData().CopyData(probed.GetPointData(), ids, 0)
    return R.polydata(out)


# =========================================================================== #
# volume rendering: the voxel grid
# =========================================================================== #
@volume_op('volume.image')
def volumeImage(view, params):
    """The volume resampled onto a box-aligned image, ``resolution`` samples
    on its longest edge (P4 GFX-25)."""
    from vtkmodules.vtkFiltersCore import vtkResampleToImage
    mesh = view.internal()
    if mesh is None or mesh.GetNumberOfCells() == 0:
        from vtkmodules.vtkCommonDataModel import vtkImageData
        return R.image(vtkImageData(), reason='no internal mesh')
    resolution = int(params.get('resolution', 64))
    b = mesh.GetBounds()
    sizes = [max(b[2 * i + 1] - b[2 * i], 0.0) for i in range(3)]
    longest = max(sizes) or 1.0
    dims = [max(2, int(round(resolution * s / longest)) or 2) for s in sizes]
    r = vtkResampleToImage()
    r.SetInputDataObject(_shallow(mesh))
    r.UseInputBoundsOn()
    r.SetSamplingDimensions(*dims)
    watch(params, r)
    r.Update()
    return R.image(_detached(r.GetOutput()))


# =========================================================================== #
# oil flow: lines on a wall patch
# =========================================================================== #
#: GH RS (S-D4): oil-flow step in cell lengths, and the length limit
OIL_FLOW_STEP, OIL_FLOW_MIN_STEP, OIL_FLOW_MAX_STEP = 0.5, 0.05, 1.0
OIL_FLOW_LENGTHS = 4.0            # x patch diagonal, when no length is typed
OIL_FLOW_AUTO_LENGTH = 1.0e9      # TracerConfig maxLength at or above this: automatic


def buildStreamTracer(inputPort, seeds, cfg):
    """A volume tracer from a ``sources.TracerConfig`` (G-P1..P5)."""
    tracer = newTracer()
    tracer.SetInputConnection(inputPort)
    tracer.SetSourceData(seeds)
    tracer.SetInputArrayToProcess(0, 0, 0, 0, cfg.vectorArray)

    direction = getattr(cfg.direction, 'value', cfg.direction)
    if direction == 'forward':
        tracer.SetIntegrationDirectionToForward()
    elif direction == 'backward':
        tracer.SetIntegrationDirectionToBackward()
    else:
        tracer.SetIntegrationDirectionToBoth()

    if cfg.integratorOrder == 2:
        tracer.SetIntegratorTypeToRungeKutta2()
    elif cfg.integratorOrder == 4:
        tracer.SetIntegratorTypeToRungeKutta4()
    else:
        tracer.SetIntegratorTypeToRungeKutta45()

    tracer.SetMaximumNumberOfSteps(int(cfg.maxSteps))
    tracer.SetMaximumPropagation(float(cfg.maxLength))
    tracer.SetTerminalSpeed(float(cfg.terminalSpeed))
    tracer.SetInitialIntegrationStep(float(cfg.initialStepLength))
    tracer.SetComputeVorticity(True)   # enables ribbon twist + vorticity color
    return tracer


def buildOilFlowTracer(surfacePolyData, seeds, cfg, shearArray: str = 'wallShearStress'):
    """Surface-restricted pathlines on a wall patch along the wall shear
    stress (the steady wall field of one time)."""
    from vtkmodules.vtkFiltersFlowPaths import vtkStreamTracer
    tracer = newTracer()
    tracer.SetInputData(surfacePolyData)
    tracer.SetSourceData(seeds)
    tracer.SetInputArrayToProcess(0, 0, 0, 0, shearArray)
    tracer.SetSurfaceStreamlines(True)          # constrain to the surface
    tracer.SetIntegrationDirectionToBoth()
    # GH RS (S-D4): a fixed RK4 step of 0.01 cell x 2000 steps stopped every
    # line after about 20 cells.  Adaptive steps of 0.05..1 cell (from 0.5) and,
    # without a typed limit, a maximum length of 4 x the patch size.
    tracer.SetIntegratorTypeToRungeKutta45()
    tracer.SetIntegrationStepUnit(vtkStreamTracer.CELL_LENGTH_UNIT)
    tracer.SetInitialIntegrationStep(OIL_FLOW_STEP)
    tracer.SetMinimumIntegrationStep(OIL_FLOW_MIN_STEP)
    tracer.SetMaximumIntegrationStep(OIL_FLOW_MAX_STEP)
    tracer.SetMaximumNumberOfSteps(int(cfg.maxSteps))
    maxLength = float(cfg.maxLength)
    if not (0 < maxLength < OIL_FLOW_AUTO_LENGTH):
        maxLength = OIL_FLOW_LENGTHS * max(surfacePolyData.GetLength(), 1e-12)
    tracer.SetMaximumPropagation(maxLength)
    tracer.SetTerminalSpeed(float(cfg.terminalSpeed))
    tracer.SetComputeVorticity(False)
    return tracer


def findPatchSurface(mBlock, patchName, region: str = ''):
    """The patch polydata of ``region`` (region -> boundary -> patch), by block name."""
    # vtkCompositeDataSet.NAME(), as polymesh.findBlock reads it: the pre-W2-C
    # walk asked for vtkDataObject.DATA_NAME, which VTK does not have, so every
    # named block raised AttributeError.
    from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet, vtkMultiBlockDataSet
    from vtkmodules.vtkFiltersGeometry import vtkGeometryFilter

    def name(mb, i):
        if mb.HasMetaData(i) and mb.GetMetaData(i).Has(vtkCompositeDataSet.NAME()):
            return mb.GetMetaData(i).Get(vtkCompositeDataSet.NAME())
        return ''

    def child(mb, wanted):
        if not isinstance(mb, vtkMultiBlockDataSet):
            return None
        for i in range(mb.GetNumberOfBlocks()):
            if name(mb, i) == wanted and mb.GetBlock(i) is not None:
                return mb.GetBlock(i)
        return None

    def walk(mb, result):
        if not isinstance(mb, vtkMultiBlockDataSet):
            return
        for i in range(mb.GetNumberOfBlocks()):
            block = mb.GetBlock(i)
            if isinstance(block, vtkMultiBlockDataSet):
                walk(block, result)
            elif block is not None and name(mb, i) == patchName:
                result.append(block)

    if mBlock is None:
        return None
    found = None
    container = child(mBlock, region) if region else mBlock
    if region and container is None:
        return None   # never take a same-named patch from another region
    boundary = child(container, 'boundary')
    if boundary is not None:
        found = child(boundary, patchName)
    if found is None and not region:
        result = []
        walk(mBlock, result)
        found = result[0] if result else None
    if found is None or isinstance(found, vtkMultiBlockDataSet):
        return None
    geo = vtkGeometryFilter()
    geo.SetInputDataObject(found)
    geo.Update()
    return geo.GetOutput()


@volume_op('oilflow.trace')
def oilflowTrace(view, params):
    """Oil-flow lines on wall patch ``patch`` (of ``region``) along ``field``.

    Empty with reason ``patch-missing`` / ``field-missing`` when there is
    nothing to trace on."""
    from foamflow.base.render.sources import SeedConfig, SeedType, TracerConfig, makeSeedPoints
    patch, region = params['patch'], params.get('region') or ''
    surface = findPatchSurface(getattr(view, 'block', None), patch, region)
    if surface is None:
        return R.emptyPolydata('patch-missing')
    field = params.get('field', 'wallShearStress')
    if surface.GetPointData().GetArray(field) is None:
        return R.emptyPolydata('field-missing')
    seeds = makeSeedPoints(SeedConfig(seedType=SeedType.POLYDATA, polyData=surface,
                                      maxPolyDataPoints=int(params.get('seeds', 200))))
    cfg = TracerConfig(maxSteps=int(params.get('maxSteps', 2000)),
                       maxLength=float(params.get('maxLength', OIL_FLOW_AUTO_LENGTH)),
                       terminalSpeed=float(params.get('terminalSpeed', 1.0e-12)))
    tracer = buildOilFlowTracer(surface, seeds, cfg, shearArray=field)
    watch(params, tracer)
    tracer.Update()
    return R.polydata(_detached(tracer.GetOutput()))


# =========================================================================== #
# all-times colour range: one time's share
# =========================================================================== #
def _magnitudeRange(values: np.ndarray):
    """``|v|`` with invalid values 0.0 (the calculator's rule, core_utils.util.magnitudeRange)."""
    values = values.reshape(len(values), -1).astype(np.float64, copy=False)
    with np.errstate(invalid='ignore', over='ignore'):
        magnitude = np.sqrt(np.einsum('ij,ij->i', values, values))
    magnitude[~np.isfinite(magnitude)] = 0.0
    return float(magnitude.min()), float(magnitude.max())


def graphicRange(mesh, field: str, vector: bool, component, points: bool):
    """The graphic's field range on one grid, as ``all_times_range.meshRange``
    computed it (core_utils.util getScalarRange / getVectorRange)."""
    from vtkmodules.util.numpy_support import vtk_to_numpy
    if mesh is None:
        return math.nan, math.nan
    data = mesh.GetPointData() if points else mesh.GetCellData()
    if vector:
        array = data.GetVectors(field)
        if not array:
            return math.nan, math.nan
        if component in (None, 'magnitude'):
            if array.GetNumberOfTuples() == 0:
                return math.nan, math.nan
            return _magnitudeRange(vtk_to_numpy(array))
        return tuple(array.GetRange(int(component)))
    array = data.GetScalars(field)
    if not array:
        return math.nan, math.nan
    return tuple(array.GetRange())


@volume_op('range.alltimes')
def rangeAllTimes(view, params):
    """This time's share of the all-times colour range: numbers ``min``, ``max``
    (NaN when the time has no such field).

    R11.14 A2 switch (FF-1116h): with ``times`` (data server only) the loop
    over the written times runs here: each time read once (``serving.readOnce``,
    not held, no held read evicted), its share taken, the copy dropped; the
    answer is the range over all of them (NaN when none has the field), with
    ``times_read``.  ``coordinates``: the coordinate vector's name when the
    field is it.  Progress and soft cancel per time (``job.current()``)."""
    times = params.get('times')
    if times is None:
        lo, hi = graphicRange(view.internal(), params['field'], bool(params.get('vector')),
                              params.get('component'), bool(params.get('points')))
        return R.numbers({'min': float(lo), 'max': float(hi)})
    from foamflow.volume_ops import job, serving
    from foamflow.volume_ops.view import LocalVolumeView
    running = job.current()
    ref = view.ref
    lo, hi, read = math.inf, -math.inf, 0
    for i, t in enumerate(times):
        running.checkpoint()
        running.progress(i / max(len(times), 1), f'all-times range: t = {t}')
        try:
            block = serving.readOnce(ref.case, float(t), ref.source, ref.region or '', params.get('coordinates'))
        except Exception:       # noqa: BLE001 - an unreadable time is skipped, as the window loop did
            logger.debug('all-times range: t=%s unreadable', t, exc_info=True)
            continue
        once = LocalVolumeView(ref, block)
        a, b = graphicRange(once.internal(), params['field'], bool(params.get('vector')),
                            params.get('component'), bool(params.get('points')))
        del once, block
        read += 1
        if math.isnan(a) or math.isnan(b):
            continue
        lo, hi = min(lo, a), max(hi, b)
    if lo > hi:
        lo = hi = math.nan
    return R.numbers({'min': float(lo), 'max': float(hi), 'times_read': read})
