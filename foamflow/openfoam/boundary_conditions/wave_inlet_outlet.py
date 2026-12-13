#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""D9 GAP-V03-58: phase fractions and scalars at a Wave inlet (v13 waveInletOutlet).

src/waves/derivedFvPatchFields/waveInletOutlet/waveInletOutletFvPatchField.H:27-50:
an inlet-outlet condition whose inlet value differs on either side of the wave
interface, the wave taken from the case's waveSuperposition. Both
``inletValueAbove`` and ``inletValueBelow`` are read with no default
(waveInletOutletFvPatchField.C:45-60), so both are always written. Like the
other wave conditions it lives in libwaves (the wave tutorials load it per patch,
incompressibleVoF/wave/0/alpha.water.orig `libs ("libwaves.so")`).

The v13 wave tutorials (incompressibleVoF/wave, wave3D, DTCHullWave,
floatingObjectWaves) write the wave liquid fraction as waveAlpha, which stays
the default. A Wave patch may instead give each phase fraction its own value
above and below the wave. A user scalar at a Wave patch is always
waveInletOutlet: until the user sets values, above and below both take the
patch's stored scalar value (before this the scalar had no entry there at all).

Stored under ``<boundary>/waveInletOutlet``.
"""
from __future__ import annotations

ELEMENT = '/waveInletOutlet'
WAVE_ALPHA = 'waveAlpha'
INLET_OUTLET = 'inletOutlet'
LIBS = ['"libwaves.so"']


def _get(db, path, default=None):
    try:
        if db.exists(path):
            v = db.getValue(path)
            if v is not None and str(v).strip() != '':
                return str(v).strip()
    except (LookupError, ValueError):
        pass
    return default


def phase_mode(db, xpath) -> str:
    return INLET_OUTLET if _get(db, xpath + ELEMENT + '/phaseFractionMode') == INLET_OUTLET else WAVE_ALPHA


def phase_values(db, xpath, mid):
    """(above, below) of phase ``mid``, or None."""
    base = f'{xpath}{ELEMENT}/phase[material="{mid}"]'
    above, below = _get(db, base + '/above'), _get(db, base + '/below')
    if above is None or below is None:
        return None
    return above, below


def scalar_values(db, xpath, scalar_id):
    base = f'{xpath}{ELEMENT}/scalar[scalarID="{scalar_id}"]'
    above, below = _get(db, base + '/above'), _get(db, base + '/below')
    if above is None or below is None:
        return None
    return above, below


def entry(above, below):
    return {'type': 'waveInletOutlet', 'libs': LIBS,
            'inletValueAbove': above, 'inletValueBelow': below}


def phase_bc(db, xpath, mid):
    """waveInletOutlet for phase ``mid`` when the patch is set so, else None (waveAlpha)."""
    if phase_mode(db, xpath) != INLET_OUTLET:
        return None
    values = phase_values(db, xpath, mid)
    return entry(*values) if values is not None else None


def scalar_bc(db, xpath, scalar_id, value):
    values = scalar_values(db, xpath, scalar_id)
    if values is None:
        values = (value, value)
    return entry(*values)


def write(db, xpath, mode: str, phases: dict, scalars: dict):
    """Save the block. ``phases``/``scalars`` map an id to (above, below).

    ``db`` is an open CoreDB transaction.
    """
    path = xpath + ELEMENT
    rows = [f'<phaseFractionMode>{mode}</phaseFractionMode>']
    rows += [f'<phase><material>{mid}</material><above>{a}</above><below>{b}</below></phase>'
             for mid, (a, b) in phases.items()]
    rows += [f'<scalar><scalarID>{sid}</scalarID><above>{a}</above><below>{b}</below></scalar>'
             for sid, (a, b) in scalars.items()]
    if db.exists(path):
        db.removeElement(path)
    db.addElementFromString(xpath, '<waveInletOutlet xmlns="https://foamflow.org">' + ''.join(rows)
                            + '</waveInletOutlet>')
