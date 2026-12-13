# -*- coding: utf-8 -*-
"""The dynamic-mesh model the window edits, and its way to the store.

The dynamic-mesh settings are one model object (``base.dynamic_mesh.dynamic_mesh.DynamicMesh``)
held by ``DynamicMeshService``. The window edits a draft of it and commits the
draft to the shared model; the shared model reaches the store at
``/dynamicMesh`` through ``DynamicMeshService.saveToCoreDB`` (on every project
save, and here at the end of each command). Modules are imported at call time:
the service module pulls in the event bus.
"""
from __future__ import annotations

import copy
from contextlib import contextmanager

DYNAMIC_MESH_PATH = '/dynamicMesh'


def service():
    from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
    return DynamicMeshService()


def shared():
    """The shared model (what the case writers read)."""
    return service().getDynamicMesh()


def persist() -> bool:
    """Write the shared model to the store inside the caller's transaction;
    False when the store holds it already."""
    return service().saveToCoreDB()


@contextmanager
def editing():
    """Yield the shared model; on any error inside the block (or in the store
    write after it) the shared model gets its values back. The store write is
    the last step, inside the command's transaction."""
    model = shared()
    before = copy.deepcopy(model)
    try:
        yield model
        persist()
    except BaseException:
        model.replaceWith(before)
        raise


def regions(db=None) -> list:
    from foamflow.coredb import coredb
    db = db or coredb.CoreDB()
    return list(db.getRegions())


__all__ = ['DYNAMIC_MESH_PATH', 'service', 'shared', 'persist', 'editing', 'regions']


# ------------------------------------------------------------------ HO3 W4A (2026-12-06; module tail)
# Owner decision (DECISIONS.md HO3): the rotor walls of a .foammesh rotating part follow the person's choice.
# A solid-body motion of the part's zone (a sliding mesh) gives its walls v13 movingWallVelocity, as the v13
# propeller tutorial; taking the motion off gives a wall still holding the value FoamFlow set its stationary
# wall back (base/boundary/handoff_rotor.py syncRotorWalls). Every dynamic_mesh.* write goes through
# editing(): the walls follow after the store write, inside the same transaction.
_editing_before_rotor_walls_W4A = editing


@contextmanager
def editing():  # noqa: F811
    with _editing_before_rotor_walls_W4A() as model:
        yield model
    from foamflow.base.boundary import handoff_rotor
    handoff_rotor.safeSync()


editing.__wrapped__ = _editing_before_rotor_walls_W4A
