#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Interactive section tool for the Results viewport (Phase 1, package s5).

``SectionToolController`` is owned by the ``ResultsWorkspacePage`` (attached by an
end-of-file seam in ``results_workspace_page``).  It wires the merged parts:

* ``section_gizmo.SectionGizmo``      the draggable plane in the viewport;
* ``section_cut.SectionHandle``       the per-move cut of the graphic's volume, run where the
                                     volume is held (``section.*`` requests, R11.14 A2.4 P4;
                                     the engine is ``volume_ops._section.LiveSectionCut``);
* ``section_save``                    ``save_plane`` / ``DragSuppression`` / copy;
* ``section_panel.SectionPanel``      the numeric panel.

Flow of one gesture (drag of the gizmo, or a slider / typed / step edit):

1. move      ``DragSuppression`` begins (``VisualReportView._scaffoldUpdated`` is
             skipped for this plane); a gizmo drag runs no cut per mouse
             move: at most one preview per frame, for the latest plane (GH WC),
             through ``LiveSectionCut.preview(50 ms)``; the result is put straight
             into every ``DisplayControl`` whose display item uses the plane
             (contour fill, contour lines, vectors); the colour range is not
             touched (frozen); a 0.4 s single-shot timer restarts.
2. release   (or the idle timer) the exact cut replaces the preview in place;
             "rescale on release" re-ranges the legend; the suppression ends and
             ``save_plane`` runs ONCE (one CoreDB write, one scaffoldUpdated, so
             every graphic and open editor follows the normal path).  A save that
             already stored the same plane (idle timer inside a long drag) is not
             repeated.

Large meshes (GH S11, FRZ-13; more cells than
``offthread_jobs.OFFTHREAD_MIN_CELLS``): the merged mesh and the reduced image
are built in the VTK worker when the tool opens (or the mesh changes); a move
previews on the reduced image only; the exact cut of a release / idle / typed
edit runs in the worker and replaces the preview when it is ready (latest plane
wins, a late cut for a closed control or a closed tool is dropped).  Smaller
meshes keep the synchronous flow above.

Sheet vs camera: the sheet is pickable (the user story is "drag the sheet to push
the plane").  The gizmo's observers sit above the camera style, so a press on the
sheet, arrow or outline is the gizmo's and any other press is the camera's; the
Lock option hands every press back to the camera (Ctrl+drag moves a locked plane
once).

Undo: FoamFlow has no undo stack; a save is one write (see ``section_save``).
"""
from __future__ import annotations

import asyncio
import logging
import math
import time
from typing import Optional

from PySide6.QtCore import QEvent, QObject, QPoint, QTimer, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QWidget

from foamflow.core_utils import tasks
from foamflow.view.results.workspace.section_plane import (
    SectionPlane, cell_step, offset_range, sweep_offsets)

logger = logging.getLogger(__name__)

IDLE_SAVE_MS = 400            # save after this much idle time inside a gesture
PREVIEW_BUDGET_MS = 50.0
PREVIEW_FRAME_MS = 16         # GH WC: at most one drag preview per frame (latest plane wins)
SWEEP_INTERVAL_MS = 150
_AXES = {'x': (1.0, 0.0, 0.0), 'y': (0.0, 1.0, 0.0), 'z': (0.0, 0.0, 1.0)}


# --------------------------------------------------------------------------- #
# pure helpers
# --------------------------------------------------------------------------- #
def planeFrom(origin, normal) -> SectionPlane:
    """A ``SectionPlane`` whose offset is the ABSOLUTE position along the normal
    (distance from the world origin), so a typed 0.35 on a Z plane is z = 0.35.

    ``ref`` is the part of ``origin`` perpendicular to the normal, ``d`` the part
    along it: ``ref + d*normal`` is ``origin`` again.  Raises ``ValueError`` for a
    zero normal.
    """
    base = SectionPlane.from_origin_normal(origin, normal)
    n = base.normal
    o = tuple(float(v) for v in origin)
    d = sum(a * b for a, b in zip(o, n))
    ref = tuple(a - d * b for a, b in zip(o, n))
    return SectionPlane(n, ref, d)


def _saveKey(origin, normal):
    """A plane as ``save_plane`` stores it (12 significant digits), for equality."""
    return (tuple(float(f'{float(v):.12g}') for v in origin),
            tuple(float(f'{float(v):.12g}') for v in normal))


def _run_sync(coro):
    """Run a coroutine that never awaits anything real (``_setUpVectors``)."""
    try:
        coro.send(None)
    except StopIteration:
        return True
    coro.close()
    return False


def _loopRunning() -> bool:
    """An asyncio loop runs on this thread (qasync in the app)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def controlsUsingPlane(view, planeUuid) -> list:
    """Every live ``DisplayControl`` of ``view`` (bound graphic and overlays)
    whose display item draws the scaffold ``planeUuid``."""
    out = []
    for control in list(getattr(view, '_controls', {}).values()):
        item = getattr(control, 'displayItem', None)
        if item is None or getattr(control, '_closed', False):
            continue
        if getattr(item, 'scaffoldUuid', None) == planeUuid:
            out.append(control)
    return out


def _installNameMemo():
    """Memoise ``getSolverFieldName`` for the length of a drag.

    Every in-place update asks for the solver array name three or four times
    (here, the contour lines, the vectors); each ask walks the CoreDB (the
    p / p_rgh decision), which dominated the per-move cost.  The answer cannot
    change while the plane is being dragged.  Returns the callable that puts the
    original back.
    """
    from foamflow.view.results.graphics import display_control as dc
    original = dc.getSolverFieldName
    memo = {}

    def cached(field):
        try:
            key = field
            hash(key)
        except TypeError:
            return original(field)
        if key not in memo:
            memo[key] = original(field)
        return memo[key]

    dc.getSolverFieldName = cached

    def restore():
        if dc.getSolverFieldName is cached:
            dc.getSolverFieldName = original
    return restore, cached


def _colorArray(control, data, nameOf=None):
    if nameOf is None:
        from foamflow.openfoam.solver_field import getSolverFieldName as nameOf
    name = nameOf(control._graphic.field)
    point, cell = data.GetPointData(), data.GetCellData()
    if control._useNodeValues:
        order = (point, cell)
    else:
        order = (cell, point)
    for owner in order:
        if owner.GetArray(name) is not None:
            return name, owner is point
    return name, bool(control._useNodeValues)


def updateControlInPlace(control, polyData, nameOf=None) -> None:
    """Swap ``polyData`` into ``control`` without rebuilding its pipeline.

    Mirrors the data part of ``DisplayControl.executePipeline``: the display
    item's dataset, the filtered (clip / threshold / warp / banded) mapper input,
    the contour-line overlay and the vector glyphs.  The lookup table and the
    graphic's colour range are NOT touched, so the colours stay frozen.
    """
    item = control.displayItem
    item.dataSet = polyData
    filtered = control._computeFilteredDataSet()
    data = filtered if filtered is not None else polyData
    control._fullResMapperData = data
    control._lodProxyData = None
    mapper = control._scaffoldMapper
    mapper.SetInputData(data)
    # A reduced preview carries point data only; colour by whichever association
    # holds the field so the sheet never goes blank while moving.
    if not control._applyProcessorColoring():
        name, usePoint = _colorArray(control, data, nameOf)
        if usePoint:
            mapper.SetScalarModeToUsePointFieldData()
        else:
            mapper.SetScalarModeToUseCellFieldData()
        mapper.SelectColorArray(name)
    control._updateContourLines()
    if item.vectorsOn or control._vectorActor is not None:
        _run_sync(control._setUpVectors())
    mapper.Update()


# Smallest positive normal float32: a single-precision array cannot hold less.
FLOAT32_TINY = 1.1754943508222875e-38


def uniformRangeNote(array, value: float, display=None) -> str:
    """VT-05: why a re-ranged legend has a single value (empty when it does not).
    A4 P3-2: the value in the shown unit (``display``: Pa for kinematic pressure)."""
    unit = ''
    if display is not None:
        value = display.value(value)
        unit = f' {display.unit}' if display.unit and display.unit != '-' else ''
    text = 'Colours: the field is uniform (%.4g%s) on this plane.' % (value, unit)
    if value == 0.0 and array is not None and array.GetDataTypeAsString() == 'float':
        text += ' Values below %.2g (single precision) show as 0.' % FLOAT32_TINY
    return text


def rescaleToData(control, polyData, notes: Optional[list] = None) -> Optional[tuple]:
    """Re-range the graphic's colours (and legend) to the field on ``polyData``.

    A custom range, or no such array, leaves the colours alone.  Returns the new
    ``(min, max)`` or None.  A uniform field (min == max, e.g. values that
    underflow single precision to 0) is applied as that one value, as the Classic
    graphic range does, instead of keeping a stale range; ``notes`` receives why.
    """
    graphic = control._graphic
    if getattr(graphic, 'useCustomRange', False):
        return None
    name, usePoint = _colorArray(control, polyData)
    owner = polyData.GetPointData() if usePoint else polyData.GetCellData()
    array = owner.GetArray(name)
    if array is None or array.GetNumberOfTuples() == 0:
        return None
    lo, hi = array.GetRange(-1 if array.GetNumberOfComponents() > 1 else 0)
    if not (math.isfinite(lo) and math.isfinite(hi)) or hi < lo:
        return None
    if hi == lo and notes is not None:
        from foamflow.view.results.graphics import legend_units
        notes.append(uniformRangeNote(array, lo, legend_units.graphicDisplay(graphic)))
    graphic.rangeMin, graphic.rangeMax = lo, hi
    lut = getattr(control, '_lookupTable', None)
    if lut is not None:
        lut.SetTableRange(lo, hi)
    return lo, hi


class _KeyForwarder(QObject):
    """PgUp / PgDn typed while the viewport has focus go to the panel; the panel
    keeps the host's resize so it stays in the top-right corner."""

    def __init__(self, controller):
        super().__init__(controller)
        self._controller = controller

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.Type.KeyPress:
            panel = self._controller.panel()
            if panel is not None and panel.handleStepKey(event):
                return True
        elif kind in (QEvent.Type.Resize, QEvent.Type.Show):
            self._controller._placePanel()
        return False


# --------------------------------------------------------------------------- #
# the controller
# --------------------------------------------------------------------------- #
class SectionToolController(QObject):
    activated = Signal(object)        # plane uuid
    deactivated = Signal()
    saved = Signal(object)            # plane uuid, after each completed save
    saveFailed = Signal(str)

    def __init__(self, page):
        super().__init__(page)
        self._page = page
        self._uuid = None
        self._gizmo = None
        self._panel = None
        self._forwarder = None
        self._filtered = []            # widgets carrying the event filter
        self._plane: Optional[SectionPlane] = None
        self._bounds = (0.0, 1.0, 0.0, 1.0, 0.0, 1.0)
        self._owed = set()              # graphics moved while their cut was still being prepared
        self._step = 0.1
        self._cuts = {}                # graphic uuid -> (VolumeRef, section_cut.SectionHandle)
        self._prep = {}                # GH S11: graphic uuid -> (VolumeRef, task) preparing a large cut
        self._exactJobs = {}           # GH S11: graphic uuid -> section_cut.LatestCut (latest wins)
        self._ownRefs = None           # A2.4 P4: volume_refs.HeldVolumes (meshes held here)
        self._suppression = None
        self._nameMemo = None          # (restore, cached) while a gesture is open
        self._burst = False            # a gesture (drag / slider / typing) is open
        self._dragging = False         # the gizmo is held
        self._dirty = False            # moved since the last exact in-place update
        self._rescale = True           # R6 SURF-04: an auto-range legend follows the plane
        self._lastSaved = None
        self._saveTask = None
        self.copied = None            # uuid of the last 'Copy plane here'
        self._pendingUuid = None      # P4 VIEW-17: the section to switch to
        self._disposed = False
        self._sweepTimer = QTimer(self)
        self._sweepTimer.timeout.connect(self._sweepTick)
        self._sweep = None
        self._idle = QTimer(self)
        self._idle.setSingleShot(True)
        self._idle.setInterval(IDLE_SAVE_MS)
        self._idle.timeout.connect(self._onIdle)
        self._previewTimer = QTimer(self)
        self._previewTimer.setSingleShot(True)
        self._previewTimer.setInterval(PREVIEW_FRAME_MS)
        self._previewTimer.timeout.connect(self.flushPreview)
        self.scheduler = self._defaultScheduler     # tests swap it
        self.recorderFactory = None                 # export; None = RecipeRecorder
        self._exportNote = ''
        self.sweepIntervalMs = SWEEP_INTERVAL_MS
        self.previewMs = []            # per-preview cut + in-place update (ms)
        self.cutMs = []
        self.saveCount = 0
        self._connected = False
        action = page.sectionAction()
        action.toggled.connect(self._onToggled)
        from foamflow.services.results.viewport_service import ResultsViewportService
        service = ResultsViewportService()
        service.selectionChanged.connect(self._onSelection)
        service.canvasChanged.connect(self._onCanvasChanged)
        self._service = service
        self._viewShortcut = self._installViewportShortcut()

    def _installViewportShortcut(self):
        """S while the viewport has focus toggles the Section action.

        The Results page owns the action, but the viewport lives in the rendering
        dock, outside the page's widget tree, so the action's own
        WidgetWithChildren shortcut never sees a key typed there.  A shortcut on
        the viewport host covers it.  When the host is inside the page the action's
        shortcut already reaches it (and a second one would make S ambiguous).
        """
        host = getattr(self._page, '_viewport', None)
        page = self._page
        if not isinstance(host, QWidget) or not isinstance(page, QWidget) or page.isAncestorOf(host):
            return None
        shortcut = QShortcut(QKeySequence('S'), host)
        shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        shortcut.activated.connect(self._toggleFromViewport)
        return shortcut

    def _toggleFromViewport(self) -> None:
        action = self._page.sectionAction()
        if action.isEnabled():
            action.toggle()

    # -- accessors --------------------------------------------------------- #
    def isActive(self) -> bool:
        return self._gizmo is not None

    def planeUuid(self):
        return self._uuid

    def gizmo(self):
        return self._gizmo

    def panel(self):
        return self._panel

    def plane(self) -> Optional[SectionPlane]:
        return self._plane

    def bounds(self):
        return self._bounds

    def step(self) -> float:
        return self._step

    def isSweeping(self) -> bool:
        return self._sweep is not None

    def isDirty(self) -> bool:
        return self._dirty

    def _view(self):
        host = getattr(self._page, '_viewport', None)
        return host.currentView() if host is not None else None

    def _rendering(self):
        view = self._view()
        return getattr(view, '_view', None)

    def _controls(self) -> list:
        view = self._view()
        return controlsUsingPlane(view, self._uuid) if view is not None else []

    @staticmethod
    def _defaultScheduler(coro):
        try:
            return asyncio.ensure_future(coro)
        except RuntimeError:
            coro.close()
            logger.warning('section tool: no event loop for the save')
            return None

    # -- activation -------------------------------------------------------- #
    def _onToggled(self, on: bool) -> None:
        if on:
            if not self.activate():
                self._page.sectionAction().setChecked(False)
        else:
            self.deactivate()

    def _onSelection(self, ref) -> None:
        if not self.isActive() or getattr(self._page, '_switchingCategory', False):
            return      # R6-SCN-03: the selection cleared by a category switch is not a move off the plane
        try:
            from foamflow.view.results.workspace.section_panel import resolvePlaneScaffold
            resolved = resolvePlaneScaffold(ref)
        except Exception:                                   # noqa: BLE001
            resolved = None
        if resolved != self._uuid:
            self._page.sectionAction().setChecked(False)

    def _onCanvasChanged(self, canvas) -> None:
        if self.isActive():
            self._page.sectionAction().setChecked(False)

    def activate(self) -> bool:
        """Show the gizmo and the panel on the selected plane; False if it cannot."""
        if self.isActive():
            return True
        from foamflow.base.scaffold.plane_scaffold import PlaneScaffold
        from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
        uuid = self._pendingUuid or self._page.sectionPlaneUuid()
        scaffold = ScaffoldsDB().findScaffold(uuid) if uuid is not None else None
        rendering = self._rendering()
        if not isinstance(scaffold, PlaneScaffold) or rendering is None:
            return False
        interactor = rendering.interactor()
        if interactor is None:
            return False
        from foamflow.view.results.workspace.section_gizmo import SectionGizmo
        from foamflow.view.results.workspace.section_panel import SectionPanel
        from foamflow.view.results.workspace.section_save import DragSuppression

        self._uuid = uuid
        origin = tuple(float(getattr(scaffold, f'origin{a}')) for a in 'XYZ')
        normal = tuple(float(getattr(scaffold, f'normal{a}')) for a in 'XYZ')
        try:
            self._plane = planeFrom(origin, normal)
        except ValueError:
            self._uuid = None
            return False
        self._bounds, nCells = self._modelBounds(rendering, origin)
        self._step = cell_step(self._bounds, nCells)
        self._lastSaved = _saveKey(origin, self._plane.normal)
        self._clearCuts()
        self._suppression = DragSuppression(uuid)
        self._rescale = True           # R6 SURF-04: an auto-range legend follows the plane
        self._rangeNotes = []
        self._burst = self._dragging = self._dirty = False

        self._gizmo = SectionGizmo(interactor, self)
        self._gizmo.setBounds(self._bounds)
        self._gizmo.setPlane(origin, self._plane.normal)
        self._gizmo.interactionStarted.connect(self._onGizmoStarted)
        self._gizmo.planeMoved.connect(self._onGizmoMoved)
        self._gizmo.interactionFinished.connect(self._onGizmoFinished)

        host = getattr(self._page, '_viewport', None)
        self._panel = SectionPanel(host)
        self._panel.setObjectName('sectionPanel')
        self._panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._panel.setStyleSheet(
            '#sectionPanel { background: palette(window); border: 1px solid palette(mid);'
            ' border-radius: 6px; padding: 6px; }')
        self._panel.setFixedWidth(max(300, self._panel.preferredWidth()))
        self._seatPanel()
        self._connectPanel(self._panel)
        self._syncPanel()
        from foamflow.view.results.workspace import section_multi
        section_multi.attach(self); self._panel._onMore(False); self._panel.setPlaneName(self._planeName())    # P4 VIEW-17: the Sections list, under More
        self._panel.setStatus(self.tr('Drag the plane in the view, or type an offset.'))
        self._forwarder = _KeyForwarder(self)
        for widget in (host, getattr(rendering, '_widget', None)):
            if isinstance(widget, QObject):
                widget.installEventFilter(self._forwarder)
                self._filtered.append(widget)
        self._panel.show()
        self._panel.raise_()
        self._placePanel()
        self._gizmo.show()

        ScaffoldsDB().removingScaffold.asyncConnect(self._onScaffoldRemoving)
        ScaffoldsDB().scaffoldUpdated.asyncConnect(self._onScaffoldUpdated)
        self._connected = True
        for control in self._controls():
            if self._isLarge(control):
                self._readyCut(control)    # GH S11: merge + reduced image off-thread now
        self.activated.emit(uuid)
        return True

    def deactivate(self) -> None:
        """Flush a pending save, then remove the gizmo, panel and observers."""
        if not self.isActive():
            return
        self.stopSweep(restore=True)
        pendingSave = self._dirty or self._burst
        if pendingSave:
            self._commit(endGesture=True)
        self._idle.stop()
        self._previewTimer.stop()
        if self._connected:
            from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
            db = ScaffoldsDB()
            for signal, slot in ((db.removingScaffold, self._onScaffoldRemoving),
                                 (db.scaffoldUpdated, self._onScaffoldUpdated)):
                try:
                    signal.disconnect(slot)
                except AssertionError:
                    pass
            self._connected = False
        if self._suppression is not None:
            self._suppression.end()
        self._dropNameMemo()
        gizmo, self._gizmo = self._gizmo, None
        if gizmo is not None:
            for signal in (gizmo.interactionStarted, gizmo.planeMoved, gizmo.interactionFinished):
                try:
                    signal.disconnect()
                except (RuntimeError, TypeError):
                    pass
            try:
                gizmo.hide()
            except Exception:                               # noqa: BLE001
                logger.debug('section gizmo hide failed', exc_info=True)
            gizmo.close()
            gizmo.deleteLater()
        for widget in self._filtered:
            try:
                widget.removeEventFilter(self._forwarder)
            except RuntimeError:
                pass
        self._filtered = []
        panel, self._panel = self._panel, None
        self._unseatPanel(panel)
        if panel is not None:
            panel.hide()
            panel.setParent(None)
            panel.deleteLater()
        self._dropOffThread()
        self._clearCuts()
        self._owed.clear()
        self._uuid = None
        self._plane = None
        self._burst = self._dragging = self._dirty = False
        rendering = self._rendering()
        if rendering is not None:
            try:
                rendering.refresh()
            except Exception:                               # noqa: BLE001
                logger.debug('section tool refresh failed', exc_info=True)
        self.deactivated.emit()

    def dispose(self) -> None:
        """Page close / case close: tear everything down and drop the signals."""
        if self._disposed:
            return
        self._disposed = True
        if self._viewShortcut is not None:
            try:
                self._viewShortcut.setEnabled(False)
                self._viewShortcut.deleteLater()
            except RuntimeError:
                pass
            self._viewShortcut = None
        try:
            action = self._page.sectionAction()
            action.toggled.disconnect(self._onToggled)
            blocked = action.blockSignals(True)
            action.setChecked(False)
            action.blockSignals(blocked)
        except (RuntimeError, TypeError, AttributeError):
            pass
        self.deactivate()
        for signal, slot in ((self._service.selectionChanged, self._onSelection),
                             (self._service.canvasChanged, self._onCanvasChanged)):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass

    def _modelBounds(self, rendering, origin):
        bounds, nCells = None, 0
        for control in self._controls():
            mesh = getattr(control, '_internalMesh', None)
            if mesh is not None and mesh.GetNumberOfCells():
                bounds, nCells = mesh.GetBounds(), mesh.GetNumberOfCells()
                break
        if bounds is None:
            try:
                bounds = rendering.renderer().ComputeVisiblePropBounds()
            except Exception:                               # noqa: BLE001
                bounds = None
        if (bounds is None or len(bounds) != 6 or bounds[0] > bounds[1]
                or not all(math.isfinite(v) for v in bounds)):
            bounds = (origin[0] - 1, origin[0] + 1, origin[1] - 1, origin[1] + 1,
                      origin[2] - 1, origin[2] + 1)
        return tuple(float(v) for v in bounds), nCells

    # -- panel wiring ------------------------------------------------------ #
    def _connectPanel(self, panel) -> None:
        panel.presetRequested.connect(self._onPreset)
        panel.flipRequested.connect(self._onFlip)
        panel.offsetChanged.connect(self._onOffset)
        panel.stepRequested.connect(self._onStep)
        panel.stepSizeChanged.connect(self._onStepSize)
        panel.originNormalEdited.connect(self._onOriginNormal)
        panel.dragAxisChanged.connect(lambda axis: self._gizmo and self._gizmo.setDragAxis(axis))
        panel.lockToggled.connect(lambda on: self._gizmo and self._gizmo.setLocked(on))
        panel.sliderReleased.connect(self._onSliderReleased)
        panel.rescaleOnReleaseToggled.connect(self._onRescaleToggled)
        panel.copyPlaneRequested.connect(self._onCopyPlane)
        panel.quickGraphicRequested.connect(self._onQuickGraphic)
        panel.sweepRequested.connect(self.startSweep)
        panel.closeRequested.connect(lambda: self._page.sectionAction().setChecked(False))

    def _planeName(self) -> str:
        from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
        scaffold = ScaffoldsDB().findScaffold(self.planeUuid())
        return getattr(scaffold, 'name', '') if scaffold is not None else ''

    def _optionsBar(self):
        from foamflow.view.results.workspace.options_bar import optionsBarOf
        return optionsBarOf(self._page)

    def _seatPanel(self) -> None:
        """R11.26 RG-67: the plane's fields are the group "Section" of the options bar, not a second panel in
        the corner of the Display list. Without the bar (a page on its own) they float as before."""
        bar = self._optionsBar()
        self._seated = bar is not None and bar.seatSection(self._panel)

    def _unseatPanel(self, panel) -> None:
        if getattr(self, '_seated', False):
            self._seated = False
            bar = self._optionsBar()
            if bar is not None:
                bar.unseatSection(panel)

    def _placePanel(self) -> None:
        if getattr(self, '_seated', False):
            self._optionsBar().panel.refit()
            return
        panel, host = self._panel, getattr(self._page, '_viewport', None)
        if panel is None or host is None:
            return
        panel.adjustSize()
        panel.move(QPoint(max(0, host.width() - panel.width() - 12), 48))     # below the Display button
        panel.raise_()

    def _syncPanel(self) -> None:
        if self._panel is None or self._plane is None:
            return
        self._panel.setPlane(self._plane.origin(), self._plane.normal, self._plane.d,
                             offset_range(self._plane, self._bounds), self._step)

    def _onRescaleToggled(self, on: bool) -> None:
        self._rescale = bool(on)

    def _onStepSize(self, step: float) -> None:
        if step > 0:
            self._step = float(step)

    # -- gizmo events ------------------------------------------------------ #
    def _onGizmoStarted(self) -> None:
        self.stopSweep(restore=True)
        self._dragging = True
        self._beginBurst()

    def _onGizmoMoved(self, origin, normal) -> None:
        try:
            self._plane = planeFrom(origin, normal)
        except ValueError:
            return
        self._moved(syncGizmo=False, deferred=True)

    def _onGizmoFinished(self, origin, normal) -> None:
        try:
            self._plane = planeFrom(origin, normal)
        except ValueError:
            pass
        self._dragging = False
        self._commit(endGesture=True)

    # -- panel events ------------------------------------------------------ #
    def _settleSweep(self) -> bool:
        """Every plane edit starts here: a running sweep is stopped and the plane put back to
        where the sweep began, so the edit applies to the start plane, never a transient one."""
        if not self.isActive():
            return False
        self.stopSweep(restore=True)
        return True

    def _setPlane(self, plane: SectionPlane) -> None:
        if not self._settleSweep():
            return
        self._plane = plane
        self._beginBurst()
        self._moved(syncGizmo=True)
        panel = self._panel
        if panel is not None and panel.isLocked():
            panel.setStatus(self.tr('Locked: moved by typed value'))
        if self._rescale and not (panel is not None and panel.isSliderDown()):
            self._rescaleNow()

    def _onSliderReleased(self) -> None:
        if self._rescale and self.isActive() and self._burst:
            self._rescaleNow()

    def _rescaleNow(self) -> None:
        """A discrete panel change re-ranges the colours at once (the save still waits for idle)."""
        self._rangeNotes = []
        results = self._display(self._plane.origin(), self._plane.normal, exact=True,
                                rescale=True)
        for control, pd, _ in results:
            rescaleToData(control, pd, self._rangeNotes)
        if self._panel is not None and self._rangeNotes:
            self._panel.setStatus(self._rangeNotes[0])
        rendering = self._rendering()
        if rendering is not None:
            rendering.refresh()

    def _onPreset(self, key: str) -> None:
        if not self._settleSweep():
            return
        if key == 'view':
            rendering = self._rendering()
            if rendering is None:
                return
            direction = rendering.renderer().GetActiveCamera().GetDirectionOfProjection()
            self._setPlane(planeFrom(self._plane.origin(), tuple(-v for v in direction)))
        else:
            self._setPlane(planeFrom(self._plane.origin(), _AXES[key]))

    def _onFlip(self) -> None:
        if self._settleSweep():
            f = self._plane.flipped()
            self._setPlane(planeFrom(f.origin(), f.normal))

    def _onOffset(self, offset: float) -> None:
        if self._settleSweep():
            self._setPlane(SectionPlane(self._plane.normal, self._plane.ref, float(offset)))

    def _onStep(self, direction: int, fine: bool) -> None:
        if self._settleSweep():
            delta = self._step * (0.1 if fine else 1.0) * (1 if direction >= 0 else -1)
            self._setPlane(self._plane.offset_by(delta))

    def _onOriginNormal(self, origin, normal) -> None:
        if not self._settleSweep():
            return
        try:
            plane = planeFrom(origin, normal)
        except ValueError:
            return
        self._setPlane(plane)

    # -- gestures: preview, commit, save ----------------------------------- #
    def _beginBurst(self) -> None:
        if self._burst:
            return
        self._burst = True
        if self._nameMemo is None:
            self._nameMemo = _installNameMemo()
        self._suppression.begin()
        for _mesh, cut in self._cuts.values():
            cut.begin_drag()

    def _moved(self, *, syncGizmo: bool, deferred: bool = False) -> None:
        """A plane change inside a gesture.  ``deferred`` (a gizmo drag): the cut
        is not run per mouse move; one preview runs on the next frame for the
        latest plane, and the exact cut waits for the release (or idle)."""
        origin, normal = self._plane.origin(), self._plane.normal
        if syncGizmo and self._gizmo is not None:
            self._gizmo.setPlane(origin, normal)
        self._syncPanel()
        self._panel.setStatus(self.tr('Preview while moving'))
        if deferred:
            if not self._previewTimer.isActive():   # not restarted: a steady drag still draws
                self._previewTimer.start()
        else:
            self._previewTimer.stop()
            self._display(origin, normal, exact=False)
        self._dirty = True
        self._idle.start()

    def flushPreview(self) -> None:
        """Run the pending drag preview now, for the latest plane (frame timer, tests)."""
        self._previewTimer.stop()
        if self.isActive() and self._burst and self._dirty and self._plane is not None:
            self._display(self._plane.origin(), self._plane.normal, exact=False)

    def _cutFor(self, control):
        """The section handle of ``control``'s graphic (a new one when its volume changed).

        R11.14 A2.4 P4: the cut runs where the volume is held (``section.*``
        requests of ``foamflow.volume_ops``), not on a mesh in the window."""
        from foamflow.view.results.workspace.section_cut import SectionHandle
        ref = self._sectionRef(control)
        key = control._graphic.uuid
        held = self._cuts.get(key)
        if held is None or held[0] is not ref:
            cut = SectionHandle(ref, self._handleName(key))
            self._applyBoundsClip(cut)
            self._installCut(key, ref, cut)
            return cut
        return held[1]

    # -- A2.4 P4: the volume the section is cut from ------------------------- #
    def _handleName(self, key) -> str:
        return f'section:{id(self):x}:{key}'

    def _sectionRef(self, control):
        """The ``VolumeRef`` of ``control``'s graphic.  A mesh that was never
        handed to volume_ops (scripts, tests) is held here, once per mesh."""
        from foamflow.view.results.volume_refs import HeldVolumes
        if self._ownRefs is None:
            self._ownRefs = HeldVolumes()
        ref = self._ownRefs.refFor(control._graphic, self._meshOf(control), key=control._graphic.uuid)
        if ref is None:
            raise ValueError('the graphic has no volume to cut')
        return ref

    def _installCut(self, key, ref, cut) -> None:
        if self._burst:
            cut.begin_drag()
        old = self._cuts.get(key)
        if old is not None and old[1] is not cut:
            old[1].release()
        self._cuts[key] = (ref, cut)

    def _clearCuts(self) -> None:
        """Release the prepared cuts (and the meshes held here) where they are held."""
        cuts, self._cuts = self._cuts, {}
        for _ref, cut in cuts.values():
            try:
                cut.release()
            except Exception:                               # noqa: BLE001
                logger.debug('section tool: cut release failed', exc_info=True)
        own, self._ownRefs = self._ownRefs, None
        if own is not None:
            own.release()

    def _boundsClip(self, origin=None, normal=None):
        """``(bounds_min, bounds_max)`` of a bounded plane scaffold, else (None, None);
        moved with the section plane (RG-149)."""
        from foamflow.base.scaffold.plane_scaffold import movedBox
        from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
        scaffold = ScaffoldsDB().findScaffold(self._uuid)
        if origin is None and self._plane is not None:
            origin, normal = self._plane.origin(), self._plane.normal
        try:
            box = movedBox(scaffold, origin, normal) if scaffold is not None and origin is not None else None
            if box is not None:
                return list(box[0]), list(box[1])
            if scaffold is not None and scaffold.bounded:
                return ([float(getattr(scaffold, f'boundsMin{a}')) for a in 'XYZ'],
                        [float(getattr(scaffold, f'boundsMax{a}')) for a in 'XYZ'])
        except (TypeError, ValueError, AttributeError):
            logger.debug('section tool: plane bounds unreadable', exc_info=True)
        return None, None

    def _applyBoundsClip(self, cut, origin=None, normal=None) -> None:
        cut.set_bounds_clip(*self._boundsClip(origin, normal))

    # -- GH S11 (FRZ-13): large meshes are cut in the VTK worker ------------ #
    @staticmethod
    def _meshOf(control):
        return getattr(control._graphic, 'internalMesh', None) or control._internalMesh

    def _isLarge(self, control) -> bool:
        from foamflow.view.results.graphics import offthread_jobs
        return offthread_jobs.isLarge(self._meshOf(control))

    def _readyCut(self, control, *, now: bool = False):
        """The prepared cut of ``control``'s large mesh, or None while it is
        prepared where the volume is (the request is sent here if needed).  With
        ``now`` (a sweep frame is captured right after) it is prepared here
        (local mode; server mode keeps the request and shows the last frame)."""
        from foamflow.view.results.graphics import offthread_jobs
        from foamflow.view.results.workspace.section_cut import SectionHandle
        ref = self._sectionRef(control)
        key = control._graphic.uuid
        held = self._cuts.get(key)
        if held is not None and held[0] is ref:
            return held[1]
        canBlock = SectionHandle.canBlock(ref)
        prep = self._prep.get(key)
        if prep is not None and prep[0] is ref and not prep[1].done():
            if not (now and canBlock):
                return None
            prep[1].cancel()
        bmin, bmax = self._boundsClip()
        cut = SectionHandle(ref, self._handleName(key), bmin, bmax)
        holder = {}
        if canBlock and (now or not _loopRunning()):    # sweep frame, or no event loop (scripts, tests)
            self._prep.pop(key, None)
            cut.prepare()
            self._installCut(key, ref, cut)
            return cut

        async def build():
            await cut.prepareAsync()
            if (self._disposed or not self.isActive()
                    or self._prep.get(key, (None, None))[1] is not holder.get('task')):
                cut.release()
                return              # tool closed or mesh changed meanwhile: dropped
            self._prep.pop(key, None)
            self._installCut(key, ref, cut)
            if self._plane is not None and (self._dirty or key in self._owed):   # released before it was ready
                self._display(self._plane.origin(), self._plane.normal, exact=not self._dirty)

        task = tasks.spawn(build(), owner=self, name='section cut prepare')
        holder['task'] = task
        self._prep[key] = (ref, task)
        offthread_jobs.track(task)
        return None

    def _scheduleExact(self, control, cut, origin, normal, *, rescale: bool, mode: str = 'exact'):
        """A cut of a large mesh where the volume is held; put in place (and the
        colours re-ranged when ``rescale``) when it arrives.  Latest wins
        (``section_cut.LatestCut``): one cut per graphic in flight, a newer plane
        replaces the one waiting.  ``mode`` 'reduced': a drag preview (server mode)."""
        from foamflow.view.results.workspace.section_cut import LatestCut
        key = control._graphic.uuid
        job = self._exactJobs.get(key)
        if job is None:
            job = LatestCut(lambda: self.isActive() and not self._disposed, 'section cut')
            self._exactJobs[key] = job
        origin, normal = tuple(origin), tuple(normal)
        exact = mode == 'exact'

        def apply(pd):
            if getattr(control, '_closed', False) or self._cuts.get(key, (None, None))[1] is not cut:
                return
            updateControlInPlace(control, pd, self._nameMemo[1] if self._nameMemo else None)
            if rescale and exact:
                notes = []
                rescaleToData(control, pd, notes)
                self._rangeNotes = list(getattr(self, '_rangeNotes', None) or []) + notes
            if self._panel is not None:
                if not exact:
                    self._panel.setStatus(self.tr('Reduced preview while moving'))
                else:
                    notes = getattr(self, '_rangeNotes', None)
                    self._panel.setStatus(self._savedText() if self._lastSaved == _saveKey(origin, normal)
                                          else (notes[0] if rescale and notes else self.tr('Exact section shown')))
            rendering = self._rendering()
            if rendering is not None:
                rendering.refresh()

        if not _loopRunning() and cut.canBlock():      # no event loop (scripts, tests): cut here
            apply(cut.cut(origin, normal) if exact else cut.preview_reduced(origin, normal))
            return None
        return job.submit(cut, origin, normal, apply, mode)

    def _dropOffThread(self) -> None:
        for job in self._exactJobs.values():
            job.supersede()
        self._exactJobs.clear()
        for _mesh, task in self._prep.values():
            if not task.done():
                task.cancel()
        self._prep.clear()

    async def settled(self) -> None:
        """Wait for the section cuts in flight (frame capture, tests)."""
        from foamflow.view.results.graphics import offthread_jobs
        await offthread_jobs.waitSettled()

    def _display(self, origin, normal, *, exact: bool, rescale: bool = False) -> list:
        """Cut for every control that draws the plane and put the result in place.

        GH S11: a control on a large mesh previews on the reduced image when
        ``exact`` is False, and gets its exact cut from the VTK worker when it
        is True (re-ranged there when ``rescale``); it is not in the returned
        list then.  During a sweep (a frame is captured right after) the exact
        cut stays synchronous."""
        results = []
        t0 = time.perf_counter()
        cutMs = 0.0
        preparing = False
        from foamflow.view.results.workspace.section_cut import SectionHandle
        local = SectionHandle.canBlock()    # A2.4 P4: server mode has no sync cut, any size
        for control in self._controls():
            try:
                if self._isLarge(control) or not local:
                    cut = self._readyCut(control, now=self._sweep is not None)
                    if cut is None:
                        preparing = True
                        self._owed.add(control._graphic.uuid)
                        continue
                    if exact:
                        self._owed.discard(control._graphic.uuid)
                    self._applyBoundsClip(cut, origin, normal)      # RG-149
                    if not local or (exact and self._sweep is None):
                        self._scheduleExact(control, cut, origin, normal, rescale=rescale,
                                            mode='exact' if exact else 'reduced')
                        continue
                    if exact:
                        pd, isExact = cut.cut(origin, normal), True
                    else:
                        pd, isExact = cut.preview_reduced(origin, normal), False
                else:
                    cut = self._cutFor(control)
                    self._applyBoundsClip(cut, origin, normal)      # RG-149
                    if exact:
                        pd, isExact = cut.cut(origin, normal), True
                    else:
                        pd, isExact = cut.preview(origin, normal, PREVIEW_BUDGET_MS)
                cutMs += cut.last_ms
                updateControlInPlace(control, pd, self._nameMemo[1] if self._nameMemo else None)
                results.append((control, pd, isExact))
            except Exception:                               # noqa: BLE001
                logger.exception('section tool: live update failed')
                from foamflow.view.results.graphics import results_notice
                results_notice.tell('The section cut could not be updated.')
        if results:
            ms = (time.perf_counter() - t0) * 1000.0
            if not exact:
                self.previewMs.append(ms)
                self.cutMs.append(cutMs)
            if not all(r[2] for r in results) and self._panel is not None:
                self._panel.setStatus(self.tr('Reduced preview while moving'))
            rendering = self._rendering()
            if rendering is not None:
                rendering.refresh()
        if preparing and self._panel is not None:
            self._panel.setStatus(self.tr('Preparing the section...'))
        return results

    def _dropNameMemo(self) -> None:
        memo, self._nameMemo = self._nameMemo, None
        if memo is not None:
            memo[0]()

    def _onIdle(self) -> None:
        if self._burst and self._dirty:
            self._commit(endGesture=not self._dragging)

    def _commit(self, *, endGesture: bool) -> None:
        """Exact in-place update, optional rescale, then ONE save of what changed."""
        self._idle.stop()
        self._previewTimer.stop()      # the exact cut supersedes a pending drag preview
        if not self.isActive():
            return
        origin, normal = self._plane.origin(), self._plane.normal
        if self._dirty:
            self._rangeNotes = []
            results = self._display(origin, normal, exact=True,
                                    rescale=self._rescale and endGesture)
            if self._rescale and endGesture:
                for control, pd, _ in results:
                    rescaleToData(control, pd, self._rangeNotes)
                rendering = self._rendering()
                if rendering is not None:
                    rendering.refresh()
            self._dirty = False
        if endGesture:
            for _mesh, cut in self._cuts.values():
                cut.end_drag()
            self._burst = False
            self._suppression.end()
            self._dropNameMemo()
        self._save(origin, normal)

    def isOutside(self) -> bool:
        """True when the plane no longer cuts the model (empty contour)."""
        if self._plane is None:
            return False
        lo, hi = offset_range(self._plane, self._bounds)
        tol = 1e-9 * max(1.0, abs(lo), abs(hi))
        return not (lo - tol <= self._plane.d <= hi + tol)

    def _savedText(self) -> str:
        if self.isOutside():
            return self.tr('Plane is outside the model: nothing to show (position saved).')
        notes = getattr(self, '_rangeNotes', None)
        if self._rescale and notes:
            return self.tr('Saved') + '. ' + notes[0]
        return self.tr('Saved')

    def _save(self, origin, normal) -> None:
        key = _saveKey(origin, normal)
        if key == self._lastSaved:
            if self._panel is not None:
                self._panel.setStatus(self._savedText())
            return
        previous, self._lastSaved = self._lastSaved, key
        uuid = self._uuid
        prior = self._saveTask
        task = self.scheduler(self._saveCoro(uuid, origin, normal, previous, prior))
        if task is not None:
            self._saveTask = task

    async def _saveCoro(self, uuid, origin, normal, previous, prior) -> None:
        from foamflow.view.results.workspace.section_save import save_plane
        if prior is not None and not prior.done():
            try:
                await prior
            except Exception as exc:                               # noqa: BLE001
                logger.debug('prior save failed: %s', exc)
        try:
            await save_plane(uuid, origin, normal)
        except Exception as exc:                            # noqa: BLE001
            logger.exception('section tool: saving the plane failed')
            if self._lastSaved == _saveKey(origin, normal):
                self._lastSaved = previous
            if self._panel is not None:
                self._panel.setStatus(self.tr('Not saved: %s') % exc)
            self.saveFailed.emit(str(exc))
            return
        self.saveCount += 1
        if self._panel is not None:
            self._panel.setStatus(self._savedText())
        self.saved.emit(uuid)

    async def flushed(self) -> None:
        """Wait for the save in flight (tests, copy, teardown helpers)."""
        task = self._saveTask
        if task is not None and not task.done():
            await task

    # -- external changes -------------------------------------------------- #
    async def _onScaffoldUpdated(self, uuid) -> None:
        """The plane was edited elsewhere (surface editor): follow it."""
        if uuid != self._uuid or not self.isActive() or self._burst or self._dragging:
            return
        from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
        scaffold = ScaffoldsDB().findScaffold(uuid)
        if scaffold is None:
            return
        try:
            origin = tuple(float(getattr(scaffold, f'origin{a}')) for a in 'XYZ')
            normal = tuple(float(getattr(scaffold, f'normal{a}')) for a in 'XYZ')
            plane = planeFrom(origin, normal)
        except (TypeError, ValueError):
            return
        if (tuple(plane.origin()), tuple(plane.normal)) == (
                tuple(self._plane.origin()), tuple(self._plane.normal)):
            return
        self._plane = plane
        self._lastSaved = _saveKey(origin, plane.normal)
        if self._gizmo is not None:
            self._gizmo.setPlane(origin, plane.normal)
        self._syncPanel()

    async def _onScaffoldRemoving(self, uuid) -> None:
        if uuid == self._uuid:
            # the signal is iterating its callbacks: leave after it returns
            QTimer.singleShot(0, self, lambda: self._page.sectionAction().setChecked(False))

    # -- copy plane here --------------------------------------------------- #
    def _onCopyPlane(self) -> None:
        if not self.isActive():
            return
        if self._dirty or self._burst:
            self._commit(endGesture=not self._dragging)
        origin, normal = self._plane.origin(), self._plane.normal
        uuid = self._uuid
        task = self.scheduler(self._copyCoro(uuid, origin, normal, self._saveTask))
        if task is not None and self._panel is not None:
            self._panel.setStatus(self.tr('Copying the plane...'))

    async def _copyCoro(self, uuid, origin, normal, prior) -> None:
        from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
        from foamflow.view.results.workspace.section_save import copy_plane_here_async
        if prior is not None and not prior.done():
            try:
                await prior
            except Exception as exc:                               # noqa: BLE001
                logger.debug('prior copy failed: %s', exc)
        try:
            newUuid = await copy_plane_here_async(uuid, origin, normal)
        except Exception as exc:                            # noqa: BLE001
            logger.exception('section tool: copying the plane failed')
            if self._panel is not None:
                self._panel.setStatus(self.tr('Not copied: %s') % exc)
            return
        self.copied = newUuid
        from foamflow.view.results.workspace import section_multi
        await section_multi.afterCopy(self, newUuid)   # P4 VIEW-17: a second section
        scaffold = ScaffoldsDB().findScaffold(newUuid)
        if self._panel is not None:
            self._panel.setStatus(self.tr('Copied as %s') % getattr(scaffold, 'name', newUuid))

    # -- GH R4A T8: a graphic on this plane in one action ------------------ #
    def _onQuickGraphic(self, preset: str) -> None:
        """Save the plane where it is, then create and show a ``preset``
        graphic on it (quick_graphic; cancellable through graphic_build)."""
        if not self.isActive():
            return
        if self._dirty or self._burst:
            self._commit(endGesture=not self._dragging)
        task = self.scheduler(self._quickCoro(preset, self._uuid, self._saveTask))
        if task is not None and self._panel is not None:
            self._panel.setStatus(self.tr('Creating the graphic...'))

    async def _quickCoro(self, preset, uuid, prior):
        from foamflow.view.results.workspace.quick_graphic import createOnSurfaces
        if prior is not None and not prior.done():
            try:
                await prior
            except Exception as exc:                               # noqa: BLE001
                logger.debug('prior plane save failed: %s', exc, exc_info=True)
        return await createOnSurfaces(self._page, preset, [uuid])

    # -- sweep ------------------------------------------------------------- #
    def startSweep(self, steps: int, export: bool = False) -> bool:
        """Play ``steps`` planes across the model in the viewport.

        Nothing is saved: the plane is put back where it was when the sweep
        ends or is interrupted.  ``export`` also records the frames through the
        Animations recorder (``RecipeRecorder``) into the case's media folder.
        """
        if not self.isActive():
            return False
        self.stopSweep(restore=True)
        if self._dirty or self._burst:
            self._commit(endGesture=not self._dragging)
        offsets = sweep_offsets(self._plane, self._bounds, int(steps))
        if not offsets:
            return False
        recorder, path = None, None
        self._exportNote = ''
        if export:
            recorder, path = self._openRecorder()
            if recorder is None:
                export = False
        for _mesh, cut in self._cuts.values():
            cut.begin_drag()
        self._sweep = {'offsets': offsets, 'i': 0, 'start': self._plane,
                       'recorder': recorder, 'path': path, 'note': self._exportNote}
        self._panel.setStatus(self.tr('Sweep: 1 / %d') % len(offsets))
        self._sweepTimer.start(int(self.sweepIntervalMs))
        self._sweepTick()
        return True

    def _openRecorder(self):
        from pathlib import Path
        try:
            from foamflow.view.results.workspace.animations_page import (
                AnimationRecipe, _defaultMediaDir, _defaultRecorderFactory)
            from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
            recipe = AnimationRecipe(id='section-sweep', fps=6.0, fmt='mp4')
            folder = _defaultMediaDir()
            if not folder:
                raise ValueError('The case has no media folder yet.')
            Path(folder).mkdir(parents=True, exist_ok=True)     # the Animations page's folder
            name = getattr(ScaffoldsDB().findScaffold(self._uuid), 'name', 'plane')
            from foamflow.base.render.animations_render import suffixFor
            path = Path(folder) / f'section-sweep-{name}{suffixFor(recipe.fmt)}'
            factory = self.recorderFactory or _defaultRecorderFactory
            return factory(path, **recipe.recorderSettings(), **recipe.frameSettings()), path
        except Exception as exc:                            # noqa: BLE001
            logger.warning('section sweep export unavailable: %s', exc)
            self._exportNote = self.tr('Export unavailable (%s); playing only.') % exc
            if self._panel is not None:
                self._panel.setStatus(self._exportNote)
            return None, None

    def _sweepTick(self) -> None:
        sweep = self._sweep
        if sweep is None or not self.isActive():
            self._sweepTimer.stop()
            return
        i = sweep['i']
        if i >= len(sweep['offsets']):
            self._finishSweep()
            return
        start = sweep['start']
        plane = SectionPlane(start.normal, start.ref, sweep['offsets'][i])
        self._plane = plane
        origin, normal = plane.origin(), plane.normal
        if self._gizmo is not None:
            self._gizmo.setPlane(origin, normal)
        self._syncPanel()
        self._display(origin, normal, exact=False)
        recorder = sweep['recorder']
        rendering = self._rendering()
        if recorder is not None and rendering is not None:
            try:
                recorder.addFrame(rendering._widget.GetRenderWindow())
            except Exception as exc:                        # noqa: BLE001
                logger.warning('section sweep export failed: %s', exc)
                sweep['note'] = self.tr('Export failed: %s') % exc
                self._closeRecorder(abort=True)
        sweep['i'] = i + 1
        if self._panel is not None and not sweep.get('done'):
            text = self.tr('Sweep: %d / %d') % (i + 1, len(sweep['offsets']))
            if sweep.get('note'):
                text += '; ' + sweep['note']
            self._panel.setStatus(text)

    def _closeRecorder(self, abort: bool = False):
        sweep = self._sweep
        recorder = sweep['recorder'] if sweep else None
        if recorder is None:
            return None
        sweep['recorder'] = None
        try:
            if abort:
                recorder.abort()
                return None
            return recorder.finish()
        except Exception as exc:                            # noqa: BLE001
            logger.warning('section sweep export could not finish: %s', exc)
            sweep['note'] = self.tr('Export failed: %s') % exc
            return None

    def _finishSweep(self) -> None:
        sweep = self._sweep
        total = len(sweep['offsets'])
        hadRecorder = sweep['recorder'] is not None
        path = self._closeRecorder()
        exported = sweep['path'] if path is not None else None
        if hadRecorder and path is None and not sweep.get('note'):
            sweep['note'] = self.tr('Export failed: no file was written.')
        if exported is not None:
            try:
                from foamflow.services.results.media_service import MediaService
                MediaService().announce(exported)
            except Exception:                               # noqa: BLE001
                logger.debug('section sweep: announce failed', exc_info=True)
        self.stopSweep(restore=True)
        if self._panel is not None:
            text = self.tr('Sweep done (%d planes)') % total
            if exported is not None:
                text += self.tr('; saved %s') % exported.name
            elif sweep.get('note'):
                text += '; ' + sweep['note']
            self._panel.setStatus(text)

    def stopSweep(self, restore: bool = True) -> None:
        sweep, self._sweep = self._sweep, None
        self._sweepTimer.stop()
        if sweep is None:
            return
        if sweep['recorder'] is not None:
            self._sweep = sweep
            self._closeRecorder(abort=True)
            self._sweep = None
        if restore and self.isActive():
            self._plane = sweep['start']
            origin, normal = self._plane.origin(), self._plane.normal
            if self._gizmo is not None:
                self._gizmo.setPlane(origin, normal)
            self._syncPanel()
            self._display(origin, normal, exact=True)


# --------------------------------------------------------------------------- #
# S6-4 part 4c: the open section tool as the window part ``results_section``
# (operations results.sections.*). Methods take and return plain values.
# --------------------------------------------------------------------------- #
class SectionToolProvider:
    """The live ``SectionToolController`` objects, by plain values."""

    @staticmethod
    def controllers() -> list:
        from PySide6.QtWidgets import QApplication
        qapp = QApplication.instance()
        if qapp is None:
            return []
        out = []
        for widget in qapp.topLevelWidgets():
            try:
                out.extend(c for c in widget.findChildren(SectionToolController) if not c._disposed)
            except RuntimeError:        # a widget being deleted
                continue
        return out

    def controller(self, active: bool = True):
        from foamflow.commands.errors import PreconditionFailed
        found = self.controllers()
        if not found:
            raise PreconditionFailed('no section tool is open', reason='no_section_tool')
        live = [c for c in found if c.isActive()]
        if active and not live:
            raise PreconditionFailed('the section tool is not on a plane (workspace.section.set opens it)',
                                     reason='not_active')
        return (live or found)[0]

    # -- results.sections.state
    def state(self) -> dict:
        ctl = self.controller(active=False)
        out = {'active': ctl.isActive(), 'plane': None if ctl.planeUuid() is None else str(ctl.planeUuid()),
               'sweeping': ctl.isSweeping()}
        plane, panel = ctl.plane(), ctl.panel()
        if ctl.isActive() and plane is not None:
            low, high = offset_range(plane, ctl.bounds())
            out.update({'origin': [float(v) for v in plane.origin()], 'normal': [float(v) for v in plane.normal],
                        'offset': float(plane.d), 'offset_range': [low, high], 'step': float(ctl.step()),
                        'rescale': bool(ctl._rescale)})
        if panel is not None:
            group = getattr(panel, '_sectionsGroup', None)
            rows = group.rows() if group is not None else {}
            out.update({'unit': panel.lengthUnit(), 'locked': panel.isLocked(),
                        'drag_axis': panel._axis.currentData(), 'more': panel._more.isChecked(),
                        'sweep_steps': panel._sweepSteps.value(), 'sweep_export': panel._sweepExport.isChecked(),
                        'status': panel.status(),
                        'sections': [{'scaffold': str(u), 'shown': bool(r[0].isChecked()) if isinstance(r, tuple)
                                      else None} for u, r in rows.items()]})
        return out

    @staticmethod
    async def _settled(ctl) -> None:
        """The panel's idle save done now: the plane saved where it is (the
        save runs in this call, not on the tool's scheduler)."""
        started = []
        scheduler = ctl.scheduler
        ctl.scheduler = lambda coro: started.append(
            tasks.spawn(coro, owner=tasks.PROJECT, report=False, name='section tool save')) or started[-1]
        try:
            if ctl._dirty or ctl._burst:
                ctl._commit(endGesture=not ctl._dragging)
        finally:
            ctl.scheduler = scheduler
        for task in started:
            await task
        await ctl.flushed()

    # -- results.sections.place
    async def place(self, preset=None, flip=None, offset=None, step=None, steps=None, origin=None,
                    normal=None) -> dict:
        from foamflow.commands.errors import ExecutionFailed, PreconditionFailed
        ctl = self.controller()
        if step is not None:
            ctl._onStepSize(float(step))
        if preset is not None:
            if preset == 'view' and ctl._rendering() is None:
                raise PreconditionFailed('no view to face', reason='no_view')
            ctl._onPreset(preset)
        if flip:
            ctl._onFlip()
        if origin is not None:
            ctl._onOriginNormal(tuple(origin), tuple(normal))
        if offset is not None:
            low, high = offset_range(ctl.plane(), ctl.bounds())
            ctl._onOffset(min(max(float(offset), low), high))
        for _ in range(abs(int(steps or 0))):
            ctl._onStep(1 if steps > 0 else -1, False)
        failed = []
        ctl.saveFailed.connect(failed.append)
        try:
            await self._settled(ctl)
        finally:
            ctl.saveFailed.disconnect(failed.append)
        if failed:
            raise ExecutionFailed(failed[0], reason='not_saved')
        return self.state()

    # -- results.sections.options_set
    def setOptions(self, unit=None, drag_axis=None, locked=None, rescale=None, more=None) -> dict:
        ctl = self.controller()
        panel = ctl.panel()
        if unit is not None:
            panel._unitBox.setCurrentIndex(panel._unitBox.findData(unit))
        if drag_axis is not None:
            panel._axis.setCurrentIndex(panel._axis.findData(drag_axis))
        if locked is not None:
            panel._lock.setChecked(bool(locked))
        if rescale is not None:
            panel._rescale.setChecked(bool(rescale))
        if more is not None:
            panel._more.setChecked(bool(more))
        return self.state()

    # -- results.sections.copy
    async def copy(self) -> dict:
        from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
        from foamflow.commands.errors import ExecutionFailed
        ctl = self.controller()
        await self._settled(ctl)
        before = ctl.copied
        plane = ctl.plane()
        await ctl._copyCoro(ctl.planeUuid(), plane.origin(), plane.normal, ctl._saveTask)
        if ctl.copied is None or ctl.copied == before:
            panel = ctl.panel()
            raise ExecutionFailed(panel.status() if panel is not None else 'not copied', reason='not_copied')
        scaffold = ScaffoldsDB().findScaffold(ctl.copied)
        return {'scaffold': str(ctl.copied), 'name': getattr(scaffold, 'name', None)}

    # -- results.sections.sweep
    def sweep(self, steps=20, export=False) -> dict:
        from foamflow.commands.errors import PreconditionFailed
        ctl = self.controller()
        panel = ctl.panel()
        panel._sweepSteps.setValue(int(steps))
        panel._sweepExport.setChecked(bool(export))
        if not ctl.startSweep(int(steps), bool(export)):
            raise PreconditionFailed('nothing to sweep: the plane does not cross the model', reason='no_sweep')
        return {'started': True, 'steps': int(steps), 'export': bool(export)}

    # -- results.sections.quick_graphic
    def quickGraphic(self, preset) -> dict:
        ctl = self.controller()
        ctl._onQuickGraphic(preset)
        return {'preset': preset, 'started': True}

    # -- results.sections.section_set
    def setSection(self, scaffold, shown=None, edit=None) -> dict:
        from foamflow.commands.errors import ExecutionFailed, NotFound
        from foamflow.view.results.workspace import section_multi
        ctl = self.controller()
        view = ctl._view()
        items = section_multi.sectionItems(view) if view is not None else {}
        uid = next((u for u in items if str(u) == str(scaffold)), None)
        if uid is None:
            raise NotFound(f'the graphic draws no plane {scaffold}', field='scaffold', reason='unknown_section',
                           id=str(scaffold))
        if shown is not None:
            section_multi._shown(ctl, uid, bool(shown))
            section_multi.refresh(ctl)
        if edit and not section_multi.switchTo(ctl, uid):
            raise ExecutionFailed('the section tool could not move to that plane', reason='not_switched')
        return self.state()


_SECTION_TOOLS = SectionToolProvider()


def _attachSectionTools():
    from foamflow.commands.shell import host as _host
    _host.attach('results_section', _SECTION_TOOLS)


_attachSectionTools()


# ==== R11.14 win tail block: a sweep shows every frame in server mode ===============================
# Appended so no register-cited line above moves.  Local mode keeps its synchronous tick (each frame is
# cut and drawn before the next).  Server mode has no sync cut and the drag path is latest-wins, so a
# timer tick would show (and record) only the frames that happen to arrive.  Here each tick cuts its
# plane for every control, waits for the answers, draws and records that frame, then lets the next tick
# go: every plane of the sweep is shown, in order.
def _sweepMode(self, control) -> str:
    return 'reduced' if self._isLarge(control) else 'exact'


async def _readyCutAsync(self, control):
    """The prepared cut of ``control``, waiting for its prepare when it is still running."""
    for _ in range(3):
        cut = self._readyCut(control)
        if cut is not None:
            return cut
        prep = self._prep.get(control._graphic.uuid)
        if prep is None:
            return None
        try:
            await asyncio.shield(prep[1])
        except asyncio.CancelledError:
            if prep[1].cancelled():
                continue
            raise
    return self._readyCut(control)


async def _sweepFrame(self, sweep, i, origin, normal):
    try:
        for control in self._controls():
            if self._sweep is not sweep:
                return
            try:
                cut = await _readyCutAsync(self, control)
                if cut is None:
                    continue
                self._applyBoundsClip(cut, origin, normal)      # RG-149
                pd = await cut.cutAsync(origin, normal, _sweepMode(self, control))
            except LookupError:     # the volume was replaced meanwhile
                continue
            except Exception:       # noqa: BLE001 - one control's frame must not stop the sweep
                logger.exception('section sweep: frame %d failed', i + 1)
                continue
            if self._sweep is not sweep or getattr(control, '_closed', False):
                return
            updateControlInPlace(control, pd, self._nameMemo[1] if self._nameMemo else None)
        if self._sweep is not sweep:
            return
        rendering = self._rendering()
        if rendering is not None:
            rendering.refresh()
        recorder = sweep['recorder']
        if recorder is not None and rendering is not None:
            try:
                recorder.addFrame(rendering._widget.GetRenderWindow())
            except Exception as exc:                        # noqa: BLE001
                logger.warning('section sweep export failed: %s', exc)
                sweep['note'] = self.tr('Export failed: %s') % exc
                self._closeRecorder(abort=True)
        sweep['i'] = i + 1
        if self._panel is not None and not sweep.get('done'):
            text = self.tr('Sweep: %d / %d') % (i + 1, len(sweep['offsets']))
            if sweep.get('note'):
                text += '; ' + sweep['note']
            self._panel.setStatus(text)
    finally:
        sweep['busy'] = False


_sweepTickLocal = SectionToolController._sweepTick


def _sweepTickAnyMode(self) -> None:
    from foamflow.view.results.workspace.section_cut import SectionHandle
    if SectionHandle.canBlock() or not _loopRunning():
        return _sweepTickLocal(self)
    sweep = self._sweep
    if sweep is None or not self.isActive():
        self._sweepTimer.stop()
        return None
    if sweep.get('busy'):           # the last frame is still being cut: it is shown first
        return None
    i = sweep['i']
    if i >= len(sweep['offsets']):
        self._finishSweep()
        return None
    start = sweep['start']
    plane = SectionPlane(start.normal, start.ref, sweep['offsets'][i])
    self._plane = plane
    origin, normal = plane.origin(), plane.normal
    if self._gizmo is not None:
        self._gizmo.setPlane(origin, normal)
    self._syncPanel()
    sweep['busy'] = True
    tasks.spawn(_sweepFrame(self, sweep, i, tuple(origin), tuple(normal)), owner=self,
                name='section sweep frame', report=False)
    return None


_sweepTickAnyMode.__name__ = '_sweepTick'
_sweepTickAnyMode.__qualname__ = 'SectionToolController._sweepTick'
_sweepTickAnyMode.__wrapped__ = _sweepTickLocal
SectionToolController._sweepTick = _sweepTickAnyMode
# ==== end of the R11.14 win tail block ==============================================================


# RG-137: the frame of a bounded plane is as large as its box (it moves with the plane), not as the whole domain.
_syncPanelOnly = SectionToolController._syncPanel


def _syncPanelAndFrame(self, *args, **kwargs):
    if self._gizmo is not None and self._plane is not None:
        lo, hi = self._boundsClip()
        bounds = tuple(self._bounds)
        if lo is not None and hi is not None:
            from types import SimpleNamespace
            from .surface_editor_preview import boxInside
            names = {f'bounds{end}{a}': v for end, corner in (('Min', lo), ('Max', hi)) for a, v in zip('XYZ', corner)}
            bounds = boxInside(SimpleNamespace(bounded=True, **names), bounds)
        if tuple(self._gizmo.bounds()) != tuple(float(v) for v in bounds):
            self._gizmo.setBounds(bounds)
    return _syncPanelOnly(self, *args, **kwargs)


SectionToolController._syncPanel = _syncPanelAndFrame
