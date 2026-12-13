# -*- coding: utf-8 -*-
"""FF-0443 (D-TURB-5): the coefficients of the LES delta (length-scale) sub-dictionaries.

OpenFOAM 13 (src/MomentumTransportModels/momentumTransportModels/LES/LESdeltas) reads:

* cubeRootVol  ``cubeRootVolCoeffs/deltaCoeff`` (default 1; cubeRootVolDelta.C:94-96)
* maxDeltaxyz  ``maxDeltaxyzCoeffs/deltaCoeff`` (default 1; maxDeltaxyz.C:105-107)
* vanDriest    ``vanDriestCoeffs``: the inner geometric ``delta`` and its coeffs (LESdelta::New on the
  sub-dict, vanDriestDelta.C:120-126), ``Aplus`` 26, ``Cdelta`` 0.158, ``calcInterval`` 1
  (vanDriestDelta.C:129-150), and ``kappa`` 0.41 from the LES dict itself (vanDriestDelta.C:128)
* smooth       ``smoothCoeffs``: the inner ``delta`` (smoothDelta.C:155-161), ``maxDeltaRatio``
  (required, smoothDelta.C:165)
* Prandtl      ``PrandtlCoeffs``: the inner ``delta`` (PrandtlDelta.C:65-71), ``Cdelta`` 0.158
  (PrandtlDelta.C:74-80), and ``kappa`` 0.41 from the LES dict (PrandtlDelta.C:73)
* IDDESDelta   ``IDDESDeltaCoeffs/Cw`` (default 0.15; IDDESDelta.C:143-148)

The store holds a value only when the user set one: ``/models/turbulenceModels/LES/deltaCoeffs/
<delta>_<name>``. An absent leaf writes what the writer wrote before (``written``), or nothing when
the writer left the key to the v13 default (``written`` None).
"""
from __future__ import annotations

from foamflow.coredb import coredb

XPATH = '/models/turbulenceModels/LES/deltaCoeffs'
INNER_DELTAS = ('cubeRootVol', 'maxDeltaxyz')      # the geometric deltas a wrapping delta takes

# delta: ((name, type, v13 default, what the writer writes when unset or None), ...)
SPECS = {
    'cubeRootVol': (('deltaCoeff', 'float', '1', '1'),),
    'maxDeltaxyz': (('deltaCoeff', 'float', '1', None),),
    'vanDriest': (('delta', 'choice', 'cubeRootVol', 'cubeRootVol'),
                  ('deltaCoeff', 'float', '1', '2.0'),
                  ('Aplus', 'float', '26', '26'),
                  ('Cdelta', 'float', '0.158', '0.158'),
                  ('calcInterval', 'int', '1', '1'),
                  ('kappa', 'float', '0.41', None)),
    'smooth': (('delta', 'choice', 'cubeRootVol', 'cubeRootVol'),
               ('deltaCoeff', 'float', '1', '1'),
               ('maxDeltaRatio', 'float', None, '1.1')),
    'Prandtl': (('delta', 'choice', 'cubeRootVol', 'cubeRootVol'),
                ('deltaCoeff', 'float', '1', '1'),
                ('Cdelta', 'float', '0.158', '0.158'),
                ('kappa', 'float', '0.41', '0.41')),
    'IDDESDelta': (('Cw', 'float', '0.15', None),),
}


def leaf(delta: str, name: str) -> str:
    return f'{delta}_{name}'


def info() -> dict:
    """{delta: {name: {type, default, written, choices}}} as plain JSON."""
    return {delta: {name: {'type': kind, 'default': default, 'written': written,
                           'choices': list(INNER_DELTAS) if kind == 'choice' else []}
                    for name, kind, default, written in spec}
            for delta, spec in SPECS.items()}


def problem(delta: str, name: str, text: str) -> str:
    """'' when ``text`` is a value the key takes ('' = unset), else why not."""
    text = (text or '').strip()
    if not text:
        return ''
    kind = {n: k for n, k, _d, _w in SPECS[delta]}[name]
    if kind == 'choice':
        return '' if text in INNER_DELTAS else f'{name} must be one of {", ".join(INNER_DELTAS)}, not {text!r}'
    try:
        value = int(text) if kind == 'int' else float(text)
    except ValueError:
        return f'{name} must be {"an integer" if kind == "int" else "a number"}, not {text!r}'
    if not value > 0:
        return f'{name} must be greater than 0'
    return ''


def get(db=None) -> dict:
    """{delta: {name: stored text or ''}}."""
    db = db or coredb.CoreDB()
    out = {}
    for delta, spec in SPECS.items():
        out[delta] = {}
        for name, *_rest in spec:
            xp = f'{XPATH}/{leaf(delta, name)}'
            value = db.getValue(xp) if db.exists(xp) else None
            out[delta][name] = str(value).strip() if value is not None else ''
    return out


def set_value(db, delta: str, name: str, text: str) -> None:
    """Store ``text`` ('' removes the leaf, so the writer writes its default again)."""
    text = (text or '').strip()
    xp = f'{XPATH}/{leaf(delta, name)}'
    if not text:
        if db.exists(xp):
            db.removeElement(xp)
        return
    if db.exists(xp):
        if db.getValue(xp) != text:
            db.setValue(xp, text)
        return
    if not db.exists(XPATH):
        db.addElementFromString(XPATH.rsplit('/', 1)[0], '<deltaCoeffs xmlns="https://foamflow.org"/>')
    db.addElementFromString(XPATH, f'<{leaf(delta, name)} xmlns="https://foamflow.org">{text}</{leaf(delta, name)}>')


def apply_to_les_dict(les: dict, delta: str, stored: dict) -> None:
    """Overlay the stored values on the LES dict the writer built for ``delta``. Nothing stored
    leaves the dict as it was, so an unchanged project writes what it wrote before."""
    stored = {k: v for k, v in (stored or {}).items() if v}
    if not stored:
        return
    if delta in ('cubeRootVol', 'maxDeltaxyz', 'IDDESDelta'):
        block = les.setdefault(f'{delta}Coeffs', {})
        for name, value in stored.items():
            block[name] = value
        return
    block = les.get(f'{delta}Coeffs')
    if block is None:
        return
    inner = stored.get('delta', block.get('delta', 'cubeRootVol'))
    old = block.get('delta', 'cubeRootVol')
    if inner != old:                              # rebuild in place, keeping the key order
        rebuilt = {}
        for key, value in block.items():
            if key == 'delta':
                rebuilt['delta'] = inner
            elif key == f'{old}Coeffs':
                rebuilt[f'{inner}Coeffs'] = value
            else:
                rebuilt[key] = value
        block.clear()
        block.update(rebuilt)
    if 'deltaCoeff' in stored:
        block.setdefault(f'{inner}Coeffs', {})['deltaCoeff'] = stored['deltaCoeff']
    for name, value in stored.items():
        if name in ('delta', 'deltaCoeff'):
            continue
        if name == 'kappa':                       # read from the LES dict itself
            les['kappa'] = value
        else:
            block[name] = value
