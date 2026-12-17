# -*- coding: utf-8 -*-
"""The window tools' refs on a graphic's volume (R11.14 A2.4 P4).

Window tools (section tool, area select, find by id) ask for results on the
volume through ``foamflow.volume_ops.request(kind, params, ref)``.  A graphic
read by ``readGraphicMesh`` carries its ``VolumeRef`` (``graphic.volumeRef``).
A mesh that was never handed to volume_ops (scripts, tests, an old caller) is
held here once per owner and graphic, and released with the owner.

``blockingOr`` runs a request at once in local mode (the volume is in this
process: the old behaviour, same answer) and as a task in server mode, where
no sync answer exists.

No Qt here.
"""
from __future__ import annotations

import logging
from typing import Callable, Optional

logger = logging.getLogger(__name__)


def localMode(ref=None) -> bool:
    from foamflow.volume_ops import client  # per ref: may this thread wait for it; no ref: no data server
    return client.canBlock(ref) if ref is not None else not client.serverActive()


class HeldVolumes:
    """Refs of graphic volumes for one window tool (see the module notes)."""

    def __init__(self):
        self._own = {}      # key -> (mesh, VolumeRef) of meshes held here

    def refFor(self, graphic, mesh=None, key=None):
        """The ``VolumeRef`` of ``graphic``'s volume (``mesh`` when given), or None
        when there is no volume with cells."""
        from foamflow import volume_ops
        from foamflow.volume_ops import _section
        if mesh is None:
            mesh = getattr(graphic, 'internalMesh', None)
        ref = volume_ops.refOf(graphic) or volume_ops.refOf(mesh)
        if ref is not None and volume_ops.isHeld(ref):
            return ref
        key = id(graphic) if key is None else key
        own = self._own.get(key)
        if own is not None and own[0] is mesh and volume_ops.isHeld(own[1]):
            return own[1]
        if own is not None:
            self._own.pop(key, None)
            volume_ops.release(own[1])
        if mesh is None or not hasattr(mesh, 'IsA'):
            return None
        try:
            if not mesh.GetNumberOfCells():
                return None
        except (AttributeError, TypeError):
            return None
        if mesh.IsA('vtkCompositeDataSet'):
            snapshot = _section.snapshot_mesh(mesh)
            if any(name == 'internalMesh' for name, _d in _section._leaves(snapshot)):
                ref = volume_ops.hold('window', '', snapshot)
            else:
                ref = volume_ops.hold('window', '', None, _section.merge_mesh(snapshot))
        else:
            ref = volume_ops.hold('window', '', None, mesh)
        self._own[key] = (mesh, ref)
        return ref

    def release(self) -> None:
        from foamflow import volume_ops
        own, self._own = self._own, {}
        for _mesh, ref in own.values():
            volume_ops.release(ref)


def blockingOr(kind: str, params: dict, ref, then: Callable, owner=None, name: Optional[str] = None):
    """Local mode: run ``kind`` now and return ``then(result)``.  Server mode:
    send it, run ``then(result)`` when the answer comes, and return None."""
    from foamflow import volume_ops
    if localMode(ref):
        return then(volume_ops.requestBlocking(kind, params, ref))

    async def run():
        try:
            then(await volume_ops.request(kind, params, ref))
        except LookupError:         # the volume was released meanwhile: nothing to show
            logger.debug('%s: volume released before the answer', kind)
    from foamflow.core_utils import tasks
    tasks.spawn(run(), owner=owner or tasks.PROJECT, name=name or kind, report=False)
    return None


def send(kind: str, params: dict, ref) -> None:
    """A request whose answer nobody waits for (release a selection)."""
    from foamflow import volume_ops
    if ref is None:
        return
    if localMode(ref):
        try:
            volume_ops.requestBlocking(kind, params, ref)
        except LookupError:
            pass
        return
    import asyncio
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    from foamflow.core_utils import tasks
    tasks.spawn(volume_ops.request(kind, params, ref), owner=tasks.PROJECT, name=kind, report=False)
