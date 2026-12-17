#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The window's door to volume operations (R11.14 A2.4 P1; server switch, core lane).

    result = await client.request(kind, params, ref)            # GUI thread
    result = client.requestBlocking(kind, params, ref)          # VTK worker / other threads

``kind`` names a registered ``@volume_op``; ``params`` is plain data; ``ref`` is
the ``VolumeRef`` of the volume to work on (``refOf`` finds it from a graphic or
a block).  README.md, section "Modes", is the full contract.

Routing is per ref:
- a ref whose volume A2.3's data server holds (``isRemote``) goes to the server
  (a ``volume`` frame, ``serving.handle``);
- a ref held in this process (``hold``) runs here, on the VTK worker.
``MODE`` decides where a NEW case-time volume is held (``holdTime``,
``holdAsync``): ``'server'`` once ``serverStarted(loop)`` ran (the app's start,
when the data server is enabled), ``'local'`` otherwise (``FOAMFLOW_DATA_SERVER=0``,
unit tests, headless tools).

Nothing here imports PySide6 or ``foamflow.main``: A2.3's server imports the
package.
"""
from __future__ import annotations

import asyncio
import logging
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Callable, Optional

from foamflow.volume_ops import job as _job
from foamflow.volume_ops import registry
from foamflow.volume_ops.ref import SERIAL, VolumeMeta, VolumeRef
from foamflow.volume_ops.result import Result
from foamflow.volume_ops.view import LocalVolumeView, internalLeaves

logger = logging.getLogger(__name__)

LOCAL = 'local'
SERVER = 'server'
#: where new case-time volumes are held; ``serverStarted`` turns it to SERVER at the app's start
MODE = LOCAL

#: Report phase (False) until every switch lane is in: ``readGraphicMesh`` still puts
#: the merged grid on ``graphic.internalMesh`` and the volume blocks in
#: ``graphic.polyMesh``, and adds ``graphic.volumeRef``.  Enforce phase (True):
#: ``graphic.internalMesh`` IS the ``VolumeRef`` and ``graphic.polyMesh`` holds only
#: boundary polydata.  The guard test (tests/test_r1114_a24_no_volume_filter_in_window.py)
#: turns with it.
ENFORCE = True

#: Volumes held in this process (graphics at different times, the Setup view; in the
#: server: the reads it keeps and their region views).
MAX_HELD = 16
#: Field-data key a block carries to name its VolumeRef (survives shallow copies).
REF_KEY_ARRAY = 'foamflow.volume_ops.ref'

_held: 'OrderedDict[str, LocalVolumeView]' = OrderedDict()
#: refs whose volume the data server holds for this window
_remote: 'OrderedDict[str, VolumeRef]' = OrderedDict()
#: key -> hold arguments of a ref made by holdTime / adoptRead (re-held once after an eviction)
_rehold: dict = {}
#: (case, time, source, region) -> ref (window side: reads the server holds)
_byTime: dict = {}
#: parent key -> keys of its region refs
_children: dict = {}
#: region key -> its parent key (a region ref holds one count of its parent)
_parentOf: dict = {}
#: key -> holders of a remote ref made by holdTime / adoptRead (released at 0)
_holders: dict = {}
#: ``latest`` group -> serial of its newest request (local mode)
_latest: dict = {}
_lock = threading.RLock()
_loop: Optional[asyncio.AbstractEventLoop] = None
stats = {'requests': 0, 'held': 0, 'released': 0, 'remote': 0, 'reheld': 0}


class VolumeReleased(LookupError):
    """The ref's volume is no longer held (released, evicted, or a new read)."""


class ServerModeUnavailable(RuntimeError):
    """A remote ref with no data server running in this window (or no bound loop)."""


class ParamsNotPlain(TypeError):
    """``params`` holds something other than plain data."""


class Superseded(RuntimeError):
    """A newer request of the same ``latest`` group replaced this one before it ran."""


# --------------------------------------------------------------------------- the switch
def bindLoop(loop) -> None:
    """The window loop: a remote request from another thread goes through it."""
    global _loop
    _loop = loop


def serverStarted(loop) -> None:
    """Called by the app when it started the data server: server mode, the loop bound
    here and in ``flow_ops`` (when that module exists)."""
    global MODE
    bindLoop(loop)
    MODE = SERVER
    try:
        from foamflow.volume_ops import flow_ops
    except ImportError:
        return
    bind = getattr(flow_ops, 'bindLoop', None)
    if bind is not None:
        bind(loop)


def serverStopped() -> None:
    global MODE
    MODE = LOCAL
    with _lock:
        _remote.clear()
        _rehold.clear()
        _byTime.clear()


def serverActive() -> bool:
    """New case-time volumes go to the data server."""
    return MODE == SERVER and _dataServer() is not None


# --------------------------------------------------------------------------- params
_PLAIN = (type(None), bool, int, float, str, bytes)


def checkParams(params, path: str = 'params'):
    """Raise ``ParamsNotPlain`` unless ``params`` is plain data (numbers,
    strings, lists, tuples, dicts with string keys, numpy arrays)."""
    if isinstance(params, _PLAIN):
        return params
    if isinstance(params, dict):
        for key, value in params.items():
            if not isinstance(key, str):
                raise ParamsNotPlain(f'{path}: key {key!r} is not a string')
            checkParams(value, f'{path}[{key!r}]')
        return params
    if isinstance(params, (list, tuple)):
        for i, value in enumerate(params):
            checkParams(value, f'{path}[{i}]')
        return params
    try:
        import numpy as np
        if isinstance(params, (np.ndarray, np.generic)) and params.dtype.kind in 'biufc':
            return params
    except ImportError:     # pragma: no cover - numpy ships with VTK
        pass
    raise ParamsNotPlain(f'{path} is a {type(params).__name__}; volume_ops params are plain data '
                         f'(no VTK objects, scaffolds, Qt or CoreDB)')


# --------------------------------------------------------------------------- held volumes
def metaOf(block, merged=None) -> VolumeMeta:
    """The metadata of a volume: from ``merged`` if given, else from the leaves."""
    from foamflow.volume_ops import rules
    leaves = internalLeaves(block) if block is not None else []
    meta = VolumeMeta(nPieces=len(leaves) if leaves else int(merged is not None))
    grids = [merged] if merged is not None else leaves
    bounds = None
    for grid in grids:
        if grid is None or grid.GetNumberOfCells() == 0:
            continue
        meta.nCells += grid.GetNumberOfCells()
        meta.nPoints += grid.GetNumberOfPoints()
        b = grid.GetBounds()
        bounds = list(b) if bounds is None else [min(bounds[0], b[0]), max(bounds[1], b[1]),
                                                   min(bounds[2], b[2]), max(bounds[3], b[3]),
                                                   min(bounds[4], b[4]), max(bounds[5], b[5])]
        for t, n in rules.cellTypeCensus(grid).items():
            meta.cellTypes[t] = meta.cellTypes.get(t, 0) + n
        for attrs, target in ((grid.GetCellData(), meta.cellFields), (grid.GetPointData(), meta.pointFields)):
            for i in range(attrs.GetNumberOfArrays()):
                array = attrs.GetArray(i)
                if array is not None and array.GetName():
                    target[array.GetName()] = array.GetNumberOfComponents()
    if bounds is not None:
        meta.bounds = tuple(float(v) for v in bounds)
    meta.nPolyhedra = rules.polyhedraIn(meta.cellTypes)
    return meta


def _releaseView(view) -> None:
    view.__dict__.pop('_opState', None)     # prepared sections, selections (locate_ops)
    view.release()


def hold(case, time, block, merged=None, region: str = '', source: str = 'SERIAL',
         generation: int = 0, meta: Optional[VolumeMeta] = None) -> VolumeRef:
    """Keep ``block`` (and its merged internal mesh) in this process; its ref.

    Blocking (it reads the counts and the cell census): call it on the VTK
    worker, or use ``holdAsync``."""
    ref = VolumeRef(case=str(case), time=str(time), region=region, source=source,
                    generation=generation, meta=meta if meta is not None else metaOf(block, merged))
    view = LocalVolumeView(ref, block, merged)
    gone = []
    with _lock:
        _held[ref.key] = view
        stats['held'] += 1
        while len(_held) > MAX_HELD:
            key, old = _held.popitem(last=False)
            gone.append(old)
            gone.extend(_held.pop(k) for k in _children.pop(key, ()) if k in _held)
    for old in gone:
        _releaseView(old)
        stats['released'] += 1
    if block is not None and not region:
        tagBlock(block, ref)
    return ref


async def holdAsync(case, time, block, merged=None, **kw) -> VolumeRef:
    """``hold`` on the VTK worker.  Server mode, for a case on disk and a numeric
    time: ``holdTime`` (the volume is held by the data server; ``block`` is not sent)."""
    if serverActive() and _isCaseTime(case, time):
        return await holdTime(case, float(time), region=kw.get('region', '') or '',
                              source=kw.get('source') or SERIAL, generation=kw.get('generation', 0),
                              timeName=str(time))
    return await _runOnWorker(hold, case, time, block, merged, **kw)


def _isCaseTime(case, time) -> bool:
    try:
        float(time)
    except (TypeError, ValueError):
        return False
    try:
        return bool(case) and Path(str(case)).is_dir()
    except OSError:
        return False


def viewOf(ref: VolumeRef) -> LocalVolumeView:
    with _lock:
        view = _held.get(getattr(ref, 'key', None))
        if view is None:
            raise VolumeReleased(f'{ref!r} is not held (released or replaced by a newer read)')
        _held.move_to_end(ref.key)
        return view


def isRemote(ref) -> bool:
    """The data server holds ``ref``'s volume for this window."""
    with _lock:
        return getattr(ref, 'key', None) in _remote


def isLocal(ref) -> bool:
    """``ref``'s volume is held in this process."""
    with _lock:
        return getattr(ref, 'key', None) in _held and getattr(ref, 'key', None) not in _remote


def isHeld(ref) -> bool:
    with _lock:
        key = getattr(ref, 'key', None)
        return key in _held or key in _remote


def _onLoopThread() -> bool:
    try:
        return asyncio.get_running_loop() is not None
    except RuntimeError:
        return False


def canBlock(ref) -> bool:
    """``requestBlocking(..., ref)`` may be called here: a local ref, or a remote ref
    from a thread other than the (running, bound) window loop's."""
    if not isRemote(ref):
        return True
    return _loop is not None and _loop.is_running() and not _onLoopThread()


def adopt(refState: dict) -> VolumeRef:
    """Server mode: the window's ref of a volume the data server holds."""
    from foamflow.volume_ops.serving import refFrom
    ref = refFrom(refState)
    with _lock:
        known = _remote.get(ref.key)
        if known is not None:          # the server answered a volume it holds already
            known.meta = ref.meta
            return known
        _remote[ref.key] = ref
        stats['remote'] += 1
    return ref


def _timeKey(case, value, source, region='') -> tuple:
    from foamflow.volume_ops.serving import timeKey
    return (str(Path(str(case))), timeKey(value), str(source or SERIAL), str(region or ''))


def adoptRead(block, refState: dict, timeValue=None) -> VolumeRef:
    """``time_cache`` (lane a23x): the ref of a ``read_time`` answered with ``keep``.

    Tags ``block`` (``refOf(block)`` finds the ref, also on shallow copies) and records
    the ref, so ``holdTime`` of that time reuses it."""
    ref = adopt(refState)
    value = timeValue if timeValue is not None else ref.time
    key = _timeKey(ref.case, value, ref.source)
    with _lock:
        _holders[ref.key] = _holders.get(ref.key, 0) + 1
        _byTime[key] = ref
        _rehold[ref.key] = dict(case=ref.case, value=float(value), region='', source=ref.source,
                                generation=ref.generation, timeName=ref.time)
    if block is not None:
        tagBlock(block, ref)
    return ref


def linkChild(parent: VolumeRef, child: VolumeRef) -> None:
    """``child`` (a region ref) goes when ``parent`` goes."""
    with _lock:
        kids = _children.setdefault(parent.key, [])
        if child.key not in kids:
            kids.append(child.key)
        _parentOf[child.key] = parent.key


def holders(ref) -> int:
    """How many holders a remote ref made by holdTime / adoptRead has (0: not counted)."""
    with _lock:
        return _holders.get(getattr(ref, 'key', None), 0)


def _dataServer():
    """A2.3's running client, or None (not started, scripts, tests)."""
    try:
        from foamflow.services.data_server.client import DataServerClient
    except ImportError:
        return None
    return DataServerClient.active()


def _releaseRemote(refs) -> None:
    server = _dataServer()
    if server is None:
        return
    for ref in refs:
        try:        # fire and forget: the answer is not awaited
            _, future = server.submit('volume', op='volume.release', params={}, ref=ref.__getstate__())
            if future is not None:
                future.add_done_callback(lambda f: f.cancelled() or f.exception())
        except Exception as error:  # noqa: BLE001 - a dead server dropped its volumes already
            logger.debug('volume release not sent: %s', error)


def _forget(key) -> None:
    _rehold.pop(key, None)
    for k in [k for k, r in _byTime.items() if r.key == key]:
        del _byTime[k]


def release(ref: Optional[VolumeRef] = None) -> int:
    """Drop ``ref``'s volume (or every held volume), its region refs and its op state;
    the number dropped.  A ref made by holdTime / adoptRead is counted: each release
    drops one holder, and the volume goes with the last one (0 is returned before)."""
    parent = None
    with _lock:
        if ref is not None:
            key = getattr(ref, 'key', None)
            count = _holders.get(key, 0)
            if count > 1:
                _holders[key] = count - 1
                return 0
            _holders.pop(key, None)
            parentKey = _parentOf.pop(key, None)
            parent = _remote.get(parentKey) if parentKey is not None else None
            if parentKey is not None and parentKey in _children:
                kids = _children[parentKey]
                if key in kids:
                    kids.remove(key)
        if ref is None:
            views = list(_held.values())
            _held.clear()
            remote = list(_remote.values())
            _remote.clear()
            _rehold.clear()
            _byTime.clear()
            _children.clear()
            _parentOf.clear()
            _holders.clear()
        else:
            keys = [getattr(ref, 'key', None)]
            keys += _children.pop(keys[0], [])
            views, remote = [], []
            for key in keys:
                _holders.pop(key, None)
                _parentOf.pop(key, None)
                view = _held.pop(key, None)
                if view is not None:
                    views.append(view)
                gone = _remote.pop(key, None)
                if gone is not None:
                    remote.append(gone)
                _forget(key)
    for view in views:
        _releaseView(view)
    if remote:
        _releaseRemote(remote)
    stats['released'] += len(views) + len(remote)
    count = len(views) + len(remote)
    if parent is not None:          # a region ref held one count of its read
        count += release(parent)
    return count


def heldRefs() -> list:
    with _lock:
        return [view.ref for view in _held.values()]


# --------------------------------------------------------------------------- refs on blocks
def tagBlock(block, ref: VolumeRef) -> None:
    """Name ``ref`` in ``block``'s field data (a new field-data object, so a
    shallow copy the block shares its field data with is not changed)."""
    from vtkmodules.vtkCommonCore import vtkStringArray
    from vtkmodules.vtkCommonDataModel import vtkFieldData
    if not hasattr(block, 'GetFieldData'):
        return
    fieldData = vtkFieldData()
    old = block.GetFieldData()
    if old is not None:
        fieldData.ShallowCopy(old)
        fieldData.RemoveArray(REF_KEY_ARRAY)
    tag = vtkStringArray()
    tag.SetName(REF_KEY_ARRAY)
    tag.InsertNextValue(ref.key)
    fieldData.AddArray(tag)
    block.SetFieldData(fieldData)


def _taggedKey(block) -> Optional[str]:
    fieldData = block.GetFieldData() if hasattr(block, 'GetFieldData') else None
    if fieldData is None:
        return None
    tag = fieldData.GetAbstractArray(REF_KEY_ARRAY)
    if tag is None or tag.GetNumberOfValues() == 0:
        return None
    return tag.GetValue(0)


def refOf(obj) -> Optional[VolumeRef]:
    """The ``VolumeRef`` of a ref, a graphic (``volumeRef``) or a tagged block
    (local or remote); None if none."""
    if obj is None:
        return None
    if isinstance(obj, VolumeRef):
        return obj
    ref = getattr(obj, 'volumeRef', None)
    if isinstance(ref, VolumeRef):
        return ref
    internal = getattr(obj, 'internalMesh', None)
    if isinstance(internal, VolumeRef):
        return internal
    if not hasattr(obj, 'GetFieldData'):
        return None
    key = _taggedKey(obj)
    if key is None:
        return None
    with _lock:
        found = _remote.get(key)
        if found is not None:
            return found
        view = _held.get(key)
    return view.ref if view is not None else None


# --------------------------------------------------------------------------- requests
async def _runOnWorker(fn, *args, **kwargs):
    from foamflow_core import vtk_threads
    if vtk_threads.vtkThreadLock is None:       # no window event loop set up (server, scripts)
        return fn(*args, **kwargs)
    return await vtk_threads.vtk_run_in_thread(fn, *args, **kwargs)


def _call(fn, view, params, kind):
    result = fn(view, params)
    if not isinstance(result, Result):
        raise TypeError(f'volume_op {kind!r} returned {type(result).__name__}, not a volume_ops Result')
    return result


def _resolve(kind, ref) -> VolumeRef:
    if isinstance(ref, VolumeRef):
        return ref
    found = refOf(ref)
    if found is None:
        raise TypeError(f'request({kind!r}) needs a VolumeRef, got {type(ref).__name__}')
    return found


def _bumpLatest(group) -> Optional[int]:
    if not group:
        return None
    with _lock:
        serial = _latest.get(group, 0) + 1
        _latest[group] = serial
        return serial


def _isSuperseded(group, serial) -> bool:
    return bool(group) and _latest.get(group) != serial


def _callInJob(fn, view, params, kind, j, group, serial):
    if _isSuperseded(group, serial):
        raise Superseded(f'{kind}: a newer request of {group!r} replaced it')
    with _job.running(j):
        try:
            return _call(fn, view, params, kind)
        except _job.OpCancelled:
            if _isSuperseded(group, serial):
                raise Superseded(f'{kind}: a newer request of {group!r} replaced it') from None
            raise


def _localJob(progress: Optional[Callable], group, serial):
    cancel = threading.Event()
    send = None
    if progress is not None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        def send(fraction, text):
            if loop is not None and loop.is_running():
                loop.call_soon_threadsafe(progress, fraction, text)
            else:
                progress(fraction, text)
    j = _job.Job(None, send, lambda: cancel.is_set() or _isSuperseded(group, serial))
    return j, cancel


async def request(kind: str, params: Optional[dict], ref: VolumeRef, progress: Optional[Callable] = None,
                  latest: Optional[str] = None) -> Result:
    """Run request ``kind`` on ``ref``'s volume (README "Modes").  GUI thread.

    ``progress(fraction, text)`` is called on this loop's thread.  Cancelling the
    awaiting task is a soft cancel.  ``latest``: a newer request of the same group
    supersedes this one if it has not started (``Superseded``)."""
    from foamflow.volume_ops.serving import INTERNAL_KINDS, STEPS, runSteps
    internal = kind in INTERNAL_KINDS
    fn = (lambda view, p: Result('numbers', {'done': runSteps(p)})) if kind == STEPS else \
        (None if internal else registry.lookup(kind))
    params = checkParams(dict(params or {}))
    ref = _resolve(kind, ref)
    stats['requests'] += 1
    if isRemote(ref) or (ref.key not in _held and ref.key in _rehold):
        return await _requestServer(kind, params, ref, progress, latest)
    view = viewOf(ref)
    if kind == 'volume.release':
        result = _call(fn, view, params, kind)
        release(ref)
        return result
    serial = _bumpLatest(latest)
    j, cancel = _localJob(progress, latest, serial)
    try:
        return await _runOnWorker(_callInJob, fn, view, params, kind, j, latest, serial)
    except asyncio.CancelledError:
        cancel.set()
        raise


def requestBlocking(kind: str, params: Optional[dict], ref: VolumeRef, progress: Optional[Callable] = None,
                    latest: Optional[str] = None, _here: bool = False) -> Result:
    """``request`` from a thread that may wait: the VTK worker, tests, the server
    (``_here``: the server runs its own view, inside the job ``serving.handle`` set).

    A remote ref goes through the bound window loop; on that loop's own thread it
    raises ``RuntimeError`` (await ``request`` there)."""
    fn = registry.lookup(kind)
    params = checkParams(dict(params or {}))
    ref = _resolve(kind, ref)
    if not _here and (isRemote(ref) or (ref.key not in _held and ref.key in _rehold)):
        loop = _loop
        if loop is None or not loop.is_running():
            raise ServerModeUnavailable(f'{kind}: a remote volume from this thread needs '
                                        f'client.bindLoop(window loop)')
        if _onLoopThread():
            raise RuntimeError(f'{kind}: requestBlocking on the window loop would block it; '
                               f'await client.request(...)')
        future = asyncio.run_coroutine_threadsafe(request(kind, params, ref, progress, latest), loop)
        return future.result()
    view = viewOf(ref)
    if _here or progress is None:
        result = _call(fn, view, params, kind)
    else:
        j = _job.Job(None, progress, None)
        with _job.running(j):
            result = _call(fn, view, params, kind)
    if kind == 'volume.release':
        release(ref)
    return result


async def _requestServer(kind: str, params: dict, ref: VolumeRef, progress=None, latest=None,
                         retried: bool = False) -> Result:
    """Server mode: one ``volume`` frame (``serving.handle`` answers it)."""
    from foamflow.volume_ops import serving
    server = _dataServer()
    if server is None:
        raise ServerModeUnavailable('this volume is held by the data server, which is not running')
    if not isRemote(ref):           # evicted earlier: hold it again first
        await _reholdRef(ref)
    fields = dict(op=kind, params=params, ref=ref.__getstate__())
    if latest:
        fields['latest'] = str(latest)
    if progress is not None:
        fields['onProgress'] = progress
    try:
        answer = await server.call(serving.VOLUME, **fields)
    except asyncio.CancelledError:
        raise
    except Exception as error:
        errorKind = getattr(error, 'kind', None)
        if errorKind == serving.VOLUME_RELEASED:
            with _lock:
                _remote.pop(ref.key, None)
                canRehold = ref.key in _rehold
            if canRehold and not retried and kind != 'volume.release':
                await _reholdRef(ref)
                return await _requestServer(kind, params, ref, progress, latest, retried=True)
            with _lock:
                _forget(ref.key)
            raise VolumeReleased(str(error)) from error
        if errorKind == serving.SUPERSEDED:
            raise Superseded(str(error)) from error
        if errorKind == serving.CANCELLED:
            raise asyncio.CancelledError(str(error)) from error
        raise
    if kind == 'volume.release':
        with _lock:
            _remote.pop(ref.key, None)
            _forget(ref.key)
    result = serving.resultFromAnswer(answer)
    if kind == 'field.range' and result.kind == 'numbers' and isinstance(result.value, dict):
        try:        # the window's ref knows the range from now on, as in local mode
            key = (params.get('field'), params.get('component'), bool(params.get('points')))
            ref.meta.ranges[key] = (result.value['min'], result.value['max'])
        except Exception:  # noqa: BLE001
            pass
    return result


async def _reholdRef(ref: VolumeRef) -> None:
    """Hold ``ref``'s case time again in the server; ``ref`` (the same object) gets the new key."""
    with _lock:
        args = _rehold.get(ref.key)
    if args is None:
        raise VolumeReleased(f'{ref!r} is not held and was not made by holdTime')
    fresh = await holdTime(args['case'], args['value'], region=args['region'], source=args['source'],
                           generation=args['generation'], timeName=args.get('timeName'),
                           coordinates=args.get('coordinates'), _skipCache=True)
    with _lock:
        old = ref.key
        _rehold.pop(old, None)
        _remote.pop(fresh.key, None)
        count = _holders.pop(old, 0)
        _holders.pop(fresh.key, None)
        object.__setattr__(ref, 'key', fresh.key)
        ref.meta = fresh.meta
        _remote[ref.key] = ref
        _rehold[ref.key] = args
        if count:
            _holders[ref.key] = count
        for kids in _children.values():
            if old in kids:
                kids[kids.index(old)] = ref.key
        if old in _parentOf:
            _parentOf[ref.key] = _parentOf.pop(old)
        for k, r in list(_byTime.items()):
            if r is fresh:
                _byTime[k] = ref
    stats['reheld'] += 1


# --------------------------------------------------------------------------- case times
def _foamFile(case) -> str:
    root = Path(str(case))
    try:
        from foamflow.openfoam.file_system import FileSystem
        current = FileSystem.caseRoot()
        if current is not None and Path(current).resolve() == root.resolve():
            return str(FileSystem.foamFilePath())
    except Exception:  # noqa: BLE001 - no case open (API, scripts)
        pass
    found = sorted(root.glob('*.foam'))
    return str(found[0] if found else root / f'{root.name}.foam')


def _coordinatesName() -> Optional[str]:
    try:
        from foamflow.base.field import COORDINATE
        from foamflow.openfoam.solver_field import getSolverFieldName
        return getSolverFieldName(COORDINATE)
    except Exception:  # noqa: BLE001 - no coordinate vector (scripts)
        return None


def _tensors() -> list:
    try:
        from foamflow.base import tensor_components
        return list(tensor_components.registered())
    except Exception:  # noqa: BLE001
        return []


async def holdTime(case, timeValue, region: str = '', source: str = SERIAL, generation: int = 0,
                   refresh: bool = False, timeName: Optional[str] = None, coordinates=None,
                   boundary: bool = False, _skipCache: bool = False):
    """The ref of ``case`` at ``timeValue`` (README "Getting a ref").

    - Server mode: the data server holds the read (no volume crosses); a time it holds
      already answers at once, with the same ref object.  Every call is one holder:
      ``release(ref)`` drops one, the volume goes with the last.
    - ``coordinates``: a field name, or True for the solver name of the coordinate
      vector: the server adds it to the held read (point and cell array, as
      ``addCoordinateVector``) once; other holders see only that extra array.
    - ``boundary=True``: returns ``(block, ref)``, ``block`` the boundary-only blocks of
      the read, tagged with ``ref`` (``readTimeKeep`` + ``adoptRead``).
    - Local mode: ``time_cache.readTime`` and ``hold`` (``boundary``: the whole block).
    """
    region = str(region or '')
    source = source or SERIAL
    if coordinates is True:
        coordinates = _coordinatesName()
    if not serverActive():
        from foamflow.base.render.time_cache import readTime
        block = await readTime(Path(str(case)), timeValue)
        ref = await _runOnWorker(hold, str(case), timeName or str(timeValue), block, None, region=region,
                                 source=source, generation=generation)
        return (block, ref) if boundary else ref
    from foamflow.volume_ops import serving
    server = _dataServer()
    caseKey = str(Path(str(case)).resolve())
    rescan = bool(refresh) or server.generations.get(caseKey, generation) != generation
    keep = {'generation': int(generation or 0), 'coordinates': coordinates or None}
    if boundary:
        if region:
            raise ValueError('holdTime(boundary=True) takes the whole read (region "")')
        try:
            block, _warnings, state = await server.readTimeKeep(
                case, _foamFile(case), source, float(timeValue), refresh=rescan, tensors=_tensors(),
                timeName=timeName, keep=dict(keep, boundaryOnly=True))
        except Exception as error:
            _raiseTimeError(error)
            raise
        server.generations[caseKey] = generation
        ref = adoptRead(block, state, timeValue)
        with _lock:
            _rehold[ref.key] = dict(case=str(case), value=float(timeValue), region='', source=source,
                                    generation=int(generation or 0), timeName=timeName)
        return block, ref
    key = _timeKey(case, timeValue, source, region)
    with _lock:
        known = None if (refresh or rescan or _skipCache) else _byTime.get(key)
        if known is not None and isRemote(known) and not coordinates:
            _holders[known.key] = _holders.get(known.key, 0) + 1
            return known
    if region:
        base = await holdTime(case, timeValue, '', source, generation, refresh, timeName, coordinates,
                              _skipCache=_skipCache)
        state = (await server.call(serving.VOLUME, op=serving.REGION, params={'region': region},
                                   ref=base.__getstate__()))['value']['volume_ref']
        ref = adopt(state)
        linkChild(base, ref)
    else:
        try:
            answer = await server.call(
                'read_time', case=str(case), foamFile=_foamFile(case), source=source, time=float(timeValue),
                refresh=rescan, tensors=_tensors(), timeName=timeName, keep=dict(keep, noBlock=True))
        except Exception as error:
            _raiseTimeError(error)
            raise
        server.generations[caseKey] = generation
        ref = adopt(answer['volume_ref'])
    with _lock:
        _holders[ref.key] = _holders.get(ref.key, 0) + 1
        _byTime[key] = ref
        _rehold[ref.key] = dict(case=str(case), value=float(timeValue), region=region, source=source,
                                generation=int(generation or 0), timeName=timeName, coordinates=coordinates)
    return ref


def _raiseTimeError(error) -> None:
    kind = getattr(error, 'kind', None)
    if kind == 'TimeUnavailable':
        from foamflow.services.results.results_context import TimeUnavailable
        raise TimeUnavailable(str(error)) from error
    if kind == 'TimeMismatch':
        from foamflow.openfoam.openfoam_reader import TimeMismatch
        raise TimeMismatch(str(error)) from error
