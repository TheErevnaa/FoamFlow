#!/usr/bin/env python
import logging; from foamflow.openfoam.generation_report import writer_fault

logger = logging.getLogger(__name__)
# -*- coding: utf-8 -*-
"""PIMPLE switches the remesh driver needs on a stitched mesh.

With moving-body remeshing off (or in a formulation that does not remesh) this
returns nothing, so every other case's ``fvSolution`` is byte-identical to what
it was. The switches follow the formulation of the region being written.
"""

STITCH_SWITCHES = {'correctPhi': 'yes', 'correctMeshPhi': 'yes'}


def remesh_stitch_switches(rname: str = '') -> dict:
    try:
        from foamflow.base.dynamic_mesh.remesh_settings import RemeshFormulation
        from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
        remesh = DynamicMeshService().getDynamicMesh().remeshForRegion(rname or '')
        # Only the local-window formulation rebuilds and stitches a region;
        # whole-mesh rigid motion never remeshes.
        if remesh.formulation == RemeshFormulation.LOCAL_WINDOW:
            return dict(STITCH_SWITCHES)
    except Exception as exc:
        writer_fault('remesh_pimple.remesh_stitch_switches', exc); logger.debug('remesh settings unavailable, no stitch switches: %s', exc)
    return {}
