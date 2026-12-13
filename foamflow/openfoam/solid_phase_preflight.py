# -*- coding: utf-8 -*-
"""P1-05 (GUI deep audit 2026-11-13): the solid material a Solid Thermal
Equilibrium cell zone names must resolve before anything is written.

The v13 ``solidThermalEquilibrium`` fvModel builds a solid thermo for its named
``solidPhase`` and reads ``constant/physicalProperties.<phase>`` and
``0/T.<phase>``. FoamFlow writes physicalProperties.<phase> from the solid
material whose name is the phase. When no such solid material existed, the
generator logged a warning and still wrote the model and ``T.<phase>``: a case
the solver refuses at start-up. The rule here is the one the writer uses
(``CaseGenerator._appendSolidPhasePhysicalProperties``): a material whose name
is the phase and whose phase is SOLID.
"""
from __future__ import annotations

from typing import List, Optional

from PySide6.QtCore import QCoreApplication

DEFAULT_PHASE = 'solid'


def resolveSolidPhaseMaterial(phase: str) -> Optional[str]:
    """The material id of the solid material named ``phase``, or None."""
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.base.material.material import Phase
    for m in MaterialDB.getMaterials():
        mid, name = str(m[0]), str(m[1])
        if name == phase and MaterialDB.getPhase(mid) == Phase.SOLID:
            return mid
    return None


def solidPhaseNames() -> List[str]:
    """Names of the solid materials, for the dialog's suggestions and messages."""
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.base.material.material import Phase
    names = []
    for m in MaterialDB.getMaterials():
        mid, name = str(m[0]), str(m[1])
        if MaterialDB.getPhase(mid) == Phase.SOLID:
            names.append(name)
    return names


def unresolvedSolidPhaseMessage(zone: str, region: str, phase: str) -> str:
    solids = solidPhaseNames()
    where = (QCoreApplication.translate('SolidPhasePreflight', 'Cell zone "{0}" in region "{1}"').format(zone, region)
             if region else QCoreApplication.translate('SolidPhasePreflight', 'Cell zone "{0}"').format(zone))
    message = QCoreApplication.translate(
        'SolidPhasePreflight',
        '{0}: Solid Thermal Equilibrium names the solid phase "{1}", but there is no solid '
        'material named "{1}", so constant/physicalProperties.{1} cannot be written. Add a '
        'solid material named "{1}" on the Materials page, or choose an existing solid material.'
    ).format(where, phase)
    if solids:
        message += ' ' + QCoreApplication.translate(
            'SolidPhasePreflight', 'Solid materials in this case: {0}.').format(', '.join(solids))
    return message


def zoneSolidPhaseError(zone: str, region: str, enabled: bool, phase: str) -> Optional[str]:
    if not enabled:
        return None
    phase = phase or DEFAULT_PHASE   # the writer's own default, unstripped
    if resolveSolidPhaseMaterial(phase) is not None:
        return None
    return unresolvedSolidPhaseMessage(zone, region, phase)


def solidPhaseMaterialErrors(db) -> List[str]:
    """Writer preflight: one sentence per enabled zone whose solid phase does not resolve."""
    from foamflow.coredb.cell_zone_db import CellZoneDB
    errors = []
    for rname in db.getRegions():
        for czid, czname in db.getCellZones(rname):
            equilibrium = CellZoneDB.getConstantFvModels(czid, db).get('solidThermalEquilibrium') or {}
            error = zoneSolidPhaseError(czname, rname, bool(equilibrium.get('enabled')),
                                        equilibrium.get('solidPhase') or '')
            if error:
                errors.append(error)
            elif equilibrium.get('enabled'):
                error = _alphaFileError(db, czname, rname, equilibrium.get('solidPhase') or DEFAULT_PHASE)
                if error:
                    errors.append(error)
    return errors


def _alphaFileError(db, zone: str, region: str, phase: str) -> Optional[str]:
    """FA-A04-9: solidThermalEquilibrium.C:63-85 reads constant/alpha.<solidPhase>
    MUST_READ. FoamFlow writes alpha.<phase> only for a Volume Blockage phase
    (alpha_blockage.alphaBlockageFiles), so the phase must be one of those."""
    from foamflow.openfoam.constant.alpha_blockage import blockagePhaseFractions
    if phase in blockagePhaseFractions(db, region):
        return None
    where = (QCoreApplication.translate('SolidPhasePreflight', 'Cell zone "{0}" in region "{1}"').format(zone, region)
             if region else QCoreApplication.translate('SolidPhasePreflight', 'Cell zone "{0}"').format(zone))
    return QCoreApplication.translate(
        'SolidPhasePreflight',
        '{0}: Solid Thermal Equilibrium reads the solid volume fraction constant/alpha.{1}, which is '
        'written only for a Volume Blockage of phase "{1}". Add a Volume Blockage with phase "{1}" '
        'in this region, or name the phase of an existing blockage.').format(where, phase)
