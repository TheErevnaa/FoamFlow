# -*- coding: utf-8 -*-
"""Solid-liquid phase change of a material (PCM plan 5.2 - 5.4).

Stdlib only: no numpy, Qt, CoreDB or CoolProp, so the dev-only library QA (``tools/material_library/qa.py``)
loads this one file by path and applies the very rules the app applies.

The library already stores the block (``foamflow-material/1``, ``05_LIBRARY_FORMAT.md`` 7c) as

    "phaseChange": {"version": 1, "kind": "pure|alloy|mixture",
                    "T_melt": {...}, "T_solidus": {...}|null, "T_liquidus": {...}|null,
                    "latent_heat_fusion": {"value": J/kg, ...}, "cross_checks": [...], ...}

each value a dict ``{"value", "unit", "origin", "source": [bibkeys], "grade", "note", "method"}``.
The PCM plan's ``solidLiquid`` view of it is :class:`SolidLiquid`:

    Tsolidus, Tliquidus [K]  (an isothermal material has Tsolidus == Tliquidus == T_melt)
    latentHeatFusion    [J/kg]  heat of fusion only, never a datasheet storage capacity
    references / quality per value, optional solid-phase rho / cp / kappa, notes

``solid_liquid(entry_or_block)`` reads it, ``to_block(sl)`` writes the library form back (user library),
``problems(sl)`` / ``block_problems(block)`` are the rules, ``reference_defaults`` is plan 5.4.
"""
from __future__ import annotations

import copy
import math
import re
from dataclasses import dataclass, field

ORIGIN_LIBRARY = 'library'
ORIGIN_USER = 'user'
USER_GRADE = 'user'
PROPS = ('Tsolidus', 'Tliquidus', 'latentHeatFusion')
_BLOCK_KEY = {'Tsolidus': 'T_solidus', 'Tliquidus': 'T_liquidus', 'latentHeatFusion': 'latent_heat_fusion'}

# A heat of fusion is a latent heat at one temperature. A datasheet "storage capacity" (sensible plus latent
# over a temperature span), a "total" enthalpy change, a "heat storage" figure or a bare datasheet value is a
# different quantity and is never stored (plan 5.2).
STORAGE_MARKERS = re.compile(
    r'storage[\s_-]*capacit|heat[\s_-]*storage|sensible|combined[\s_-]*(latent|heat)|total[\s_-]*(heat|enthalpy)|'
    r'enthalpy[\s_-]*(change|difference)[\s_-]*over|over[\s_-]*(a|the)[\s_-]*(temperature|melting)[\s_-]*(range|span)|'
    r'\bdatasheet\b|\bdata[\s_-]*sheet\b', re.I)
# Same-substance cross-checks (NASA Glenn, curated, Wikidata) agree with a heat of fusion within a few percent.
# A cross-check differing by more than this is how a storage capacity (20 % and up over a 10 K span) shows.
CROSS_CHECK_LIMIT = 0.25
MAX_LATENT = 1.0e7            # J/kg: above the heat of fusion of any element (Be: 1.3e6)


class PhaseChangeError(ValueError):
    """A user-facing refusal (bad value, missing citation)."""


@dataclass
class SolidLiquid:
    Tsolidus: float | None = None
    Tliquidus: float | None = None
    latentHeatFusion: float | None = None
    references: dict = field(default_factory=dict)      # property -> [bibkey]
    quality: dict = field(default_factory=dict)         # property -> grade ('reference' ... 'user')
    solid: dict = field(default_factory=dict)           # rho / cp / kappa (floats or None)
    origin: str = ORIGIN_LIBRARY                        # 'library' | 'user'
    notes: str = ''
    cautions: list = field(default_factory=list)
    kind: str = 'pure'
    entry_id: str | None = None                         # the library entry the values were copied from

    @property
    def isothermal(self) -> bool:
        return (self.Tsolidus is not None and self.Tliquidus is not None
                and math.isclose(self.Tsolidus, self.Tliquidus, rel_tol=0.0, abs_tol=1e-9))

    @property
    def complete(self) -> bool:
        return None not in (self.Tsolidus, self.Tliquidus, self.latentHeatFusion)

    @property
    def Tmelt(self) -> float | None:
        if self.Tsolidus is None or self.Tliquidus is None:
            return self.Tsolidus if self.Tsolidus is not None else self.Tliquidus
        return 0.5 * (self.Tsolidus + self.Tliquidus)

    def overall_grade(self) -> str | None:
        order = ('reference', 'good', 'estimated', 'generic', 'low', 'unrated', 'user')
        grades = [g for g in self.quality.values() if g]
        if not grades:
            return None
        return max(grades, key=lambda g: order.index(g) if g in order else len(order))

    def values(self) -> dict:
        return {k: getattr(self, k) for k in PROPS}


# ------------------------------------------------------------------------------------ reading

def _num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _value(item):
    return _num(item.get('value')) if isinstance(item, dict) else None


def _keys(item) -> list:
    src = item.get('source') if isinstance(item, dict) else None
    if src is None:
        return []
    return [src] if isinstance(src, str) else [s for s in src if isinstance(s, str)]


def block_of(obj) -> dict | None:
    """The library ``phaseChange`` dict of an entry, a raw entry dict, or the block itself."""
    if obj is None:
        return None
    if isinstance(obj, dict):
        if 'phaseChange' in obj:
            return obj['phaseChange'] or None
        return obj or None
    pc = getattr(obj, 'phase_change', None)
    return pc if pc else None


def solid_liquid(obj) -> SolidLiquid | None:
    """The plan's solid-liquid view of a library block (or of an entry carrying one); None if the block
    holds no melting temperature at all."""
    block = block_of(obj)
    if not block:
        return None
    tm, ts, tl = block.get('T_melt'), block.get('T_solidus'), block.get('T_liquidus')
    vs, vl, vm = _value(ts), _value(tl), _value(tm)
    if vs is None and vl is None:
        vs = vl = vm
    elif vs is None:
        vs = vm if vm is not None else vl
    elif vl is None:
        vl = vm if vm is not None else vs
    if vs is None and vl is None:
        return None
    lh = block.get('latent_heat_fusion')
    sl = SolidLiquid(Tsolidus=vs, Tliquidus=vl, latentHeatFusion=_value(lh), kind=str(block.get('kind') or 'pure'),
                     cautions=[str(c) for c in (block.get('cautions') or [])])
    src_s = ts if _value(ts) is not None else tm
    src_l = tl if _value(tl) is not None else tm
    for prop, item in (('Tsolidus', src_s), ('Tliquidus', src_l), ('latentHeatFusion', lh)):
        if isinstance(item, dict) and _value(item) is not None:
            sl.references[prop] = _keys(item)
            sl.quality[prop] = item.get('grade') or ('reference' if _keys(item) else USER_GRADE)
    sol = block.get('solid') or {}
    sl.solid = {k: _num(sol.get(k)) for k in ('rho', 'cp', 'kappa') if _num(sol.get(k)) is not None}
    sl.notes = str(block.get('notes') or '')
    if any(isinstance(i, dict) and i.get('origin') == ORIGIN_USER for i in (tm, ts, tl, lh)):
        sl.origin = ORIGIN_USER
    return sl


def is_pcm(obj) -> bool:
    """True when the block has a melting temperature and a heat of fusion (what the browser filter and the
    index ``pcm`` flag mean)."""
    sl = solid_liquid(obj)
    return bool(sl and sl.complete)


# ------------------------------------------------------------------------------------ rules

def problems(sl: SolidLiquid, *, citations_required: bool = False) -> list:
    """Why ``sl`` is not a valid solid-liquid description (empty list = valid).

    ``citations_required`` is the shipped-library rule: every non-null value has a bibkey and a grade of
    reference / good / estimated / generic / low. A user-typed value is graded ``user`` with no citation."""
    out = []
    for prop in PROPS:
        v = getattr(sl, prop)
        if v is None:
            continue
        if not (_num(v) is not None and v > 0):
            out.append(f'{prop} must be a positive number (K or J/kg), not {v!r}')
        if citations_required and not sl.references.get(prop):
            out.append(f'{prop}: no citation (every value of a library entry needs a BibTeX key)')
        if citations_required and sl.quality.get(prop) in (None, '', USER_GRADE):
            out.append(f'{prop}: no quality grade')
    if sl.Tsolidus is not None and sl.Tliquidus is not None and sl.Tliquidus < sl.Tsolidus:
        out.append(f'Tliquidus {sl.Tliquidus:g} K is below Tsolidus {sl.Tsolidus:g} K')
    if sl.latentHeatFusion is not None and _num(sl.latentHeatFusion) is not None and sl.latentHeatFusion > MAX_LATENT:
        out.append(f'latentHeatFusion {sl.latentHeatFusion:g} J/kg exceeds every heat of fusion ({MAX_LATENT:g}); '
                   f'is it J/kg and the heat of fusion only?')
    for k, v in sl.solid.items():
        if _num(v) is None or v <= 0:
            out.append(f'solid {k} must be positive')
    return out


def storage_capacity_problems(block: dict) -> list:
    """Reasons to believe ``latent_heat_fusion`` is not a heat of fusion but a datasheet storage capacity
    (sensible + latent over a span): wording in its provenance, a quantity other than the heat of fusion, or a
    same-substance cross-check that disagrees by more than ``CROSS_CHECK_LIMIT``."""
    out = []
    lh = (block or {}).get('latent_heat_fusion')
    if not isinstance(lh, dict) or _value(lh) is None:
        return out
    for key in ('method', 'note', 'quantity', 'kind', 'reference'):
        text = lh.get(key)
        if isinstance(text, str) and STORAGE_MARKERS.search(text):
            out.append(f'latent_heat_fusion {key} reads as a storage capacity, not a heat of fusion: {text[:80]!r}')
    q = lh.get('quantity')
    if isinstance(q, str) and not re.search(r'fusion|melting|latent', q, re.I):
        out.append(f'latent_heat_fusion quantity {q!r} is not the heat of fusion')
    for c in block.get('cross_checks') or []:
        if not isinstance(c, dict) or c.get('property') != 'latent_heat_fusion':
            continue
        dev = _num(c.get('dev_rel'))
        if dev is not None and abs(dev) > CROSS_CHECK_LIMIT:
            out.append(f'latent_heat_fusion differs {dev * 100:+.0f} % from the {c.get("origin")} value '
                       f'{c.get("value")}: a storage capacity (sensible + latent) is that much larger')
    return out


def block_problems(block: dict, *, have_keys=None) -> list:
    """The library-QA rules for one ``phaseChange`` block (PC2): citations present and resolvable, ordering,
    positivity and the storage-capacity test. ``have_keys`` = the set of keys in ``references.bib``."""
    out = []
    sl = solid_liquid(block)
    if sl is None:
        return ['phaseChange has no melting temperature']
    out += problems(sl, citations_required=True)
    if have_keys is not None:
        for prop, keys in sl.references.items():
            miss = [k for k in keys if k not in have_keys]
            if miss:
                out.append(f'{prop}: citation {miss} not in references.bib')
    out += storage_capacity_problems(block)
    return out


# ------------------------------------------------------------------------------------ writing

def to_block(sl: SolidLiquid, *, previous: dict | None = None) -> dict:
    """The library ``phaseChange`` block for ``sl`` (Save to my library). Values the user typed carry
    ``origin: user``, ``grade: user`` and no source. ``previous`` is the block the values were copied from:
    a value that is unchanged keeps its origin, source, grade and note; a changed one is graded ``user``."""
    err = problems(sl)
    if err:
        raise PhaseChangeError('; '.join(err))
    prev = solid_liquid(previous) if previous else None
    pb = previous or {}

    def item(prop, value, unit):
        if value is None:
            return None
        key = _BLOCK_KEY[prop]
        old = pb.get(key)
        same = (prev is not None and getattr(prev, prop) is not None
                and math.isclose(getattr(prev, prop), value, rel_tol=1e-9, abs_tol=1e-12))
        if same and isinstance(old, dict):
            return copy.deepcopy(old)
        if same and prop in ('Tsolidus', 'Tliquidus') and isinstance(pb.get('T_melt'), dict):
            return copy.deepcopy(pb['T_melt'])
        refs = list(sl.references.get(prop) or [])
        user = sl.quality.get(prop, USER_GRADE) == USER_GRADE or not refs
        d = {'value': float(value), 'unit': unit, 'origin': ORIGIN_USER if user else 'literature',
             'grade': USER_GRADE if user else sl.quality.get(prop), 'source': None if user else refs}
        if user:
            d['note'] = 'typed by the user, no citation'
        return d

    iso = sl.isothermal
    block = {'version': 1, 'kind': 'pure' if iso else ('alloy' if sl.kind == 'pure' else sl.kind),
             'p_ref': (previous or {}).get('p_ref', 101325)}
    if iso:
        block['T_melt'] = item('Tsolidus', sl.Tsolidus, 'K')
        block['T_solidus'] = block['T_liquidus'] = None
    else:
        block['T_melt'] = None
        block['T_solidus'] = item('Tsolidus', sl.Tsolidus, 'K')
        block['T_liquidus'] = item('Tliquidus', sl.Tliquidus, 'K')
    block['latent_heat_fusion'] = item('latentHeatFusion', sl.latentHeatFusion, 'J/kg')
    for k in ('cross_checks', 'cautions', 'solid_transitions', 'entry_ref', 'match', 'precedence', 'molWeight',
              'molWeight_unit'):
        if k in pb:
            block[k] = copy.deepcopy(pb[k])
    block['solid'] = {**copy.deepcopy(pb.get('solid') or {}), **{k: float(v) for k, v in sl.solid.items()}}
    if pb.get('liquid') is not None:
        block['liquid'] = copy.deepcopy(pb['liquid'])
    if sl.notes:
        block['notes'] = sl.notes
    return {k: v for k, v in block.items() if v is not None or k in ('T_melt', 'T_solidus', 'T_liquidus')}


# ------------------------------------------------------------------------------------ 5.4 defaults

def reference_defaults(sl: SolidLiquid, *, rho_boussinesq: dict | None = None, rho_at=None, beta=None,
                       cp_at=None) -> dict:
    """The model defaults of plan 5.4.

    ``rho_boussinesq``  {'rho0', 'T0', 'beta'} when the chosen equation of state is Boussinesq
    ``rho_at(T)``       density of the chosen model [kg/m3]      ``cp_at(T)``  specific heat of the chosen model
    ``beta``            library ``derived.liquid.beta`` [1/K] (used unless the EoS is Boussinesq)

    Returns ``rhoRef``, ``beta``, ``Tref`` and ``CpRef`` (None where an input is missing):
    Tref = T0 of the Boussinesq model else Tliquidus; rhoRef = rho0 of the Boussinesq model else the density at
    Tref; CpRef = the thermo model's cp at Tliquidus (only used with ``thermoMode lookup``)."""
    out = {'rhoRef': None, 'beta': None, 'Tref': None, 'CpRef': None}
    if rho_boussinesq and _num(rho_boussinesq.get('T0')) is not None:
        out['Tref'] = _num(rho_boussinesq['T0'])
        out['rhoRef'] = _num(rho_boussinesq.get('rho0'))
        out['beta'] = _num(rho_boussinesq.get('beta'))
    else:
        out['Tref'] = sl.Tliquidus
        if rho_at is not None and sl.Tliquidus is not None:
            out['rhoRef'] = _num(rho_at(sl.Tliquidus))
        out['beta'] = _num(beta)
    if cp_at is not None and sl.Tliquidus is not None:
        out['CpRef'] = _num(cp_at(sl.Tliquidus))
    return out


def window_problems(data_range, case_range, model_ranges: dict | None = None) -> list:
    """The PCM operating-window rule (plan 5.4) as messages.

    ``data_range`` = (Tlo, Thi) over which the library holds liquid data, ``case_range`` = (lowest, highest)
    temperature of the case, ``model_ranges`` = {model key: (Tlo, Thi)} for every T-dependent model. Frozen cells
    sit below Tsolidus, so the window is the case's lowest to highest temperature; a model that does not cover it
    is not extrapolated: the constant form, or a table clamped with the clamp reported, is offered instead."""
    out = []
    lo, hi = case_range
    if data_range is not None:
        dlo, dhi = data_range
        if lo < dlo - 1e-9:
            out.append(f'The case reaches {lo:g} K, below the liquid data ({dlo:g} K): properties are held at their '
                       f'{dlo:g} K values below it (clamped, reported in the generation report).')
        if hi > dhi + 1e-9:
            out.append(f'The case reaches {hi:g} K, above the liquid data ({dhi:g} K): properties are held at their '
                       f'{dhi:g} K values above it (clamped, reported in the generation report).')
    for key, (mlo, mhi) in sorted((model_ranges or {}).items()):
        if lo < mlo - 1e-9 or hi > mhi + 1e-9:
            out.append(f'Model {key} ({mlo:g}..{mhi:g} K) does not cover {lo:g}..{hi:g} K and is not extrapolated: '
                       f'use the constant form or the clamped table.')
    return out
