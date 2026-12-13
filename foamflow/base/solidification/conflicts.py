# -*- coding: utf-8 -*-
"""Co-existence rules for solidificationMelting entries (plan s3), pure and mesh-injectable.

Every enabled entry, whether it comes from the dedicated subtree or from a hand-written
``kind: solidificationMelting`` YAML entry, becomes a ``Selection``. Two selections conflict
iff they are in the same effective region and their resolved cell sets intersect; two
selections that emit the same dictionary name in one region collide. Either blocks
generation. Nothing here rewrites or drops saved YAML.

``membership(region, zone) -> set|frozenset|None`` resolves a named zone to its cell labels
(``None`` = the mesh does not say). ``disjoint(region, a, b) -> bool|None`` may state that two
named zones are known to share no cell without listing them (the mesh tool's report).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations
from typing import Callable, Optional

from .entry import MODEL_KIND, DEFAULT_NAME, SolidificationEntry

ALL_WORDS = ('all', 'All', 'ALL')


@dataclass(frozen=True)
class Selection:
    source: str                      # 'dedicated' | 'yaml'
    label: str                       # text for messages: "dedicated 'name' (region r)" / "YAML entry 2 'name'"
    name: str                        # dictionary name the entry would be written under
    region: Optional[str]            # None / '' = every region (YAML only)
    kind: str                        # 'all' | 'zones' | 'generated'
    zones: tuple = ()
    index: Optional[int] = None      # YAML list index


@dataclass
class Conflict:
    kind: str                        # 'overlap' | 'name' | 'unresolved'
    region: str
    a: Selection
    b: Selection
    detail: str = ''

    @property
    def message(self) -> str:
        head = {'overlap': 'overlap in their cells',
                'name': 'write the same dictionary name',
                'unresolved': 'cannot be shown to be disjoint'}[self.kind]
        return (f'In region "{self.region or "(default)"}": {self.a.label} and {self.b.label} {head}'
                + (f' ({self.detail})' if self.detail else '') + '.')


# --------------------------------------------------------------------------- building selections
def selection_from_entry(e: SolidificationEntry) -> Selection:
    kind = 'all' if e.cellZoneScope == 'all' else 'zones'
    return Selection('dedicated', f"dedicated entry '{e.name}' (region {e.region or '(default)'})", e.name,
                     e.region or '', kind, tuple(e.cellZones if kind == 'zones' else ()))


def selection_from_yaml(entry: dict, index: int) -> Selection:
    name = entry.get('name') or entry.get('kind') or MODEL_KIND
    zone = entry.get('cellZone')
    if isinstance(zone, dict):
        kind, zones = 'generated', ()
    elif zone is None or str(zone).strip() in ALL_WORDS:
        kind, zones = 'all', ()
    else:
        kind, zones = 'zones', (str(zone).strip(),)
    reg = entry.get('region')
    return Selection('yaml', f"YAML entry {index + 1} '{name}'", str(name),
                     '' if reg in (None, '') else str(reg), kind, zones, index)


def yaml_selections(entries) -> list:
    """Selections of the enabled ``kind: solidificationMelting`` YAML entries."""
    out = []
    for i, e in enumerate(entries or ()):
        if not isinstance(e, dict) or e.get('kind') != MODEL_KIND or e.get('enabled') is False:
            continue
        out.append(selection_from_yaml(e, i))
    return out


def expand_regions(sel: Selection, regions) -> list:
    """Effective regions: a null-region YAML entry applies to every region (plan s3 item 2)."""
    return list(regions) if not sel.region else [sel.region]


# --------------------------------------------------------------------------- detection
def _cells(sel: Selection, region: str, membership) -> Optional[frozenset]:
    """Resolved cell set of a named-zone selection, or None if any zone is unresolved."""
    out = set()
    for z in sel.zones:
        m = membership(region, z) if membership else None
        if m is None:
            return None
        out |= set(m)
    return frozenset(out)


def _pair(a: Selection, b: Selection, region: str, membership, disjoint) -> Optional[Conflict]:
    # an 'all' wildcard covers every cell of the region and overlaps any other selection in it
    if a.kind == 'all' or b.kind == 'all':
        return Conflict('overlap', region, a, b, 'a selection of all cells covers the other one')
    if a.kind == 'generated' or b.kind == 'generated':
        return Conflict('unresolved', region, a, b,
                        'a generated selection (box, sphere, ...) is not resolved to cells')
    ca, cb = _cells(a, region, membership), _cells(b, region, membership)
    if ca is not None and cb is not None:
        shared = ca & cb
        if shared:
            return Conflict('overlap', region, a, b, f'{len(shared)} shared cells')
        return None
    # the mesh does not say: same zone name overlaps for certain; otherwise it must be provably disjoint
    if set(a.zones) & set(b.zones):
        return Conflict('overlap', region, a, b, 'the same cell zone')
    if disjoint is not None and all(disjoint(region, x, y) is True for x in a.zones for y in b.zones):
        return None
    return Conflict('unresolved', region, a, b,
                    'the mesh is not available, so the zones cannot be compared; generate the mesh first')


def find_conflicts(selections, regions, membership: Optional[Callable] = None,
                   disjoint: Optional[Callable] = None) -> list:
    """All name collisions and cell-set conflicts among ``selections`` (dedicated and YAML together)."""
    per_region = {}
    for s in selections:
        for r in expand_regions(s, regions):
            per_region.setdefault(r, []).append(s)
    found = []
    for region in sorted(per_region):
        group = per_region[region]
        for a, b in combinations(group, 2):
            if a.name == b.name:
                found.append(Conflict('name', region, a, b, f'"{a.name}"'))
                continue          # a name collision is the finding; the overlap check adds nothing
            c = _pair(a, b, region, membership, disjoint)
            if c is not None:
                found.append(c)
    return found


def generation_errors(conflicts) -> list:
    """Messages for ``GenerationReport.error``: every entry involved is named."""
    msgs = []
    for c in conflicts:
        extra = ''
        if c.a.source == 'yaml' or c.b.source == 'yaml':
            extra = (' Disable one of them, change a zone, or promote the YAML entry on the '
                     'Solidification & Melting page.')
        else:
            extra = ' Disable one of them or change a zone.'
        msgs.append(c.message + extra)
    return msgs
