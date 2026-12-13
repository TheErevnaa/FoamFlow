# -*- coding: utf-8 -*-
"""Where an OpenFOAM 13 Lagrangian cloud lives: its carrier region and the
time directory that holds its initial fields (AH CL, P1-06).

A v13 cloud is a LagrangianMesh registered on ONE fvMesh -- the carrier
region. Every file of the cloud is read relative to that mesh:

    <startTime>/<region>/Lagrangian/<cloud>/<field>   (mesh.time().name())
    constant/<region>/Lagrangian/<cloud>/...
    system/<region>/Lagrangian/<cloud>/...            (LagrangianSchemes.C:239)

and the entry that constructs it must sit in that region too: a two-way cloud
in constant/<region>/fvModels, a one-way cloud as a controlDict function
object carrying `region <region>;` (regionFunctionObject.C:55).

The cloud field writers, the cloud model writers and both activation paths
ask this module, so they cannot disagree about the region. The cloud fields
take the time directory the generator gives the Eulerian initial fields
(RunCalculationDB.getStartTime), so the two cannot disagree about the time.
"""
from foamflow.coredb.region_db import DEFAULT_REGION_NAME

V13_FRAMEWORK = 'v13Lagrangian'


def _canonical(name) -> str:
    # A single-region case stores its region as '' while a cloud defaults to
    # 'region0', and an empty <carrierRegion/> parses to None; the validation
    # service (lagrangian_validation_service.py) normalises the same way.
    return name or DEFAULT_REGION_NAME


def carrier_region(cloud, regions) -> str | None:
    """The region name (as the CoreDB stores it) that carries `cloud`.

    A single-region case has one possible carrier, so the cloud always lives
    there (as before). In a multi-region case the cloud lives only in the
    region its `carrier_region` names; None when no region matches (the
    generator's validation refuses that case before any file is written).
    """
    regions = list(regions or [])
    if len(regions) <= 1:
        return regions[0] if regions else ''
    wanted = _canonical(getattr(cloud, 'carrier_region', None))
    for rname in regions:
        if _canonical(rname) == wanted:
            return rname
    return None


def is_v13_cloud(cloud) -> bool:
    return getattr(cloud, 'framework', '') == V13_FRAMEWORK


def v13_clouds_in_region(clouds, rname, regions) -> list:
    """The v13 Lagrangian clouds whose carrier is `rname`, in stored order."""
    return [c for c in (clouds or [])
            if is_v13_cloud(c) and carrier_region(c, regions) == rname]


def legacy_clouds_in_region(clouds, rname, regions) -> list:
    """The legacy (constant/<name>Properties) clouds whose carrier is `rname`.

    FA-RL2-12: the clouds fvModel builds its clouds on the mesh of the region
    whose fvModels names it and looks up U/rho there (clouds.C:139), so a
    cloud belongs in its carrier region only, as a v13 cloud does.
    """
    return [c for c in (clouds or [])
            if not is_v13_cloud(c) and carrier_region(c, regions) == rname]


def one_way_region_entry(cloud, regions) -> dict:
    """`{'region': <name>}` for a one-way cloud function object whose carrier
    is a named region; {} for the default region (single-region case), so the
    single-region controlDict is unchanged."""
    rname = carrier_region(cloud, regions)
    return {'region': rname} if rname else {}
