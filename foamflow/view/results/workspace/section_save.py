#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Phase 1 section tool: the plane save path (package s3).

* ``save_plane``       one CoreDB write and one ``scaffoldUpdated`` per save.
* ``DragSuppression``  keeps ``VisualReportView._scaffoldUpdated`` from running
                       its full recompute for one plane while it is dragged.
* ``copy_plane_here``  a new plane with the source's settings at a new place.

Undo: the Results workspace has no undo stack (no QUndoStack / undo command
anywhere under ``foamflow``), so a save is one *write*, and nothing here invents
an undo mechanism.  When one is added, ``save_plane`` is already the single
place to wrap as one step.
"""
from __future__ import annotations

import asyncio
import dataclasses
import math
from uuid import UUID, uuid4

_AXES = 'xyz'


def _fmt(value) -> str:
    return f'{float(value):.12g}'  # same precision as surface_preview_controller._format


def _vector(label: str, value) -> tuple[float, float, float]:
    try:
        vec = tuple(float(v) for v in value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f'{label} must be three numbers.') from exc
    if len(vec) != 3 or not all(math.isfinite(v) for v in vec):
        raise ValueError(f'{label} must be three finite numbers.')
    return vec


def _live_plane(scaffold_uuid):
    from foamflow.base.scaffold.plane_scaffold import PlaneScaffold
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    scaffold = ScaffoldsDB().getScaffold(scaffold_uuid)
    if not isinstance(scaffold, PlaneScaffold):
        raise ValueError(f'Scaffold {scaffold_uuid} is not a plane.')
    return scaffold


def _plane_draft(source, origin, normal, **changes):
    origin = _vector('Origin', origin)
    normal = _vector('Normal', normal)
    if math.sqrt(sum(v * v for v in normal)) == 0.0:
        raise ValueError('Normal must not be the zero vector.')
    values = {f'origin{a}': _fmt(v) for a, v in zip('XYZ', origin)}
    values.update({f'normal{a}': _fmt(v) for a, v in zip('XYZ', normal)})
    from foamflow.base.scaffold.plane_scaffold import movedBoxFields
    values.update(movedBoxFields(source, origin, normal))       # RG-149: the box goes with the plane
    values.update(changes)
    return dataclasses.replace(source, **values)


async def save_plane(scaffold_uuid, origin, normal) -> None:
    """Save ``origin``/``normal`` on the live plane: one CoreDB write, one
    ``scaffoldUpdated`` (``ScaffoldsDB.updateScaffold`` also tells the plane's
    per-instance listeners once).  A zero or non-finite vector, or anything
    ``ScaffoldsDB.validateScaffold`` rejects, raises ``ValueError`` and writes
    nothing (``ScaffoldValidationError`` is a ``ValueError``)."""
    from foamflow.commands.results_graphics import client as _gclient   # results.sections.plane_save
    # the operation checks the plane and both vectors (the texts above) and
    # writes once through ResultsObjectsService.update_scaffold
    await _gclient.plane_save(scaffold_uuid, origin, normal)


class DragSuppression:
    """While active, ``VisualReportView._scaffoldUpdated`` skips its full
    ``getDataSet`` + ``executePipeline`` for ``scaffold_uuid``: the live section
    cut drives the display during the drag.

    Leaving it does nothing by itself: the final ``save_plane`` publishes
    ``scaffoldUpdated`` and, with the suppression released, that is the normal
    update.  Re-entrant and nestable (a counter per uuid).  Usable as
    ``with DragSuppression(uuid):`` or as ``begin()`` / ``end()``.
    """

    def __init__(self, scaffold_uuid):
        self._uuid = scaffold_uuid
        self._active = False

    @property
    def active(self) -> bool:
        return self._active

    def begin(self) -> None:
        if self._active:
            return
        from foamflow.view.results.graphics import graphic_view
        registry = graphic_view._SUPPRESSED_SCAFFOLD_UPDATES
        registry[self._uuid] = registry.get(self._uuid, 0) + 1
        self._active = True

    def end(self) -> None:
        if not self._active:
            return
        from foamflow.view.results.graphics import graphic_view
        registry = graphic_view._SUPPRESSED_SCAFFOLD_UPDATES
        left = registry.get(self._uuid, 1) - 1
        if left > 0:
            registry[self._uuid] = left
        else:
            registry.pop(self._uuid, None)
        self._active = False

    def __enter__(self):
        self.begin()
        return self

    def __exit__(self, *exc):
        self.end()
        return False


def _axis_of(normal, tol: float = 1e-9):
    """('x'|'y'|'z', sign) when ``normal`` is along one axis, else None."""
    length = math.sqrt(sum(v * v for v in normal))
    if length == 0.0:
        return None
    unit = [v / length for v in normal]
    for index, axis in enumerate(_AXES):
        if abs(abs(unit[index]) - 1.0) <= tol:
            return axis, index
    return None


def _name_number(value: float) -> str:
    """``0.35`` -> ``0p35``, ``-0.35`` -> ``m0p35``: the surface-name rule (D-8) allows no '.'
    and no leading '-' glued to a letter-free token, so the point and the sign are spelled out."""
    text = f'{value:.6g}'
    if text.startswith('-'):
        text = 'm' + text[1:]
    return text.replace('.', 'p')


def _copy_name(db, source_name: str, origin, normal) -> str:
    hit = _axis_of(normal)
    if hit is not None:
        axis, index = hit
        base = f'{source_name}-{axis}{_name_number(origin[index])}'
        candidates = (base,) + tuple(f'{base}-{n}' for n in range(2, 10000))
    else:
        candidates = tuple(f'{source_name}-copy{n}' for n in range(1, 10000))
    for name in candidates:
        if not db.nameDuplicates(uuid4(), name):
            return name
    raise ValueError(f'No free name for a copy of {source_name}.')


_PENDING: dict[UUID, asyncio.Future] = {}


def copy_plane_here(source_uuid, origin, normal) -> UUID:
    """A new ``PlaneScaffold`` with the source's settings (bounds, bounded flag)
    at ``origin``/``normal``; returns its uuid.  The source is left unchanged.

    Named ``<source>-<axis><value>`` for an axis-aligned normal (``planeZ-z0p35``: the name
    rule allows no '.', so the point is spelled ``p`` and a minus ``m``),
    else ``<source>-copy<N>``; made unique.  The draft is validated here, so a bad
    vector raises ``ValueError`` before anything is queued.  Adding goes through
    ``ResultsObjectsService.add_scaffold`` (the GUI's add path), which is a
    coroutine: it is scheduled on the running loop and ``await_copy(uuid)`` waits
    for it (``copy_plane_here_async`` does both in one await).
    """
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    from foamflow.commands.results_graphics import client as _gclient   # results.surfaces.save (add)
    source = _live_plane(source_uuid)
    origin_v, normal_v = _vector('Origin', origin), _vector('Normal', normal)
    new_uuid = uuid4()
    db = ScaffoldsDB()
    draft = _plane_draft(source, origin_v, normal_v, uuid=new_uuid,
                         name=_copy_name(db, source.name, origin_v, normal_v))
    db.validateScaffold(draft)
    task = asyncio.ensure_future(_gclient.surface_add(draft))
    _PENDING[new_uuid] = task
    return new_uuid


async def await_copy(new_uuid) -> None:
    """Wait for the add queued by ``copy_plane_here``; re-raises its failure."""
    task = _PENDING.pop(new_uuid, None)
    if task is not None:
        await task


async def copy_plane_here_async(source_uuid, origin, normal) -> UUID:
    new_uuid = copy_plane_here(source_uuid, origin, normal)
    await await_copy(new_uuid)
    return new_uuid
