# -*- coding: utf-8 -*-
"""The data server process (README).  Entry: ``python -m foamflow.services.data_server``.

Light: standard library, numpy, psutil, VTK data/IO modules and the Qt-free FoamFlow helpers (field macro
expansion, symmTensor components, the boundary reader).  Never PySide6 or ``foamflow.main``.

One request at a time, on the main thread.  While a VTK ``Update()`` runs the server cannot answer (its
Python is stopped); the window takes liveness and progress from the OS, not from messages.
"""
from __future__ import annotations

import logging
import math
import os
import queue
import sys
import threading
import time
import traceback
from pathlib import Path

from foamflow.services.data_server import protocol

logger = logging.getLogger('foamflow.data_server')

SERIAL = 'SERIAL'
DECOMPOSED = 'DECOMPOSED'


class RequestError(Exception):
    def __init__(self, kind: str, message: str, details=None):
        super().__init__(message)
        self.kind = kind
        self.details = details or {}


# --------------------------------------------------------------------------------------- disk helpers
def _isTimeName(name: str):
    try:
        return float(name)
    except ValueError:
        return None


def timeDirName(base: Path, value: float):
    """The name of the time folder of ``value`` under ``base``, or None."""
    try:
        for child in base.iterdir():
            t = _isTimeName(child.name)
            if t is not None and child.is_dir() and math.isclose(t, value, rel_tol=1e-9, abs_tol=1e-12):
                return child.name
    except OSError:
        pass
    return None


def _bases(caseRoot: Path, source: str) -> list:
    if source == DECOMPOSED:
        try:
            return sorted(p for p in caseRoot.glob('processor*') if p.is_dir())
        except OSError:
            return []
    return [caseRoot]


def _filesUnder(path: Path) -> list:
    try:
        return [p for p in path.rglob('*') if p.is_file()]
    except OSError:
        return []


def plannedFiles(caseRoot: Path, source: str, value=None) -> tuple:
    """(number of files, total bytes) a read will touch: polyMesh members and the time folder."""
    files = []
    for base in _bases(caseRoot, source):
        constant = base / 'constant'
        if (constant / 'polyMesh').is_dir():
            files += _filesUnder(constant / 'polyMesh')
        try:
            for child in constant.iterdir():
                if (child / 'polyMesh').is_dir():
                    files += _filesUnder(child / 'polyMesh')
        except OSError:
            pass
        if value is not None:
            name = timeDirName(base, value)
            if name is not None:
                files += [p for p in _filesUnder(base / name) if 'uniform' not in p.parts]
    total = 0
    for p in files:
        try:
            total += p.stat().st_size
        except OSError:
            pass
    return len(files), total


# --------------------------------------------------------------------------------------- VTK set-up
def _setUpVtk():
    from vtkmodules.vtkCommonCore import vtkSMPTools, vtkOutputWindow, vtkStringOutputWindow
    smp = vtkSMPTools()
    try:
        import psutil
        cores = max(1, (psutil.cpu_count(logical=False) or 2) - 1)     # as main.py: one core left for the user
    except Exception:  # noqa: BLE001
        cores = 0
    if cores:
        smp.Initialize(cores)
    smp.SetBackend('STDThread')         # as main.py: processor folders are read in parallel (FF-1114a)
    window = vtkStringOutputWindow()    # C++ sink: no Python on a VTK pool thread (FF-1114a)
    vtkOutputWindow.SetInstance(window)
    return window


class _Reader:
    """One warm ``vtkPOpenFOAMReader`` of one case and source, set up as ``OpenFOAMReader.setupReader``."""

    def __init__(self, caseRoot: Path, foamFile: str, source: str):
        from vtkmodules.vtkIOParallel import vtkPOpenFOAMReader
        self.caseRoot = caseRoot
        self.foamFile = foamFile
        self.source = source
        self.meshRead = False
        reader = vtkPOpenFOAMReader()
        reader.EnableAllCellArrays()
        reader.EnableAllPointArrays()
        reader.EnableAllPatchArrays()
        reader.EnableAllLagrangianArrays()
        reader.CreateCellToPointOn()
        reader.SkipZeroTimeOff()
        reader.CacheMeshOn()
        reader.ReadZonesOn()
        from foamflow.services.data_server.memory_check import labelBits
        if labelBits(caseRoot, decomposed=source == DECOMPOSED) == 64:
            reader.Use64BitLabelsOn()
        reader.SetCaseType(vtkPOpenFOAMReader.DECOMPOSED_CASE if source == DECOMPOSED
                           else vtkPOpenFOAMReader.RECONSTRUCTED_CASE)
        reader.SetFileName(str(foamFile))
        reader.UpdateInformation()
        self.reader = reader
        self.enableAll()

    def enableAll(self):
        reader = self.reader
        for i in range(reader.GetNumberOfCellArrays()):
            reader.SetCellArrayStatus(reader.GetCellArrayName(i), 1)
        for i in range(reader.GetNumberOfPointArrays()):
            reader.SetPointArrayStatus(reader.GetPointArrayName(i), 1)
        for i in range(reader.GetNumberOfPatchArrays()):
            reader.SetPatchArrayStatus(reader.GetPatchArrayName(i), 1)

    def refresh(self):
        self.reader.SetRefresh()
        self.reader.UpdateInformation()
        self.enableAll()

    def times(self) -> list:
        tv = self.reader.GetTimeValues()
        return [] if tv is None else [tv.GetValue(i) for i in range(tv.GetNumberOfTuples())]

    def hasTime(self, value: float) -> bool:
        return any(math.isclose(v, value, rel_tol=1e-9, abs_tol=1e-12) for v in self.times())

    def info(self) -> dict:
        r = self.reader
        return {
            'times': self.times(),
            'patches': [r.GetPatchArrayName(i) for i in range(r.GetNumberOfPatchArrays())],
            'cellArrays': [r.GetCellArrayName(i) for i in range(r.GetNumberOfCellArrays())],
            'pointArrays': [r.GetPointArrayName(i) for i in range(r.GetNumberOfPointArrays())],
            'label64': bool(r.GetUse64BitLabels()),
        }


class Server:
    def __init__(self, inStream, outStream):
        self.inStream = inStream
        self.outStream = outStream
        self.readers = {}
        self.pending = {}           # block name -> SharedMemory
        self.window = _setUpVtk()
        self.serial = 0
        self.lastWarnings = []
        self.pendingLock = threading.Lock()
        #: request ids the window soft-cancelled (set by the pipe thread, read by ops at checkpoints)
        self.cancelled = set()
        self.queue = None
        try:
            from foamflow.volume_ops import serving
            serving.attach(self)
        except Exception:  # noqa: BLE001 - volume_ops missing: reads still work
            traceback.print_exc(file=sys.stderr)

    # ------------------------------------------------------------------ messaging
    def send(self, message: dict):
        protocol.write(self.outStream, message)

    def run(self):
        """The pipe is read on its own thread: ``ack`` and ``soft_cancel`` are taken at once (also
        while an op runs Python between its steps); every other frame queues for this thread."""
        self.queue = queue.Queue()
        threading.Thread(target=self._pipeLoop, daemon=True, name='data-server-pipe').start()
        while True:
            message = self.queue.get()
            if message is None:
                break
            kind = message.get('kind')
            if kind == protocol.SHUTDOWN:
                break
            rid = message.get('id')
            if rid in self.cancelled:
                self.cancelled.discard(rid)
                self.send({'id': rid, 'kind': protocol.ERROR, 'type': protocol.CANCELLED,
                           'message': 'soft-cancelled before it started', 'details': {}})
                continue
            if message.get('latest') and self._newerQueued(message):
                self.send({'id': rid, 'kind': protocol.ERROR, 'type': protocol.SUPERSEDED,
                           'message': f'a newer request of {message["latest"]!r} replaced it', 'details': {}})
                continue
            self.handle(message)
        self.releaseAll()

    def _pipeLoop(self):
        while True:
            try:
                message = protocol.read(self.inStream)
            except Exception:  # noqa: BLE001 - a torn frame: the window is gone
                message = None
            if message is None:
                self.queue.put(None)
                return
            kind = message.get('kind')
            if kind == protocol.ACK:
                self.ack(message.get('blocks', ()))
                continue
            if kind == protocol.SOFT_CANCEL:
                self.cancelled.add(message.get('target'))
                continue
            self.queue.put(message)
            if kind == protocol.SHUTDOWN:
                return

    def _newerQueued(self, message) -> bool:
        group = message.get('latest')
        with self.queue.mutex:
            return any(isinstance(m, dict) and m.get('latest') == group for m in self.queue.queue)

    def handle(self, message: dict):
        rid = message.get('id')
        kind = message.get('kind')
        handler = getattr(self, 'do_' + str(kind), None)
        try:
            if handler is None:
                raise RequestError(protocol.READ_ERROR, f'unknown request kind {kind!r}')
            handler(rid, message)
        except RequestError as error:
            self.send({'id': rid, 'kind': protocol.ERROR, 'type': error.kind, 'message': str(error),
                       'details': error.details})
        except Exception as error:  # noqa: BLE001 - every failure is an answer, never a dead server
            traceback.print_exc(file=sys.stderr)
            self.send({'id': rid, 'kind': protocol.ERROR, 'type': protocol.READ_ERROR,
                       'message': f'{type(error).__name__}: {error}', 'details': {}})

    def result(self, rid, value):
        self.send({'id': rid, 'kind': protocol.RESULT, 'value': value})

    # ------------------------------------------------------------------ shared memory
    def sendDataset(self, rid, obj, started, warnings=()):
        from foamflow.services.data_server import shm_codec
        self.serial += 1
        tree, arrays, blocks = shm_codec.pack(obj, prefix=f'{os.getpid()}_{self.serial}')
        with self.pendingLock:
            for shm in blocks:
                self.pending[shm.name] = shm
        self.send({'id': rid, 'kind': protocol.DATASET, 'tree': tree, 'arrays': arrays,
                   'blocks': [shm.name for shm in blocks], 'warnings': list(warnings),
                   'seconds': time.perf_counter() - started})

    def ack(self, names):
        from foamflow.services.data_server import shm_codec
        with self.pendingLock:
            gone = [self.pending.pop(name) for name in names if name in self.pending]
        shm_codec.releaseBlocks(gone)

    def releaseAll(self):
        from foamflow.services.data_server import shm_codec
        with self.pendingLock:
            gone = list(self.pending.values())
            self.pending.clear()
        shm_codec.releaseBlocks(gone)

    # ------------------------------------------------------------------ readers
    def reader(self, message, refresh=False) -> _Reader:
        caseRoot = Path(message['case'])
        source = message.get('source') or SERIAL
        key = (str(caseRoot), str(message['foamFile']), source)
        current = self.readers.get(key)
        if current is None:
            # one warm reader at a time, as the window's singleton OpenFOAMReader: a new case or source
            # frees the old reader's mesh before the new one is read
            self.readers.clear()
            current = _Reader(caseRoot, message['foamFile'], source)
            self.readers[key] = current
        elif refresh:
            current.refresh()
        return current

    def warnings(self) -> list:
        text = self.window.GetOutput() or ''
        lines = [line.strip() for line in text.splitlines() if 'OpenFOAM' in line and line.strip()]
        from vtkmodules.vtkCommonCore import vtkOutputWindow, vtkStringOutputWindow
        self.window = vtkStringOutputWindow()
        vtkOutputWindow.SetInstance(self.window)
        if text:
            sys.stderr.write(text)
        return lines

    def checkMemory(self, message, reader: _Reader, value=None):
        """Refuse a read that will not fit (a warm reader adds only the fields of the new time)."""
        from foamflow.services.data_server import memory_check
        if message.get('skipMemoryCheck'):
            return
        if reader.meshRead and not message.get('memoryLimit'):
            return
        caseRoot = Path(message['case'])
        decomposed = reader.source == DECOMPOSED
        timeDirs = []
        if value is not None:
            for base in _bases(caseRoot, reader.source):
                name = timeDirName(base, value)
                if name is not None:
                    timeDirs.append(base / name)
        est = memory_check.estimate(caseRoot, decomposed, timeDirs, withFields=value is not None)
        found = memory_check.verdict(est, message.get('memoryLimit'))
        if found is not None:
            text, details = found
            raise RequestError(protocol.MEMORY_REFUSED, text, details)

    # ------------------------------------------------------------------ request kinds
    def do_hello(self, rid, message):
        from vtkmodules.vtkCommonCore import vtkVersion
        self.result(rid, {'pid': os.getpid(), 'vtk': vtkVersion.GetVTKVersion(), 'python': sys.version})

    def do_status(self, rid, message):
        import psutil
        info = psutil.Process().memory_info()
        self.result(rid, {'forbidden': protocol.forbiddenModules(sys.modules),
                          'pending': sorted(self.pending), 'readers': len(self.readers),
                          'workingSet': int(info.rss),
                          'modules': sorted(m for m in sys.modules if m.startswith('foamflow'))})

    def do_open(self, rid, message):
        reader = self.reader(message, refresh=bool(message.get('refresh')))
        self.result(rid, reader.info())

    def do_estimate(self, rid, message):
        from foamflow.services.data_server import memory_check
        caseRoot = Path(message['case'])
        decomposed = (message.get('source') or SERIAL) == DECOMPOSED
        self.result(rid, memory_check.estimate(caseRoot, decomposed, withFields=False))

    def do_release(self, rid, message):
        if message.get('case') is None:
            self.readers.clear()
        else:
            case = str(Path(message['case']))
            for key in [k for k in self.readers if k[0] == case]:
                del self.readers[key]
        self.result(rid, True)

    def do_read_time(self, rid, message):
        """``OpenFOAMReader.readResolved`` in the server: the whole output of one time.

        Every read is held (``serving.readTimeAnswer``: at most ``MAX_READS`` times, a leaf-level
        copy): a time held already is answered without a second ``Update()`` unless ``refresh``.
        ``keep`` (volume_ops server mode) adds the ref state to the answer, or answers boundary
        only, or (``noBlock``) only the ref state."""
        value = float(message['time'])
        from foamflow.volume_ops import serving

        def readNow():
            output = self.readNow(message, value, rid)
            return output, self.lastWarnings
        if message.get('keep'):
            serving.readTimeAnswer(self, rid, message, value, readNow)
            return
        started = time.perf_counter()
        source = message.get('source') or SERIAL
        held = None
        if not message.get('refresh'):
            held = serving.heldRead(serving.readKey(message['case'], value, source,
                                                    int(message.get('generation') or 0)))
        if held is not None:
            from foamflow.volume_ops import client as vclient
            self.sendDataset(rid, vclient.viewOf(held).block, started, [])
            return
        output = self.readNow(message, value, rid)
        warnings = self.lastWarnings
        try:
            serving.keepRead(message['case'], value, output, timeName=message.get('timeName'), source=source,
                             generation=int(message.get('generation') or 0))
        except Exception:  # noqa: BLE001 - the answer does not depend on the hold
            traceback.print_exc(file=sys.stderr)
        self.sendDataset(rid, output, started, warnings)

    def readNow(self, message, value: float, rid=None):
        """One reader ``Update()`` of ``value``; the reader's output (shared with the warm reader:
        copy it before the next read).  ``rid`` None: no plan frame (a read inside an op)."""
        reader = self.reader(message)
        r = reader.reader
        if message.get('refresh') or r.GetTimeValue() == value:
            reader.refresh()     # a same-time re-read needs it: the reader keeps the step's fields
        if not reader.hasTime(value):
            reader.refresh()
            if not reader.hasTime(value):
                raise RequestError(protocol.TIME_UNAVAILABLE,
                                   f't={message.get("timeName", value)} is not listed by the reader '
                                   f'({reader.source.lower()} source)')
        self.checkMemory(message, reader, value)
        if rid is not None:
            count, size = plannedFiles(Path(message['case']), reader.source, value)
            self.send({'id': rid, 'kind': protocol.PLAN, 'phase': 'read', 'files': count, 'bytes': size})
        self.warnings()
        r.SetTimeValue(value)
        r.Modified()
        r.Update()
        reader.meshRead = True
        try:
            from foamflow.openfoam.field_macros import expandMacroFields
            expandMacroFields(r, Path(message['case']))
        except Exception:  # noqa: BLE001
            traceback.print_exc(file=sys.stderr)
        try:
            from foamflow.base import tensor_components
            for name in message.get('tensors') or ():
                tensor_components.register(name)
            tensor_components.addComponentArrays(r.GetOutput())
        except Exception:  # noqa: BLE001 - the fields read stay usable without the components
            traceback.print_exc(file=sys.stderr)
        loaded = r.GetTimeValue()
        if not math.isclose(loaded, value, rel_tol=1e-9, abs_tol=1e-12):
            raise RequestError(protocol.TIME_MISMATCH, f'requested t={value} but the reader loaded t={loaded}')
        self.lastWarnings = self.warnings()
        return r.GetOutput()

    def do_volume(self, rid, message):
        """A volume_ops request on a held volume (foamflow/volume_ops/README.md, "Modes")."""
        from foamflow.volume_ops import serving
        serving.handle(self, rid, message)

    def do_mesh(self, rid, message):
        """Mesh blocks only: ``updateMeshOnly`` (warm reader) or, ``internalOnly``, ``readInternalMeshesNow``."""
        started = time.perf_counter()
        caseRoot = Path(message['case'])
        source = message.get('source') or SERIAL
        value = float(message.get('time', 0.0))
        if message.get('internalOnly'):
            from vtkmodules.vtkIOParallel import vtkPOpenFOAMReader
            from foamflow.services.data_server.memory_check import estimate, labelBits, verdict
            if not message.get('skipMemoryCheck'):
                found = verdict(estimate(caseRoot, source == DECOMPOSED, withFields=False),
                                message.get('memoryLimit'))
                if found is not None:
                    raise RequestError(protocol.MEMORY_REFUSED, found[0], found[1])
            r = vtkPOpenFOAMReader()
            r.SetCaseType(vtkPOpenFOAMReader.DECOMPOSED_CASE if source == DECOMPOSED
                          else vtkPOpenFOAMReader.RECONSTRUCTED_CASE)
            if labelBits(caseRoot, decomposed=source == DECOMPOSED) == 64:
                r.Use64BitLabelsOn()
            r.SetFileName(str(message['foamFile']))
            r.CreateCellToPointOff()
            r.SkipZeroTimeOff()
            r.ReadZonesOff()
            r.UpdateInformation()
            r.DisableAllCellArrays()
            r.DisableAllPointArrays()
            r.DisableAllLagrangianArrays()
            for i in range(r.GetNumberOfPatchArrays()):
                name = r.GetPatchArrayName(i)
                r.SetPatchArrayStatus(name, 1 if name.endswith('internalMesh') else 0)
            count, size = plannedFiles(caseRoot, source)
            self.send({'id': rid, 'kind': protocol.PLAN, 'phase': 'mesh', 'files': count, 'bytes': size})
            self.warnings()
            r.SetTimeValue(value)
            r.Update()
            self.sendDataset(rid, r.GetOutput(), started, self.warnings())
            return
        reader = self.reader(message, refresh=bool(message.get('refresh')))
        r = reader.reader
        self.checkMemory(message, reader)
        saved = ({r.GetCellArrayName(i): r.GetCellArrayStatus(r.GetCellArrayName(i))
                  for i in range(r.GetNumberOfCellArrays())},
                 {r.GetPointArrayName(i): r.GetPointArrayStatus(r.GetPointArrayName(i))
                  for i in range(r.GetNumberOfPointArrays())},
                 {r.GetLagrangianArrayName(i): r.GetLagrangianArrayStatus(r.GetLagrangianArrayName(i))
                  for i in range(r.GetNumberOfLagrangianArrays())})
        # FF-1116q: cell-to-point stays on for every read of the warm reader (no toggle, no re-read)
        r.DisableAllCellArrays()
        r.DisableAllPointArrays()
        r.DisableAllLagrangianArrays()
        count, size = plannedFiles(caseRoot, reader.source)
        self.send({'id': rid, 'kind': protocol.PLAN, 'phase': 'mesh', 'files': count, 'bytes': size})
        self.warnings()
        try:
            r.SetTimeValue(value)
            r.Modified()
            r.Update()
            reader.meshRead = True
            self.sendDataset(rid, r.GetOutput(), started, self.warnings())
        finally:
            cells, points, lagrangian = saved
            for name, status in cells.items():
                r.SetCellArrayStatus(name, status)
            for name, status in points.items():
                r.SetPointArrayStatus(name, status)
            for name, status in lagrangian.items():
                r.SetLagrangianArrayStatus(name, status)

    def do_boundary(self, rid, message):
        """Patches of every region from FoamFlow's own boundary reader (no VTK reader, no cells)."""
        started = time.perf_counter()
        from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet, vtkMultiBlockDataSet
        from foamflow.mesh.preview import STATUS_OK, build_boundary_preview
        out = vtkMultiBlockDataSet()
        regions = message.get('regions') or ['']
        meshInTimeDirs = False
        for i, rname in enumerate(regions):
            result = build_boundary_preview(message['case'], rname or None, layout=message.get('layout', 'auto'),
                                            triangle_budget=1 << 62, max_bytes=1 << 62,
                                            with_feature_edges=False)
            if result.status != STATUS_OK:
                reason = result.unsupported.reason if result.unsupported is not None else result.status
                raise RequestError(protocol.UNSUPPORTED, f'{reason} in region "{rname}"', {'region': rname})
            meshInTimeDirs = meshInTimeDirs or bool(result.mesh_in_time_dirs)
            region = vtkMultiBlockDataSet()
            for j, patch in enumerate(result.patches):
                region.SetBlock(j, patch.surface)
                region.GetMetaData(j).Set(vtkCompositeDataSet.NAME(), patch.name)
            out.SetBlock(i, region)
            out.GetMetaData(i).Set(vtkCompositeDataSet.NAME(), rname)
        self.sendDataset(rid, out, started, ['mesh_in_time_dirs'] if meshInTimeDirs else [])

    def do_sleep(self, rid, message):
        """Test stand-in for a long read: the server cannot answer meanwhile."""
        self.send({'id': rid, 'kind': protocol.PLAN, 'phase': 'read', 'files': 0, 'bytes': 0})
        time.sleep(float(message.get('seconds', 1.0)))
        self.result(rid, 'slept')

    def do_crash(self, rid, message):
        os._exit(3)


def main():
    # The protocol owns the real stdout; anything printed (or written by VTK) goes to stderr.
    out = os.fdopen(os.dup(sys.stdout.fileno()), 'wb')
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = sys.stderr
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr,
                        format='data server %(levelname)s %(name)s: %(message)s')
    warmUp()
    server = Server(sys.stdin.buffer, out)
    server.run()


def warmUp():
    """Import what a read needs before the first request (the window starts the server early, so this
    overlaps the window's own start; a small case then reads as fast as in the window)."""
    import numpy  # noqa: F401
    import psutil  # noqa: F401
    from vtkmodules import vtkIOParallel, vtkIOLegacy  # noqa: F401
    from foamflow.services.data_server import memory_check, shm_codec  # noqa: F401
    from foamflow.mesh import preview  # noqa: F401
    from foamflow.openfoam import field_macros  # noqa: F401
    from foamflow.base import tensor_components  # noqa: F401
