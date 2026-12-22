#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""What the Results canvas really draws, for the eyes of the Results lists (R11.26).

Owner 2026-12-21: "if it's visible, it should be visible; if not visible, it should not be visible". The eyes read
flags stored with the graphics, so every surface and contour of a freshly opened case read "visible" over an empty
view. ``ShownObjects`` answers for one Results page:

* a graphic is shown when it is on the canvas (bound, or laid over the bound one); ``showGraphic`` puts it there;
* a surface is shown when its own sheet is drawn; ``drawSurface`` cuts it from the results mesh and draws it as the
  render layer ``surface:<uid>``. The graphics drawn on the surface are never touched (rule D-10).
"""
from __future__ import annotations

import asyncio
import logging
import re
from types import SimpleNamespace
from uuid import UUID, uuid4

from PySide6.QtCore import QCoreApplication, QObject, QTimer
from PySide6.QtWidgets import QLabel

logger = logging.getLogger(__name__)

LAYER = 'surface:'
SHEET_OPACITY = 0.65                       # a tint: what lies behind stays readable
_COLOR = (0.20, 0.55, 0.85)               # stands out from the white case mesh and the dark backdrop
_REDRAW_MS = 200
THUMB_DELAY_MS = 1500                      # the drawing has settled


def surfaceOfActorName(name) -> UUID | None:
    """The surface whose sheet carries ``name``, else None."""
    text = str(name or '')
    if not text.startswith(LAYER):
        return None
    try:
        return UUID(text[len(LAYER):])
    except ValueError:
        return None


def sheetActor(uid, data):
    """The actor of a surface's own sheet; a graphic drawn on the same surface stays in front of it."""
    from vtkmodules.vtkFiltersGeometry import vtkDataSetSurfaceFilter
    from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper
    poly = data
    if not data.IsA('vtkPolyData'):
        surface = vtkDataSetSurfaceFilter()
        surface.SetInputData(data)
        surface.Update()
        poly = surface.GetOutput()
    mapper = vtkPolyDataMapper()
    mapper.SetInputData(poly)
    mapper.ScalarVisibilityOff()
    mapper.SetResolveCoincidentTopologyToPolygonOffset()
    mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(4.0, 4.0)
    actor = vtkActor()
    actor.SetMapper(mapper)
    actor.SetObjectName(f'{LAYER}{uid}')
    prop = actor.GetProperty()
    prop.SetColor(*_COLOR)
    prop.SetLineWidth(3)
    prop.SetPointSize(8)
    prop.SetOpacity(SHEET_OPACITY)
    return actor


def borderActor(uid, sheet):
    """The edge of a sheet (RG-25): on a 2D case the sheet lies on the mesh and only its rim told them apart."""
    from vtkmodules.vtkFiltersCore import vtkFeatureEdges
    from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper
    edges = vtkFeatureEdges()
    edges.SetInputData(sheet.GetMapper().GetInput())
    edges.BoundaryEdgesOn()
    edges.FeatureEdgesOff()
    edges.NonManifoldEdgesOff()
    edges.ManifoldEdgesOff()
    edges.ColoringOff()
    mapper = vtkPolyDataMapper()
    mapper.SetInputConnection(edges.GetOutputPort())
    mapper.ScalarVisibilityOff()
    actor = vtkActor()
    actor.SetMapper(mapper)
    actor.SetObjectName(f'{LAYER}{uid}')
    prop = actor.GetProperty()
    prop.LightingOff()
    prop.SetColor(*_COLOR)
    prop.SetLineWidth(3)
    return actor


class ShownObjects(QObject):
    """One per Results page. ``page`` gives ``_viewport`` (GraphicsViewportHost), ``_startTask`` and
    ``visibilityModel()``."""

    def __init__(self, page):
        super().__init__(page)
        self._page = page
        self._wanted: set[str] = set()          # surfaces whose eye is on (drawn, or being drawn)
        self._generation: dict[str, int] = {}
        self._caseMesh = None                    # GraphicMesh read when no graphic is on the canvas
        self._caseMeshTask = None
        self._controller = None
        self._disposed = False
        self._redraw = QTimer(self)
        self._redraw.setSingleShot(True)
        self._redraw.setInterval(_REDRAW_MS)
        self._redraw.timeout.connect(self.redrawAll)
        self._strip = QTimer(self)
        self._strip.setSingleShot(True)
        self._strip.setInterval(_REDRAW_MS)
        self._strip.timeout.connect(self._writeStatus)
        from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
        from foamflow.services.results.viewport_service import ResultsViewportService
        self._service = ResultsViewportService()
        self._service.canvasChanged.connect(self._onCanvasChanged)
        page._viewport.shownListeners.append(self._onShownChanged)
        self._db = ScaffoldsDB()
        self._db.scaffoldUpdated.asyncConnect(self._onSurfaceUpdated)
        self._db.removingScaffold.asyncConnect(self._onSurfaceRemoving)

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        self._redraw.stop()
        self._strip.stop()
        for uid in tuple(self._wanted):
            self.dropSurface(uid)
        listeners = self._page._viewport.shownListeners
        if self._onShownChanged in listeners:
            listeners.remove(self._onShownChanged)
        for signal, slot in ((self._service.canvasChanged, self._onCanvasChanged),
                             (self._db.scaffoldUpdated, self._onSurfaceUpdated),
                             (self._db.removingScaffold, self._onSurfaceRemoving)):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError, ValueError):
                logger.debug('shown objects: already disconnected', exc_info=True)
        self._watchTime(None)
        self._releaseCaseMesh()

    # ------------------------------------------------------------ graphics
    def graphicShown(self, uid) -> bool:
        return uid in self._page._viewport.activeGraphicUids()

    def showGraphic(self, graphic) -> bool:
        return bool(self._page._viewport.addGraphic(graphic))

    # ------------------------------------------------------------ surfaces
    def surfaceShown(self, uid) -> bool:
        return str(uid) in self._wanted

    def drawSurface(self, uid) -> None:
        key = str(uid)
        self._wanted.add(key)
        generation = self._generation[key] = self._generation.get(key, 0) + 1
        self._page._startTask(self._draw(key, generation))

    def dropSurface(self, uid) -> None:
        key = str(uid)
        self._wanted.discard(key)
        self._generation[key] = self._generation.get(key, 0) + 1     # a draw under way is dropped
        self._service.layers.remove(LAYER + key)

    def redrawAll(self) -> None:
        for key in tuple(self._wanted):
            self.drawSurface(key)

    async def _draw(self, key: str, generation: int) -> None:
        reason = ''
        data = None
        name = key
        try:
            scaffold = self._db.findScaffold(UUID(key))
            if scaffold is not None:
                name = scaffold.name
                mesh = await self.mesh()
                if mesh is not None:
                    data = await scaffold.getDataSet(mesh)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - told below, and the eye goes off
            logger.exception('surface %s could not be drawn', key)
            reason = str(error)
        if self._disposed or self._generation.get(key) != generation or key not in self._wanted:
            return
        if data is None or data.GetNumberOfPoints() == 0:
            self.dropSurface(key)
            self._refresh()
            from foamflow.view.results.graphics import results_notice
            text = QCoreApplication.translate('ShownObjects', '"{0}" cannot be shown: {1}').format(
                name, reason or QCoreApplication.translate(
                    'ShownObjects', 'it does not cut the mesh, or there are no results yet.'))
            results_notice.tell(text)
            return
        sheet = sheetActor(key, data)
        self._service.layers.replace(LAYER + key, [sheet, borderActor(key, sheet)])

    # ---------------------------------------------------------------- mesh
    async def mesh(self):
        """The mesh of the graphic on the canvas, else the case mesh at the latest time (None without results)."""
        graphic = getattr(self._service.canvas, '_graphic', None)
        mesh = getattr(graphic, 'polyMesh', None)
        if mesh is not None:
            return mesh
        if self._caseMesh is not None:
            return self._caseMesh.polyMesh
        if self._caseMeshTask is None or self._caseMeshTask.done():
            from foamflow.core_utils.tasks import spawn
            self._caseMeshTask = spawn(self._readCaseMesh(), owner=self, name='case mesh', report=False)
        return await asyncio.shield(self._caseMeshTask)

    async def _readCaseMesh(self):
        from foamflow.base.graphic.graphic import readGraphicMesh
        from foamflow.services.results.results_service import ResultsService
        times = ResultsService.instance().times()
        if not times:
            return None
        stand_in = SimpleNamespace(uuid=uuid4(), region='', displayItems={}, time=str(times[-1]))
        read = await readGraphicMesh(stand_in, scaffolds=[])
        if self._disposed:
            self._release(read)
            return None
        self._caseMesh = read
        return read.polyMesh

    def forgetCaseMesh(self) -> None:
        """The case, or its results, changed: the next draw reads the mesh again."""
        self._releaseCaseMesh()

    def _releaseCaseMesh(self) -> None:
        read, self._caseMesh = self._caseMesh, None
        self._release(read)

    @staticmethod
    def _release(read) -> None:
        ref = getattr(read, 'volumeRef', None)
        if ref is not None:
            from foamflow import volume_ops
            volume_ops.client.release(ref)

    # ------------------------------------------------------------- signals
    def _refresh(self) -> None:
        if not self._disposed:
            self._page.visibilityModel().refresh()

    def _onShownChanged(self) -> None:
        view = getattr(self._page._viewport, '_view', None)
        self._watchTime(getattr(view, '_timeController', None))
        QTimer.singleShot(THUMB_DELAY_MS, self, self._storeThumb)
        self._refresh()

    def _watchTime(self, controller) -> None:
        if controller is self._controller:
            return
        if self._controller is not None:
            try:
                self._controller.timeChanged.disconnect(self._onTimeChanged)
                self._controller.timeApplied.disconnect(self._onTimeApplied)
            except (RuntimeError, TypeError):
                logger.debug('shown objects: the old clock is gone', exc_info=True)
        self._controller = controller
        if controller is not None and hasattr(controller, 'timeChanged'):
            controller.timeChanged.connect(self._onTimeChanged)
        if controller is not None and hasattr(controller, 'timeApplied'):
            controller.timeApplied.connect(self._onTimeApplied)

    def _onTimeChanged(self, _time) -> None:
        if self._wanted:
            self._redraw.start()

    def _onTimeApplied(self, _time) -> None:
        """The open card names the time on screen; the fields a user may be typing in are left alone."""
        if not self._strip.isActive():
            self._strip.start()                  # RG-89: the line below the list names it too
        for label in self._page.findChildren(QLabel):
            graphic = getattr(getattr(label.parent(), '_ref', None), 'payload', None)
            if getattr(graphic, 'time', None) and '<b>Time:</b>' in label.text():
                label.setText(re.sub(r'(<b>Time:</b> )[^<]*', lambda m: m.group(1) + str(graphic.time), label.text()))

    def _storeThumb(self) -> None:
        """A picture of every graphic on screen, for the Images page.  One alone gives
        its own picture; several together give the picture of them all to each that has
        none yet (RG-105: they said "Not displayed yet" while they were on screen)."""
        view = getattr(self._page._viewport, '_view', None)
        graphic = getattr(view, '_graphic', None)
        if self._disposed or graphic is None or not view.isVisible():
            return
        from foamflow.view.results.workspace import images_page, saved_thumbs
        others = getattr(view, '_overlayGraphics', None) or {}
        keys = ['gfx:' + str(uid) for uid in dict.fromkeys([graphic.uuid, *others])]
        if others:
            keys = [key for key in keys if saved_thumbs.loadThumb(key) is None]
        image = saved_thumbs.grabRenderWindow(view._view.renderer().GetRenderWindow()) if keys else None
        for key in keys if image is not None else ():
            if saved_thumbs.storeThumb(key, image):
                images_page.dropThumbnails(key)

    def _writeStatus(self) -> None:
        if not self._disposed:
            self._page._updateStatusStrip()

    def _onCanvasChanged(self, _canvas) -> None:
        self._wanted.clear()                     # the layers went with the old canvas
        self._refresh()

    async def _onSurfaceUpdated(self, uid) -> None:
        if str(uid) in self._wanted:
            self._redraw.start()

    async def _onSurfaceRemoving(self, uid) -> None:
        if str(uid) in self._wanted:
            self.dropSurface(uid)
