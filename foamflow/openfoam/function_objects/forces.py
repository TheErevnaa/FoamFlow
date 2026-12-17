#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.openfoam.function_objects.cadence import monitorCadence
from foamflow.openfoam.function_objects.monitor_options import applyForcesOptions


def _foForcesBase(boundaries: list[str],
                  cofr: list[float],
                  pRef: float | None,
                  rname: str | None, rho: str | None = None, rhoInf: float | None = None) -> dict:
    data = {
        'type': 'forces',

        'patches': boundaries,
        'CofR': cofr,

        'log': 'false',
    }

    # FU-012: the producer names its own density.  forcesBase defaults `rho`
    # to the field "rho", which a kinematic-pressure module does not register
    # ("Could not find rho"); there it must be `rho rhoInf;` + `rhoInf`.
    # rho=None resolves from the loaded case (case_density.forcesRhoEntries).
    if rho is None:
        from foamflow.openfoam.function_objects.case_density import forcesRhoEntries
        data.update(forcesRhoEntries(rhoInf=rhoInf))
    else:
        data['rho'] = rho
        if rho == 'rhoInf':
            if rhoInf is None:
                from foamflow.openfoam.function_objects.case_density import caseReferenceDensity
                rhoInf = caseReferenceDensity()
            data['rhoInf'] = float(rhoInf)

    if pRef is not None:
        data['pRef'] = pRef

    if rname:
        data['region'] = rname

    return data


def foForcesReport(boundaries: list[str],
                   cofr: list[float],
                   pRef: float | None,
                   rname: str | None,
                   rho: str | None = None,
                   rhoInf: float | None = None) -> dict:
    data = _foForcesBase(boundaries, cofr, pRef, rname, rho=rho, rhoInf=rhoInf)
    data.update({
        'executeControl': 'onEnd',

        'writeControl': 'onEnd',
    })

    return data


def foForcesMonitor(boundaries: list[str],
                    cofr: list[float],
                    pRef: float | None,
                    rname: str | None,
                    interval: int,
                    rho: str | None = None,
                    rhoInf: float | None = None,
                    writeControl: str = 'timeStep',
                    options: dict | None = None) -> dict:
    data = _foForcesBase(boundaries, cofr, pRef, rname, rho=rho, rhoInf=rhoInf)
    data.update(monitorCadence(interval, writeControl, options))  # R2-fix3 T GG-688; MA-046
    applyForcesOptions(data, options)  # R2-fix5 GFOS MA-048

    return data



# D-FMPH (r1119-b). v13 forcesBase reads `phase` (optional) and then looks up
# p, U and rho as groupName(<name>, phase) (forcesBase.C:658-680), and stops
# "Could not find U, p" when they are absent (forcesBase.C:180-190). A
# multiphaseEuler region registers no plain `U`: each phase has U.<phase> and
# rho.<phase>, and the pressure p is shared. So a force or forceCoeffs object on
# such a region names the phase it integrates (its alpha.<phase> weights the
# surface force, forcesBase.C:370-410) and `p p;`. The phase is the monitor's
# Advanced "Phase" choice; Automatic is the region's continuous (primary)
# phase, the first entry of its phaseProperties `phases` list.
def multiphaseForcePhases(rname) -> list[str]:
    """The phases a force monitor on region `rname` can name: the region's
    phases when it runs multiphaseEuler, else [] (the entry needs none)."""
    try:
        from foamflow.openfoam.solver import findSolver
        cmd = findSolver(rname or '')
        if not cmd or cmd.solver_module != 'multiphaseEuler':
            return []
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.coredb.region_db import RegionDB
        mids = [RegionDB.getMaterial(rname or '')] + list(RegionDB.getSecondaryMaterials(rname or ''))
        return [MaterialDB.getOpenfoamName(mid) for mid in mids if mid]
    except Exception:                                           # noqa: BLE001  no case loaded
        import logging
        logging.getLogger(__name__).debug('force monitor phases: region %r not read', rname, exc_info=True)
        return []


def applyMultiphaseForces(data: dict, rname, phase: str = '', phases: list[str] | None = None) -> dict:
    """Add `phase`, `p` and `rho` to a forces / forceCoeffs entry on a
    multiphaseEuler region; leave every other entry as it is."""
    if not isinstance(data, dict) or str(data.get('directForceDensity', '')).lower() in ('true', 'yes', 'on'):
        return data      # directForceDensity reads fD only (forcesBase.C:650-653)
    phases = multiphaseForcePhases(rname) if phases is None else phases
    if not phases:
        return data
    phase = str(phase or '').strip()
    if phase and phase not in phases:
        from foamflow.openfoam.generation_report import GenerationReport
        GenerationReport.current().warn(
            f'The force monitor phase "{phase}" is not a phase of this case ({", ".join(phases)}); '
            f'the forces are written for "{phases[0]}". Choose the phase again in the monitor\'s Advanced group.')
        phase = ''
    phase = phase or phases[0]
    data['phase'] = phase
    data['p'] = 'p'                    # shared pressure, not p.<phase>
    data['rho'] = f'rho.{phase}'       # the phase thermo's rho (BasicThermo phasePropertyName)
    if data.get('type') == 'forces':
        data.pop('rhoInf', None)       # read only with `rho rhoInf`; forceCoeffs keeps it for the coefficients
    return data
