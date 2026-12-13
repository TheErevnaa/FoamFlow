#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.openfoam.function_objects.cadence import monitorCadence


def _foProbesBase(field: str, probeLocation: [float, float, float], rname: str) -> dict:
    data = {
        'type': 'probes',

        'fields': [field],
        'probeLocations': [probeLocation],

        'log': 'false',
    }

    if rname:
        data['region'] = rname

    return data


def foProbesReport(field: str, probeLocation: [float, float, float], rname: str) -> dict:
    data = _foProbesBase(field, probeLocation, rname)
    data.update({
        'executeControl': 'onEnd',

        'writeControl': 'onEnd',
    })

    return data


def foProbesMonitor(field: str, probeLocation: [float, float, float], rname: str, interval: int,
                   writeControl: str = 'timeStep', fixedLocations: bool = True,
                   interpolationScheme: str = 'cell', options: dict | None = None) -> dict:
    data = _foProbesBase(field, probeLocation, rname)
    data.update(monitorCadence(interval, writeControl, options))  # R2-fix3 T GG-688; MA-046
    # R2-fix5 GFOS MA-034: probes.C:282-303 -- fixedLocations defaults true, interpolationScheme cell;
    # a moving-mesh case (incompressibleVoF/sloshingTank2D) writes `fixedLocations false`, and v13 ignores
    # any scheme but cell then (probes.C:297-303), so it is not written.
    if not fixedLocations:
        data['fixedLocations'] = 'false'
    elif interpolationScheme and interpolationScheme != 'cell':
        data['interpolationScheme'] = interpolationScheme

    return data

