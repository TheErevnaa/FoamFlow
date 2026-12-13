#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Oil-flow (surface-restricted) pathlines dialog (G1-T5, R2-T6 UI, G-P7).

Generates `wallShearStress` on demand (FO registry, like collateral fields),
extracts the chosen wall patch surface, then traces with the surface-
restricted tracer (`buildOilFlowTracer`). Persisted in renderOptions
('oilflow.*'). Limitation (by design): uses the steady wall field at the
graphic's time.

W2-C: the oil-flow API the GraphicView (W2-E) drives
-----------------------------------------------------
* ``ensureWallShearStress(caseRoot, time, region='') -> Resolution``
  resolves ``time`` through the ResultsContext (no snapping), REUSES the
  ``wallShearStress`` already in that time directory when it is at least as
  new as every other field there, and otherwise runs a standalone
  ``wallShearStress`` function object at exactly that time and region
  (``foamPostProcess -time <dir>``, the FO's ``region``), removes its temporary dict
  and log, raises ``OilFlowError`` on a failed run, and announces the write
  with ``ResultsService.fields_written([dir])``.
* ``buildOilFlow(graphic, patchBcid, seeds, maxSteps) -> vtkPolyData``
  ensures the field for ``graphic.time`` and the patch's region, reads that
  time through ``time_cache.readTime`` (generation- and fingerprint-aware),
  finds the patch inside its region and traces.
* ``refreshOilFlow(graphic, sceneManager) -> bool`` re-traces at the
  graphic's CURRENT time when oil-flow lines are on screen (call it after a
  time change or a results invalidation); False when none are shown.
* ``hasOilFlow(sceneManager)`` / ``clearOilFlow(sceneManager)``.  "On" is the
  scene item itself (as before W2-C, it is not persisted): no new key in the
  graphic's property bag.
"""
import logging
import uuid as uuidlib
from pathlib import Path

import qasync
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QLabel, QSpinBox, QVBoxLayout)

from foamflow_core.natural_name_uuid import uuidToNnstr
from widgets.progress_dialog import ProgressDialog

from foamflow.base.graphic import props_xml as P
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.openfoam import parallel

logger = logging.getLogger(__name__)

OILFLOW_KEY = 'oilflow'
WSS_FIELD = 'wallShearStress'


class OilFlowError(RuntimeError):
    """The oil-flow input could not be produced; the message says why."""


class OilFlowDialog(QDialog):
    def __init__(self, parent, graphic, sceneManager):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Oil-flow (wall) pathlines'))
        self._graphic = graphic
        self._scene = sceneManager
        props = graphic.renderOptions

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(self.tr(
            'Traces wall-limited streamlines along the wall shear-stress\n'
            'direction (steady field at the graphic\'s time).')))
        form = QFormLayout()
        self._patch = QComboBox()
        self._patch.setObjectName('patch')
        # Q17 (owner decision 2026-12-02): only fluid-region walls (wallShearStress needs the flow's
        # momentum-transport model); a case with no fluid region is refused on Apply with the reason.
        from foamflow.commands.results_graphics.custom import oil_flow_wall_items
        for item in oil_flow_wall_items():
            self._patch.addItem(item.label, item.data)
        current = P.getStr(props, 'oilflow.patch', '')
        for i in range(self._patch.count()):
            if str(self._patch.itemData(i)) == current:
                self._patch.setCurrentIndex(i)
        form.addRow(self.tr('Wall patch'), self._patch)
        self._seeds = QSpinBox(minimum=10, maximum=10000)
        self._seeds.setObjectName('seeds')
        self._seeds.setValue(P.getInt(props, 'oilflow.seeds', 200))
        form.addRow(self.tr('Seed points'), self._seeds)
        self._maxSteps = QSpinBox(minimum=100, maximum=100000)
        self._maxSteps.setObjectName('maxSteps')
        self._maxSteps.setValue(P.getInt(props, 'oilflow.maxSteps', 2000))
        form.addRow(self.tr('Max steps'), self._maxSteps)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Apply
                                   | QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self._apply)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    # ------------------------------------------------------------------ #
    @qasync.asyncSlot()
    async def _apply(self):
        props = self._graphic.renderOptions
        from foamflow.commands.results_graphics.custom import oil_flow_refusal
        refusal = oil_flow_refusal()
        if refusal:
            progressDialog = ProgressDialog(self, self.tr('Oil-flow'), openDelay=0)
            progressDialog.abort(self.tr(refusal))
            return
        if self._patch.currentData() is None:
            # FF-0249. An empty combo has currentData() None; str() of it is
            # "None", which was stored and then built as a patch named None.
            progressDialog = ProgressDialog(self, self.tr('Oil-flow'), openDelay=0)
            progressDialog.abort(self.tr(
                'No wall patch is available. Select a wall patch to draw oil-flow lines.'))
            return
        props['oilflow.patch'] = str(self._patch.currentData())
        props['oilflow.seeds'] = str(self._seeds.value())
        props['oilflow.maxSteps'] = str(self._maxSteps.value())
        _gfx.save(self._graphic)

        progressDialog = ProgressDialog(self, self.tr('Oil-flow'), openDelay=500)
        progressDialog.setLabelText(self.tr('Generating wallShearStress...'))
        progressDialog.open()
        try:
            polyData = await buildOilFlow(self._graphic, self._patch.currentData(),
                                          self._seeds.value(), self._maxSteps.value())
            _show(self._graphic, self._scene, polyData)
            progressDialog.finish(self.tr('Oil-flow lines drawn'))
        except Exception as exc:
            logger.exception('oil-flow failed')
            progressDialog.abort(str(exc)[:1500])


# ---------------------------------------------------------------------- #
# The API (see the module docstring)
# ---------------------------------------------------------------------- #
def _fieldDir(resolution, region: str) -> Path:
    return Path(resolution.path) / region if region else Path(resolution.path)


def wallShearStressIsFresh(fieldDir: Path, field: str = WSS_FIELD) -> bool:
    """True when ``fieldDir/<field>`` exists and no other field there is newer."""
    from foamflow.services.results import result_files
    return result_files.field_is_newest(fieldDir, field)


def wallShearStressField(region: str = '') -> str:
    """FA-A60-3: the field the wallShearStress function object writes; with a
    ``phase`` entry (multiphaseEuler) it is ``wallShearStress.<phase>``
    (wallShearStress.C:177, IOobject::groupName)."""
    from foamflow.openfoam.function_objects.collateral_fields import foWallShearStressReport
    phase = foWallShearStressReport(region or '').get('phase')
    return f'{WSS_FIELD}.{phase}' if phase else WSS_FIELD


def _environmentFor(caseRoot: Path, source: str):
    """Serial run for the serial source; the decomposition's width for processor dirs."""
    from foamflow_core.mpi import ParallelEnvironment, ParallelType
    from foamflow.services.results.results_context import DECOMPOSED

    if source != DECOMPOSED:
        return ParallelEnvironment(1, ParallelType.LOCAL_MACHINE, '')
    env = parallel.getEnvironment()
    if env.isParallelOn():
        return env
    from foamflow.services.results import result_files
    width = result_files.processor_dir_count(caseRoot)
    return ParallelEnvironment(max(width, 1), ParallelType.LOCAL_MACHINE, '')


async def ensureWallShearStress(caseRoot, time, region: str = ''):
    """``wallShearStress`` at exactly ``time`` / ``region``; returns the Resolution."""
    from foamflow.services.results.results_service import ResultsService
    # S6A (S6-3 part 3b): the field, the run, its checks and the announcement
    # are the operation results.graphic_edit.wall_shear_stress_write (the
    # command layer's results_graphics/custom.py):
    # * the field already there is reused when it is the newest field of
    #   that time directory (result_files.field_is_newest);
    # * else a standalone wallShearStress function object runs at exactly
    #   that time (foamPostProcess -time <dir>); the function object carries
    #   `region` (as collateralFieldDict does); no -region argument, which
    #   would move the run's own mesh off region0;
    # * the run is serial for the serial source, else as wide as the
    #   decomposition; its temporary log is removed whatever happens;
    # * a failed run, or a run that wrote no field, is refused with the texts
    #   of before (shown here as OilFlowError);
    # * the write is announced (ResultsService.fields_written) while
    #   own_wall_shear_stress_write() is true, so this view does not re-trace
    #   for the field its own trace made (isOwnWallShearStressWrite below).
    caseRoot = Path(caseRoot)
    region = region or ''
    resolution = ResultsService.instance().context(caseRoot).resolve(time, region or None)
    try:
        await _gfx.wall_shear_stress_write(caseRoot, time, region)
    except _gfx.WallShearStressError as exc:
        raise OilFlowError(str(exc)) from None
    # the Resolution of the time (the operation answers with plain values;
    # buildOilFlow reads the time by its value and names it by its folder)
    #
    #
    return resolution


def _findPatchSurface(mBlock, patchName, region: str = ''):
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


async def buildOilFlow(graphic, patchBcid, seeds: int, maxSteps: int):
    """Trace oil-flow lines on ``patchBcid`` at ``graphic.time``."""
    from foamflow.base.render.sources import (SeedConfig, SeedType, TracerConfig,
                                              buildOilFlowTracer, makeSeedPoints)
    from foamflow.base.render.time_cache import readTime
    from foamflow.services.results import result_files

    caseRoot = result_files.case_root()
    region = BoundaryDB.getBoundaryRegion(patchBcid) or ''
    patchName = BoundaryDB.getBoundaryName(patchBcid)
    resolution = await ensureWallShearStress(caseRoot, graphic.time, region)
    mBlock = await readTime(caseRoot, resolution.value, region or None)

    surface = _findPatchSurface(mBlock, patchName, region)
    where = f'{region}:{patchName}' if region else patchName
    if surface is None:
        raise OilFlowError(f'Patch "{where}" not found in the results at t={resolution.dir_name}')
    field = wallShearStressField(region)
    if surface.GetPointData().GetArray(field) is None:
        raise OilFlowError(f'{field} missing on patch "{where}" at t={resolution.dir_name}')

    seedPoints = makeSeedPoints(SeedConfig(
        seedType=SeedType.POLYDATA, polyData=surface, maxPolyDataPoints=int(seeds)))
    tracer = buildOilFlowTracer(
        surface, seedPoints, TracerConfig(maxSteps=int(maxSteps), maxLength=1e9),
        shearArray=field)
    from foamflow_core.vtk_threads import vtk_run_in_thread
    await vtk_run_in_thread(tracer.Update)   # FA-A57-7: the surface tracer, off the GUI thread
    return tracer.GetOutput()


def _show(graphic, sceneManager, polyData):
    sceneManager.removeItem(OILFLOW_KEY)
    sceneManager.addItem(OILFLOW_KEY, _OilFlowItem(polyData))


def hasOilFlow(sceneManager) -> bool:
    return sceneManager.item(OILFLOW_KEY) is not None


def clearOilFlow(sceneManager):
    sceneManager.removeItem(OILFLOW_KEY)


async def refreshOilFlow(graphic, sceneManager) -> bool:
    """Re-trace at the graphic's current time; False when oil flow is off.

    Raises what ``buildOilFlow`` raises; the stale lines are removed first so a
    failure never leaves the previous time's lines on screen."""
    if not hasOilFlow(sceneManager):
        return False
    props = graphic.renderOptions
    sceneManager.removeItem(OILFLOW_KEY)
    polyData = await buildOilFlow(graphic, P.getStr(props, 'oilflow.patch', ''),
                                  P.getInt(props, 'oilflow.seeds', 200),
                                  P.getInt(props, 'oilflow.maxSteps', 2000))
    _show(graphic, sceneManager, polyData)
    return True


from foamflow.base.render.pipeline_item import DisplayItemBase  # noqa: E402


class _OilFlowItem(DisplayItemBase):
    """Static display item for traced oil-flow polydata."""

    ITEM_TYPE = 'oilflow'

    def __init__(self, polyData, name='oilflow'):
        super().__init__(name)
        self._polyData = polyData

    def _buildSource(self):
        from vtkmodules.vtkFiltersCore import vtkPassThrough
        self._pass = vtkPassThrough()
        self._pass.SetInputDataObject(self._polyData)
        return self._pass.GetOutputPort()


from foamflow.services.results.results_objects_service import ResultsObjectsService  # noqa: E402  W3-B


# GFX-FU-029: the oil-flow path's own wallShearStress announcement.
# ``resultsInvalidated`` is delivered synchronously, so while this counter is
# non-zero the receiver is looking at a write the oil-flow trace itself made
# (it reads the field it just generated); GraphicView must not re-trace for it.
_ownWssWrites = 0


def _announceWallShearStress(service, dirName):
    global _ownWssWrites
    _ownWssWrites += 1
    try:
        _gfx.wall_shear_stress_announce(dirName)   # through ResultsService.instance()
    finally:
        _ownWssWrites -= 1


def isOwnWallShearStressWrite() -> bool:
    """True while the oil-flow path is announcing its own wallShearStress write."""
    return _ownWssWrites > 0 or _gfx.own_wall_shear_stress_write()


# --------------------------------------------------------------------------- #
# W4-GFX-L2 (Phase E): oil flow "on" is persisted and restored.
#
# ``oilflow.on`` ('true' / 'false') in the graphic's renderOptions is the user's
# choice: OilFlowDialog._apply writes 'true' (saved with the other oilflow.*
# options), ``clearOilFlow(sceneManager, graphic)`` writes 'false' and saves.
# Closing a view calls ``clearOilFlow(sceneManager)`` without the graphic: the
# lines leave the scene but the choice stays, so a reopened view redraws them.
# ``restoreOilFlowOptions`` is the seam GraphicView._restoreOilFlowSeam
# (graphic_view.py) looks up at view construction.  The module docstring's
# "it is not persisted" predates this block.
# --------------------------------------------------------------------------- #
import asyncio as _asyncio  # noqa: E402

OILFLOW_ON = 'oilflow.on'

_restoreTasks: dict = {}          # id(sceneManager) -> the pending restore task

_applyWithoutOnFlag = OilFlowDialog._apply
_applyCoroutine = OilFlowDialog._apply.__wrapped__


@qasync.asyncSlot()
async def _applyWithOnFlag(self):
    if self._patch.currentData() is not None:   # FF-0249: a refused Apply is not "on"
        self._graphic.renderOptions[OILFLOW_ON] = 'true'
    await _applyCoroutine(self)


OilFlowDialog._apply = OilFlowDialog._applyWithOnFlag = _applyWithOnFlag

_clearOilFlowItem = clearOilFlow


def clearOilFlow(sceneManager, graphic=None):  # noqa: F811
    """Remove the lines (and cancel a pending restore).  With ``graphic`` it is
    the user's "off": ``oilflow.on`` = 'false' is saved."""
    task = _restoreTasks.pop(id(sceneManager), None)
    if task is not None and not task.done():
        task.cancel()
    _clearOilFlowItem(sceneManager)
    if graphic is not None:
        graphic.renderOptions[OILFLOW_ON] = 'false'
        _gfx.save(graphic)


def isOilFlowOn(graphic) -> bool:
    props = graphic.renderOptions
    return props.get(OILFLOW_ON) == 'true' and bool(P.getStr(props, 'oilflow.patch', ''))


async def drawOilFlowFromOptions(graphic, sceneManager):
    """Trace from the persisted oilflow.* options and show the lines.  The old
    lines go first, so a failure never leaves stale lines on screen."""
    props = graphic.renderOptions
    sceneManager.removeItem(OILFLOW_KEY)
    polyData = await buildOilFlow(graphic, P.getStr(props, 'oilflow.patch', ''),
                                  P.getInt(props, 'oilflow.seeds', 200),
                                  P.getInt(props, 'oilflow.maxSteps', 2000))
    _show(graphic, sceneManager, polyData)
    return polyData


def _restoreDone(key):
    def done(task):
        if _restoreTasks.get(key) is task:
            del _restoreTasks[key]
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error('oil-flow restore failed: %s', exc)
    return done


def restoreOilFlowOptions(graphic, sceneManager):
    """Redraw the oil-flow lines of a graphic whose ``oilflow.on`` is 'true'.

    Called from synchronous view construction, so the trace is scheduled on the
    running loop; returns the task (None when oil flow is off or no loop runs).
    A failure is logged and draws nothing."""
    if sceneManager is None or not isOilFlowOn(graphic):
        return None
    try:
        loop = _asyncio.get_running_loop()
    except RuntimeError:
        logger.warning('oil-flow restore: no running event loop; not redrawn')
        return None
    key = id(sceneManager)
    previous = _restoreTasks.pop(key, None)
    if previous is not None and not previous.done():
        previous.cancel()
    task = loop.create_task(drawOilFlowFromOptions(graphic, sceneManager))
    _restoreTasks[key] = task
    task.add_done_callback(_restoreDone(key))
    return task


def pendingRestore(sceneManager):
    """The restore task still running for ``sceneManager``, or None."""
    return _restoreTasks.get(id(sceneManager))


# S6A (S6-3): the graphic's persists go through the command layer
# (results.graphic_edit.*).
from foamflow.commands.results_graphics import client as _gfx  # noqa: E402


# ==== GW.6 lane E tail block (results/12, widget decision 2026-12-07) ================================
# Appended so no register-cited line above moves.  Apply comes first and is the default button
# (Enter applies; it used to close the dialog without applying): "Apply, Close".
def _gw6ApplyFirst(self):
    from PySide6.QtWidgets import QDialogButtonBox as _Box
    from foamflow.view.results.graphics.panel_layout import applyFirst
    buttons = self.findChild(_Box)
    if buttons is not None:
        applyFirst(buttons)


from foamflow.view.results.graphics.panel_layout import wrapInit as _gw6WrapInit  # noqa: E402
_gw6WrapInit(OilFlowDialog, _gw6ApplyFirst)
# ==== end of the GW.6 lane E tail block ==============================================================
