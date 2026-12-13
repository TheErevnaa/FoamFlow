#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""The phaseProperties `phases` order of a multiphase region (GG-266).

The CoreDB keeps a region's phases as region/material (the "stored primary")
and region/secondaryMaterials. Each phaseProperties writer lists them in its
own order:

* VoF, two phases       (phase_properties.py _buildTwoPhase):    secondary, primary
* VoF, more than two    (phase_properties.py _buildMultiphase):  primary, secondaries
* drift flux            (phase_properties_drift_flux.py build):  secondaries, primary
* Euler-Euler           (phase_properties_euler.py build):       primary, secondaries
  (unless eulerEuler/phaseOrder reorders it)

So in the most common case, two-phase VoF, the material the selector called
"Primary" was written SECOND: t131 climbingRod, phases (liquid air), needed
"primary = air". In v13 the first-listed phase is the one the solver names
first -- alpha.<first> is the solved fraction of a two-phase VoF
(src/twoPhaseModels/twoPhaseMixture/twoPhaseMixture.C:176-190: phase1Name_
is phases[0] and alpha1_ = alpha.<phase1Name_> is MUST_READ; alpha2 is
1 - alpha1) -- so the selector now labels the first-written phase "primary".

The stored meaning does not change (no migration): the selector converts
between the order shown (= the written order) and the storage with
writtenOrder/storageFromWritten below, which mirror the writers above.
"""

from __future__ import annotations

VOF = 'vof'
DRIFT_FLUX = 'driftFlux'
EULER = 'euler'


def currentFamily(db=None, rname=None) -> str:
    """The phaseProperties writer the case generator picks for region ``rname`` (case_generator.py)."""
    from foamflow.coredb.region_db import RegionDB; rname = rname or _firstMultiphaseRegion(db)  # MRMP
    if rname and RegionDB.isEulerEulerRegion(rname, db):
        return EULER
    if rname and RegionDB.isDriftFluxRegion(rname, db):
        return DRIFT_FLUX
    return VOF


def writtenOrder(primary, secondaries, family: str) -> list:
    """The phases in phaseProperties order, from the stored primary and secondaries."""
    secondaries = list(secondaries or [])
    if primary is None:
        return secondaries
    if not secondaries:
        return [primary]
    if family == DRIFT_FLUX:
        return secondaries + [primary]
    if family == VOF and len(secondaries) == 1:
        return [secondaries[0], primary]
    return [primary] + secondaries


def storageFromWritten(ordered, family: str) -> tuple:
    """(stored primary, stored secondaries) that the writer lists as `ordered`."""
    ordered = list(ordered)
    if len(ordered) < 2:
        return (ordered[0] if ordered else None), []
    if family == DRIFT_FLUX:
        return ordered[-1], ordered[:-1]
    if family == VOF and len(ordered) == 2:
        return ordered[1], [ordered[0]]
    return ordered[0], ordered[1:]


def _firstMultiphaseRegion(db=None):
    """MRMP / FF-0841: without a region, the first multiphase region of the case (None when there is none)."""
    from foamflow.coredb.region_db import RegionDB
    regions = RegionDB.multiphaseRegions(db)
    return regions[0] if regions else None
