# -*- coding: utf-8 -*-
"""FF-1119l: gamma of the non-reflecting (waveTransmissive) boundary, Automatic or typed.

v13 waveTransmissive requires ``gamma``, the ratio of specific heats Cp/Cv
(waveTransmissiveFvPatchField.H:54, read with no default at .C:46), and uses
it only for the wave speed ``phip/magSf + sqrt(gamma/psi)`` (.C:109-110).
v13 states no bound; physically Cv = Cp - R, so Cp/Cv > 1 for every gas, and
a typed value <= 1 is refused with that reason.

Two optional leaves sit beside the switch that turns the condition on
(``pressureOutlet`` for the outlet, ``velocityInlet`` / ``flowRateInlet``
beside ``pressureTreatment`` for the inlet):

* ``waveGammaAutomatic`` -- absent or ``true``: FoamFlow writes Cp/Cv of the
  region gas (``derived``); ``false``: the typed value is written.
* ``waveGamma`` -- the typed value, kept while Automatic is ticked so that
  unticking brings it back.

Old projects have neither leaf, so they open with Automatic ticked.
"""
from __future__ import annotations

from typing import Optional, Tuple

AUTO_LEAF = 'waveGammaAutomatic'
GAMMA_LEAF = 'waveGamma'
CITATION = 'waveTransmissiveFvPatchField.H:54, .C:46, .C:109-110'

TEXTS = {
    'label': 'Ratio of specific heats gamma (Cp/Cv)',
    'number': 'Ratio of specific heats gamma (Cp/Cv): a number is needed. Type a number greater than 1, '
              'or tick Automatic to use Cp/Cv of the gas.',
    'not_above_one': 'Ratio of specific heats gamma (Cp/Cv) must be greater than 1: Cv = Cp - R, so Cp/Cv > 1 '
                     'for every gas (OpenFOAM 13 uses it for the wave speed sqrt(gamma/psi), '
                     + CITATION + '). Type a value greater than 1 (air 1.4), or tick Automatic.',
}


def typed_text(text, automatic: bool, texts: Optional[dict] = None) -> str:
    """The typed gamma as stored (stripped). Checked only when Automatic is clear; ValueError with
    the reason and what makes the value accepted."""
    t = {**TEXTS, **(texts or {})}
    text = '' if text is None else str(text).strip()
    if automatic and not text:
        return ''
    try:
        value = float(text)
    except ValueError:
        if automatic:
            return ''                 # a stale non-number under Automatic is dropped, never written
        raise ValueError(t['number'])
    if value != value or value in (float('inf'), float('-inf')):
        raise ValueError(t['number'])
    if value <= 1.0:
        if automatic:
            return ''
        raise ValueError(t['not_above_one'])
    return text


def stored(db, base: str) -> Tuple[bool, str]:
    """(automatic, typed text) of the element ``base`` (absent flag = Automatic)."""
    def get(tag):
        path = f'{base}/{tag}'
        try:
            return (db.getValue(path) or '').strip() if db.exists(path) else ''
        except LookupError:
            return ''
    return get(AUTO_LEAF) != 'false', get(GAMMA_LEAF)


def derived(db, bxpath: str, mid, temperature: float) -> float:
    """Cp/Cv of the region gas at ``temperature`` (the boundary's species composition):
    Cp / (Cp - R/W), the writer's long-standing Automatic value."""
    from foamflow.base.material.material import UNIVERSAL_GAS_CONSTANT
    from foamflow.coredb.material_db import MaterialDB
    materials = MaterialDB.getMaterialComposition(bxpath + '/species', mid)
    cp = db.getSpecificHeat(materials, temperature)
    mw = db.getMolecularWeight(materials)
    return cp / (cp - UNIVERSAL_GAS_CONSTANT / mw)


def outlet_temperature(db, bxpath: str) -> float:
    """The temperature the outlet's Automatic gamma is taken at: the backflow total temperature
    when Calculate Backflow is on, else 300 K (p.py / u.py, unchanged)."""
    po = bxpath + '/pressureOutlet'
    try:
        if db.getValue(po + '/calculatedBackflow') == 'true':
            return float(db.getValue(po + '/backflowTotalTemperature'))
    except (LookupError, TypeError, ValueError):
        pass
    return 300.0


def inlet_temperature(db, bxpath: str) -> float:
    """The temperature the inlet's Automatic gamma is taken at: the constant inlet temperature,
    else 300 K (p.py, unchanged)."""
    path = bxpath + '/temperature/constant'
    try:
        if db.exists(path):
            return float(db.getValue(path))
    except (LookupError, TypeError, ValueError):
        pass
    return 300.0


def written(db, base: str, bxpath: str, mid, temperature: float):
    """The gamma the writer puts in the file: the typed text when Automatic is clear and a
    valid value is stored, else the derived Cp/Cv."""
    automatic, typed = stored(db, base)
    if not automatic and typed:
        return typed_text(typed, False)
    return derived(db, bxpath, mid, temperature)


def derived_text(bxpath: str, inlet: bool) -> str:
    """The Automatic value as the window shows it (read-only), '' when it cannot be worked out
    (no gas material yet): the writer's rule at the boundary's temperature."""
    import re
    try:
        from foamflow.coredb.boundary_db import BoundaryDB
        from foamflow.coredb.coredb_reader import CoreDBReader
        from foamflow.coredb.region_db import RegionDB
        bcid = re.search(r'@bcid="?(\d+)', bxpath).group(1)
        mid = RegionDB.getMaterial(BoundaryDB.getBoundaryRegion(bcid))
        db = CoreDBReader()
        t = inlet_temperature(db, bxpath) if inlet else outlet_temperature(db, bxpath)
        return f'{derived(db, bxpath, mid, t):.6g}'
    except Exception:                                   # noqa: BLE001 - a display value only
        return ''


def steps(db, base: str, automatic: bool, typed: str, field_auto: str, field_gamma: str) -> list:
    """Create-or-set the two leaves under ``base`` (the store places them by the schema order).
    The typed text is checked first (ValueError)."""
    from foamflow.commands.boundary import _bsteps
    typed = typed_text(typed, automatic)
    out = []
    for tag, text, field in ((AUTO_LEAF, 'true' if automatic else 'false', field_auto),
                             (GAMMA_LEAF, typed, field_gamma)):
        path = f'{base}/{tag}'
        if not db.exists(path):
            if (tag == GAMMA_LEAF and text == '') or (tag == AUTO_LEAF and automatic):
                continue              # absent = Automatic / nothing typed: old projects stay as they were
            out.append(_bsteps.add(base, f'<{tag} xmlns="https://foamflow.org">{text}</{tag}>', field))
        else:
            out.append(_bsteps.setNoted(path, text, field, None))
    return out


__all__ = ['AUTO_LEAF', 'GAMMA_LEAF', 'TEXTS', 'typed_text', 'stored', 'derived', 'outlet_temperature',
           'inlet_temperature', 'written', 'derived_text', 'steps']
