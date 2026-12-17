#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Pathlines graphic: trace through the written times (P4 GFX-12).

``install(DisplayControl)`` wraps ``_setUpStreamlines``.  With
``stream.unsteady`` 'pathlines' or 'streaklines' the steady pipeline is built
as before (seeds, style, colouring), then the traced lines are replaced by the
time-dependent ones from ``foamflow.base.render.unsteady_pathlines``: the line
style, tof / seed-id / field colouring, arrows, pulse and the pathline export
all read them, because ``control._streamTracer`` becomes an ``UnsteadyTracer``
(the steady tracer's settings, the unsteady output).  'steady' (the default)
leaves the steady tracer untouched.

The written times come from the case's ResultsContext; each is read as the
graphic reads its own time (time_cache.readTime + region view + internal mesh).
Notes (release before the first time, nothing traced, …) are kept on
``control.unsteadyNotes`` and logged.

GH R3S (S-P4): the steady pipeline is only set up, not traced, in unsteady
mode; the unsteady trace runs in the VTK worker (two written times held at a
time) with a progress window and Cancel, and its lines are kept with the key
of what made them, so a colour or style edit does not trace again.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging

import numpy as np
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkFiltersCore import vtkPassThrough
from vtkmodules.vtkFiltersModeling import vtkRibbonFilter

from foamflow.base.render import unsteady_pathlines as U
from foamflow.core_utils import diagnostics, tasks

logger = logging.getLogger(__name__)


class UnsteadyTracer:
    """The steady vtkStreamTracer's settings with the unsteady lines as output."""

    def __init__(self, steady, polyData, result):
        self.steady = steady
        self.result = result
        self._holder = vtkPassThrough()
        self._holder.SetInputData(polyData)
        self._holder.Update()

    def GetOutput(self):
        return self._holder.GetOutput()

    def GetOutputPort(self, *args):
        return self._holder.GetOutputPort(*args)

    def Update(self):
        self._holder.Update()

    def __getattr__(self, name):
        return getattr(self.steady, name)


def seedPoints(tracer) -> np.ndarray:
    """The seed points the steady tracer was given (input port 1)."""
    alg = tracer.GetInputAlgorithm(1, 0) if tracer.GetNumberOfInputConnections(1) else None
    if alg is None:
        return np.zeros((0, 3))
    alg.Update()
    data = alg.GetOutputDataObject(0)
    if data is None or not data.GetNumberOfPoints():
        return np.zeros((0, 3))
    return vtk_to_numpy(data.GetPoints().GetData()).astype(float).reshape(-1, 3)


def caseLoader(graphic):
    """(written time values, async load(t) -> the volume at t).

    R11.14 A2.4 P3: each written time is held by volume_ops
    (``flow_ops.holdTime``: the read, the coordinate vector and the region view
    as the graphic's own read) and comes back as its ``VolumeRef``; the trace
    samples it with the ``stream.unsteady`` request and releases it when it
    passes it.  No volume read or merge in the window."""
    from foamflow.services.results import result_files
    from foamflow.services.results.results_service import ResultsService
    from foamflow.volume_ops import flow_ops

    caseRoot = result_files.case_root()
    times = ResultsService.instance().context(caseRoot).time_values()
    region = getattr(graphic, 'region', '') or ''

    async def load(t):
        return await flow_ops.holdTime(caseRoot, t, region=region, coordinates=True)
    load.caseRoot = caseRoot        # GH R3S: part of the traced lines' cache key
    return times, load


def _loader(control):
    return caseLoader(control._graphic)


#: GH R3S (S-P4): seconds of integration per worker slice; between slices the
#: GUI thread shows the progress and the VTK worker can serve other jobs.
TRACE_SLICE_S = 0.1
#: the progress window appears only for a trace that runs longer than this
PROGRESS_AFTER_MS = 500


class UnsteadyJob:
    """The unsteady trace of one pathlines graphic (GH R3S S-P4).

    Keeps the last traced lines with the key of what made them, so a colour,
    width or style edit draws them again without tracing; runs one trace at
    a time (a newer request cancels the older one) and lets the user cancel."""

    def __init__(self):
        self.generation = 0
        self.task = None
        self.key = None
        self.result = None
        self.traces = 0              # traces run (tests, diagnostics)
        self.userCancelled = False

    @property
    def pending(self) -> bool:
        return self.task is not None and not self.task.done()

    def supersede(self) -> int:
        self.generation += 1
        if self.pending:
            self.task.cancel()
        return self.generation

    def cancel(self) -> None:
        """The user's cancel: stop the trace in flight; the lines stay out."""
        if self.pending:
            self.userCancelled = True
            self.task.cancel()


def unsteadyJob(control) -> UnsteadyJob:
    job = getattr(control, '_unsteadyJob', None)
    if job is None:
        job = UnsteadyJob()
        control._unsteadyJob = job
        _offerToOverlayCancel(control, job)   # AG A4 P3-3
    return job


def traceKey(cfg, seeds, times, vector, end, region, load):
    """What the traced lines depend on: seeds, vector field, written times,
    release and graphic time, step settings, region, case and its data."""
    from foamflow.base.render.time_cache import GLOBAL_TIME_CACHE
    seeds = np.ascontiguousarray(seeds, dtype=float)
    return (cfg.mode, cfg.release, cfg.steps, vector, float(end),
            tuple(float(t) for t in times), str(region or ''),
            str(getattr(load, 'caseRoot', '')), GLOBAL_TIME_CACHE.generation,
            seeds.shape, hashlib.sha1(seeds.tobytes()).hexdigest())


class _Progress:
    """A non-modal "Tracing pathlines" window with Cancel, shown only when
    the trace runs longer than ``PROGRESS_AFTER_MS`` (GUI thread only)."""

    def __init__(self, control, mode, job):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QProgressDialog, QWidget
        view = getattr(control, '_view', None)
        parent = view.window() if isinstance(view, QWidget) else None
        what = 'streaklines' if mode == 'streaklines' else 'pathlines'
        self.dialog = QProgressDialog(f'Tracing {what} of {control._graphic.name}…',
                                      'Cancel', 0, 100, parent)
        self.dialog.setWindowTitle('Tracing')
        self.dialog.setWindowModality(Qt.WindowModality.NonModal)
        self.dialog.setMinimumDuration(PROGRESS_AFTER_MS)
        self.dialog.setAutoClose(False)
        self.dialog.setAutoReset(False)
        self.dialog.canceled.connect(job.cancel)
        self.dialog.setValue(0)

    def __call__(self, fraction: float) -> None:
        self.dialog.setValue(int(round(100 * fraction)))

    def close(self) -> None:
        try:
            self.dialog.canceled.disconnect()
        except (RuntimeError, TypeError):
            logger.debug('progress cancel already disconnected', exc_info=True)
        self.dialog.close()
        self.dialog.deleteLater()


async def _runTrace(control, cfg, seeds, times, load, vector, end):
    """The trace in the VTK worker, a slice at a time, with progress."""
    from foamflow_core import vtk_threads
    progress = _Progress(control, cfg.mode, unsteadyJob(control))
    try:
        return await U.trace(seeds, times, load, vector, cfg, end,
                             run=vtk_threads.vtk_run_in_thread, progress=progress,
                             budget=TRACE_SLICE_S)
    finally:
        progress.close()


async def applyUnsteady(control) -> bool:
    """Replace the traced lines by the unsteady ones; False when steady.

    GH R3S (S-P4): the trace runs off the GUI thread and is cancellable; the
    traced lines are kept, so an edit that does not change them (colour,
    width, style, arrows, pulse) draws them again at once."""
    from foamflow.base.graphic import stream_scale
    from foamflow.openfoam.solver_field import getSolverFieldName
    from foamflow.view.results.graphics import offthread_jobs as offthread
    props = control._displayItem.properties
    cfg = U.settings(props)
    job = unsteadyJob(control)
    if not cfg.unsteady:
        control.unsteadyNotes = []
        control._unsteadyShown = None
        job.supersede()                 # a trace still running is not wanted now
        return False
    steady = control._streamTracer
    times, load = _loader(control)
    if offthread.isLarge(control._currentInternalMesh()):
        from foamflow_core.vtk_threads import vtk_run_in_thread
        seeds = await vtk_run_in_thread(seedPoints, steady)
    else:
        seeds = seedPoints(steady)
    vector = getSolverFieldName(control._graphic.vectorField)
    end = float(control._graphic.time)
    key = traceKey(cfg, seeds, times, vector, end, getattr(control._graphic, 'region', ''), load)
    generation = job.supersede()
    if job.key == key and job.result is not None:
        result = job.result                         # same lines: no trace
    else:
        previous = getattr(control, '_unsteadyShown', None)
        if previous is not None:
            # the lines on screen stay until the new ones are ready
            control._streamTracer = UnsteadyTracer(steady, previous.polyData, previous)
        job.userCancelled = False
        task = tasks.spawn(_runTrace(control, cfg, seeds, times, load, vector, end),
                           owner=tasks.PROJECT, name=f'{cfg.mode} trace', report=False)
        job.task = task
        offthread.track(task)
        job.traces += 1
        try:
            result = await task
        except asyncio.CancelledError:
            me = asyncio.current_task()
            if me is not None and me.cancelling():
                task.cancel()
                raise
            if job.userCancelled and generation == job.generation and not control._closed:
                control._streamTracer = steady
                control._unsteadyShown = None
                control._showNoStreamlines(stream_scale.TraceStatus(
                    len(seeds), 0, {}, f'No lines: the {cfg.mode} trace was cancelled.',
                    True, 'cancelled'))
            return True                               # superseded or cancelled
        except Exception as exc:                      # noqa: BLE001 - shown to the user
            if generation != job.generation or control._closed:
                return True
            logger.warning('%s trace of %s failed', cfg.mode, control._graphic.uuid,
                           exc_info=True)
            control._streamTracer = steady
            control._unsteadyShown = None
            job.key = job.result = None
            text = (f'No lines: the vector field "{vector}" is missing in a written time.'
                    if isinstance(exc, KeyError) else f'No lines: the {cfg.mode} trace failed.')
            control._showNoStreamlines(stream_scale.TraceStatus(
                len(seeds), 0, {}, text, True, 'failed'))
            if not isinstance(exc, KeyError):
                diagnostics.report_exception(exc, context=f'{cfg.mode} trace')
            return True
        if generation != job.generation or control._closed:
            return True                               # a newer request or a closed graphic
        job.key, job.result = key, result
    control.unsteadyNotes = list(result.notes)
    for note in result.notes:
        logger.warning('%s %s: %s', cfg.mode, control._graphic.uuid, note)
    # GH RS S-P3: the notes reach the user with the trace status
    control._setStreamStatus(stream_scale.withNotes(
        stream_scale.traceStatus(result.polyData, len(seeds)), result.notes))
    control._unsteadyShown = result
    tracer = UnsteadyTracer(steady, result.polyData, result)
    await _showLines(control, props, tracer)
    return True


async def _showLines(control, props, tracer) -> None:
    """Style, colour, arrows and pulse of the unsteady lines.

    GH S11 (H3): the decorator and the arrow glyphs feed no mapper (the
    mappers get detached copies), so on a large mesh they run in the VTK
    worker through ``control._streamJob``, on a small one here."""
    from foamflow.base.graphic import props_xml as propsutil
    from foamflow.view.results.graphics import offthread_jobs as offthread
    deco = control._streamDeco
    twisted = (isinstance(deco, vtkRibbonFilter)
               and str(props.get('ribbon.twist', '')).lower() == 'true')
    colorMode = props.get('stream.colorMode', 'field')
    arrowPlan = (control._streamArrowPlan(props)
                 if propsutil.getBool(props, 'stream.arrows', False) else None)
    if arrowPlan is not None:
        control._ensureStreamArrowFilters()
    arrowMask, arrowGlyph = control._streamArrowMask, control._streamArrowGlyph
    # the new tracer's static output: no live object reads it before apply()
    lineInput = tracer.GetOutput()

    def compute():
        deco.SetInputData(lineInput)
        if twisted:
            # a twisted ribbon needs the tracer's AngularVelocity; the unsteady
            # lines have none, so the ribbon keeps its own default normal
            deco.UseDefaultNormalOn()
        deco.Update()
        lines = offthread.detachedCopy(deco.GetOutput())
        arrows = None
        if arrowPlan is not None:
            arrows = control._computeStreamArrows(arrowMask, arrowGlyph, arrowPlan, lineInput)
        return lines, arrows

    def apply(result):
        lines, arrows = result
        control._streamTracer = tracer
        mapper = control._streamMapper
        mapper.SetInputData(lines)
        if colorMode == 'tof':
            arr = lines.GetPointData().GetArray('IntegrationTime')
            if arr is not None:
                mapper.SetScalarRange(arr.GetRange())
        elif colorMode == 'seedId':
            arr = lines.GetCellData().GetArray('SeedIds')
            if arr is not None:
                mapper.SetScalarRange(arr.GetRange())
        mapper.Update()
        control._applyStreamLegend(colorMode)   # GH R3S: the legend shows these lines' range
        if arrows is None:
            control._clearStreamArrows()
        else:
            control._applyStreamArrows(props, arrows)
        control._setUpPulse()

    job = control._streamJob
    mesh = control._currentInternalMesh()
    # R11.14 A2 switch (FF-1116f): the held times are in the data server; the
    # trace waits for them on the VTK worker, never on the window loop
    from foamflow.volume_ops import flow_ops
    remote = mesh if flow_ops.isRemote(mesh) else None
    if offthread.isLarge(mesh) or remote is not None or job.busy:
        await job.run(compute, apply,
                      abortables=tuple(f for f in (deco, arrowMask, arrowGlyph) if f is not None),
                      ref=remote)
    else:
        job.runSync(compute, apply, ref=remote)


def install(cls) -> None:
    base = cls._setUpStreamlines
    if getattr(base, '_gfx12', False):
        return

    async def _setUpStreamlines(self):
        tracer = getattr(self, '_streamTracer', None)
        if isinstance(tracer, UnsteadyTracer):
            self._streamTracer = tracer.steady          # the base sets the steady one up
        await base(self)
        status = getattr(self, 'streamStatus', None)
        if getattr(status, 'kind', '') == 'missingField':
            return                                      # GH RS S-P2: said so already
        await applyUnsteady(self)

    _setUpStreamlines._gfx12 = True
    _setUpStreamlines.__doc__ = base.__doc__
    cls._setUpStreamlines = _setUpStreamlines


class _TraceCancel:
    """AG A4 P3-3: the busy overlay's Cancel of one pathlines/streaklines trace.

    With traced lines on screen the trace is superseded, so those lines stay
    (the last completed display); with none it ends as the progress window's
    Cancel ends it ("the trace was cancelled")."""

    def __init__(self, control, job):
        import weakref
        try:
            self._control = weakref.ref(control)
        except TypeError:
            self._control = lambda c=control: c
        self._job = job

    @property
    def pending(self) -> bool:
        return self._job.pending

    def cancel(self) -> None:
        control = self._control()
        if control is not None and getattr(control, '_unsteadyShown', None) is not None:
            self._job.supersede()
        else:
            self._job.cancel()


def _offerToOverlayCancel(control, job) -> None:
    from foamflow.view.results.graphics import offthread_jobs
    job._overlayCancel = _TraceCancel(control, job)    # held by the job, offered weakly
    offthread_jobs.registerCancellable(job._overlayCancel)
