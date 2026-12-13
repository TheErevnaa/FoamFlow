#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""A spatial (x, y, z, value) table written as a per-face boundary list.

WHY THIS EXISTS (R5, 2026-10-24; user decision of the same date)
-----------------------------------------------------------------
The fixed-value inlets carry a spatial temperature as
``timeVaryingMappedFixedValue``, which v13 interpolates itself from
``constant/boundaryData``. That is a fixed-value condition, so it cannot
carry the temperature of a Pressure Inlet (``inletOutletTotalTemperature``,
whose ``T0`` is the total temperature) or a Free Stream (``inletOutlet``).
Both of those read their temperature as a per-face field, though:

* ``totalTemperatureFvPatchScalarField.C:46`` and
  ``inletOutletTotalTemperatureFvPatchScalarField.C:46``:
  ``T0_("T0", dimTemperature, dict, p.size())``;
* ``inletOutletFvPatchField.C:58-59``:
  ``refValue() = Field<Type>("inletValue", iF.dimensions(), dict, p.size())``.

``Field(name, dims, dict, size)`` accepts ``nonuniform List<scalar> N (...)``,
so the table is interpolated here, onto the patch face centres of the mesh the
case is generated on, and written as that list.

INTERPOLATION: inverse-distance weighting (Shepard, power 2), exact at a
sample point. Chosen over a reimplementation of v13's planarInterpolation
(Delaunay triangulation in a fitted plane) because it

* needs no plane fit, so a 1-, 2- or collinear-point table and a curved patch
  are all well defined, where a triangulation is not;
* is a convex combination of the samples, so every face value lies between
  the smallest and largest temperature the user entered: a table of positive
  absolute temperatures can never produce a non-positive face value, which a
  linear extrapolation outside the triangulated hull could;
* is deterministic and dependency-free (numpy only).
"""

from pathlib import Path
from typing import List, Sequence

import numpy as np

_POWER = 2.0


def idwInterpolate(samples: Sequence[Sequence[float]], targets: np.ndarray) -> np.ndarray:
    """Interpolate the (x, y, z, v) `samples` onto the (M, 3) `targets`."""
    s = np.asarray(samples, dtype=float).reshape(-1, 4)
    if s.shape[0] == 0:
        raise ValueError('the spatial distribution has no points')
    xyz, v = s[:, :3], s[:, 3]
    t = np.asarray(targets, dtype=float).reshape(-1, 3)
    d2 = ((t[:, None, :] - xyz[None, :, :]) ** 2).sum(axis=2)
    out = np.empty(t.shape[0])
    exact = d2 <= 1e-24
    hit = exact.any(axis=1)
    out[hit] = v[exact[hit].argmax(axis=1)]
    miss = ~hit
    if miss.any():
        w = d2[miss] ** (-_POWER / 2.0)
        out[miss] = (w * v[None, :]).sum(axis=1) / w.sum(axis=1)
    return out


def patchProfile(caseRoot, rname: str, patchName: str, samples) -> List[float]:
    """The table's value at every face centre of `patchName`, in face order.

    Raises ValueError (with the reason) when the mesh or the patch cannot be
    read, so the save is refused with a message rather than written wrong.
    """
    from foamflow.openfoam.polymesh.patch_geometry import PatchGeometryError, patchFaceCentres
    try:
        centres = patchFaceCentres(Path(caseRoot), rname, patchName)
    except PatchGeometryError as e:
        raise ValueError(
            f'Spatial temperature on patch "{patchName}": the patch face centres '
            f'cannot be read ({e}).') from e
    return [float(x) for x in idwInterpolate(samples, centres)]
