#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Regions and bodies of a FoamMesh hand-off (plan part 3, G5; HO3 wave 3 lane W3B).

What arrives (``setup.regions[]``, ``regions[]``, ``zones[]``) and what FoamFlow does with it:

* the region's name and fluid or solid: the import builds the regions from them already;
* ``material``, when one was set in FoamCAD: **FoamFlow's materials decide (Q-F4, user
  2026-12-06).** When the project's own materials have one of that name (case ignored) and of a
  phase the region takes, it is selected for the region (:func:`fillMaterials`), recorded as
  ``material`` by the region's stable id. Otherwise the region keeps FoamFlow's default material
  and the carried name is shown in the summary. FoamFlow never creates a material from the file,
  and the carried density is never used;
* ``mass``, ``centre`` (or ``centreOfMass``), ``inertia``, when a density was set: offered as the
  rigid-body inputs of a body (:func:`bodies`; the rigid-body dialog's offer fills its fields only
  when the person asks);
* region and zone volume, bounding box, inside point: the zone pickers and the initial-field
  boxes (lane W2A's mesh details);
* a porous cell zone (``zones[].purpose`` porous): listed as a porous zone with its cell zone
  (:func:`porousZones`); nothing is switched on, the person chooses Porous and enters the
  coefficients, and an imported datum frame can be picked as its coordinate system.

An item whose FoamMesh check failed fills nothing. No Qt, no FoamMesh import.
"""

from __future__ import annotations

import logging
from typing import List, Optional

from foamflow.openfoam.polymesh import foammesh_handoff as fh

logger = logging.getLogger(__name__)

#: The record's field of the region material selected from the carried name.
FIELD_MATERIAL = 'material'
TARGET_REGION = 'region'
PAGE_CELL_ZONES = 'Cell Zones'      # handoff_values.PAGE_CELL_ZONES: the region row's material
POROUS_PURPOSES = frozenset({'porous', 'porousZone', 'porous_zone', 'porousMedia'})


def _fmt(value: float) -> str:
    return format(float(value), '.12g')


def regionStableId(handoff: fh.Handoff, rname: str) -> str:
    """The id a region is followed by: its own id when FoamMesh writes one, else its name
    (the same key lane W2A records the region extent by)."""
    entry = handoff.region(rname) or {}
    return str(entry['id']) if entry.get('id') else f'region:{rname or fh.SINGLE_REGION_NAME}'


def region_target(rname: str) -> dict:
    return {'kind': TARGET_REGION, 'region': rname, 'name': rname}


def _itemRegion(item: fh.CarriedItem) -> Optional[str]:
    """The FoamFlow region a ``setup.regions`` item names: ``region`` resolved to a region name
    (or ``{region}``); an unresolved FoamCAD id names none the file knows."""
    value = item.data.get('region')
    if isinstance(value, dict):
        value = value.get('region') or value.get('name')
    return fh.toFoamFlowRegion(str(value)) if isinstance(value, str) and value else None


def setupRegion(handoff: fh.Handoff, rname: str) -> Optional[fh.CarriedItem]:
    """The ``setup.regions`` item of FoamFlow region ``rname`` (failed or not), or None."""
    names = set(handoff.regionNames())
    for item in handoff.setupRegions():
        r = _itemRegion(item)
        if r == rname and r in names:
            return item
    return None


def carriedMaterial(handoff: fh.Handoff, rname: str) -> Optional[str]:
    """The material name the file gives region ``rname``: the ``setup.regions`` item's, else
    ``regions[].material``; None when none was set or the item's check failed."""
    item = setupRegion(handoff, rname)
    if item is not None:
        if item.failed:
            return None
        value = item.data.get('material')
        if isinstance(value, str) and value.strip():
            return value.strip()
    return handoff.regionMaterial(rname)


def _projectMaterials(rname: str, solid: Optional[bool]) -> list:
    """(mid, name) of the project's materials a region of this kind may take."""
    from foamflow.base.material.material import Phase
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.models_db import ModelsDB
    materials = MaterialDB.getMaterials() if ModelsDB.isSpeciesModelOn() else MaterialDB.getMaterials('nonmixture')
    out = []
    for mid, name, _type, phase in materials:
        if solid is not None and (phase == Phase.SOLID.value) != solid:
            continue
        out.append((mid, name))
    return out


def matchMaterial(name: Optional[str], rname: str, fluidSolid: str = 'unknown') -> Optional[str]:
    """The project's material id named ``name`` (case ignored) that region ``rname`` may take, or None."""
    if not name:
        return None
    solid = True if fluidSolid == 'solid' else False if fluidSolid == 'fluid' else None
    key = name.strip().casefold()
    for mid, mname in _projectMaterials(rname, solid):
        if str(mname).strip().casefold() == key:
            return str(mid)
    return None


def materialStatus(handoff: Optional[fh.Handoff]) -> List[dict]:
    """``[{region, carried, mid, selectable}]`` for each region whose file names a material."""
    out = []
    if handoff is None:
        return out
    for rname in handoff.regionNames():
        name = carriedMaterial(handoff, rname)
        if not name:
            continue
        try:
            mid = matchMaterial(name, rname, handoff.fluidSolid(rname))
        except Exception:  # noqa: BLE001 - no store: nothing selectable
            mid = None
        out.append({'region': rname, 'carried': name, 'mid': mid, 'selectable': mid is not None})
    return out


def fillMaterials(record, handoff: Optional[fh.Handoff]) -> int:
    """After the regions are written: select the project's own material of the carried name for
    each region (single-phase cases; a multiphase region's phases are the person's), recorded as
    ``material`` (the material id; the target carries the name). Returns the count selected."""
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.region_db import RegionDB
    if handoff is None:
        return 0
    try:
        if ModelsDB.anyMultiphaseRegion():
            return 0
    except Exception:  # noqa: BLE001 - no models: treat as single phase
        logger.debug('multiphase state not known', exc_info=True)
    count = 0
    for s in materialStatus(handoff):
        if not s['selectable']:
            continue
        rname, mid = s['region'], s['mid']
        if RegionDB.getMaterial(rname) != mid:
            RegionDB.updateMaterials(rname, mid, RegionDB.getSecondaryMaterials(rname))
        target = dict(region_target(rname), material=s['carried'])
        record.set_filled(regionStableId(handoff, rname), FIELD_MATERIAL, mid, target=target,
                          page=PAGE_CELL_ZONES)
        count += 1
    return count


def fileMaterial(rname: str) -> Optional[str]:
    """The material id the file selected for region ``rname`` (the reset arrow's value), or None."""
    from foamflow.base.boundary import handoff_values as hv
    record = hv.for_case()
    if record is None:
        return None
    sid = record.find(TARGET_REGION, rname, rname)
    return record.file_value(sid, FIELD_MATERIAL) if sid is not None else None


def unmatchedMaterial(rname: str) -> Optional[str]:
    """The carried material name of region ``rname`` when FoamFlow has no material of that name."""
    handoff = fh.current()
    for s in materialStatus(handoff):
        if s['region'] == rname and not s['selectable']:
            return s['carried']
    return None


# ------------------------------------------------------------------------------------- bodies
def _inertia(value) -> Optional[List[float]]:
    """The inertia tensor as FoamFlow's six (xx, xy, xz, yy, yz, zz): six numbers, nine numbers,
    a 3x3 list or a dict with those keys; None when malformed."""
    def num(v):
        return fh._num(v)
    if isinstance(value, dict):
        out = [num(value.get(k)) for k in ('xx', 'xy', 'xz', 'yy', 'yz', 'zz')]
    elif isinstance(value, list) and len(value) == 3 and all(isinstance(r, list) and len(r) == 3 for r in value):
        out = [num(value[0][0]), num(value[0][1]), num(value[0][2]), num(value[1][1]), num(value[1][2]),
               num(value[2][2])]
    elif isinstance(value, list) and len(value) == 9:
        out = [num(value[i]) for i in (0, 1, 2, 4, 5, 8)]
    elif isinstance(value, list) and len(value) == 6:
        out = [num(v) for v in value]
    else:
        return None
    return out if all(v is not None for v in out) else None


def bodies(handoff: Optional[fh.Handoff]) -> List[dict]:
    """The rigid-body inputs the file carries: ``[{id, name, region, mass, centre, inertia}]``
    for each usable ``setup.regions`` item with a mass (as text, ready for the dialog's fields;
    ``centre`` / ``inertia`` None when not carried)."""
    out = []
    if handoff is None:
        return out
    for item in handoff.usableSetupItems('regions'):
        mass = item.number('mass')
        if mass is None or mass <= 0:
            continue
        rname = _itemRegion(item)
        centre = item.vector('centreOfMass') or item.vector('centre')
        inertia = _inertia(item.data.get('inertia'))
        name = item.name or (rname if rname else None) or str(item.data.get('region') or '?')
        out.append({'id': item.id or f'region:{rname or fh.SINGLE_REGION_NAME}', 'name': name or 'region0',
                    'region': rname, 'mass': _fmt(mass),
                    'centre': [_fmt(v) for v in centre] if centre else None,
                    'inertia': [_fmt(v) for v in inertia] if inertia else None})
    return out


def porousZones(handoff: Optional[fh.Handoff]) -> List[dict]:
    """The file's porous cell zones: ``[{region, zone}]`` (a zone whose check failed is left out)."""
    out = []
    if handoff is None:
        return out
    for z in handoff.zones(None, 'cellZone'):
        purpose = z.get('purpose')
        if purpose not in POROUS_PURPOSES:
            continue
        check = z.get('check')
        status = check.get('status') if isinstance(check, dict) else check
        if status == fh.FAILED:
            continue
        out.append({'region': fh.toFoamFlowRegion(str(z.get('region', fh.SINGLE_REGION_NAME))),
                    'zone': str(z['name'])})
    return out


def isPorousZone(rname: str, zname: str) -> bool:
    return any(p['region'] == rname and p['zone'] == zname for p in porousZones(fh.current()))


# ------------------------------------------------- HO3 wave 4 lane W4B (library match + Q-F5 gate; module tail)
# Owner decision 2026-12-06 (night, W3B question 2): when the project has no material of the carried name,
# FoamFlow's own material library is searched too, by exact name (case ignored), and only a material of a
# phase the region takes. A library match is added to the project through the Materials page's own
# operations (``materials.add`` for the classic list, ``materials.library.add`` for the shipped and user
# library, with that operation's defaults: the person's Add with nothing changed), then selected for the
# region and recorded (target ``library`` = where it came from); the summary says "added from the library".
# Nothing is ever created from the file's data: the material's properties are FoamFlow's library entry.
#
# Which entry: the classic list by name, else a shipped or user library entry whose id is the name, else
# one whose name is the name; the first of these that finds anything decides, and it must find exactly
# one (two "Air" entries of one kind is no match: the person chooses). Species entries (they become a
# mixture) are not taken.
#
# Q-F5 (owner, 2026-12-06): the carried material names and the bodies come from the setup block, read only
# when the case's setup block may be read (base/boundary/handoff_setup.py setupGated).
# Appended so no cited line moves (FF-H712).
LIBRARY_CLASSIC = 'classic'
LIBRARY_LABELS = {'classic': 'FoamFlow classic', 'shipped': 'FoamFlow library', 'user': 'My library'}
_FLUID_PHASES = ('gas', 'liquid')

_carriedMaterial_ungated = carriedMaterial
_bodies_ungated = bodies


def _carriedMaterial_gated(handoff: fh.Handoff, rname: str) -> Optional[str]:
    from foamflow.base.boundary import handoff_setup
    return _carriedMaterial_ungated(handoff_setup.setupGated(handoff), rname)


def _bodies_gated(handoff: Optional[fh.Handoff]) -> List[dict]:
    from foamflow.base.boundary import handoff_setup
    return _bodies_ungated(handoff_setup.setupGated(handoff))


_carriedMaterial_gated.__wrapped__ = _carriedMaterial_ungated
_bodies_gated.__wrapped__ = _bodies_ungated
carriedMaterial = _carriedMaterial_gated
bodies = _bodies_gated


def _phaseFits(phases, fluidSolid: str) -> bool:
    phases = set(phases or ())
    if fluidSolid == 'solid':
        return 'solid' in phases
    if fluidSolid == 'fluid':
        return bool(phases & set(_FLUID_PHASES))
    return bool(phases)


def _classicEntries() -> list:
    """``[(name, phase)]`` of the classic material list (the Add Material dialog's list)."""
    from foamflow.base.material.database import materialsBase
    return [(str(name), str(values.get('phase'))) for name, values in (materialsBase.getMaterials() or {}).items()]


def _libraryItems() -> list:
    """The shipped and user library entries a region can take (not the classic list, not species)."""
    from foamflow.base.material.library import default_catalog
    return [i for i in default_catalog().items()
            if i.source in ('shipped', 'user') and not str(i.category).startswith(('species', 'classic'))]


def libraryMatch(name: Optional[str], fluidSolid: str = 'unknown') -> dict:
    """``{match, candidates}`` for a carried material name: ``match`` is ``{source, key, name, label, phase}``
    of the one library entry it names (exact name, case ignored, of a phase the region takes), else None;
    ``candidates`` the labels when the name was found more than once (no match: the person chooses)."""
    out = {'match': None, 'candidates': []}
    if not name or not str(name).strip():
        return out
    key = str(name).strip().casefold()
    tiers = []
    try:
        tiers.append([{'source': LIBRARY_CLASSIC, 'key': n, 'name': n, 'phase': p,
                       'label': f'{LIBRARY_LABELS[LIBRARY_CLASSIC]} "{n}"'}
                      for n, p in _classicEntries() if n.casefold() == key and _phaseFits([p], fluidSolid)])
    except Exception:  # noqa: BLE001 - no classic list: the other sources still answer
        logger.debug('classic material list not readable', exc_info=True)
    try:
        items = [i for i in _libraryItems() if _phaseFits(i.phases, fluidSolid)]
    except Exception:  # noqa: BLE001 - no library: no library match
        logger.debug('material library not readable', exc_info=True)
        items = []

    def entry(i):
        fluid = [p for p in i.phases if p in _FLUID_PHASES]
        phase = fluid[0] if fluidSolid == 'fluid' and len(fluid) == 1 else None
        return {'source': i.source, 'key': [i.source, i.id], 'name': i.name, 'phase': phase,
                'label': f'{LIBRARY_LABELS.get(i.source, i.source)} "{i.name}" ({i.id})'}
    tiers.append([entry(i) for i in items if str(i.id).casefold() == key])
    tiers.append([entry(i) for i in items if str(i.name).casefold() == key])
    for found in tiers:
        if not found:
            continue
        if len(found) == 1:
            out['match'] = found[0]
        else:
            out['candidates'] = [f['label'] for f in found]
        return out
    return out


_materialStatus_noLibrary = materialStatus


def _materialStatus_with_library(handoff: Optional[fh.Handoff]) -> List[dict]:
    """As before, plus ``library`` (the library entry a name without a project material names, or None)
    and ``library_candidates`` (the entries when the name is found more than once)."""
    out = _materialStatus_noLibrary(handoff)
    for s in out:
        s['library'], s['library_candidates'] = None, []
        if s['selectable'] or handoff is None:
            continue
        found = libraryMatch(s['carried'], handoff.fluidSolid(s['region']))
        s['library'], s['library_candidates'] = found['match'], found['candidates']
    return out


_materialStatus_with_library.__wrapped__ = _materialStatus_noLibrary
materialStatus = _materialStatus_with_library


def addFromLibrary(match: dict) -> str:
    """Add the library entry ``match`` to the project through the Materials page's operation; its mid."""
    from foamflow.commands.session import session
    if match['source'] == LIBRARY_CLASSIC:
        result = session().call('materials.add', {'names': [match['key']]})
    else:
        params = {'key': list(match['key'])}
        if match.get('phase'):
            params['phase'] = match['phase']
        result = session().call('materials.library.add', params)
    return str(result['mids'][0])


_fillMaterials_projectOnly = fillMaterials


def _fillMaterials_with_library(record, handoff: Optional[fh.Handoff]) -> int:
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.region_db import RegionDB
    count = _fillMaterials_projectOnly(record, handoff)
    if handoff is None:
        return count
    try:
        if ModelsDB.anyMultiphaseRegion():
            return count
    except Exception:  # noqa: BLE001 - no models: treat as single phase
        logger.debug('multiphase state not known', exc_info=True)
    added = {}
    for s in materialStatus(handoff):
        match = s.get('library')
        if s['selectable'] or match is None:
            continue
        rname = s['region']
        token = json_key(match)
        try:
            mid = added.get(token) or addFromLibrary(match)
        except Exception:  # noqa: BLE001 - the library entry could not be added: the default stays
            logger.warning('library material %s not added for region %r', match.get('label'), rname, exc_info=True)
            continue
        added[token] = mid
        if RegionDB.getMaterial(rname) != mid:
            RegionDB.updateMaterials(rname, mid, RegionDB.getSecondaryMaterials(rname))
        target = dict(region_target(rname), material=s['carried'], library=match['label'],
                      librarySource=match['source'])
        record.set_filled(regionStableId(handoff, rname), FIELD_MATERIAL, mid, target=target, page=PAGE_CELL_ZONES)
        count += 1
    return count


def json_key(match: dict) -> str:
    key = match.get('key')
    return f'{match.get("source")}:{"/".join(key) if isinstance(key, list) else key}'


_fillMaterials_with_library.__wrapped__ = _fillMaterials_projectOnly
fillMaterials = _fillMaterials_with_library


_unmatchedMaterial_noLibrary = unmatchedMaterial


def _unmatchedMaterial_with_library(rname: str) -> Optional[str]:
    """The carried name only when neither the project nor the library had a material of it (a library
    material is added at import, so the region then holds it)."""
    from foamflow.base.boundary import handoff_values as hv
    carried = _unmatchedMaterial_noLibrary(rname)
    if carried is None:
        return None
    record = hv.for_case()
    sid = record.find(TARGET_REGION, rname, rname) if record is not None else None
    if sid is not None and (record.target(sid) or {}).get('library'):
        return None
    return carried


_unmatchedMaterial_with_library.__wrapped__ = _unmatchedMaterial_noLibrary
unmatchedMaterial = _unmatchedMaterial_with_library


def libraryOfRegion(record, rname: str) -> Optional[str]:
    """The library label of the material the import added for region ``rname``, or None."""
    sid = record.find(TARGET_REGION, rname, rname) if record is not None else None
    return (record.target(sid) or {}).get('library') if sid is not None else None
