#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
import logging
import math
import threading
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Signal, SIGNAL
from vtkmodules.vtkIOParallel import vtkPOpenFOAMReader

from foamflow.openfoam.file_system import FileSystem

from foamflow_core import vtk_threads
from foamflow_core.vtk_threads import vtk_run_in_thread

logger = logging.getLogger(__name__)


# Singleton construction only (GFX-003): a short threading.Lock that is never
# held across an await.  Reader OWNERSHIP is the asyncio lock below.
_constructionLock = threading.Lock()

# Reader ownership: an asyncio.Lock created lazily for the running loop.  The
# module attribute always names the current lock so callers can ask
# ``openfoam_reader._mutex.locked()``.
_mutex: Optional[asyncio.Lock] = None
_mutexLoop = None


def _ownershipLock() -> asyncio.Lock:
    global _mutex, _mutexLoop
    loop = asyncio.get_running_loop()
    if _mutex is None or _mutexLoop is not loop:
        _mutex = asyncio.Lock()
        _mutexLoop = loop
    return _mutex


class TimeMismatch(RuntimeError):
    """The VTK reader loaded a different time than the one requested."""


SERIAL = 'SERIAL'
DECOMPOSED = 'DECOMPOSED'


class OpenFOAMReader(QObject):
    readerProgressEvent = Signal(int)
    readerError = Signal(str)       # FA-A55-7: a file the VTK reader could not read

    def __new__(cls, *args, **kwargs):
        with _constructionLock:
            if not hasattr(cls, '_instance'):
                cls._instance = super(OpenFOAMReader, cls).__new__(cls, *args, **kwargs)

        return cls._instance

    def __init__(self):
        with _constructionLock:
            if hasattr(self, '_initialized'):
                return
            else:
                self._initialized = True

        super().__init__()

        self._acquired = False
        self._readerSetUpOnEnter = False
        self._lock: Optional[asyncio.Lock] = None

        self._reader: Optional[vtkPOpenFOAMReader] = None
        self._caseRoot: Optional[Path] = None
        self._source: Optional[str] = None
        # Invalidation flags applied on the next __aenter__ (set by
        # ResultsService.invalidate without touching VTK outside the lock).
        self._needsSetup = False
        self._needsRefresh = False
        # Cache generation the reader's time/array information was refreshed at.
        self._infoGeneration = None

    async def __aenter__(self):
        lock = _ownershipLock()
        await lock.acquire()
        self._lock = lock

        self._acquired = True

        try:
            if self._reader is None or self._needsSetup or self._rootChanged():
                await self.setupReader()
                self._readerSetUpOnEnter = True
            elif self._needsRefresh:
                await self._refreshInformation()
        except BaseException:
            # __aexit__ is NOT called when __aenter__ raises; release here.
            self._release()
            raise

        return self

    async def __aexit__(self, eType, eValue, eTraceback):
        self._release()
        logger.debug('exit without error')
        return None

    def _release(self):
        self._acquired = False
        self._readerSetUpOnEnter = False
        lock, self._lock = self._lock, None
        if lock is None:
            return

        def free():
            if lock.locked():
                lock.release()
        # GFX-FU-001: a cancelled read leaves its VTK job running; ownership is
        # released only when that job exits, so the next user cannot mutate
        # the reader while Update runs on the worker thread.
        vtk_threads.callWhenIdle(free)

    def _rootChanged(self) -> bool:
        root = FileSystem.caseRoot()
        return root is not None and self._caseRoot is not None and Path(root) != Path(self._caseRoot)

    def getOutput(self):
        if not self._acquired:
            raise AssertionError

        return self._reader.GetOutput()

    def source(self) -> Optional[str]:
        return self._source

    async def setupReader(self, source: Optional[str] = None):
        if not self._acquired:
            raise AssertionError

        caseRoot = FileSystem.caseRoot()
        if caseRoot is None:
            return

        if self._readerSetUpOnEnter and source in (None, self._source):
            return

        if source is None:
            source = await self._defaultSourceOffThread(caseRoot)

        self._caseRoot = caseRoot
        self._source = source
        self._needsSetup = False
        self._needsRefresh = False
        self._reader = vtkPOpenFOAMReader()

        self._reader.EnableAllCellArrays()
        self._reader.EnableAllPointArrays()
        self._reader.EnableAllPatchArrays()
        self._reader.EnableAllLagrangianArrays()
        self._reader.CreateCellToPointOn()
        self._reader.SkipZeroTimeOff()
        self._reader.CacheMeshOn()
        self._reader.ReadZonesOn()

        # FF-1114A: no Python ProgressEvent observer.  UpdateProgress runs on VTK SMP pool
        # threads (a multi-region or decomposed read), where Python deadlocks on the GIL;
        # _runReaderJobQuiet polls GetProgress from the GUI thread instead.

        if source == DECOMPOSED:
            self._reader.SetCaseType(vtkPOpenFOAMReader.DECOMPOSED_CASE)
        else:
            self._reader.SetCaseType(vtkPOpenFOAMReader.RECONSTRUCTED_CASE)

        self._reader.SetFileName(str(FileSystem.foamFilePath()))

        # FRZ-02 information only (no full Update).  FF-1116s: the data server reads it first in
        # its own process (files warm; the window's GIL-holding call below is short, was 2.6 s cold).
        await self._warmInServer(source)
        await self._runReaderJob(self._reader.UpdateInformation)

        self._enableAllArrays()
        self._infoGeneration = self._cacheGeneration()

    @staticmethod
    def _defaultSource(caseRoot) -> str:
        try:
            from foamflow.services.results.results_service import ResultsService
            return ResultsService.instance().context(caseRoot).default_source()
        except Exception:
            logger.debug('results context unavailable; probing processor0', exc_info=True)
            return DECOMPOSED if (Path(caseRoot) / 'processor0').is_dir() else SERIAL

    @staticmethod
    def _cacheGeneration():
        try:
            from foamflow.base.render.time_cache import GLOBAL_TIME_CACHE
            return GLOBAL_TIME_CACHE.generation
        except Exception:
            return None

    def _enableAllArrays(self):
        reader = self._reader
        for i in range(reader.GetNumberOfCellArrays()):
            reader.SetCellArrayStatus(reader.GetCellArrayName(i), 1)
        for i in range(reader.GetNumberOfPointArrays()):
            reader.SetPointArrayStatus(reader.GetPointArrayName(i), 1)
        for i in range(reader.GetNumberOfPatchArrays()):
            reader.SetPatchArrayStatus(reader.GetPatchArrayName(i), 1)

    def setTimeValue(self, value: float):
        if not self._acquired:
            raise AssertionError

        time = self._reader.GetTimeValue()
        logger.debug('read %s set %s', time, value)

        self._reader.SetTimeValue(value)
        if time != value:
            self._reader.Modified()

    def getTimeValue(self):
        if not self._acquired:
            raise AssertionError

        return self._reader.GetTimeValue()

    def timeValues(self) -> list:
        tv = self._reader.GetTimeValues()
        if tv is None:
            return []
        return [tv.GetValue(i) for i in range(tv.GetNumberOfTuples())]

    async def update(self):
        await self._runReaderJob(self._updateExpanded)

    async def updateMeshOnly(self):
        """The Setup mesh read (FRZ-02): mesh blocks only.

        The cell, point and Lagrangian field arrays are switched off for this one Update,
        then put back (no update).  FF-1116q: cell-to-point stays on (never toggled on a
        loaded reader: the toggle rebuilt the boundary meshes, a re-read on the next read).  The internal mesh
        stays enabled: switching it off changes the patch selection, which drops the
        reader's mesh cache, and cell zones and point location need it."""
        if not self._acquired:
            raise AssertionError

        reader = self._reader
        saved = self._fieldSelection(reader)
        # FF-1116q: no SetCreateCellToPoint(0) here; the reader's interpolation (boundary
        # values at walls) is the point-field rule, and with no field enabled it costs nothing.
        reader.DisableAllCellArrays()
        reader.DisableAllPointArrays()
        reader.DisableAllLagrangianArrays()

        def restore():
            self._restoreFieldSelection(reader, saved)
            # FF-1116q: cell-to-point was never switched off, so nothing to put back

        try:
            await self._runReaderJob(reader.Update)
        finally:
            # GFX-FU-001: a cancelled read leaves its Update running on the worker;
            # the reader is touched again only when that job has exited.
            vtk_threads.callWhenIdle(restore)

    @staticmethod
    def _fieldSelection(reader):
        return (
            {reader.GetCellArrayName(i): reader.GetCellArrayStatus(reader.GetCellArrayName(i))
             for i in range(reader.GetNumberOfCellArrays())},
            {reader.GetPointArrayName(i): reader.GetPointArrayStatus(reader.GetPointArrayName(i))
             for i in range(reader.GetNumberOfPointArrays())},
            {reader.GetLagrangianArrayName(i): reader.GetLagrangianArrayStatus(reader.GetLagrangianArrayName(i))
             for i in range(reader.GetNumberOfLagrangianArrays())},
        )

    @staticmethod
    def _restoreFieldSelection(reader, saved):
        cells, points, lagrangian = saved
        for name, status in cells.items():
            reader.SetCellArrayStatus(name, status)
        for name, status in points.items():
            reader.SetPointArrayStatus(name, status)
        for name, status in lagrangian.items():
            reader.SetLagrangianArrayStatus(name, status)

    async def _refreshInformation(self):
        """Rescan time directories and field lists (new times, new fields).

        FRZ-11: the rescan walks every time directory, so it runs as a reader
        job (VTK worker thread) like Update, under the ownership lock every
        caller holds; only the cheap array enabling stays on this thread."""
        await self._runReaderJob(self._rescanInformation)
        self._enableAllArrays()
        self._needsRefresh = False
        self._infoGeneration = self._cacheGeneration()

    def _rescanInformation(self):
        """Reader job body for _refreshInformation (FRZ-11)."""
        self._reader.SetRefresh()
        self._reader.UpdateInformation()

    async def refresh(self, reason: str = 'reader refresh'):
        """Re-read the case from disk.

        Besides rescanning the reader information this is a full results
        invalidation (GFX-001 / A-01 / A-03): a refresh means "the disk
        changed", so no cached block may be served for any time afterwards
        and bound graphics rebind (ResultsService.resultsInvalidated)."""
        if not self._acquired:
            raise AssertionError

        from foamflow.services.results.results_service import notify_invalidate
        notify_invalidate(reason)
        if self._needsSetup or self._rootChanged() or self._sourceStale():
            await self.setupReader()
            return
        await self._refreshInformation()

    def _sourceStale(self) -> bool:
        try:
            from foamflow.services.results.results_service import ResultsService
            ctx = ResultsService.instance().context(self._caseRoot)
        except Exception:
            return False
        return ctx.default_source() != self._source and self._source is not None

    async def readResolved(self, resolution, refreshInfo: bool = False):
        """Read exactly ``resolution`` (a ResultsContext.resolve result).

        Rebinds the source when needed, refreshes the reader information when
        the requested time is unknown to VTK or the caller saw stale data, and
        verifies the loaded time afterwards: VTK snaps a missing time to its
        nearest neighbour, which must never pass silently.
        """
        if not self._acquired:
            raise AssertionError

        root = FileSystem.caseRoot()
        if self._reader is None or resolution.source != self._source or \
                (root is not None and Path(root) != Path(self._caseRoot or root)):
            self._readerSetUpOnEnter = False
            await self.setupReader(resolution.source)
        requested = float(resolution.value)
        if refreshInfo or self._infoGeneration != self._cacheGeneration() \
                or self._reader.GetTimeValue() == requested:
            # A same-time re-read needs a refresh: vtkPOpenFOAMReader keeps the
            # current time step's fields and Modified() alone does not reload them.
            await self._refreshInformation()
        if not self._hasTime(requested):
            await self._refreshInformation()
            if not self._hasTime(requested):
                from foamflow.services.results.results_context import TimeUnavailable
                raise TimeUnavailable(
                    f't={resolution.dir_name} is not listed by the reader '
                    f'({resolution.source.lower()} source)')
        self._reader.SetTimeValue(requested)
        self._reader.Modified()
        await self._runReaderJob(self._updateExpanded)
        loaded = self._reader.GetTimeValue()
        if not math.isclose(loaded, requested, rel_tol=1e-9, abs_tol=1e-12):
            raise TimeMismatch(f'requested t={requested} but the reader loaded t={loaded}')
        return self._reader.GetOutput()

    def _hasTime(self, value: float) -> bool:
        return any(math.isclose(v, value, rel_tol=1e-9, abs_tol=1e-12) for v in self.timeValues())

    def _updateExpanded(self):
        """Update the reader, then add the fields it dropped because their file
        uses ``$macros`` / ``#include`` (PLT-03: OpenFOAM expands them)."""
        self._reader.Update()
        try:
            from foamflow.openfoam.field_macros import expandMacroFields
            expandMacroFields(self._reader, self._caseRoot)
        except Exception:
            logger.warning('macro field expansion failed', exc_info=True)

    async def _runReaderJob(self, func):
        """FA-A55-7: ``_runReaderJobQuiet`` with the VTK reader's error output
        (routed to the 'vtk' logger) collected and emitted as ``readerError``."""
        collector = _ReaderErrors()
        vtkLogger = logging.getLogger('vtk')
        vtkLogger.addHandler(collector)
        try:
            return await self._runReaderJobQuiet(func)
        finally:
            vtkLogger.removeHandler(collector)
            if collector.messages:
                self.readerError.emit(collector.summary())

    async def _runReaderJobQuiet(self, func):
        """``vtk_run_in_thread(func)``; while it runs, the reader's progress is polled
        (``GetProgress``, never observed) from this, the GUI thread, the only thread that
        emits ``readerProgressEvent`` (SEGV-2): 0 first, the polled values, 100 at the end.

        FF-1114A (FF-0988 generalised to every reader): the reader has no Python observer, so
        no Python runs on the VTK SMP pool threads that read regions or processor directories
        in parallel.  VTK's output goes to a C++ sink that core_utils.diagnostics drains at
        the end of the job, while _runReaderJob's collector still listens."""
        reader = self._reader
        if reader is None or self.receivers(SIGNAL('readerProgressEvent(int)')) <= 0:
            return await vtk_run_in_thread(func)

        reader.UpdateProgress(0.0)      # no observers: only resets the value polled below
        self.readerProgressEvent.emit(0)
        last = [0]

        def flush():
            value = min(99, int(100 * reader.GetProgress()))
            if value > last[0]:
                last[0] = value
                self.readerProgressEvent.emit(value)

        async def poll():
            while True:
                await asyncio.sleep(0.05)
                flush()

        from foamflow.core_utils.tasks import spawn
        poller = spawn(poll(), owner=self, name='reader progress', report=False)
        done = False
        try:
            result = await vtk_run_in_thread(func)
            done = True
            return result
        finally:
            poller.cancel()
            await asyncio.wait([poller])    # reap it; never raises its CancelledError
            if done:
                flush()
                self.readerProgressEvent.emit(100)


class _ReaderErrors(logging.Handler):
    """FA-A55-7: the VTK OpenFOAM reader's error lines logged while one reader
    job runs (diagnostics routes VTK's output window to the 'vtk' logger)."""

    def __init__(self):
        super().__init__(level=logging.ERROR)
        self.messages: list = []

    def emit(self, record):
        try:
            text = record.getMessage()
        except Exception:   # noqa: BLE001 - never raise into VTK's caller
            return
        if 'OpenFOAM' in text:
            self.messages.append(text)

    def summary(self) -> str:
        lines = [line.strip() for line in self.messages[-1].splitlines() if line.strip()]
        text = lines[-1] if lines else self.messages[-1]
        more = len(self.messages) - 1
        return text[:240] + (f' (and {more} more)' if more > 0 else '')


# R11.14 lane E (FF-1114h): after every Update (and the macro expansion) the
# output carries the components and magnitude of each registered symmTensor
# (sigma -> sigmaxx .. sigmaxz, mag(sigma)), so a contour or report draws them as
# scalars (foamflow.base.tensor_components).  Runs in the reader job, on the
# reader's worker thread, like the macro expansion.  Appended so no
# register-cited line moves.
_updateExpandedNoTensorComponents = OpenFOAMReader._updateExpanded


def _updateExpandedWithTensorComponents(self):
    _updateExpandedNoTensorComponents(self)
    try:
        from foamflow.base.tensor_components import addComponentArrays
        addComponentArrays(self._reader.GetOutput())
    except Exception:   # noqa: BLE001 - the fields read stay usable without the components
        logger.warning('symmTensor component arrays not added', exc_info=True)


OpenFOAMReader._updateExpanded = _updateExpandedWithTensorComponents


# R11.14 A2 a23x (FF-1116s): VTK's Python calls hold the GIL for the whole C call, so
# UpdateInformation on the VTK worker froze the window while it read a cold case (2.6 s on
# the 3.8 M cell ASCII 8-processor motorBike, 11 ms warm).  In server mode the data server
# answers the same information request first (its process, the window waits without the
# GIL); the files are then warm and the server keeps that reader for the reads that follow.
# Local mode (no data server) is unchanged.  Appended so no register-cited line moves.
async def _warmInServer(self, source):
    try:
        from foamflow.services.data_server.client import DataServerClient
        client = DataServerClient.active()
        if client is None or self._caseRoot is None:
            return
        await client.open(str(Path(self._caseRoot).resolve()), FileSystem.foamFilePath(), source)
    except asyncio.CancelledError:
        raise
    except Exception:   # noqa: BLE001 - the window's own UpdateInformation still runs
        logger.debug('data server information warm-up failed', exc_info=True)


OpenFOAMReader._warmInServer = _warmInServer


# R11.14 A2 a23x (FF-1116t): the default source needs the results context, which reads the
# header of every file in every time directory; built on the GUI thread it stalled the
# window (cold files: up to 0.25 s on the 3.8 M cases).  The context is built in a worker
# thread first (ResultsService.refresh_context, paths only, adopted on the loop), then
# _defaultSource answers from it.  Appended so no register-cited line moves.
async def _defaultSourceOffThread(self, caseRoot):
    try:
        from foamflow.services.results.results_service import ResultsService
        await ResultsService.instance().refresh_context(caseRoot)
    except asyncio.CancelledError:
        raise
    except Exception:   # noqa: BLE001 - _defaultSource still answers (or probes processor0)
        logger.debug('results context not built off the GUI thread', exc_info=True)
    return self._defaultSource(caseRoot)


OpenFOAMReader._defaultSourceOffThread = _defaultSourceOffThread
