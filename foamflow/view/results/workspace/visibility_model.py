#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The one Results visibility model (WP-21).

Implements ``foamflow.view.shell.interfaces.VisibilityModel`` over the existing
``ResultsWorkspacePage._onVisibility`` path. It is the single source of truth
for the Results tree eyes, the display list (WP-22) and the viewport actors.

Where the truth lives
---------------------
* A graphic's eye reads the facets of its ``DisplayItem`` s (``visibility``,
  ``vectorsOn``, ``streamlinesOn``), exactly the predicate ``_addGraphicItems``
  uses. The live VTK actors follow those fields through
  ``DisplayItem.instanceUpdated``, so tree -> actor needs nothing more than the
  existing ``_onVisibility`` write, and actor -> tree is a ``refresh`` that the
  model runs from the same ``instanceUpdated`` signal.
* D-10: a surface eye controls only the surface's own actor, that is the
  ``DisplayItem`` s of ``itemType == 'scaffold'`` drawn for that scaffold. The
  contour / vectors / pathlines graphics drawn on the surface are never touched
  by hiding it.

Applying a change
-----------------
``setVisible`` does not re-implement ``_onVisibility``. It emits
``applyRequested(ref, on)``; ``ResultsTree`` forwards that to its existing
``visibilityToggled`` signal, which the workspace page already wires to
``_onVisibility``. ``setApplier`` replaces that route with a direct callable.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable, Iterable, Optional
from uuid import UUID

from PySide6.QtCore import QObject, Signal

from .results_object import ResultsCategory, ResultsObjectRef
from foamflow.core_utils import tasks

logger = logging.getLogger(__name__)

_OWN_ITEM_TYPE = 'scaffold'


def _persist(item) -> None:
    """Mirror of the page's ``_persist``: tolerate a missing event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    tasks.spawn(_gfx.item_apply(item), owner=tasks.PROJECT, name='visibility display item update')   # S6A S6-3


def _itemShown(item) -> bool:
    return bool(getattr(item, 'visibility', False)
                or getattr(item, 'vectorsOn', False)
                or getattr(item, 'streamlinesOn', False))


class VisibilityModel(QObject):
    """See the module docstring. ``changed`` emits the ref whose eye moved."""

    changed = Signal(object)
    applyRequested = Signal(object, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._refs: dict[str, ResultsObjectRef] = {}
        self._published: dict[str, bool] = {}
        self._surfaceState: dict[str, bool] = {}
        self._applier: Optional[Callable[[Any, bool], None]] = None
        self._surfaceItems: Callable[[UUID], Iterable] = self._defaultSurfaceItems
        self._watched: dict[int, tuple] = {}     # id(item) -> (item, callback, owner uid)

    # ------------------------------------------------------------------ #
    # Wiring
    # ------------------------------------------------------------------ #
    def setApplier(self, applier: Optional[Callable[[Any, bool], None]]) -> None:
        """Route graphic changes to ``applier(ref, on)`` (normally the page's
        ``_onVisibility``) instead of the ``applyRequested`` signal."""
        self._applier = applier

    def setSurfaceItemsResolver(self, resolver: Optional[Callable]) -> None:
        """``resolver(scaffold_uuid)`` -> the DisplayItems that are the surface's
        own actors. Tests and the page may install their own."""
        self._surfaceItems = resolver or self._defaultSurfaceItems

    @staticmethod
    def hasEye(ref) -> bool:
        """Surfaces have an eye although the page marks them ``checkable=False``."""
        if ref is None:
            return False
        return bool(ref.checkable) or ref.category is ResultsCategory.SURFACES

    def track(self, ref: ResultsObjectRef) -> None:
        """Register (or re-register, after a repopulate) an eye-bearing row."""
        if not self.hasEye(ref):
            return
        uid = str(ref.uid)
        self._refs[uid] = ref
        self._published[uid] = self.isVisible(ref)
        self._watch(ref)

    def untrack(self, uid) -> None:
        key = str(uid)
        self._refs.pop(key, None)
        self._published.pop(key, None)
        self._surfaceState.pop(key, None)
        for itemId, (item, callback, owner) in list(self._watched.items()):
            if owner == key:
                self._unwatchItem(item, callback)
                del self._watched[itemId]

    def clear(self) -> None:
        for item, callback, _owner in list(self._watched.values()):
            self._unwatchItem(item, callback)
        self._watched.clear()
        self._refs.clear()
        self._published.clear()
        self._surfaceState.clear()

    def trackedRefs(self) -> tuple[ResultsObjectRef, ...]:
        return tuple(self._refs.values())

    # ------------------------------------------------------------------ #
    # VisibilityModel protocol
    # ------------------------------------------------------------------ #
    def isVisible(self, ref) -> bool:
        if ref is None:
            return False
        if ref.category is ResultsCategory.SURFACES:
            items = self._ownItems(ref)
            if items:
                return any(bool(getattr(i, 'visibility', False)) for i in items)
            return self._surfaceState.get(str(ref.uid), True)
        payload = ref.payload
        if hasattr(payload, 'visibility') and hasattr(payload, 'vectorsOn'):
            return bool(payload.visibility)                  # a bare DisplayItem row
        displayItems = getattr(payload, 'displayItems', None)
        if displayItems:
            return any(_itemShown(i) for i in displayItems.values())
        return bool(ref.visible)

    def setVisible(self, ref, on: bool) -> None:
        if ref is None or not self.hasEye(ref):
            return
        on = bool(on)
        if self.isVisible(ref) == on and self._published.get(str(ref.uid)) == on:
            return
        if ref.category is ResultsCategory.SURFACES:
            self._setSurface(ref, on)
        else:
            ref.visible = on
            if self._applier is not None:
                self._applier(ref, on)
            else:
                self.applyRequested.emit(ref, on)
        self._publish(ref)

    def isolate(self, ref) -> None:
        """Show only ``ref`` (Alt+click on an object eye)."""
        self.isolateMany([ref])

    # ------------------------------------------------------------------ #
    # Group operations (tri-state group eyes)
    # ------------------------------------------------------------------ #
    def setVisibleMany(self, refs: Iterable, on: bool) -> None:
        for ref in tuple(refs):
            self.setVisible(ref, on)

    def isolateMany(self, refs: Iterable) -> None:
        keep = {str(r.uid) for r in refs if r is not None}
        for ref in tuple(self._refs.values()):
            if str(ref.uid) not in keep:
                self.setVisible(ref, False)
        for ref in tuple(refs):
            self.setVisible(ref, True)

    def isIsolated(self, refs: Iterable) -> bool:
        """True when exactly ``refs`` are shown among all tracked rows."""
        keep = {str(r.uid) for r in refs if r is not None}
        if not keep:
            return False
        return all(self.isVisible(r) == (str(r.uid) in keep)
                   for r in self._refs.values())

    def showAll(self) -> None:
        self.setVisibleMany(tuple(self._refs.values()), True)

    def state(self, refs: Iterable) -> Optional[str]:
        """'on' / 'off' / 'mix' over ``refs``; ``None`` when there are none."""
        values = [self.isVisible(r) for r in refs if self.hasEye(r)]
        if not values:
            return None
        if all(values):
            return 'on'
        if not any(values):
            return 'off'
        return 'mix'

    # ------------------------------------------------------------------ #
    # actor -> tree
    # ------------------------------------------------------------------ #
    def refresh(self, ref: Optional[ResultsObjectRef] = None) -> None:
        """Re-read the truth (the DisplayItems the actors follow) and emit
        ``changed`` for every tracked row whose eye no longer matches."""
        refs = ([ref] if ref is not None else list(self._refs.values()))
        for candidate in refs:
            uid = str(candidate.uid)
            if uid not in self._refs:
                continue
            tracked = self._refs[uid]
            now = self.isVisible(tracked)
            if self._published.get(uid) != now:
                tracked.visible = now
                self._publish(tracked)

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #
    def _publish(self, ref) -> None:
        self._published[str(ref.uid)] = self.isVisible(ref)
        self.changed.emit(ref)

    def _ownItems(self, ref) -> list:
        try:
            return list(self._surfaceItems(ref.uid))
        except Exception:
            logger.debug('visibility: surface items unavailable', exc_info=True)
            return []

    @staticmethod
    def _defaultSurfaceItems(scaffoldUid) -> list:
        from foamflow.base.graphic.graphics_db import GraphicsDB
        found = []
        for graphic in GraphicsDB().getVisualReports().values():
            for item in getattr(graphic, 'displayItems', {}).values():
                if (getattr(item, 'itemType', _OWN_ITEM_TYPE) == _OWN_ITEM_TYPE
                        and getattr(item, 'scaffoldUuid', None) == scaffoldUid):
                    found.append(item)
        return found

    def _setSurface(self, ref, on: bool) -> None:
        ref.visible = on
        self._surfaceState[str(ref.uid)] = on
        for item in self._ownItems(ref):          # D-10: the surface's own actor only
            item.visibility = on
            _persist(item)

    # ---- instanceUpdated listeners (the actor side of the loop) -------- #
    def _watch(self, ref) -> None:
        items = []
        payload = ref.payload
        if ref.category is ResultsCategory.SURFACES:
            items = self._ownItems(ref)
        elif hasattr(payload, 'vectorsOn') and hasattr(payload, 'instanceUpdated'):
            items = [payload]
        else:
            items = list(getattr(payload, 'displayItems', {}).values())
        for item in items:
            if id(item) in self._watched or not hasattr(item, 'instanceUpdated'):
                continue
            uid = ref.uid

            async def _onItemUpdated(*_args, _uid=uid):
                tracked = self._refs.get(str(_uid))
                if tracked is not None:
                    self.refresh(tracked)

            try:
                item.instanceUpdated.asyncConnect(_onItemUpdated)
            except Exception:
                logger.debug('visibility: could not watch item', exc_info=True)
                continue
            self._watched[id(item)] = (item, _onItemUpdated, str(uid))

    @staticmethod
    def _unwatchItem(item, callback) -> None:
        try:
            item.instanceUpdated.disconnect(callback)
        except Exception:
            logger.debug('_unwatchItem: ignored', exc_info=True)


# S6A (S6-3): the graphic's persists go through the command layer
# (results.graphic_edit.*).
from foamflow.commands.results_graphics import client as _gfx  # noqa: E402


# R11.26 (owner 2026-12-21; module tail, FF-H712): an eye says what the 3D view draws. ``setCanvas`` installs the
# page's ``shown_objects.ShownObjects``; without one (tests, a tree on its own) the stored flags decide as before.
_isVisibleStored = VisibilityModel.isVisible
_setVisibleStored = VisibilityModel.setVisible
_trackStored = VisibilityModel.track
_isolateManyStored = VisibilityModel.isolateMany
_showAllStored = VisibilityModel.showAll


def _setCanvas(self, canvas) -> None:
    self._canvas = canvas
    for ref in tuple(self._refs.values()):
        ref.visible = self.isVisible(ref)
    self.refresh()


def _isGraphicRow(ref) -> bool:
    return ref.category is ResultsCategory.GRAPHICS and ref.owner_uid is not None \
        and not hasattr(ref.payload, 'vectorsOn')


def _isVisibleOnCanvas(self, ref) -> bool:
    canvas = getattr(self, '_canvas', None)
    if canvas is None or ref is None:
        return _isVisibleStored(self, ref)
    if ref.category is ResultsCategory.SURFACES:
        return canvas.surfaceShown(ref.uid)
    if _isGraphicRow(ref):
        return canvas.graphicShown(ref.owner_uid) and self.facetsOn(ref)
    return _isVisibleStored(self, ref)


def _facetsOn(self, ref) -> bool:
    """Whether the graphic's own parts are switched on."""
    if not getattr(ref.payload, 'displayItems', None):
        from foamflow.view.results.graphics import graphic_eye
        return graphic_eye.isShown(ref.payload)
    return _isVisibleStored(self, ref)


def _setVisibleOnCanvas(self, ref, on: bool) -> None:
    canvas = getattr(self, '_canvas', None)
    if canvas is None or ref is None or not (ref.category is ResultsCategory.SURFACES or _isGraphicRow(ref)):
        _setVisibleStored(self, ref, on)
        return
    on = bool(on)
    if self.isVisible(ref) == on and self._published.get(str(ref.uid)) == on:
        return
    ref.visible = on
    if ref.category is ResultsCategory.SURFACES:
        canvas.drawSurface(ref.uid) if on else canvas.dropSurface(ref.uid)
    else:
        if self.facetsOn(ref) != on or not on:
            if self._applier is not None:
                self._applier(ref, on)
            else:
                self.applyRequested.emit(ref, on)
        if on and not canvas.graphicShown(ref.owner_uid):
            canvas.showGraphic(ref.payload)
    ref.visible = self.isVisible(ref)
    self._publish(ref)


def _trackOnCanvas(self, ref) -> None:
    _trackStored(self, ref)
    if getattr(self, '_canvas', None) is not None and self.hasEye(ref):
        ref.visible = self.isVisible(ref)


def _isolateManyRemembered(self, refs) -> None:
    """What was shown is remembered: Alt+click again brings back that, not every object of the case."""
    refs = tuple(refs)
    if not self.isIsolated(refs):
        self._beforeIsolate = [str(r.uid) for r in self._refs.values() if self.isVisible(r)]
    _isolateManyStored(self, refs)


def _showAllRemembered(self) -> None:
    before = getattr(self, '_beforeIsolate', None)
    if getattr(self, '_canvas', None) is None or not before:
        _showAllStored(self)
        return
    self._beforeIsolate = None
    self.setVisibleMany([self._refs[uid] for uid in before if uid in self._refs], True)


VisibilityModel.setCanvas = _setCanvas
VisibilityModel.facetsOn = _facetsOn
VisibilityModel.isVisible = _isVisibleOnCanvas
VisibilityModel.setVisible = _setVisibleOnCanvas
VisibilityModel.track = _trackOnCanvas
VisibilityModel.isolateMany = _isolateManyRemembered
VisibilityModel.showAll = _showAllRemembered
