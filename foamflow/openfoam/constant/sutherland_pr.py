# -*- coding: utf-8 -*-
"""FF-0989 (R11.14 lane B): the Prandtl number of a Sutherland transport.

OpenFOAM 13 ``sutherlandTransport`` itself reads only As and Ts
(src/thermophysicalModels/specie/transport/sutherland/sutherlandTransport.C:44-53),
which is why FA-RG2-5 dropped Pr. Its one v13 reader is the wall condition
``smoluchowskiJumpT`` (applications/modules/shockFluid/derivedFvPatchFields/T/
smoluchowskiJumpTFvPatchScalarField.C:157-166): it looks up
``mixture/transport/Pr`` in ``physicalProperties`` with ``lookup`` (mandatory,
no default), so a shockFluid case with such a wall stops at iteration 1 without
it (biconic25-55Run35; the v13 tutorial writes ``Pr 0.72`` next to As and Ts).

So: the Pr the user typed is written whenever it is set; no Pr is invented; a
case with a ``smoluchowskiJump`` wall and no Pr is refused, with the reason and
what makes it accepted.
"""

SUTHERLAND_PR = '/transport/sutherland/prandtlNumber'
SMOLUCHOWSKI = 'smoluchowskiJump'

REFUSAL = (
    "Material '{material}': wall {walls} uses the Smoluchowski temperature jump (smoluchowskiJumpT), which "
    "reads the Prandtl number Pr of the Sutherland transport with no default (OpenFOAM 13 "
    "smoluchowskiJumpTFvPatchScalarField.C:157-166). Enter the Sutherland Prandtl number (above 0) in the "
    "Materials dialog (Transport, Prandtl Number), or choose another wall heat-transfer mode.")
NOT_POSITIVE = 'The Sutherland Prandtl number must be a number above 0 (or empty when no wall needs it).'


def positive(text) -> bool:
    try:
        v = float(str(text).strip())
    except (TypeError, ValueError):
        return False
    return 0.0 < v < float('inf')


def storedPr(db, path):
    """The stored Sutherland Pr of the material at ``path`` as text, or None (absent, blank, not above 0)."""
    xp = path + SUTHERLAND_PR
    try:
        raw = (db.getValue(xp) or '').strip() if db.exists(xp) else ''
    except (LookupError, TypeError, ValueError):
        return None
    return raw if positive(raw) else None


def _regions(db):
    try:
        return list(db.getRegions())
    except Exception:  # noqa: BLE001 - a stand-in db without regions: nothing to look at
        return []


def smoluchowskiWalls(db, rnames=None) -> list:
    """Names of the walls whose heat transfer is smoluchowskiJump, in ``rnames`` (None: every region)."""
    from foamflow.coredb.boundary_db import BoundaryDB
    out = []
    for rname in (_regions(db) if rnames is None else rnames):
        try:
            bcs = db.getBoundaryConditions(rname)
        except Exception:  # noqa: BLE001
            continue
        for bcid, name, _type in bcs:
            xp = BoundaryDB.getXPath(bcid) + '/wall/heatTransfer/type'
            try:
                if db.exists(xp) and db.getValue(xp) == SMOLUCHOWSKI:
                    out.append(name)
            except (LookupError, TypeError, ValueError):
                continue
    return out


def regionsOfMaterial(db, mid) -> list:
    """The regions whose material or secondary materials hold ``mid``."""
    from foamflow.coredb.region_db import RegionDB
    out = []
    for rname in _regions(db):
        x = RegionDB.getXPath(rname)
        try:
            held = [db.getValue(x + '/material')]
            if db.exists(x + '/secondaryMaterials'):
                held += (db.getValue(x + '/secondaryMaterials') or '').split()
        except (LookupError, TypeError, ValueError):
            continue
        if str(mid) in [str(m) for m in held]:
            out.append(rname)
    return out


def refusal(material, walls) -> str:
    return REFUSAL.format(material=material, walls=', '.join(f'"{w}"' for w in walls))


__all__ = ['SUTHERLAND_PR', 'SMOLUCHOWSKI', 'REFUSAL', 'NOT_POSITIVE', 'positive', 'storedPr',
           'smoluchowskiWalls', 'regionsOfMaterial', 'refusal']
