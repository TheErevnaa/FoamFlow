# -*- coding: utf-8 -*-
"""LWB-093 (t180 bubblePipe): which multiphaseEuler interaction pair speaks for
a phase, and which authored pairs v13 can build.

RegionDB.ensurePhaseInteractionModels keeps every ordered pair of CURRENT
materials (an N-phase all-pairs matrix is authored that way), so after the
primary phase is changed the old `<old primary> -> X` pairs stay behind next to
the new derived `<primary> -> X` pairs. The writers took the FIRST pair whose
dispersed phase matched, which is the stale one: air2 was written kEpsilon with
12 size groups (pair air1->air2) instead of laminar with 7 (pair water->air2).

The derived pair (continuous = region primary) is the one the Multiphase dialog
edits for a phase, so it is consulted first; others only when none exists.

A pair whose DISPERSED phase has `diameterModel none` cannot be built as a
dispersed-phase drag/lift/virtualMass: v13 diameterModels/noneDiameter/
noneDiameter.C d() is a FatalError ("Requested diameter of phase ... from
diameter model none"), which is how the stale water_dispersedIn_air1 killed
bubblePipe on step 1.
"""
from __future__ import annotations


def primary_first_elements(pair_elements, primary_mid):
    """Pair XML elements with the `continuous == primary` ones first."""
    import foamflow.coredb.libdb as xml
    els = list(pair_elements)
    p = str(primary_mid)
    return ([e for e in els if xml.getText(e, 'continuous') == p]
            + [e for e in els if xml.getText(e, 'continuous') != p])


def primary_first_items(pair_options: dict, primary_name):
    """`{(continuous, dispersed): opts}` items, continuous == primary first."""
    items = list(pair_options.items())
    return ([kv for kv in items if kv[0][0] == primary_name]
            + [kv for kv in items if kv[0][0] != primary_name])


def has_no_diameter(writer, phase_name: str, primary: str) -> bool:
    """True when `phase_name` is written with `diameterModel none`
    (phase_properties_euler._build_phase_dict's rule)."""
    from foamflow.coredb.region_db import RegionDB
    from foamflow.openfoam.constant.granular_phase import GranularPhaseConfig
    if phase_name == primary:
        if GranularPhaseConfig.hasGranularPhase(writer._rname):
            return True
        xp = (RegionDB.getXPath(writer._rname)
              + '/phaseInteractions/interactionModels/eulerEuler/primaryDiameterModel')
        return writer._db.exists(xp) and (writer._db.getValue(xp) or '').strip() == 'none'
    opts = (writer.__dict__.get('_pair_options') or {}).get((primary, phase_name), {})
    return (opts.get('diameterModel') or '').strip() == 'none'
