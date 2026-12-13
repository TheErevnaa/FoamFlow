# -*- coding: utf-8 -*-
"""Optional per-material thermo leaves the thermophysical writers share.

Kept out of thermophysical_properties.py so adding them moves none of that
file's cited lines.
"""


def explicitPrandtl(db, path):
    """GG-177: the Pr typed for constant transport (`transport/prandtlNumber`),
    or None when absent/blank/non-positive (the Cp*mu/kappa derivation applies)."""
    xp = path + '/transport/prandtlNumber'
    try:
        raw = (db.getValue(xp) or '').strip() if db.exists(xp) else ''
        value = float(raw) if raw else 0.0
    except (LookupError, TypeError, ValueError):
        return None
    return value if value > 0.0 else None


def mixtureElements(db, path):
    """GG-173/GG-329: the per-specie `elements {}` block (v13
    multicomponentMixture.C:79-94), or None when none was stored."""
    xp = path + '/elements'
    try:
        tokens = (db.getValue(xp) or '').split() if db.exists(xp) else []
    except LookupError:
        return None
    out = {el: n for el, n in zip(tokens[0::2], tokens[1::2])}
    return out or None


def elementsEntry(db, path):
    """`{'elements': {...}}` or `{}`; splat into a specie dictionary literal."""
    elements = mixtureElements(db, path)
    return {'elements': elements} if elements else {}


def elementsRefusal(text) -> str:
    """FA-RL6-1: why an Elements entry cannot be saved ('' = fine). The
    entry is `element count` pairs; each count is a label
    (multicomponentMixture.C:91 lookupOrDefault<label>)."""
    toks = str(text or '').split()
    if not toks:
        return ''
    if len(toks) % 2:
        return 'Elements must be pairs of an element and a whole number, e.g. C 1 H 4.'
    for el, n in zip(toks[0::2], toks[1::2]):
        if not el[:1].isalpha() or not n.isdigit():
            return ('Elements must be pairs of an element and a whole number, '
                    'e.g. C 1 H 4 (got "%s %s").' % (el, n))
    return ''


def speciesWithoutElements(db) -> list:
    """FA-RL6-1: names of the species of every mixture a region uses that
    carry no `elements {}` block (DAC needs them all, DAC.C:120-123)."""
    from foamflow.base.material.material import MaterialType
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    missing = []
    for rname in db.getRegions():
        for mid in [RegionDB.getMaterial(rname)] + RegionDB.getSecondaryMaterials(rname):
            if not mid or MaterialDB.getType(mid) != MaterialType.MIXTURE:
                continue
            for sid, name in MaterialDB.getSpecies(mid).items():
                if not mixtureElements(db, MaterialDB.getXPath(sid)) and name not in missing:
                    missing.append(name)
    return missing
