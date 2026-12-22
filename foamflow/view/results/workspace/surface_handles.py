#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Handles on a clicked surface (R11.26, RG-19).

A plane clicked in the 3D view got its section handles; a sphere, disk, box or line was only selected.  Here every
surface with a place gets the handles its editor shows, right on the model: drag, let go, and the new place is saved
(one ``results.surfaces.save``), as for a plane.
"""
from __future__ import annotations

import dataclasses
import json
import logging

from PySide6.QtCore import QObject

from .surface_editor_preview import SurfaceEditorPreview

logger = logging.getLogger(__name__)

#: scaffold class -> (handle, the fields of its first and second value)
_PLACES = {
    'DiskScaffold': ('disk', 'center', 'normal'),
    'SphereScaffold': ('sphere', 'center', None),
    'LineScaffold': ('line', 'point1', 'point2'),
    'RakeScaffold': ('line', 'point1', 'point2'),
    'PointScaffold': ('point', 'point', None),
}
#: derived operation -> (handle, its two inputs)
_DERIVED = {'slices': ('plane', 'origin', 'normal'), 'surfaceSlice': ('plane', 'origin', 'normal'),
            'implicit': ('disk', 'centre', 'axis'), 'resample': ('box', 'bmin', 'bmax')}


def _text(value) -> str:
    return f'{0.0 if value == 0 else float(value):.12g}'


def _placeOf(scaffold):
    """(handle, first, second, kept in the params) of ``scaffold``, or None: it has no handles."""
    name = type(scaffold).__name__
    if name == 'DerivedScaffold':
        place = _DERIVED.get(scaffold.operation)
        if place is None or (place[0] == 'box' and not scaffold.param('bounded')):
            return None
        return (*place, True)
    if name == 'RegionScaffold':
        return ('box', 'boxMin', 'boxMax', False) if scaffold.method == 'box' else None
    place = _PLACES.get(name)
    return (*place, False) if place else None


def geometryOf(scaffold):
    """What ``SurfaceEditorPreview`` places its handle on: ('sphere', centre, radius)...; None without one."""
    place = _placeOf(scaffold) if scaffold is not None else None
    if place is None:
        return None
    handle, first, second, params = place

    def triple(key):
        values = scaffold.param(key) if params else [getattr(scaffold, key + a) for a in 'XYZ']
        return tuple(float(v) for v in values)
    try:
        if handle == 'sphere':
            return handle, triple(first), float(scaffold.radius)
        return (handle, triple(first), triple(second)) if second else (handle, triple(first))
    except (TypeError, ValueError):
        return None


def movedTo(scaffold, payload):
    """A copy of ``scaffold`` at the place its handle was moved to."""
    handle, first, second, params = _placeOf(scaffold)
    changes = {}
    for key, value in zip((first, second), payload):
        if key is None:
            continue
        if params:
            changes[key] = [float(_text(v)) for v in value]
        else:
            changes.update({key + a: _text(v) for a, v in zip('XYZ', value)})
    if handle == 'sphere':
        changes['radius'] = _text(payload[1])
    if params:
        return dataclasses.replace(scaffold, params=json.dumps({**scaffold.paramDict(), **changes}))
    return dataclasses.replace(scaffold, **changes)


class _Form(QObject):
    """What the preview reads and writes in place of the editor's fields."""

    def __init__(self, page, scaffold):
        super().__init__(page)
        self._page = page
        self.scaffold = scaffold
        self.draft = scaffold

    def _workspace(self):
        return self._page

    def previewDraft(self):
        return self.draft

    def widgetGeometry(self):
        return geometryOf(self.draft)

    def applyWidget(self, _kind, payload) -> None:
        self.draft = movedTo(self.scaffold, payload)


class SurfaceHandles(SurfaceEditorPreview):
    """The handles of one stored surface; ``start`` gives the save its task."""

    def __init__(self, page, scaffold, service=None, start=None):
        form = _Form(page, scaffold)
        super().__init__(form, service=service)
        self._live = False              # the surface itself is redrawn by the save
        self._start = start or page._startTask

    @property
    def uid(self):
        return self._editor.scaffold.uuid

    def _dragFinished(self, *_):
        super()._dragFinished()
        if self._editor.draft != self._editor.scaffold:
            self._start(self.saveAsync())

    async def saveAsync(self) -> bool:
        from foamflow.commands import CommandError, session
        form = self._editor
        try:
            await session().call_async('results.surfaces.save', {
                'scaffold': form.draft, 'mode': 'update', 'id': str(form.scaffold.uuid)})
        except CommandError as error:
            from foamflow.view.results.graphics import results_notice
            results_notice.tell(self.tr('"{0}" was not moved: {1}').format(form.scaffold.name, error.cause or error))
            self.follow()
            return False
        return True

    def follow(self) -> None:
        """The stored surface changed (saved here, edited elsewhere): the handle goes to it."""
        form = self._editor
        form.draft = form.scaffold
        if not self._dragging:
            self.syncWidget()

    def close(self):
        super().close()
        self._editor.deleteLater()
