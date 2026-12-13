#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Publish a mesh that a tool changed on disk under the GUI (AJ MT, P2-03).

Mesh Repair and Restore rewrite constant/polyMesh.  Before, a repair only refreshed the
mesh-strip summary and a restore said nothing at all, so the actors, the CoreDB patch and
zone topology and the Results reader stayed on the earlier mesh.  Both now go through the
path a mesh load uses: ``PolyMeshLoader.loadMesh()`` in a CoreDB transaction.  It
invalidates Results with scope MESH, keeps the CoreDB configuration when regions and
patches are unchanged and rebuilds it (with ``EventBus.onMeshLoading``) when they are not,
rebuilds the mesh actors, and calls ``app.updateMesh()`` when the topology changed.  The
parallel workspace is marked stale because processor meshes were decomposed from the
earlier mesh.
"""

import logging

logger = logging.getLogger(__name__)


def _console(text):
    try:
        from foamflow.app import app
        win = getattr(app, 'window', None)
        if win is not None:
            win.appendConsole(text)
    except Exception:   # noqa: BLE001 - the console is a convenience
        logger.debug('console unavailable', exc_info=True)


async def publishMeshChangeOnDisk(reason, loader=None):
    """Reload topology, actors and Results for a mesh changed on disk by ``reason``.
    Raises what the load raises (the CoreDB transaction is then rolled back)."""
    from foamflow.coredb import coredb
    if loader is None:
        from foamflow.openfoam.polymesh.polymesh_loader import PolyMeshLoader
        loader = PolyMeshLoader()
    with coredb.CoreDB():
        await loader.loadMesh()
    try:
        from foamflow.services.parallel_workspace_service import ParallelWorkspaceService
        ParallelWorkspaceService.invalidate(f'The mesh was changed by {reason}.')
    except Exception:   # noqa: BLE001 - no project metadata (tests, no project): nothing to mark
        logger.debug('parallel workspace not marked stale', exc_info=True)
    return True


def scheduleMeshChangeOnDisk(reason, onDone=None, console=None):
    """Run publishMeshChangeOnDisk as a task; a failure is logged and told on the Console.
    ``onDone(task)`` runs after it finished (also after a failure)."""
    from foamflow.core_utils import tasks
    console = console or _console
    task = tasks.spawn(publishMeshChangeOnDisk(reason), name=f'mesh reload after {reason}', report=False)

    def done(t):
        if not t.cancelled() and t.exception() is not None:
            logger.error('mesh reload after %s failed', reason, exc_info=t.exception())
            console(f'The mesh view could not be reloaded after {reason}: {t.exception()}. '
                    f'Reopen the project to see the mesh on disk.')
        if onDone is not None:
            try:
                onDone(t)
            except Exception:   # noqa: BLE001
                logger.debug('mesh change follow-up failed', exc_info=True)

    task.add_done_callback(done)
    return task
