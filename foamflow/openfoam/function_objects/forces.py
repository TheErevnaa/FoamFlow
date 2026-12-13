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

