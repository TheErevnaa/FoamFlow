#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""A click on an object in the 3D view selects it and gives its handles (R11.26, owner 2026-12-21).

"I click a surface or a contour on the screen, then I should be able to move it, without going back to the surface."
A click (no drag) on a surface sheet, or on a graphic drawn on a surface, selects its row. For a plane the section
handles open on it; a sphere, disk, box, line or point gets its own handles (surface_handles). A click on empty space
or on the case mesh puts the handles away again when a click brought them, and marks no wall (RG-23). A right-click
opens the menu of the thing under the pointer (RG-111).
"""
from __future__ import annotations

import logging
from uuid import UUID

from PySide6.QtCore import QEvent, QObject, QTimer

from widgets.rendering import click_owner
from .results_object import ResultsCategory
from .shown_objects import surfaceOfActorName
from .surface_handles import SurfaceHandles, geometryOf

logger = logging.getLogger(__name__)


class PickToSelect(QObject):
    def __init__(self, page):
        super().__init__(page)
        from foamflow.services.results.viewport_service import ResultsViewportService
        self._page = page
        self._rendering = None
        self._opened = False               # the section handles were opened by a click
        self._handles = None               # SurfaceHandles of a surface that is no plane
        self._service = ResultsViewportService()
        self._service.canvasChanged.connect(self._bind)
        self._bind(self._service.canvas)
        from foamflow.view.results.graphics import graphic_view
        graphic_view.sheetUnder = lambda pos: self.thingAt(pos)[0] is not None
        from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
        self._db = ScaffoldsDB()
        self._db.scaffoldUpdated.asyncConnect(self._onSurfaceUpdated)
        self._db.removingScaffold.asyncConnect(self._onSurfaceRemoving)
        page._tree.objectSelected.connect(self._onRowSelected)
        page.installEventFilter(self)

    def dispose(self) -> None:
        if self.__dict__.get('_disposed'):
            return
        self._disposed = True
        self._putAwayHandles()
        for signal, slot in ((self._db.scaffoldUpdated, self._onSurfaceUpdated),
                             (self._db.removingScaffold, self._onSurfaceRemoving),
                             (self._page._tree.objectSelected, self._onRowSelected)):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError, ValueError):
                logger.debug('pick to select: already disconnected', exc_info=True)
        self._bind(None)
        try:
            self._service.canvasChanged.disconnect(self._bind)
        except (RuntimeError, TypeError):
            logger.debug('pick to select: already disconnected', exc_info=True)

    def _bind(self, canvas) -> None:
        rendering = canvas.view() if canvas is not None else None
        if rendering is self._rendering:
            return
        self._putAwayHandles()
        if self._rendering is not None:
            try:
                self._rendering.actorPicked.disconnect(self._picked)
                self._rendering.customContextMenuRequested.disconnect(self.showMenu)
            except (RuntimeError, TypeError):
                logger.debug('pick to select: the old view is gone', exc_info=True)
        self._rendering = rendering
        if rendering is not None:
            rendering.actorPicked.connect(self._picked)
            rendering.customContextMenuRequested.connect(self.showMenu)

    # ------------------------------------------------------------- resolve
    def target(self, actor):
        """(surface uid, graphic uid or None) of ``actor``; (None, None) for anything else."""
        name = actor.GetObjectName() if actor is not None else ''
        surface = surfaceOfActorName(name)
        if surface is not None:
            return surface, None
        control = None
        try:
            control = getattr(self._service.canvas, '_controls', {}).get(UUID(str(name)))
        except ValueError:
            return None, None
        if control is None:
            return None, None
        graphic = getattr(control, '_graphic', None)
        return control.displayItem.scaffoldUuid, getattr(graphic, 'uuid', None)

    def _behind(self, actor, at=None):
        """The selectable object under the pointer behind a see-through ``actor`` (the case walls), else None."""
        look = actor.GetProperty() if actor is not None else None
        if look is None or (look.GetOpacity() >= 1.0 and look.GetRepresentation() == 2):      # 2: a filled surface
            return None
        from vtkmodules.vtkRenderingCore import vtkPropCollection, vtkPropPicker
        rendering = self._rendering
        renderer = rendering.renderer()
        selectable = vtkPropCollection()      # PickProp reads the list of the call, not the picker's own pick list
        props = renderer.GetViewProps()
        for i in range(props.GetNumberOfItems()):
            prop = props.GetItemAsObject(i)
            if prop.IsA('vtkActor') and self.target(prop)[0] is not None:
                selectable.AddItem(prop)
        if not selectable.GetNumberOfItems():
            return None
        picker = vtkPropPicker()
        x, y = at or rendering.interactor().GetEventPosition()
        picker.PickProp(int(x), int(y), renderer, selectable)
        return picker.GetActor()

    def thingAt(self, pos) -> tuple:
        """(surface, graphic or None) under the widget point ``pos``; (None, None) on the case mesh and empty space."""
        from foamflow.app import app
        rendering = self._rendering
        if rendering is None or not self._page.isVisible():
            return None, None
        ratio = app.qApplication.primaryScreen().devicePixelRatio()
        x, y = pos.x() * ratio, (rendering.height() - pos.y() - 1) * ratio
        actor = rendering.pickActor(x, y)
        if actor is not None and self.target(actor)[0] is None:
            actor = self._behind(actor, (x, y))
        return self.target(actor)

    def sheetAt(self, pos):
        """The surface whose bare sheet is under the widget point ``pos``, else None."""
        surface, graphic = self.thingAt(pos)
        return surface if graphic is None else None

    def showMenu(self, pos) -> bool:
        """Right-click on a surface sheet or on a graphic: the menu its row in the list has."""
        from foamflow.view.results.graphics import legends_on_view
        canvas = self._service.canvas
        if canvas is not None and legends_on_view.hit(canvas, pos) is not None:
            return False                       # RG-136: the menu of the legend, not of what lies behind it
        surface, graphic = self.thingAt(pos)
        if surface is None:
            return False
        tree = self._page._tree
        if graphic is not None:
            ref = next((r for r in tree.refs(ResultsCategory.GRAPHICS) if graphic in (r.uid, r.owner_uid)), None)
        else:
            ref = next((r for r in tree.refs(ResultsCategory.SURFACES) if r.uid == surface), None)
        if ref is None:
            return False
        tree.selectObject(ref.uid)
        self._page._onContext(ref, self._rendering.mapToGlobal(pos))
        return True

    # -------------------------------------------------------------- select
    def _picked(self, actor, ctrl=False) -> None:
        page = self._page
        if ctrl or click_owner.taken() or not page.isVisible() or not page.window().isVisible():
            return
        hit = actor is not None
        if hit and self.target(actor)[0] is None:
            actor = self._behind(actor)
        surface, graphic = self.target(actor)
        if surface is None:
            if hit:
                # the setup view marked the wall under the click, before or after this slot
                self._clearWallHighlight()
                QTimer.singleShot(0, self, self._clearWallHighlight)
            self._putAwayHandles()
            if self._opened:
                self._opened = False
                page.sectionAction().setChecked(False)
            return
        self._clearWallHighlight()
        # after the mouse event: the handles must not take the release of the click that brought them
        QTimer.singleShot(0, lambda: self.select(surface, graphic))

    def _clearWallHighlight(self) -> None:
        """The same click marked the case wall in front (MeshModel); the surface was meant. Taking the mark off draws
        the wall as on a Setup page, with mesh lines, so the domain's own look is put back after it."""
        from foamflow.app import app
        if app.meshModelLoaded():
            app.meshModel().setCurrentId(None)
            self._service.refreshDomainContext(again=True)

    def select(self, surface, graphic=None) -> bool:
        """Select ``surface`` (through ``graphic`` when it was drawn by one) and give its handles."""
        from foamflow.base.scaffold.boundary_scaffold import BoundaryScaffold
        from foamflow.base.scaffold.plane_scaffold import PlaneScaffold
        from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
        page = self._page
        scaffold = ScaffoldsDB().findScaffold(surface)
        if scaffold is None:
            return False
        fixed = isinstance(scaffold, BoundaryScaffold)
        plane = isinstance(scaffold, PlaneScaffold)
        onGraphics = page.activeCategory() is ResultsCategory.GRAPHICS and graphic is not None
        if onGraphics and (fixed or plane or geometryOf(scaffold) is not None):
            page._tree.selectObject(graphic)
            if plane:
                self._openHandles(surface)
            elif not fixed:
                self._openSurfaceHandles(scaffold)
            return True
        if page.activeCategory() is not ResultsCategory.SURFACES:
            self._openSurfaces()
        page._tree.selectObject(surface)
        if plane:
            self._openHandles(surface)
        else:
            self._openSurfaceHandles(scaffold)
        return True

    # ------------------------------------------- handles of the other surfaces
    def _openSurfaceHandles(self, scaffold) -> None:
        """The handles of a sphere, disk, box, line or point (a surface with no place of its own has none)."""
        if self._handles is not None and self._handles.uid == scaffold.uuid:
            return
        self._putAwayHandles()
        if geometryOf(scaffold) is None or self._rendering is None:
            return
        if self._opened:
            self._opened = False
            self._page.sectionAction().setChecked(False)
        self._handles = SurfaceHandles(self._page, scaffold)
        self._handles.syncWidget()

    def _putAwayHandles(self) -> None:
        handles, self._handles = self._handles, None
        if handles is not None:
            handles.close()
            render = getattr(self._rendering, 'refresh', None)
            if callable(render):
                render()

    def _onRowSelected(self, ref) -> None:
        """Another row was chosen in the list: the handles go, and so does the frame of the old choice (RG-59)."""
        uid = getattr(ref, 'uid', None)
        owner = getattr(ref, 'owner_uid', None)
        if self._handles is not None and uid != self._handles.uid and not self._drawnBy(owner or uid):
            self._putAwayHandles()
        canvas = self._service.canvas
        controls = list(getattr(canvas, '_controls', {}).values())
        framed = [c for c in controls if getattr(c, '_highlighted', False)]
        if ref is None or not framed:
            return
        chosen = {str(uid), str(owner)}
        for control in framed:
            graphic = getattr(getattr(control, '_graphic', None), 'uuid', None)
            if not chosen & {str(control.displayItem.scaffoldUuid), str(graphic)}:
                try:
                    control.setSelected(False)
                except (AttributeError, RuntimeError):
                    logger.debug('pick to select: no row to clear', exc_info=True)
                control.setHighlighted(False)

    def _drawnBy(self, graphic) -> bool:
        """The surface with the handles is drawn on by ``graphic`` (a click on it selected that graphic)."""
        drawn = self._page._resolveGraphic(graphic) if graphic is not None else None
        return self._handles.uid in (getattr(drawn, 'displayItems', None) or {})

    async def _onSurfaceUpdated(self, uid) -> None:
        if self._handles is not None and str(uid) == str(self._handles.uid):
            self._handles.follow()
        refreshDetails(self._page, uid)

    async def _onSurfaceRemoving(self, uid) -> None:
        if self._handles is not None and str(uid) == str(self._handles.uid):
            self._putAwayHandles()

    def eventFilter(self, watched, event) -> bool:
        if watched is self._page and event.type() == QEvent.Type.Hide:
            self._putAwayHandles()
        return False

    def _openHandles(self, plane) -> None:
        self._putAwayHandles()
        action = self._page.sectionAction()
        tool = self._page.sectionTool()
        if tool is None or not action.isEnabled():
            return
        if tool.isActive():
            if tool.planeUuid() == plane:
                return
            action.setChecked(False)
        tool._pendingUuid = plane
        try:
            action.setChecked(True)
        finally:
            tool._pendingUuid = None
        self._opened = tool.isActive()

    def _openSurfaces(self) -> None:
        from foamflow.app import app
        window = getattr(app, 'window', None)
        from foamflow.view.main_window.show_steps.actions import _open_results_category
        if not _open_results_category(window, ResultsCategory.SURFACES):
            self._page.setActiveCategory(ResultsCategory.SURFACES)


def refreshDetails(page, uid) -> None:
    """The details of the surface ``uid`` follow a save (RG-134: they were one step behind)."""
    ref = page._tree.selectedRef()
    if ref is not None and str(ref.uid) == str(uid) and getattr(page, '_propertyHost', None) is not None:
        page._propertyHost.showRef(ref)
