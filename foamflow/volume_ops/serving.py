#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""volume_ops in A2.3's data server (R11.14 A2.4 P1; server switch, core lane).

The data server (``foamflow.services.data_server``, README "Pipe protocol")
dispatches a frame of kind ``k`` to ``Server.do_<k>(rid, message)``.  Server mode
adds one frame kind, ``volume``, and the ``keep`` field on ``read_time``:

- ``read_time`` with ``keep`` (dict: ``generation``, ``boundaryOnly``, ``noBlock``,
  ``coordinates``): the server holds the read with ``keepRead`` (at most
  ``MAX_READS`` case times, least recently used out) and answers the dataset
  (whole, or boundary only) with the ref state as ``warnings[0] =
  {'volume_ref': state}``; with ``noBlock`` a ``result`` ``{'volume_ref': state}``.
  A time already held answers from the held block, with no second ``Update()``.
- ``volume`` (``op``, ``params``, ``ref``: the ref's plain state, optional
  ``latest``): ``handle`` runs the registered op here, inside a ``job`` (progress
  frames, soft cancel at checkpoints), and answers ``dataset`` when the result
  holds any VTK object (all lifted into one multiblock, put back in place in the
  window) or ``result`` with the ``Result`` as a plain dict.  A ref the server no
  longer holds answers ``error`` of type ``VolumeReleased``.
- ``volume.region`` (internal kind, not in the registry): a region ref over a
  held read (same block, own caches, the region's metadata).

Nothing here imports PySide6, shiboken6, qasync or foamflow.main.
"""
from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict
from typing import Optional

from foamflow.volume_ops import client, job, registry
from foamflow.volume_ops.ref import SERIAL, VolumeMeta, VolumeRef
from foamflow.volume_ops.result import Result
from foamflow.volume_ops.view import boundaryOnly, regionBlock

#: frame kind of a volume request (window -> server)
VOLUME = 'volume'
#: error type of a request on a ref the server no longer holds
VOLUME_RELEASED = 'VolumeReleased'
#: error type of a request the server cannot run (unknown kind, bad params)
VOLUME_ERROR = 'VolumeError'
#: error type of a request stopped by a soft cancel
CANCELLED = 'Cancelled'
#: error type of a request a newer one of its ``latest`` group replaced before it ran
SUPERSEDED = 'Superseded'
#: answer frame of a running op's progress (server -> window)
PROGRESS = 'progress'
#: the internal request kind that makes a region ref
REGION = 'volume.region'
#: case-time reads the server keeps at once (each holds every field of one time)
MAX_READS = 4
#: cells of all held reads together above which older reads go (the newest always stays)
MAX_READ_CELLS = 60_000_000
#: internal test kind: ``steps`` steps of ``seconds`` each, progress and a checkpoint per step
STEPS = 'volume.testSteps'
#: kinds served here without the registry
INTERNAL_KINDS = (REGION, STEPS)
#: placeholder of a VTK object in a lifted answer
VTK_SLOT = '__volume_ops_vtk__'

_reads: 'OrderedDict[tuple, str]' = OrderedDict()       # read key -> base ref key
_lock = threading.RLock()


# --------------------------------------------------------------------------- holding reads
def timeKey(value) -> str:
    """A stable key of a time value (``repr`` of the float, 12 significant digits)."""
    try:
        return f'{float(value):.12g}'
    except (TypeError, ValueError):
        return str(value)


def readKey(case, value, source, generation=None) -> tuple:
    """The key of a held read: case, time, source.  The generation is not in it: a window
    whose cache generation moved sends ``refresh`` and the read is held again."""
    return (str(case), timeKey(value), str(source or SERIAL))


# --------------------------------------------------------------------------- reads inside an op
_server = None


def attach(server) -> None:
    """The data server of this process (``Server.__init__``): ``readOnce`` reads through it."""
    global _server
    _server = server


def readOnce(case, timeValue, source: str = SERIAL, region: str = '', coordinates=None):
    """One time of ``case`` read here and now, from inside an op (server process only).

    Uses the warm reader; the read is NOT held and no held read is evicted.  The answer is
    this call's own copy (leaf level): the next read does not change it.  ``region`` picks
    the region's block; ``coordinates`` (a name) adds the coordinate vector.  Raises
    ``TimeUnavailable`` / ``TimeMismatch`` (results_context / openfoam_reader) as a window
    read does."""
    if _server is None:
        raise RuntimeError('serving.readOnce runs only inside the data server')
    from pathlib import Path
    root = Path(str(case))
    foamFile = None
    for key in getattr(_server, 'readers', {}):
        if key[0] == str(root) and key[2] == (source or SERIAL):
            foamFile = key[1]
    if foamFile is None:
        found = sorted(root.glob('*.foam'))
        foamFile = str(found[0] if found else root / f'{root.name}.foam')
    message = {'case': str(root), 'foamFile': foamFile, 'source': source or SERIAL}
    try:
        output = _server.readNow(message, float(timeValue), None)
    except Exception as error:   # RequestError -> the window's error types
        kind = getattr(error, 'kind', None)
        if kind == 'TimeUnavailable':
            from foamflow.services.results.results_context import TimeUnavailable
            raise TimeUnavailable(str(error)) from error
        if kind == 'TimeMismatch':
            from foamflow.openfoam.openfoam_reader import TimeMismatch
            raise TimeMismatch(str(error)) from error
        raise
    block = _leafCopy(addCoordinates(output, coordinates) if coordinates else output)
    return regionBlock(block, region) if region else block


def viewOnce(case, timeValue, source: str = SERIAL, region: str = '', generation=None):
    """``readOnce`` wrapped in the view ops get (``LocalVolumeView``), not held anywhere:
    it goes with the last reference to it."""
    from foamflow.volume_ops.view import LocalVolumeView
    block = readOnce(case, timeValue, source, region)
    ref = VolumeRef(case=str(case), time=timeKey(timeValue), region=region or '', source=source or SERIAL,
                    generation=int(generation or 0), meta=client.metaOf(block))
    return LocalVolumeView(ref, block)


def heldRead(key) -> Optional[VolumeRef]:
    """The base ref of a held read, or None (released, evicted)."""
    with _lock:
        refKey = _reads.get(key)
        if refKey is None:
            return None
        try:
            view = client.viewOf(_stub(refKey))
        except client.VolumeReleased:
            _reads.pop(key, None)
            return None
        _reads.move_to_end(key)
        return view.ref


def _stub(key) -> VolumeRef:
    ref = VolumeRef.__new__(VolumeRef)
    ref.__setstate__({'case': '', 'time': '', 'region': '', 'source': SERIAL, 'generation': 0,
                      'key': key, 'meta': VolumeMeta()})
    return ref


def _detachLeaf(leaf):
    """A new leaf that owns its points and its point / cell / field arrays (deep copies);
    the cell topology stays shared (the reader builds new topology for a new mesh, it
    never rewrites it in place)."""
    out = leaf.NewInstance()
    out.ShallowCopy(leaf)
    points = getattr(leaf, 'GetPoints', lambda: None)()
    if points is not None:
        from vtkmodules.vtkCommonCore import vtkPoints
        own = vtkPoints()
        own.DeepCopy(points)
        out.SetPoints(own)
    for get in ('GetPointData', 'GetCellData', 'GetFieldData'):
        source = getattr(leaf, get, None)
        if source is None:
            continue
        getattr(out, get)().DeepCopy(source())
    return out


def _detach(node):
    from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet, vtkDataObject, vtkMultiBlockDataSet
    if node is None:
        return None
    if isinstance(node, vtkMultiBlockDataSet):
        out = vtkMultiBlockDataSet()
        out.SetNumberOfBlocks(node.GetNumberOfBlocks())
        for i in range(node.GetNumberOfBlocks()):
            out.SetBlock(i, _detach(node.GetBlock(i)))
            if node.HasMetaData(i):
                out.GetMetaData(i).Copy(node.GetMetaData(i))
        if node.GetFieldData() is not None:
            out.GetFieldData().DeepCopy(node.GetFieldData())
        return out
    if isinstance(node, vtkCompositeDataSet):     # other composites: plain deep copy
        out = node.NewInstance()
        out.DeepCopy(node)
        return out
    if isinstance(node, vtkDataObject):
        return _detachLeaf(node)
    return node


def _leafCopy(block):
    """A copy of a reader output that owns every array it holds (points, point, cell and
    field data): the warm reader's next ``Update()`` (another time) reuses and rewrites its
    own arrays, and must never change a read held here or handed to an op."""
    return _detach(block)


def addCoordinates(block, name: str):
    """``addCoordinateVector`` of foamflow_core.openfoam.polymesh, here and now: the point
    coordinates as point array ``name`` and its cell average as cell array ``name``."""
    from vtkmodules.vtkCommonDataModel import vtkDataSet, vtkMultiBlockDataSet
    from vtkmodules.vtkFiltersCore import vtkArrayCalculator, vtkPointDataToCellData
    calculator = vtkArrayCalculator()
    calculator.SetAttributeTypeToPointData()
    calculator.AddCoordinateVectorVariable('pCoords', 0, 1, 2)
    calculator.SetFunction('pCoords')
    calculator.SetInputData(block)
    calculator.SetResultArrayName(name)
    calculator.Update()
    out = calculator.GetOutput()

    def toCells(mb):
        for i in range(mb.GetNumberOfBlocks()):
            child = mb.GetBlock(i)
            if isinstance(child, vtkMultiBlockDataSet):
                toCells(child)
            elif isinstance(child, vtkDataSet):
                conv = vtkPointDataToCellData()
                conv.PassPointDataOn()
                conv.ProcessAllArraysOff()
                conv.AddPointDataArray(name)
                conv.SetInputData(child)
                conv.Update()
                mb.SetBlock(i, conv.GetOutput())
    toCells(out)
    return out


def _copyArrays(src, dst, name: str) -> None:
    """Put array ``name`` of every leaf of ``src`` on the same leaf of ``dst`` (same tree)."""
    from vtkmodules.vtkCommonDataModel import vtkDataSet, vtkMultiBlockDataSet
    for i in range(min(src.GetNumberOfBlocks(), dst.GetNumberOfBlocks())):
        a, b = src.GetBlock(i), dst.GetBlock(i)
        if isinstance(a, vtkMultiBlockDataSet) and isinstance(b, vtkMultiBlockDataSet):
            _copyArrays(a, b, name)
        elif isinstance(a, vtkDataSet) and isinstance(b, vtkDataSet):
            for attrs, target in ((a.GetPointData(), b.GetPointData()), (a.GetCellData(), b.GetCellData())):
                array = attrs.GetArray(name)
                if array is not None:
                    target.AddArray(array)


def ensureCoordinates(ref: VolumeRef, name: Optional[str]) -> None:
    """The coordinate vector ``name`` on the held read of ``ref`` (once; idempotent).

    Only an array is added to the held leaves (they are this server's copies, not the
    reader's); the view's merged meshes and point fields are rebuilt on the next ask."""
    if not name:
        return
    view = client.viewOf(ref)
    if name in view.ref.meta.cellFields or view.block is None:
        return
    with_ = addCoordinates(view.block, name)
    _copyArrays(with_, view.block, name)
    with view._lock:
        view._merged.clear()
        view._pointFields.clear()
    view.ref.meta.cellFields[name] = 3
    view.ref.meta.pointFields[name] = 3


def _evict() -> list:
    """Base keys pushed out: more than MAX_READS reads, or more than MAX_READ_CELLS cells held."""
    gone = []
    with _lock:
        def cells():
            total = 0
            for key in _reads.values():
                view = client._held.get(key)
                meta = view.ref.meta if view is not None else None
                total += (meta.nCells or 0) if meta is not None else 0
            return total
        while len(_reads) > MAX_READS or (len(_reads) > 1 and cells() > MAX_READ_CELLS):
            gone.append(_reads.popitem(last=False)[1])
    return gone


def keepRead(case, value, block, *, timeName=None, source: str = SERIAL, generation: int = 0,
             coordinates: Optional[str] = None) -> VolumeRef:
    """Hold one case-time read here (server side); its base ref.  At most ``MAX_READS``
    reads (and ``MAX_READ_CELLS`` cells) are held, least recently used out, with their
    region refs."""
    registry.discover()
    key = readKey(case, value, source, generation)
    held = _leafCopy(block)
    name = str(timeName) if timeName not in (None, '') else timeKey(value)
    ref = client.hold(str(case), name, held, None, region='', source=source or SERIAL,
                      generation=generation)
    if coordinates:
        try:
            ensureCoordinates(ref, coordinates)
        except Exception:   # noqa: BLE001 - the read stays usable without the coordinate vector
            import logging
            logging.getLogger(__name__).warning('coordinate vector not added', exc_info=True)
    gone = []
    with _lock:
        old = _reads.pop(key, None)
        if old is not None and old != ref.key:
            gone.append(old)
        _reads[key] = ref.key
    gone += _evict()
    for oldKey in gone:
        if oldKey != ref.key:
            client.release(_stub(oldKey))
    return ref


def keepVolume(case, time_, block, region: str = '', source: str = SERIAL,
               generation: int = 0, merged=None):
    """Hold ``block``'s volume in this (server) process (P1 form).

    Returns ``(boundaryBlock, refState)``: what goes back to the window instead
    of the whole read, and the plain state the window builds its ref from."""
    registry.discover()
    block = _leafCopy(block)     # detached from the reader: a later time never changes it
    ref = client.hold(case, time_, block, merged=None, region=region, source=source,
                      generation=generation)
    return boundaryOnly(block), ref.__getstate__()


def regionRef(base: VolumeRef, region: str) -> VolumeRef:
    """A ref of ``region`` over the read ``base`` names (server side)."""
    view = client.viewOf(base)
    if not region or region == base.region:
        return view.ref
    for key in client._children.get(view.ref.key, ()):     # one region view per read
        known = client._held.get(key)
        if known is not None and known.ref.region == region:
            return known.ref
    sub = regionBlock(view.block, region)
    ref = client.hold(base.case, base.time, sub, None, region=region, source=base.source,
                      generation=base.generation, meta=client.metaOf(sub))
    client.linkChild(view.ref, ref)
    return ref


def refFrom(state) -> VolumeRef:
    ref = VolumeRef.__new__(VolumeRef)
    ref.__setstate__(dict(state))
    return ref


# --------------------------------------------------------------------------- lifting VTK objects
def _isVtk(value) -> bool:
    return hasattr(value, 'IsA') and hasattr(value, 'GetClassName')


def lift(value, objs: list):
    """``value`` with every VTK object replaced by ``{VTK_SLOT: index}`` (appended to ``objs``)."""
    if _isVtk(value):
        objs.append(value)
        return {VTK_SLOT: len(objs) - 1}
    if isinstance(value, dict):
        return {k: lift(v, objs) for k, v in value.items()}
    if isinstance(value, list):
        return [lift(v, objs) for v in value]
    if isinstance(value, tuple):
        return tuple(lift(v, objs) for v in value)
    return value


def unlift(value, objs: list):
    if isinstance(value, dict):
        if len(value) == 1 and VTK_SLOT in value:
            return objs[value[VTK_SLOT]]
        return {k: unlift(v, objs) for k, v in value.items()}
    if isinstance(value, list):
        return [unlift(v, objs) for v in value]
    if isinstance(value, tuple):
        return tuple(unlift(v, objs) for v in value)
    return value


def _asMultiBlock(objs: list):
    from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet, vtkMultiBlockDataSet
    out = vtkMultiBlockDataSet()
    out.SetNumberOfBlocks(len(objs))
    for i, obj in enumerate(objs):
        out.SetBlock(i, obj)
        out.GetMetaData(i).Set(vtkCompositeDataSet.NAME(), str(i))
    return out


def _fromMultiBlock(mBlock) -> list:
    return [mBlock.GetBlock(i) for i in range(mBlock.GetNumberOfBlocks())]


# --------------------------------------------------------------------------- answering
def answer(message: dict):
    """``('dataset', multiblock, extra)`` or ``('result', plainDict)`` for a ``volume`` frame.

    Raises ``client.VolumeReleased`` / ``registry.UnknownVolumeOp`` /
    ``client.ParamsNotPlain`` / ``job.OpCancelled`` as the local mode does.
    VTK objects never go through pickle."""
    registry.discover()
    ref = refFrom(message['ref'])
    op = str(message['op'])
    if op == REGION:
        made = regionRef(ref, str((message.get('params') or {}).get('region') or ''))
        return 'result', {'kind': 'numbers', 'value': {'volume_ref': made.__getstate__()},
                          'reason': None, 'info': {}, 'empty': False}
    if op == STEPS:
        return 'result', {'kind': 'numbers', 'value': {'done': runSteps(message.get('params') or {})},
                          'reason': None, 'info': {}, 'empty': False}
    result: Result = client.requestBlocking(op, message.get('params') or {}, ref, _here=True)
    objs: list = []
    skeleton = lift(result.value, objs)
    extra = {'kind': result.kind, 'reason': result.reason, 'info': dict(result.info), 'value': skeleton,
             'empty': result.empty}
    if objs:
        return 'dataset', _asMultiBlock(objs), extra
    return 'result', extra


def runSteps(params) -> int:
    """``volume.testSteps``: a long op in small steps (tests of progress, soft cancel, latest)."""
    j = job.current()
    steps = int(params.get('steps', 10))
    for i in range(steps):
        j.checkpoint()
        time.sleep(float(params.get('seconds', 0.05)))
        j.progress((i + 1) / steps, f'step {i + 1}')
    return steps


def jobFor(server, rid) -> job.Job:
    cancelled = getattr(server, 'cancelled', None)

    def send(fraction, text):
        server.send({'id': rid, 'kind': PROGRESS, 'phase': 'volume', 'fraction': fraction, 'text': text})

    return job.Job(rid, send, (lambda: rid in cancelled) if cancelled is not None else None)


def handle(server, rid, message: dict) -> None:
    """``Server.do_volume``: answer a ``volume`` frame through ``server``."""
    started = time.perf_counter()
    try:
        with job.running(jobFor(server, rid)):
            shape, *rest = answer(message)
    except client.VolumeReleased as error:
        server.send({'id': rid, 'kind': 'error', 'type': VOLUME_RELEASED, 'message': str(error),
                     'details': {'key': (message.get('ref') or {}).get('key')}})
        return
    except job.OpCancelled as error:
        server.send({'id': rid, 'kind': 'error', 'type': CANCELLED, 'message': str(error), 'details': {}})
        return
    except (registry.UnknownVolumeOp, client.ParamsNotPlain, TypeError, ValueError, KeyError) as error:
        server.send({'id': rid, 'kind': 'error', 'type': VOLUME_ERROR,
                     'message': f'{type(error).__name__}: {error}', 'details': {}})
        return
    finally:
        cancelled = getattr(server, 'cancelled', None)
        if cancelled is not None:
            cancelled.discard(rid)
    if shape == 'dataset':
        obj, extra = rest
        # the dataset answer has no free field: the Result's skeleton rides as the first warning
        server.sendDataset(rid, obj, started, warnings=[{'volume_ops': extra}])
    else:
        server.result(rid, rest[0])


def resultFromAnswer(answer_) -> Result:
    """The window side of ``handle``: a ``Result`` from what ``DataServerClient.call`` gave."""
    if isinstance(answer_, tuple):                  # (dataset, warnings, seconds)
        obj, warnings, seconds = (tuple(answer_) + (None, None))[:3]
        extra = next((w['volume_ops'] for w in (warnings or ())
                      if isinstance(w, dict) and 'volume_ops' in w), None)
        if extra is None:       # a dataset with no skeleton: one polydata / block set
            extra = {'kind': 'polydata' if obj.IsA('vtkPolyData') else 'blocks', 'reason': None,
                     'info': {}, 'value': {VTK_SLOT: 0}}
            objs = [obj]
        else:
            objs = _fromMultiBlock(obj) if obj is not None else []
        value = unlift(extra.get('value'), objs)
        info = dict(extra.get('info') or {}, seconds=seconds)
        return Result(extra['kind'], value, reason=extra.get('reason'), info=info)
    if isinstance(answer_, dict) and 'kind' in answer_:
        value = answer_.get('value')
        if value is None and answer_.get('empty') and answer_['kind'] == 'polydata':
            from vtkmodules.vtkCommonDataModel import vtkPolyData
            value = vtkPolyData()
        return Result(answer_['kind'], value, reason=answer_.get('reason'),
                      info=dict(answer_.get('info') or {}))
    raise TypeError(f'not a volume_ops answer: {type(answer_).__name__}')


# --------------------------------------------------------------------------- read_time with keep
def readTimeAnswer(server, rid, message: dict, value: float, readNow) -> None:
    """``do_read_time`` with ``keep``: hold the read (or reuse the held one) and answer.

    ``readNow()`` runs the reader and returns its output (called only when the time
    is not held yet, or on a refresh)."""
    keep = dict(message.get('keep') or {})
    started = time.perf_counter()
    source = message.get('source') or SERIAL
    generation = int(keep.get('generation') or 0)
    key = readKey(message['case'], value, source, generation)
    ref = None if message.get('refresh') else heldRead(key)
    warnings = []
    if ref is None:
        output, warnings = readNow()
        ref = keepRead(message['case'], value, output, timeName=message.get('timeName'), source=source,
                       generation=generation, coordinates=keep.get('coordinates'))
    elif keep.get('coordinates'):
        ensureCoordinates(ref, keep.get('coordinates'))
    state = ref.__getstate__()
    if keep.get('noBlock'):
        server.result(rid, {'volume_ref': state, 'warnings': list(warnings)})
        return
    block = client.viewOf(ref).block
    out = boundaryOnly(block) if keep.get('boundaryOnly') else block
    server.sendDataset(rid, out, started, warnings=[{'volume_ref': state}] + list(warnings))


def sameTime(a, b) -> bool:
    return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-12)
