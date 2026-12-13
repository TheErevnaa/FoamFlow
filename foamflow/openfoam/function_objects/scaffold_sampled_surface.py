#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Map a scaffold to an OpenFOAM ``sampledSurface`` sub-dictionary.

Used by the Surface Report so a report can be computed over a scaffold cut
(plane / iso-surface) via ``surfaceFieldValue`` (regionType sampledSurface),
matching the solver's own post-processing rather than a viewer-side estimate.

Only the scaffold types OpenFOAM can natively sample are supported:
- PlaneScaffold -> ``cutPlane`` (pointAndNormal)
- IsoSurface    -> ``isoSurface`` (first iso value)
- SphereScaffold -> ``distanceSurface`` over the analytic ``sphere`` searchable
  surface at signed distance 0 (v13 src/sampling/sampledSurface/sampledDistanceSurface,
  src/meshTools/searchableSurfaces/sphere).
Disk / parallelogram / line / rake / point have no native OpenFOAM
sampledSurface and return None (the caller must refuse, never write the None).

Syntax is grounded in the bundled v13 tutorials:
- cutPlane: tutorial_tests/test_98_movingCone/system/cutPlane
- isoSurface: tutorial_tests/test_141_planingHullW3/system/surfaces
"""
from __future__ import annotations

from typing import Optional


def scaffoldSampledSurface(scaffold) -> Optional[dict]:
    # Imported lazily to avoid a heavy import at module load.
    from foamflow.base.scaffold.iso_surface import IsoSurface
    from foamflow.base.scaffold.plane_scaffold import PlaneScaffold
    from foamflow.base.scaffold.sphere_scaffold import SphereScaffold
    from foamflow.openfoam.solver_field import getSolverFieldName

    if isinstance(scaffold, PlaneScaffold):
        return {
            'type': 'cutPlane',
            'planeType': 'pointAndNormal',
            'point': [float(scaffold.originX), float(scaffold.originY),
                      float(scaffold.originZ)],
            'normal': [float(scaffold.normalX), float(scaffold.normalY),
                       float(scaffold.normalZ)],
            'interpolate': 'true',
        }

    if isinstance(scaffold, SphereScaffold):
        return {
            'type': 'distanceSurface',
            'surfaceType': 'sphere',
            'centre': [float(scaffold.centerX), float(scaffold.centerY),
                       float(scaffold.centerZ)],
            'radius': float(scaffold.radius),
            'distance': 0,
            'signed': 'yes',
            'interpolate': 'true',
        }

    if isinstance(scaffold, IsoSurface):
        values = scaffold.isoValues.split()
        if not values:
            return None
        return {
            'type': 'isoSurface',
            'isoField': getSolverFieldName(scaffold.field),
            'isoValue': float(values[0]),   # one value per report
            'interpolate': 'true',
        }

    return None


def isScaffoldReportable(scaffold) -> bool:
    """Whether this scaffold can be reported via an OpenFOAM sampledSurface."""
    return scaffoldSampledSurface(scaffold) is not None
