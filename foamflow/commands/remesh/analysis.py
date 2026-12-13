# -*- coding: utf-8 -*-
"""The case analyses of moving-body remeshing: zone preview, mesh scale and
eligibility. They read the case mesh on disk, so they run off the GUI thread.

Each takes the dynamic-mesh model to read the moving bodies from (the window
passes the page's draft, a command the shared model) and the settings as a
plain dict (the values shown; stored values when omitted).
"""
from __future__ import annotations

import asyncio
import dataclasses
import logging

from ..errors import ExecutionFailed, PreconditionFailed
from . import rules

logger = logging.getLogger(__name__)


def wall_contact(s):
    from foamflow.services.dynamic_mesh.remesh.contracts import WallContactParameters
    return WallContactParameters(keep_wall_layers=s.keep_wall_layers, adaptive_narrowing=s.adaptive_narrowing,
                                 min_protected_rings=s.min_protected_rings,
                                 min_buffer_cells_floor=s.min_buffer_cells_floor,
                                 contact_gap_cells=s.contact_gap_cells)


def inputs(dynamicMesh, region: str = '', values=None) -> tuple:
    """(case dir, region folder, bodies, zone parameters, wall contact) for the analyses."""
    from foamflow.openfoam.file_system import FileSystem
    from foamflow.services.dynamic_mesh.remesh import case_zones
    s = rules.from_dict(values or {}, rules.stored(dynamicMesh, region))
    bodies = case_zones.bodiesForRegion(dynamicMesh, region or '')
    return (FileSystem.caseRoot(), case_zones.region_dir_name(region or ''), bodies,
            dataclasses.replace(s.zones), wall_contact(s))


class ZonePreviewResult:
    """A zone preview: ``preview`` (the service's ``ZonePreview``), the mesh-view
    refresh flag, the morph-band warnings and bands. ``to_json`` is the summary
    a caller gets (the meshes themselves are not sent)."""

    def __init__(self, preview, zones_refreshed: bool, band_warnings: list, bands: dict):
        self.preview = preview
        self.zones_refreshed = zones_refreshed
        self.band_warnings = band_warnings
        self.bands = bands

    def to_json(self) -> dict:
        plan = self.preview.plan
        return {'written': [str(p) for p in self.preview.written], 'counts': self.preview.counts,
                'cap': plan.cap, 'margin': plan.margin, 'layer_source': plan.layer_source,
                'layer_warning': plan.layer_warning, 'zones_refreshed': self.zones_refreshed,
                'band_warnings': [str(w) for w in self.band_warnings],
                'bands': {str(k): v for k, v in self.bands.items()}}


async def preview_zones(dynamicMesh, region: str = '', values=None) -> ZonePreviewResult:
    """Build the remesh zones, write them into the polyMesh and refresh the
    mesh view's cell zones (``PolyMeshLoader.reloadZones``: zones only).

    ``PreconditionFailed`` (reason ``zone_error``) carries the zone rule's
    own message; ``ExecutionFailed`` (reason ``preview_failed``) any other
    failure."""
    from foamflow.services.dynamic_mesh.remesh import case_zones
    try:
        case_dir, folder, bodies, params, *robust = inputs(dynamicMesh, region, values)
        preview = await asyncio.to_thread(case_zones.preview_zones, case_dir, bodies, params, folder, *robust)
    except case_zones.RemeshZoneError as ex:
        raise PreconditionFailed(str(ex), reason='zone_error') from ex
    except Exception as ex:
        logger.exception("Remesh zone preview failed")
        raise ExecutionFailed(str(ex), reason='preview_failed') from ex
    refreshed = False
    try:
        from foamflow.openfoam.polymesh.polymesh_loader import PolyMeshLoader
        refreshed = await PolyMeshLoader().reloadZones()   # zones only, never rebuilds regions
    except Exception:
        logger.exception("Remesh zone refresh of the mesh view failed")
    band_warnings, bands = [], {}
    try:
        from foamflow.services.dynamic_mesh.remesh import zone_map
        motion = dynamicMesh.motionForRegion(region) if region else dynamicMesh
        band_warnings = case_zones.band_warnings(motion, case_zones.case_time_step(), preview.plan.cap)
        band_warnings += list(getattr(preview.plan, 'thin_warnings', []))     # WP2.11
        bands = zone_map.body_bands(motion)
    except Exception:
        logger.debug("Remesh morph band check failed", exc_info=True)
    return ZonePreviewResult(preview, refreshed, band_warnings, bands)


async def mesh_scale(region: str = ''):
    """``MeshScaleInfo`` of the case mesh, or None when there is none; the polyMesh read is off the GUI thread."""
    from foamflow.openfoam.file_system import FileSystem
    from foamflow.services.dynamic_mesh.remesh import case_zones, mesh_scale as ms
    return await asyncio.to_thread(ms.mesh_scale_info, FileSystem.caseRoot(), case_zones.region_dir_name(region))


async def eligibility(dynamicMesh, region: str = '', values=None):
    """The eligibility view of the case mesh for the moving bodies (``EligibilityView``)."""
    from foamflow.services.dynamic_mesh.remesh.eligibility_provider import RealEligibilityProvider
    provider = RealEligibilityProvider(lambda: inputs(dynamicMesh, region, values))
    await provider.evaluate()
    return provider.current()


__all__ = ['inputs', 'wall_contact', 'preview_zones', 'mesh_scale', 'eligibility', 'ZonePreviewResult']
