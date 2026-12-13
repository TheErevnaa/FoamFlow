# -*- coding: utf-8 -*-
"""The CoreDB material's ``phaseChange/solidLiquid`` block (PCM plan 5.3).

    sl = readSolidLiquid(db, mid)                 # phase_change.SolidLiquid | None
    writeSolidLiquid(db, mid, sl)                 # inside ``with coredb.CoreDB() as db:``
    removeSolidLiquid(db, mid)
    defaults = referenceDefaults(db, mid)         # rhoRef, beta, Tref, CpRef (plan 5.4)

The Solidification page reads the block from the material assigned to the region, never from a separately
chosen material; its Tsol / Tliq / L fields are per-entry overrides and never write back here.

Provenance in the element: ``origin`` (library | user), ``grade`` ("Tsolidus=reference;Tliquidus=reference;
latentHeatFusion=reference"; a value typed in the dialog is ``user``), ``references`` ("Tsolidus=a,b;..."; a
typed value has none, and the page shows that).
"""
from __future__ import annotations

from xml.sax.saxutils import escape

from foamflow.base.material.library import phase_change as PC
from foamflow.coredb.material_db import MaterialDB

NS = 'https://foamflow.org'
BASE = '/phaseChange/solidLiquid'


def _fmt(v) -> str:
    return f'{float(v):.9g}'


def solidLiquidXML(sl: 'PC.SolidLiquid') -> str:
    """The ``<phaseChange>`` element for ``sl`` (raises PhaseChangeError if a value is not valid)."""
    err = PC.problems(sl)
    if err:
        raise PC.PhaseChangeError('; '.join(err))
    kids = []
    for prop in PC.PROPS:
        v = getattr(sl, prop)
        if v is not None:
            kids.append(f'<{prop}>{_fmt(v)}</{prop}>')
    solid = ''.join(f'<{k}>{_fmt(v)}</{k}>' for k, v in sl.solid.items() if k in ('rho', 'cp', 'kappa') and v)
    if solid:
        kids.append(f'<solid>{solid}</solid>')
    kids.append(f'<origin>{PC.ORIGIN_USER if sl.origin == PC.ORIGIN_USER else PC.ORIGIN_LIBRARY}</origin>')
    grade = ';'.join(f'{p}={sl.quality[p]}' for p in PC.PROPS if sl.quality.get(p))
    if grade:
        kids.append(f'<grade>{escape(grade)}</grade>')
    refs = ';'.join(f'{p}={",".join(sl.references[p])}' for p in PC.PROPS if sl.references.get(p))
    if refs:
        kids.append(f'<references>{escape(refs)}</references>')
    if sl.notes:
        kids.append(f'<notes>{escape(sl.notes)}</notes>')
    return f'<phaseChange xmlns="{NS}"><solidLiquid>{"".join(kids)}</solidLiquid></phaseChange>'


def hasSolidLiquid(db, mid: str) -> bool:
    return db.exists(MaterialDB.getXPath(mid) + BASE)


def removeSolidLiquid(db, mid: str) -> bool:
    xpath = MaterialDB.getXPath(mid) + '/phaseChange'
    if db.exists(xpath):
        db.removeElement(xpath)
        return True
    return False


def writeSolidLiquid(db, mid: str, sl: 'PC.SolidLiquid') -> None:
    """Replace the material's block with ``sl``. The caller holds the transaction."""
    xml = solidLiquidXML(sl)
    xpath = MaterialDB.getXPath(mid)
    removeSolidLiquid(db, mid)
    db.addElementFromString(xpath, xml)


def writeSolidLiquidAt(db, xpath: str, sl: 'PC.SolidLiquid') -> None:
    """Same, for a material addressed by its xpath (Add to case builds the element before the id is a MaterialDB id)."""
    xml = solidLiquidXML(sl)
    if db.exists(xpath + '/phaseChange'):
        db.removeElement(xpath + '/phaseChange')
    db.addElementFromString(xpath, xml)


def _kv(text: str) -> dict:
    out = {}
    for part in (text or '').split(';'):
        if '=' in part:
            k, v = part.split('=', 1)
            out[k.strip()] = v.strip()
    return out


def readSolidLiquid(db, mid: str) -> 'PC.SolidLiquid | None':
    """The block as :class:`phase_change.SolidLiquid` (None when the material has none)."""
    xpath = MaterialDB.getXPath(mid) + BASE
    if not db.exists(xpath):
        return None

    def num(sub):
        try:
            if db.exists(xpath + sub):
                v = float(db.getValue(xpath + sub))
                return v if v == v else None
        except (LookupError, ValueError, TypeError):
            pass
        return None

    def text(sub):
        try:
            return (db.getValue(xpath + sub) or '').strip() if db.exists(xpath + sub) else ''
        except (LookupError, TypeError):
            return ''

    sl = PC.SolidLiquid(Tsolidus=num('/Tsolidus'), Tliquidus=num('/Tliquidus'), latentHeatFusion=num('/latentHeatFusion'),
                        origin=text('/origin') or PC.ORIGIN_USER, notes=text('/notes'))
    sl.solid = {k: v for k, v in ((k, num('/solid/' + k)) for k in ('rho', 'cp', 'kappa')) if v}
    for prop, g in _kv(text('/grade')).items():
        sl.quality[prop] = g
    for prop, keys in _kv(text('/references')).items():
        sl.references[prop] = [k for k in keys.split(',') if k]
    for prop in PC.PROPS:
        if getattr(sl, prop) is not None and not sl.quality.get(prop):
            sl.quality[prop] = PC.USER_GRADE
    return sl


def graded_for_edit(before: 'PC.SolidLiquid | None', typed: dict, solid: dict | None = None) -> 'PC.SolidLiquid':
    """``before`` with the values in ``typed`` ({prop: float | None}) applied: a value that changed is graded
    ``user`` and loses its citation; unchanged ones keep theirs. ``origin`` stays ``library`` while any library
    value is left."""
    import math
    sl = PC.SolidLiquid(**{k: getattr(before, k) for k in ('kind', 'entry_id', 'notes')}) if before else PC.SolidLiquid()
    sl.cautions = list(before.cautions) if before else []
    sl.solid = dict(before.solid) if before else {}
    sl.references = {k: list(v) for k, v in (before.references.items() if before else [])}
    sl.quality = dict(before.quality) if before else {}
    keep_library = False
    for prop in PC.PROPS:
        new = typed.get(prop)
        old = getattr(before, prop) if before else None
        setattr(sl, prop, new)
        if new is None:
            sl.references.pop(prop, None)
            sl.quality.pop(prop, None)
        elif old is not None and math.isclose(old, new, rel_tol=1e-9, abs_tol=1e-12):
            if sl.quality.get(prop) not in (None, PC.USER_GRADE):
                keep_library = True
        else:
            sl.references.pop(prop, None)
            sl.quality[prop] = PC.USER_GRADE
    if solid is not None:
        sl.solid = {k: v for k, v in solid.items() if v}
    sl.origin = PC.ORIGIN_LIBRARY if keep_library else PC.ORIGIN_USER
    return sl


# ------------------------------------------------------------------------------------ plan 5.4 defaults

def _floats(text, n):
    try:
        v = [float(t) for t in str(text or '').split()]
    except ValueError:
        return None
    return (v + [0.0] * n)[:n] if v else None


def referenceDefaults(db, mid: str, *, beta: float | None = None) -> dict:
    """``rhoRef``, ``beta``, ``Tref``, ``CpRef`` for the model defaults (plan 5.4) from the material's block and
    its chosen density / specific-heat models. ``beta`` overrides; else the library's ``derived.liquid.beta`` of the
    entry named by ``libraryOrigin``, else the density slope of a polynomial. None where it cannot be derived."""
    sl = readSolidLiquid(db, mid)
    if sl is None:
        return {'rhoRef': None, 'beta': None, 'Tref': None, 'CpRef': None}
    xpath = MaterialDB.getXPath(mid)

    def get(sub, default=''):
        try:
            return db.getValue(xpath + sub) if db.exists(xpath + sub) else default
        except LookupError:
            return default

    def f(text):
        try:
            return float(str(text).strip())
        except ValueError:
            return None

    spec = get('/density/specification', 'constant') or 'constant'
    bous = None
    rho_at = None
    if spec == 'boussinesq':
        bous = {k: f(get(f'/density/boussinesq/{k}')) for k in ('rho0', 'T0', 'beta')}
    elif spec == 'polynomial':
        c = _floats(get('/density/polynomial'), 8)
        if c:
            rho_at = lambda T: sum(ci * T ** i for i, ci in enumerate(c))      # noqa: E731
            if beta is None:
                T = sl.Tliquidus
                r = rho_at(T) if T else 0
                if T and r:
                    beta = -sum(i * ci * T ** (i - 1) for i, ci in enumerate(c) if i) / r
    else:
        rho = f(get('/density/constant'))
        if rho:
            rho_at = lambda T: rho                                                # noqa: E731
    cp_at = None
    cspec = get('/specificHeat/specification', 'constant') or 'constant'
    if cspec == 'constant':
        cp = f(get('/specificHeat/constant'))
        if cp:
            cp_at = lambda T: cp                                                  # noqa: E731
    elif cspec == 'polynomial':
        c = _floats(get('/specificHeat/polynomial'), 8)
        if c:
            cp_at = lambda T: sum(ci * T ** i for i, ci in enumerate(c))          # noqa: E731
    if beta is None:
        beta = _library_beta(db, xpath)
    return PC.reference_defaults(sl, rho_boussinesq=bous, rho_at=rho_at, beta=beta, cp_at=cp_at)


def _library_beta(db, xpath):
    """``derived.liquid.beta`` of the library entry the material came from (None if it has none)."""
    try:
        from foamflow.base.material import case_library
        from foamflow.base.material.library import default_catalog
        entry = case_library.originEntry(default_catalog(), case_library.readLibraryOrigin(db, xpath))
        state = entry.state('liquid') if entry is not None else None
        v = (state or {}).get('beta')
        return float(v) if v else None
    except Exception:           # noqa: BLE001 - a stale origin must not break the defaults
        return None
