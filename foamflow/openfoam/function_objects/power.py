#!/usr/bin/env python
# -*- coding: utf-8 -*-


def _foPowerBase(patches: list[str], rname: str) -> dict:
    """Generate a 'power' function object dictionary for v13.

    v13's power (src/functionObjects/field/power/power.C, read()) reads only
    `factor` (default 1e9) and computes domain power fields (tauUSf, pUSf,
    divPU, stressDDotGradU, ...).  It has no `patches` entry, so `patches`
    is accepted for the registry's call convention and not written
    (R2-fix2 K GG-824).  Entries follow etc/caseDicts/functions/fields/power.
    """
    data = {
        'type': 'power',
        'log': 'true',
        'factor': 1e9,
    }

    if rname:
        data['region'] = rname

    return data


def foPowerReport(patches: list[str], rname: str) -> dict:
    data = _foPowerBase(patches, rname)
    data.update({
        'executeControl': 'onEnd',
        'writeControl': 'onEnd',
    })
    return data


def foPowerMonitor(patches: list[str], rname: str, interval: int) -> dict:
    # The fields are written with the solution (v13 template: writeTime);
    # the object writes no .dat file a chart could read every `interval`.
    data = _foPowerBase(patches, rname)
    data.update({
        'executeControl': 'writeTime',
        'writeControl': 'writeTime',
    })
    return data
