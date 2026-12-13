# -*- coding: utf-8 -*-
"""GAP-V05-1: parcel clouds in a compressibleVoF case are the VoFClouds fvModel.

OpenFOAM 13: applications/modules/compressibleVoF/fvModels/VoFClouds/VoFClouds.C:61-82
reads ``phase`` (the phase whose thermo the clouds exchange with), ``carrierPhase``
(the phase carrying the parcels: its rho and thermo build the clouds) and the optional
``clouds`` list (default parcelCloudList::defaultCloudNames). Both thermos are
looked up as physicalProperties.<phase>, so the plain ``clouds`` fvModel, which
looks up the unnamed physicalProperties, cannot run in compressibleVoF
(tutorials/multiRegion/film/cylinderVoF/constant/VoF/fvModels:17-23).

The carrier is the cloud's Carrier Phase (DPM dialog, cloud.carrier_phase); the
other VoF phase is ``phase``. compressibleVoF has exactly two phases.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def _solver_module(rname=None) -> str:
    from foamflow.openfoam.solver import findSolver
    s = findSolver(rname)  # MRMP: the region's module
    return s.solver_module if s else ''


def vof_phases(rname: str):
    """[(openfoam name, Phase)] of the region's VoF phases (primary first)."""
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    mids = [RegionDB.getMaterial(rname)] + RegionDB.getSecondaryMaterials(rname)
    return [(MaterialDB.getOpenfoamName(m), MaterialDB.getPhase(m)) for m in mids]


def phase_names(rname: str, carrier: str):
    """(phase, carrierPhase) for the two VoF phases; the carrier named by the
    cloud wins, else the gas phase carries the parcels. None when undecidable."""
    from foamflow.coredb.material_db import Phase
    phases = vof_phases(rname)
    if len(phases) != 2:
        return None
    names = [n for n, _p in phases]
    if carrier in names:
        return names[1 - names.index(carrier)], carrier
    gas = [n for n, p in phases if p == Phase.GAS]
    if len(gas) == 1:
        return names[1 - names.index(gas[0])], gas[0]
    return None


def apply(data: dict, rname: str) -> None:
    """Turn the region's ``clouds`` fvModel into ``VoFClouds`` under compressibleVoF."""
    if not isinstance(data, dict) or 'clouds' not in data:
        return
    if data['clouds'].get('type') != 'clouds' or _solver_module(rname) != 'compressibleVoF':
        return
    from foamflow.base.model.DPM_model import DPMModelManager
    from foamflow.openfoam.generation_report import GenerationReport
    clouds = [c for c in (DPMModelManager.properties().clouds or [])
              if getattr(c, 'framework', '') != 'v13Lagrangian']
    carrier = clouds[0].carrier_phase if clouds else ''
    names = phase_names(rname, carrier)
    if names is None:
        GenerationReport.current().warn(
            'Parcel clouds in a compressibleVoF case need the VoFClouds model, whose carrier '
            'phase must be one of the two VoF phases (set the Carrier Phase in the DPM dialog); '
            'no clouds entry was written.')
        del data['clouds']
        return
    entry = {'type': 'VoFClouds', 'phase': names[0], 'carrierPhase': names[1]}
    if 'clouds' in data['clouds']:
        entry['clouds'] = data['clouds']['clouds']
    data['clouds'] = entry


# ---- FF-0875 (MRMP lane Z2): the VoFClouds carrier phase's material ----------------------------------------
# VoFClouds builds the clouds from the carrier phase's thermo (VoFClouds.C:63-88), so the parcel thermo reads
# liquids/solids from physicalProperties.<carrierPhase> (parcelThermo.C:30-63), and the composition species and
# the interpolated carrier fields are the carrier's (rho.<carrier>, mu.<carrier>, T.<carrier> ...; tutorial
# multiRegion/film/cylinderVoF/constant/VoF/cloudProperties interpolationSchemes). The SLG builders, the
# composition names and the per-phase writer therefore key on the carrier phase, not the region's primary material.

def carrier(rname: str):
    """(carrierPhase name, carrier material id) of the region's VoFClouds under compressibleVoF, else None."""
    try:
        if _solver_module(rname) != 'compressibleVoF':
            return None
    except Exception:  # no solver resolvable (yet): not a VoFClouds region
        return None
    from foamflow.base.model.DPM_model import DPMModelManager
    from foamflow.coredb.region_db import RegionDB
    try:
        props = DPMModelManager.properties()
    except Exception:
        return None
    if not props.enabled:
        return None
    clouds = [c for c in (props.clouds or []) if getattr(c, 'framework', '') != 'v13Lagrangian']
    if not clouds:
        return None
    names = phase_names(rname, clouds[0].carrier_phase or '')
    if names is None:
        return None
    mids = [RegionDB.getMaterial(rname)] + list(RegionDB.getSecondaryMaterials(rname))
    for (name, _phase), mid in zip(vof_phases(rname), mids):
        if name == names[1]:
            return name, mid
    return None


def cloud_carrier_mid(rname: str) -> str:
    """The material the region's parcel clouds take their carrier thermo from: the VoFClouds carrier phase's
    material under compressibleVoF, else the region's material."""
    from foamflow.coredb.region_db import RegionDB
    found = carrier(rname)
    return found[1] if found else RegionDB.getMaterial(rname)
