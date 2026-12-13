# -*- coding: utf-8 -*-
"""The fvModels dictionary of a dedicated entry, and the lossless-promotion comparison (plan s3).

``model_params`` returns the keys the stock model reads (01 s2), in a stable order, ready
for ``V13RegistryFvModel(kind='solidificationMelting', entry_name=name, params=...)``.
The same function is the writer's and the page's preview, so the three cannot disagree.
"""
from __future__ import annotations

import re
from typing import Optional

from .entry import (CELLZONE_ALL, MODEL_KIND, Resolved, SolidificationEntry, resolve)
from .gates import BuoyancyDecision, RegionFacts, buoyancy_decision


class EmissionError(ValueError):
    """The entry cannot be written as a valid v13 dictionary; the message says why."""


def _g_text(g) -> str:
    return '(' + ' '.join(f'{float(c):g}' for c in g) + ')'


def model_params(entry: SolidificationEntry, facts: RegionFacts, res: Optional[Resolved] = None,
                 decision: Optional[BuoyancyDecision] = None) -> dict:
    """The model dictionary (without ``type`` / ``libs``) for ``entry`` in the region ``facts``."""
    res = res or resolve(entry, facts.material)
    decision = decision or buoyancy_decision(entry, facts, res)
    if not decision.ok:
        raise EmissionError(decision.reason)
    for key, label in (('Tsol', 'solidus temperature'), ('Tliq', 'liquidus temperature'), ('L', 'latent heat')):
        if getattr(res, key) is None:
            raise EmissionError(f'The {label} is not defined: neither the entry nor the region material gives it.')
    w = float(entry.numericalMushyHalfWidth or 0.0)
    if entry.cellZoneScope == 'all':
        zone = CELLZONE_ALL
    else:
        if len(entry.cellZones) != 1:
            raise EmissionError('One entry selects one cell zone (v13 takes a single cellZone): add one '
                                'entry per zone.' if entry.cellZones else 'No cell zone is selected.')
        zone = _v13Zone(entry.cellZones[0])  # FA-RL6-6
    if res.rhoRef is None:
        raise EmissionError('rhoRef is not defined: the region material gives no reference density.')

    p = {'cellZone': zone, 'Tsol': res.Tsol - w, 'Tliq': res.Tliq + w, 'L': res.L}
    if entry.alpha1e is not None:
        p['alpha1e'] = entry.alpha1e
    if entry.relax is not None:
        p['relax'] = entry.relax
    p['thermoMode'] = entry.thermoMode
    if entry.thermoMode == 'lookup':
        if res.CpRef is None:
            raise EmissionError('thermoMode lookup needs CpRef.')
        # without "Cp CpRef" the model looks for a registered field named Cp (01 s3)
        p['Cp'] = 'CpRef'
        p['CpRef'] = res.CpRef
    p['rhoRef'] = res.rhoRef
    p['beta'] = decision.beta
    if entry.Cu is not None:
        p['Cu'] = entry.Cu
    if entry.q is not None:
        p['q'] = entry.q
    if decision.needs_g:
        p['g'] = _g_text(decision.g)
    return p


# --------------------------------------------------------------------------- comparison
_NUM = re.compile(r'^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$')


def _norm(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    if _NUM.match(s):
        return float(s)
    return ' '.join(s.split())


def normalise_dictionary(d: dict) -> dict:
    """Order- and whitespace-independent form of a model dictionary (numbers as floats)."""
    out = {}
    for k, v in d.items():
        if isinstance(v, dict):
            out[str(k)] = normalise_dictionary(v)
        elif isinstance(v, (list, tuple)):
            out[str(k)] = tuple(_norm(x) for x in v)
        else:
            out[str(k)] = _norm(v)
    return out


def dictionary_of(kind: str, name: str, params: dict) -> dict:
    """What ``V13RegistryFvModel`` writes for ``params`` (entry name, type, libs, keys)."""
    from foamflow.base.fv_models.fv_model import V13RegistryFvModel
    skip = ('type', 'kind', 'name', 'region', 'enabled')
    model = V13RegistryFvModel(kind=kind, entry_name=name,
                               params={k: v for k, v in params.items() if k not in skip})
    return {'name': name, **normalise_dictionary(model.to_openfoam_dict())}


def yaml_dictionary(entry: dict) -> dict:
    """The dictionary the existing additional-models emitter writes for a YAML entry."""
    from foamflow.base.fv_models.v13_registry import EDITOR_KEYS
    params = {k: v for k, v in entry.items() if k not in EDITOR_KEYS}
    return dictionary_of(entry['kind'], entry.get('name') or entry['kind'], params)


def dedicated_dictionary(entry: SolidificationEntry, facts: RegionFacts) -> dict:
    return dictionary_of(MODEL_KIND, entry.name, model_params(entry, facts))


def dictionary_differences(a: dict, b: dict) -> list:
    """Human-readable differences between two normalised dictionaries ([] = identical)."""
    out = []
    for k in sorted(set(a) | set(b)):
        if k not in a:
            out.append(f'{k}: only after ({b[k]})')
        elif k not in b:
            out.append(f'{k}: only before ({a[k]})')
        elif a[k] != b[k]:
            out.append(f'{k}: {a[k]} -> {b[k]}')
    return out


def _v13Zone(name):
    """FA-RL6-6: a stored placeholder 'All' (region_db.CELL_ZONE_NAME_FOR_REGION) means the whole region,
    written as v13's reserved lowercase all (ZoneList.C:146), never as cellZone All."""
    from foamflow.coredb.region_db import CELL_ZONE_NAME_FOR_REGION
    return CELLZONE_ALL if name == CELL_ZONE_NAME_FOR_REGION else name
