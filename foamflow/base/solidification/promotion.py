# -*- coding: utf-8 -*-
"""Promotion of a hand-written YAML entry to a dedicated entry (plan s3 item 5).

Promotion is lossless or not offered. ``analyse`` converts one YAML entry to a dedicated
entry and proves the claim: the dictionary the existing emitter writes for the YAML entry
and the one the dedicated writer would write for the converted entry (in the given region
facts) must be identical apart from whitespace and key order. Any key the dedicated schema
cannot represent, or any difference, makes the entry *not promotable* and names the key.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

import yaml

from .emission import (EmissionError, dedicated_dictionary, dictionary_differences,
                       normalise_dictionary, yaml_dictionary)
from .entry import MODEL_KIND, NAME_RE, MaterialFacts, SolidificationEntry
from .gates import RegionFacts

#: YAML keys the dedicated schema stores
_NUMERIC = ('Tsol', 'Tliq', 'L', 'alpha1e', 'relax', 'rhoRef', 'beta', 'Cu', 'q', 'CpRef')
#: keys that are editor metadata, not model keys
_EDITOR = ('kind', 'name', 'region', 'enabled')

_VECTOR = re.compile(r'^\(\s*([+-]?[\d.eE+-]+)\s+([+-]?[\d.eE+-]+)\s+([+-]?[\d.eE+-]+)\s*\)$')


@dataclass
class Eligibility:
    index: int
    name: str
    region: Optional[str]            # None / '' = every region
    promotable: bool = False
    blockers: list = field(default_factory=list)     # "<key>: reason"
    entry: Optional[SolidificationEntry] = None      # converted entry (single region) when promotable
    needs_region_choice: bool = False                # null region: per-region promotion or decline
    differences: list = field(default_factory=list)

    @property
    def text(self) -> str:
        if self.promotable:
            return f"YAML entry '{self.name}' can be promoted without changing the written fvModels."
        return (f"YAML entry '{self.name}' stays in Additional fvModels: "
                + '; '.join(self.blockers))


def _num(v):
    if isinstance(v, bool):
        raise ValueError('boolean')
    return float(v)


def convert(entry: dict, region: str) -> tuple:
    """(SolidificationEntry or None, blockers) for one YAML mapping, structure only."""
    blockers = []
    name = entry.get('name') or entry.get('kind') or MODEL_KIND
    if entry.get('kind') != MODEL_KIND:
        return None, [f'kind: {entry.get("kind")!r} is not {MODEL_KIND}']
    if not NAME_RE.match(str(name)):
        blockers.append(f'name: "{name}" is not a plain word, which the stored melt-fraction field '
                        'name needs')
    known = set(_NUMERIC) | set(_EDITOR) | {'cellZone', 'thermoMode', 'Cp', 'g', 'libs', 'type'}
    for k in entry:
        if k not in known:
            blockers.append(f'{k}: the dedicated page has no field for this key')
    # field-name overrides (T, U, phi, rho) and a Cp that is not the CpRef constant
    for k in ('T', 'U', 'phi', 'rho'):
        if k in entry:
            blockers.append(f'{k}: field-name overrides are not represented')
    if 'libs' in entry:
        blockers.append('libs: a custom library list is not represented')
    if 'type' in entry and entry['type'] != MODEL_KIND:
        blockers.append(f'type: {entry["type"]!r} is not {MODEL_KIND}')
    mode = str(entry.get('thermoMode', 'thermo'))
    if mode not in ('thermo', 'lookup'):
        blockers.append(f'thermoMode: {mode!r}')
    if 'Cp' in entry and not (mode == 'lookup' and str(entry['Cp']) == 'CpRef'):
        blockers.append('Cp: only "Cp CpRef" (lookup mode) is represented')
    zone = entry.get('cellZone')
    scope, zones = 'all', []
    if isinstance(zone, dict):
        blockers.append('cellZone: a generated selection (box, sphere, set, ...) is not represented')
    elif zone is None:
        blockers.append('cellZone: missing (v13 requires it)')
    else:
        z = str(zone).strip()
        if z == 'all':
            scope = 'all'
        elif z in ('All', 'ALL'):
            blockers.append(f'cellZone: "{z}" is written as lowercase "all" by the dedicated page '
                            '(only the lowercase word is verified in v13); change it to "all" first')
        else:
            scope, zones = 'zones', [z]
    vals = {}
    for k in _NUMERIC:
        if k in entry:
            try:
                vals[k] = _num(entry[k])
            except (TypeError, ValueError):
                blockers.append(f'{k}: {entry[k]!r} is not a number')
    if blockers:
        return None, blockers
    e = SolidificationEntry(
        region=region or '', name=str(name), enabled=True, cellZoneScope=scope, cellZones=zones,
        # no stored fraction means v13's own default, 0 (all solid): promotion changes no behaviour
        initialState='solid', Tsol=vals.get('Tsol'), Tliq=vals.get('Tliq'), L=vals.get('L'),
        Cu=vals.get('Cu'), q=vals.get('q'), relax=vals.get('relax'), alpha1e=vals.get('alpha1e'),
        thermoMode=mode, CpRef=vals.get('CpRef'), rhoRef=vals.get('rhoRef'), beta=vals.get('beta'),
        useBuoyancy=True, promotedFromAdditional=True)
    return e, []


def analyse(index: int, entry: dict, regions, facts_for) -> Eligibility:
    """Eligibility of one YAML entry. ``facts_for(region) -> RegionFacts`` gives the writer context."""
    name = str(entry.get('name') or entry.get('kind') or MODEL_KIND)
    region = entry.get('region')
    el = Eligibility(index, name, None if region in (None, '') else str(region))
    if el.region is None:
        el.needs_region_choice = True
        targets = list(regions)
    else:
        targets = [el.region]
        if el.region not in set(regions):
            el.blockers.append(f'region: "{el.region}" is not a region of this case')
            return el
    if not targets:
        el.blockers.append('region: the case has no region')
        return el
    before = None
    for r in targets:
        conv, blockers = convert(entry, r)
        if conv is None:
            el.blockers = blockers
            return el
        facts = facts_for(r)
        try:
            before = yaml_dictionary(entry)
            # the converted entry must write the same: pin the writer-managed parts to what the YAML says
            conv = _match_buoyancy(conv, entry, facts)
            after = dedicated_dictionary(conv, facts)
        except EmissionError as ex:
            el.blockers.append(f'emission: {ex}')
            return el
        except Exception as ex:   # a registry/validation failure is a blocker, not a crash
            el.blockers.append(f'emission: {ex}')
            return el
        diff = dictionary_differences(before, after)
        if diff:
            el.differences = diff
            el.blockers.append('the dedicated writer would change the fvModels dictionary ('
                               + '; '.join(diff) + ')')
            return el
        el.entry = conv
    el.promotable = True
    return el


def _match_buoyancy(conv: SolidificationEntry, yaml_entry: dict, facts: RegionFacts) -> SolidificationEntry:
    """``useBuoyancy`` is the user's intent; take it from ``beta`` so that a YAML ``beta 0`` is "off"."""
    beta = yaml_entry.get('beta')
    try:
        off = beta is not None and float(beta) == 0.0
    except (TypeError, ValueError):
        off = False
    return conv.copy(useBuoyancy=not off)


def yaml_text_without(entries: list, index: int) -> str:
    rest = [e for i, e in enumerate(entries) if i != index]
    return yaml.safe_dump(rest, sort_keys=False) if rest else ''


def insert_yaml_entry(entries: list, entry: dict, index: Optional[int]) -> list:
    out = list(entries)
    i = len(out) if index is None or index > len(out) else max(0, index)
    out.insert(i, entry)
    return out
