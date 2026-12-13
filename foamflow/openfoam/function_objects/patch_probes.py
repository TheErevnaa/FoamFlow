#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.openfoam.function_objects.cadence import monitorCadence


def _foPatchProbesBase(boundary: str, field: str, probeLocation: [float, float, float], rname: str) -> dict:
    data = {
        'type': 'patchProbes',

        # OpenFOAM 13 patchProbes::read is `dict.lookup("patchName")`: one patch
        # word, not a `patches` list (FATAL "keyword patchName is undefined").
        'patchName': boundary,
        'fields': [field],
        'probeLocations': [probeLocation],

        'log': 'false',
    }

    if rname:
        data['region'] = rname

    return data


def foPatchProbesReport(boundary: str, field: str, probeLocation: [float, float, float], rname: str) -> dict:
    data = _foPatchProbesBase(boundary, field, probeLocation, rname)
    data.update({
        'executeControl': 'onEnd',

        'writeControl': 'onEnd',
    })

    return data


def foPatchProbesMonitor(boundary: str, field: str, probeLocation: [float, float, float], rname: str, interval: int,
                        writeControl: str = 'timeStep', options: dict | None = None,
                        fixedLocations: bool = True) -> dict:
    data = _foPatchProbesBase(boundary, field, probeLocation, rname)
    data.update(monitorCadence(interval, writeControl, options))  # R2-fix3 T GG-688; MA-046
    # FA-A08-1: patchProbes::read ends in probes::read (patchProbes.C:223-226), which reads
    # fixedLocations, default true (probes.C:302); a moving mesh uses it (probes.C:360, :376).
    if not fixedLocations:
        data['fixedLocations'] = 'false'

    return data

