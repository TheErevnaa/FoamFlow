# -*- coding: utf-8 -*-
"""CoreDB access for the dedicated solidification & melting entries (plan s3, s4).

Subtree: ``/models/phaseChange/solidificationMelting/entry`` (one element per
``(region, name)``, schema v72). Writes go through ``with coredb.CoreDB() as db:`` (the
CoreDB transaction rule); reads work on a plain ``CoreDB()`` too.

Everything with rules in it is in ``foamflow.base.solidification`` and takes plain data;
this module only turns the stored case into that data (``material_facts``, ``region_facts``)
and stores the answers.
"""
from __future__ import annotations

import logging
import os
import re
from typing import Optional

import yaml

from foamflow.base.solidification import conflicts as cf
from foamflow.base.solidification import emission, promotion
from foamflow.base.solidification.entry import (
    MODEL_KIND, SCHEMA_VERSION, MaterialFacts, SolidificationEntry, resolve, validate_entry_values)
from foamflow.base.solidification.gates import (
    RegionFacts, evaluate_gates, refusal_text)
from foamflow.coredb import coredb

logger = logging.getLogger(__name__)

NS = 'https://foamflow.org'
ROOT_XPATH = '/models/phaseChange/solidificationMelting'
ENTRY_XPATH = ROOT_XPATH + '/entry'
YAML_XPATH = '/models/fvModels/additionalModels'

_FLOATS = ('initialFraction', 'Tsol', 'Tliq', 'L', 'numericalMushyHalfWidth', 'Cu', 'q', 'relax',
           'alpha1e', 'CpRef', 'rhoRef', 'beta')
_BOOLS = ('enabled', 'useBuoyancy', 'promotedFromAdditional')
_ORDER = ('region', 'name', 'enabled', 'cellZoneScope', 'cellZones', 'initialState', 'initialFraction',
          'Tsol', 'Tliq', 'L', 'numericalMushyHalfWidth', 'Cu', 'q', 'relax', 'alpha1e', 'thermoMode',
          'CpRef', 'rhoRef', 'beta', 'useBuoyancy', 'promotedFromAdditional', 'promotedFromYamlIndex',
          'promotedFromYaml', 'schemaVersion')


def _local(tag) -> str:
    return str(tag).split('}', 1)[-1]


def _fmt(v) -> str:
    if isinstance(v, bool):
        return 'true' if v else 'false'
    if isinstance(v, float):
        return repr(v)
    return str(v)


def _esc(s: str) -> str:
    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def entry_to_xml(e: SolidificationEntry) -> str:
    """The ``<entry>`` element text for ``e`` (optional values are written only when set)."""
    vals = {
        'region': e.region, 'name': e.name, 'enabled': e.enabled, 'cellZoneScope': e.cellZoneScope,
        'cellZones': ' '.join(e.cellZones), 'initialState': e.initialState,
        'initialFraction': e.initialFraction, 'Tsol': e.Tsol, 'Tliq': e.Tliq, 'L': e.L,
        'numericalMushyHalfWidth': e.numericalMushyHalfWidth, 'Cu': e.Cu, 'q': e.q, 'relax': e.relax,
        'alpha1e': e.alpha1e, 'thermoMode': e.thermoMode, 'CpRef': e.CpRef, 'rhoRef': e.rhoRef,
        'beta': e.beta, 'useBuoyancy': e.useBuoyancy, 'promotedFromAdditional': e.promotedFromAdditional,
        'promotedFromYamlIndex': e.promotedFromYamlIndex, 'promotedFromYaml': e.promotedFromYaml,
        'schemaVersion': e.schemaVersion,
    }
    parts = []
    for k in _ORDER:
        v = vals[k]
        if v is None or (k in ('promotedFromYaml', 'cellZones') and v == ''):
            continue
        if k == 'promotedFromAdditional' and not v:
            continue
        parts.append(f'<{k}>{_esc(_fmt(v))}</{k}>')
    return f'<entry xmlns="{NS}">' + ''.join(parts) + '</entry>'


def entry_from_element(el) -> SolidificationEntry:
    raw = {_local(c.tag): (c.text or '') for c in el}
    e = SolidificationEntry()
    e.region = raw.get('region', '')
    e.name = raw.get('name', '')
    for k in _BOOLS:
        if k in raw:
            setattr(e, k, raw[k].strip().lower() in ('true', '1'))
    for k in _FLOATS:
        if raw.get(k, '').strip() != '':
            try:
                setattr(e, k, float(raw[k]))
            except ValueError:
                logger.warning('solidification entry %s: %s=%r is not a number', e.name, k, raw[k])
    for k in ('cellZoneScope', 'initialState', 'thermoMode'):
        if raw.get(k):
            setattr(e, k, raw[k].strip())
    e.cellZones = raw.get('cellZones', '').split()
    e.numericalMushyHalfWidth = e.numericalMushyHalfWidth or 0.0
    e.promotedFromYaml = raw.get('promotedFromYaml', '')
    if raw.get('promotedFromYamlIndex', '').strip().lstrip('-').isdigit():
        e.promotedFromYamlIndex = int(raw['promotedFromYamlIndex'])
    try:
        e.schemaVersion = int(raw.get('schemaVersion', SCHEMA_VERSION))
    except ValueError:
        e.schemaVersion = SCHEMA_VERSION
    return e


class SolidificationDB:
    """Static access to the dedicated entries."""

    # ------------------------------------------------------------------ read
    @staticmethod
    def entries(db=None) -> list:
        db = db or coredb.CoreDB()
        try:
            return [entry_from_element(el) for el in db.getElements(ENTRY_XPATH)]
        except (LookupError, ValueError):
            return []

    @classmethod
    def entries_in_region(cls, region: str, db=None) -> list:
        return [e for e in cls.entries(db) if e.region == region]

    @classmethod
    def get(cls, region: str, name: str, db=None) -> Optional[SolidificationEntry]:
        return next((e for e in cls.entries(db) if e.region == region and e.name == name), None)

    # ------------------------------------------------------------------ write
    @classmethod
    def _store(cls, db, entries) -> None:
        body = ''.join(entry_to_xml(e) for e in entries)
        from lxml import etree
        element = etree.fromstring(f'<solidificationMelting xmlns="{NS}">{body}</solidificationMelting>')
        if not db.exists('/models/phaseChange'):
            db.addElementFromString('/models', f'<phaseChange xmlns="{NS}"/>')
        if db.exists(ROOT_XPATH):
            db.replaceElement(ROOT_XPATH, element)
        else:
            db.addElement('/models/phaseChange', element)

    @classmethod
    def save(cls, entry: SolidificationEntry, db=None, *, rename_from: Optional[str] = None) -> None:
        """Insert or replace the entry keyed ``(region, name)``. Names are written once: a rename is
        refused here; use ``rename`` (which also moves the stored field)."""
        owned = db is None
        if owned:
            with coredb.CoreDB() as db:
                return cls.save(entry, db, rename_from=rename_from)
        problems = validate_entry_values(entry)
        problems = [p for p in problems if p.startswith('Name')]
        if problems:
            raise ValueError(problems[0])
        entries = [e for e in cls.entries(db) if e.key != entry.key]
        previous = next((e for e in cls.entries(db) if e.key == entry.key), None)
        if previous is not None:
            entries.insert(cls.entries(db).index(previous), entry)
        else:
            entries.append(entry)
        cls._store(db, entries)

    @classmethod
    def remove(cls, region: str, name: str, db=None) -> bool:
        if db is None:
            with coredb.CoreDB() as db:
                return cls.remove(region, name, db)
        entries = cls.entries(db)
        kept = [e for e in entries if (e.region, e.name) != (region, name)]
        if len(kept) == len(entries):
            return False
        cls._store(db, kept)
        return True

    @classmethod
    def set_enabled(cls, region: str, name: str, enabled: bool, db=None) -> None:
        if db is None:
            with coredb.CoreDB() as db:
                return cls.set_enabled(region, name, enabled, db)
        e = cls.get(region, name, db)
        if e is None:
            raise LookupError(f'{name} in region {region!r}')
        cls.save(e.copy(enabled=enabled), db)

    @staticmethod
    def unique_name(region: str, base: str = MODEL_KIND, db=None) -> str:
        """``solidificationMelting_<region>_<n>`` style default name (plan s2): stable once created."""
        taken = {e.name for e in SolidificationDB.entries(db) if e.region == region}
        stem = base if not region else f'{base}_{region}'
        stem = re.sub(r'[^A-Za-z0-9_]', '_', stem)
        if stem not in taken:
            return stem
        i = 2
        while f'{stem}_{i}' in taken:
            i += 1
        return f'{stem}_{i}'

    # ------------------------------------------------------------------ YAML (the generic editor)
    @staticmethod
    def yaml_text(db=None) -> str:
        db = db or coredb.CoreDB()
        try:
            return db.getValue(YAML_XPATH) or ''
        except LookupError:
            return ''

    @classmethod
    def yaml_entries(cls, db=None) -> list:
        """The parsed additionalModels list ([] when empty or unreadable)."""
        text = cls.yaml_text(db).strip()
        if not text:
            return []
        try:
            data = yaml.safe_load(text) or []
        except yaml.YAMLError:
            return []
        return data if isinstance(data, list) else []

    @staticmethod
    def _write_yaml(db, entries: list) -> None:
        text = yaml.safe_dump(entries, sort_keys=False) if entries else ''
        if not db.exists(YAML_XPATH):
            if not text:
                return
            from foamflow.commands.models.fvmodels import FV_MODELS_XPATH, _ensure   # Q-KRW-1: not the window's
            _ensure(db, FV_MODELS_XPATH, 'additionalModels')
        db.setValue(YAML_XPATH, text)

    # ------------------------------------------------------------------ conflicts (plan s3)
    @classmethod
    def selections(cls, db=None) -> list:
        sels = [cf.selection_from_entry(e) for e in cls.entries(db) if e.enabled]
        sels += cf.yaml_selections(cls.yaml_entries(db))
        return sels

    @classmethod
    def conflicts(cls, db=None, membership=None, disjoint=None) -> list:
        db = db or coredb.CoreDB()
        regions = list(db.getRegions())
        if membership is None:
            membership = mesh_membership_provider(regions)
        return cf.find_conflicts(cls.selections(db), regions, membership, disjoint)

    # ------------------------------------------------------------------ promotion (plan s3 item 5)
    @classmethod
    def promotion_offers(cls, db=None, region: Optional[str] = None) -> list:
        """Eligibility of every enabled ``kind: solidificationMelting`` YAML entry (optionally only
        those that apply to ``region``)."""
        db = db or coredb.CoreDB()
        regions = list(db.getRegions())
        out = []
        for i, e in enumerate(cls.yaml_entries(db)):
            if not isinstance(e, dict) or e.get('kind') != MODEL_KIND or e.get('enabled') is False:
                continue
            reg = e.get('region')
            if region is not None and reg not in (None, '') and reg != region:
                continue
            out.append(promotion.analyse(i, e, regions, lambda r: region_facts(db, r)))
        return out

    @classmethod
    def promote(cls, index: int, db=None, *, per_region: bool = False) -> list:
        """Move YAML entry ``index`` to dedicated entries. Lossless or refused (``ValueError`` naming the
        blocking key). A null-region entry needs ``per_region=True`` (the default is to decline)."""
        if db is None:
            with coredb.CoreDB() as db:
                return cls.promote(index, db, per_region=per_region)
        regions = list(db.getRegions())
        entries = cls.yaml_entries(db)
        if not 0 <= index < len(entries) or not isinstance(entries[index], dict):
            raise ValueError(f'There is no YAML entry {index + 1}.')
        src = entries[index]
        el = promotion.analyse(index, src, regions, lambda r: region_facts(db, r))
        if not el.promotable:
            raise ValueError(el.text)
        if el.needs_region_choice and not per_region:
            raise ValueError(f"YAML entry '{el.name}' applies to every region: promote it per region "
                             "(one dedicated entry per region) or leave it in YAML.")
        targets = list(regions) if el.needs_region_choice else [el.region]
        before = {r: _region_dictionaries(db, r) for r in targets}
        created = []
        source_text = yaml.safe_dump(src, sort_keys=False)
        for r in targets:
            conv, _b = promotion.convert(src, r)
            conv = promotion._match_buoyancy(conv, src, region_facts(db, r)).copy(
                promotedFromAdditional=True, promotedFromYamlIndex=index, promotedFromYaml=source_text)
            if cls.get(r, conv.name, db) is not None:
                raise ValueError(f"A dedicated entry '{conv.name}' already exists in region '{r}'.")
            cls.save(conv, db)
            created.append(conv)
        rest = [e for i, e in enumerate(entries) if i != index]
        cls._write_yaml(db, rest)
        # lossless check on the stored result; a difference rolls the transaction back
        for r in targets:
            after = _region_dictionaries(db, r)
            diff = emission.dictionary_differences(before[r], after)
            if diff:
                db.markRollbackOnly()
                raise ValueError('Promotion would change the written fvModels in region '
                                 f'"{r}" ({"; ".join(diff)}); it was rolled back.')
        return created

    @classmethod
    def undo_promotion(cls, region: str, name: str, db=None) -> None:
        """Put the YAML source back at its old index and delete the dedicated entry."""
        if db is None:
            with coredb.CoreDB() as db:
                return cls.undo_promotion(region, name, db)
        e = cls.get(region, name, db)
        if e is None or not e.promotedFromAdditional or not e.promotedFromYaml:
            raise ValueError(f"'{name}' was not promoted from the Additional fvModels list.")
        src = yaml.safe_load(e.promotedFromYaml)
        cls.remove(region, name, db)
        yaml_now = cls.yaml_entries(db)
        # a null-region source promoted for several regions is restored once, when its last copy goes
        still = [x for x in cls.entries(db) if x.promotedFromAdditional and x.name == name
                 and x.promotedFromYaml == e.promotedFromYaml]
        if not still:
            cls._write_yaml(db, promotion.insert_yaml_entry(yaml_now, src, e.promotedFromYamlIndex))

    # ------------------------------------------------------------------ generation
    @classmethod
    def generation_report(cls, db=None, membership=None) -> 'GenerationFindings':
        """Everything generation must know: blocking errors and warnings, per entry and per conflict."""
        db = db or coredb.CoreDB()
        out = GenerationFindings()
        regions = list(db.getRegions())
        enabled = [e for e in cls.entries(db) if e.enabled]
        for e in enabled:
            if e.region not in regions:
                out.errors.append(f"Solidification entry '{e.name}': region '{e.region}' does not exist.")
                continue
            facts = region_facts(db, e.region)
            problems = validate_entry_values(e, facts.material, facts.solver_module)
            out.errors += [f"Solidification entry '{e.name}': {p}" for p in problems]
            res = resolve(e, facts.material)
            results = evaluate_gates(e, facts, res)
            out.gates[e.key] = results
            for r in results:
                out.warnings += [f"Solidification entry '{e.name}': {w}" for w in r.warnings]
            if any(not r.ok for r in results):
                out.errors.append(f"Solidification entry '{e.name}' (region '{e.region}'): "
                                  + refusal_text(e, results))
            out.errors += _zone_errors(db, e)
            out.errors += _pressure_mode_errors(db, e, facts)
            out.warnings += [f"Solidification entry '{e.name}': {w}" for w in facts.probe_failures]
            if facts.solver_has_gravity and facts.gravity_nonzero:
                out.warnings.append(f"Solidification entry '{e.name}': gravity is on, so pressure-velocity "
                                    "coupling is written as SIMPLEC (consistent yes); SIMPLE with one "
                                    "corrector diverges with a melting front (planning/pcm/03_GRAVITY.md).")
            out.errors += _initial_errors(db, e, facts, res)
        mem = membership if membership is not None else mesh_membership_provider(regions)
        out.errors += cf.generation_errors(cf.find_conflicts(cls.selections(db), regions, mem))
        return out


class GenerationFindings:
    def __init__(self):
        self.errors: list = []
        self.warnings: list = []
        self.gates: dict = {}

    @property
    def ok(self) -> bool:
        return not self.errors


# --------------------------------------------------------------------------- helpers: facts
def _region_dictionaries(db, region: str) -> dict:
    """{name: normalised dictionary} of every solidificationMelting model the writer would emit in
    ``region`` from the YAML list and the dedicated entries together (the lossless comparison)."""
    out = {}
    facts = region_facts(db, region)
    for e in SolidificationDB.yaml_entries(db):
        if isinstance(e, dict) and e.get('kind') == MODEL_KIND and e.get('enabled') is not False:
            if e.get('region') in (None, '') or e.get('region') == region:
                out[str(e.get('name') or MODEL_KIND)] = emission.yaml_dictionary(e)
    for e in SolidificationDB.entries_in_region(region, db):
        if e.enabled:
            out[e.name] = emission.dedicated_dictionary(e, facts)
    return out


def _zone_errors(db, e: SolidificationEntry) -> list:
    if e.cellZoneScope != 'zones':
        return []
    try:
        known = {n for _i, n in db.getCellZones(e.region)}
    except (LookupError, ValueError):
        known = set()
    if not known and not db.hasMesh():
        return []        # the mesh is not loaded: the zone cannot be checked yet
    return [f"Solidification entry '{e.name}': cell zone '{z}' does not exist in region '{e.region}'."
            for z in e.cellZones if z not in known]


def _initial_errors(db, e: SolidificationEntry, facts: RegionFacts, res) -> list:
    from foamflow.base.solidification.entry import from_temperature_refusal, initial_fraction
    msg = from_temperature_refusal(e, res, facts.T_initial)
    if msg:
        return [f"Solidification entry '{e.name}': {msg}"]
    try:
        initial_fraction(e, res, facts.T_initial)
    except ValueError as ex:
        return [f"Solidification entry '{e.name}': {ex}"]
    return []


def _float(db, xpath) -> Optional[float]:
    try:
        if db.exists(xpath):
            t = db.getValue(xpath)
            if t not in (None, ''):
                return float(t)
    except (LookupError, ValueError):
        pass
    return None


def _floats(db, xpath) -> list:
    try:
        if db.exists(xpath):
            return [float(x) for x in (db.getValue(xpath) or '').replace(',', ' ').split()]
    except (LookupError, ValueError):
        pass
    return []


def _poly(coeffs):
    if not coeffs:
        return None
    return lambda T: sum(c * T ** i for i, c in enumerate(coeffs))


_WINDOW = re.compile(r'\s*([-+0-9.eE]+?)\.\.([-+0-9.eE]+)\s*K')


def material_facts(db, mid) -> Optional[MaterialFacts]:
    """The material of a region as the gates and defaults read it. ``None`` when ``mid`` is unknown."""
    from foamflow.coredb.material_db import MaterialDB
    if not mid:
        return None
    try:
        base = MaterialDB.getXPath(str(mid))
        if not db.exists(base):
            return None
    except (LookupError, ValueError):
        return None

    def val(sub, default=''):
        try:
            return db.getValue(f'{base}/{sub}') if db.exists(f'{base}/{sub}') else default
        except LookupError:
            return default

    m = MaterialFacts(mid=str(mid), name=val('name'), phase=val('phase', 'liquid'))
    m.density_spec = val('density/specification', 'constant') or 'constant'
    m.specific_heat_spec = val('specificHeat/specification', 'constant') or 'constant'
    m.transport_spec = val('transport/specification', 'constant') or 'constant'
    m.rho_const = _float(db, f'{base}/density/constant')
    m.cp_const = _float(db, f'{base}/specificHeat/constant')
    m.beta_material = _float(db, f'{base}/thermal/thermalExpansionCoeff')
    if m.density_spec == 'boussinesq':
        r0, t0, b = (_float(db, f'{base}/density/boussinesq/{k}') for k in ('rho0', 'T0', 'beta'))
        if None not in (r0, t0, b):
            m.boussinesq = (r0, t0, b)
            m.rho_of_T = lambda T, r0=r0, t0=t0, b=b: r0 * (1.0 - b * (T - t0))
    elif m.density_spec == 'polynomial':
        m.rho_of_T = _poly(_floats(db, f'{base}/density/polynomial'))
    if m.specific_heat_spec == 'polynomial':
        m.cp_of_T = _poly(_floats(db, f'{base}/specificHeat/polynomial'))
    # the phaseChange block (pcm-mat's XSD element): absent on older materials and on classic ones
    pc = f'{base}/phaseChange/solidLiquid'
    m.Tsolidus = _float(db, pc + '/Tsolidus')
    m.Tliquidus = _float(db, pc + '/Tliquidus')
    m.latentHeatFusion = _float(db, pc + '/latentHeatFusion')
    if m.beta_material is None and m.latentHeatFusion is not None:
        try:      # library derived.liquid.beta / polynomial density slope (pcm-mat, plan 5.4)
            from foamflow.coredb.material_phase_change import referenceDefaults
            m.beta_material = referenceDefaults(db, str(mid)).get('beta')
        except Exception:
            logger.debug('reference defaults of material %s not readable', mid, exc_info=True)
    # provenance
    lo = f'{base}/libraryOrigin'
    m.library_id = val('libraryOrigin/id')
    m.library_grade = val('libraryOrigin/grade')
    m.library_modified = str(val('libraryOrigin/modified')).strip().lower() in ('true', '1', 'yes')
    w = _WINDOW.match(val('libraryOrigin/window') or '')
    if w:
        m.library_window = (float(w.group(1)), float(w.group(2)))
    # T-dependent models and the range they are known to be valid for
    ranges = []
    for prop, spec, constants in (('density', m.density_spec, ('constant',)),
                                  ('specific heat', m.specific_heat_spec, ('constant',)),
                                  ('transport', m.transport_spec, ('constant',))):
        if spec in constants:
            continue
        lo_hi = (None, None)
        if spec == 'table':
            lo_hi = _table_range(db, base)
        elif m.library_window is not None:
            lo_hi = m.library_window      # a library fit is valid over the window it was fitted for
        ranges.append((prop, spec, lo_hi[0], lo_hi[1]))
    m.model_ranges = ranges
    return m


def _table_range(db, base):
    try:
        from foamflow.base.material import tabulated
        w = tabulated.window(tabulated.load(db, base))
        if w is not None:
            return (w.TLow, w.THigh)
    except Exception:
        logger.debug('table range of %s not readable', base, exc_info=True)
    return (None, None)


def case_temperatures(db, rname: str) -> list:
    """Initial and boundary temperatures of the region [K], for the operating-window rule (plan s5.4)."""
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.coredb.region_db import RegionDB
    temps = []
    t0 = _float(db, RegionDB.getXPath(rname) + '/initialization/initialValues/temperature')
    if t0 is not None:
        temps.append(t0)
    try:
        for bid, _n, btype in db.getBoundaryConditions(rname):
            bx = BoundaryDB.getXPath(bid)
            if btype == 'wall':
                # only the fixed-temperature wall states a temperature; the other heat-transfer
                # kinds keep inactive defaults in the tree that are not part of the case
                if db.exists(bx + '/wall/heatTransfer/type') and                         db.getValue(bx + '/wall/heatTransfer/type') == 'constantTemperature':
                    v = _float(db, bx + '/wall/heatTransfer/temperature')
                    if v and v > 0:
                        temps.append(v)
                continue
            if btype in ('empty', 'symmetry', 'symmetryPlane', 'wedge', 'cyclic', 'cyclicAMI', 'internal'):
                continue
            el = db.getElement(bx)
            for node in el.iter():
                if _local(node.tag) == 'temperature' and (node.text or '').strip():
                    try:
                        v = float(node.text)
                    except ValueError:
                        continue
                    if v > 0:
                        temps.append(v)
    except (LookupError, ValueError):
        pass
    return temps


def region_facts(db, rname: str) -> RegionFacts:
    """Everything the gates read, from the stored case."""
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.region_db import RegionDB
    from foamflow.coredb.material_db import MaterialDB, Phase
    f = RegionFacts(region=rname)
    try:
        mid = RegionDB.getMaterial(rname)
        f.is_fluid = MaterialDB.getPhase(mid) != Phase.SOLID
    except (LookupError, ValueError, AttributeError):
        mid = None
    f.material = material_facts(db, mid)
    f.energy_on = bool(ModelsDB.isEnergyModelOn())
    try:
        f.gravity = tuple(float(c) for c in db.getVector(GeneralDB.OPERATING_CONDITIONS_XPATH + '/gravity/direction'))
    except (LookupError, ValueError, TypeError):
        f.gravity = (0.0, 0.0, 0.0)
    try:
        from foamflow.openfoam.solver import findSolver, usePrgh
        f.solver_module = findSolver().solver_module
        f.uses_prgh = bool(usePrgh())
        if len(db.getRegions()) > 1:
            f.solver_module = 'fluid' if f.is_fluid else 'solid'
    except Exception:                # a half-configured case: leave the defaults, gates will say why
        logger.debug('solver of region %s not resolvable', rname, exc_info=True)
        f.probe_failures.append(f"the solver of region '{rname}' could not be resolved, so the checks "
                                "used default case facts")
    f.T_initial = _float(db, RegionDB.getXPath(rname) + '/initialization/initialValues/temperature')
    temps = case_temperatures(db, rname)
    f.T_window = (min(temps), max(temps)) if temps else None
    return f


# --------------------------------------------------------------------------- mesh membership
def mesh_membership_provider(regions, case_root=None):
    """``membership(region, zone) -> frozenset|None`` reading ``constant/[region/]polyMesh/cellZones``.
    ``None`` for every zone when the mesh files are not there (plan s3: report unresolved)."""
    cache = {}

    def zones_of(region):
        if region in cache:
            return cache[region]
        zones = None
        try:
            from foamflow.openfoam.file_system import FileSystem
            from foamflow.services.dynamic_mesh.remesh import polymesh_io as io
            root = case_root or FileSystem.caseRoot()
            d = io.mesh_dir(str(root), region)
            if os.path.isdir(d) and io._find_file(d, 'cellZones'):
                zones = io._read_zone_file(d, 'cellZones', 'cellLabels', False)
        except Exception:
            logger.debug('cellZones of region %r not readable', region, exc_info=True)
            zones = None
        cache[region] = zones
        return zones

    def membership(region, zone):
        zs = zones_of(region)
        if zs is None or zone not in zs:
            return None
        return frozenset(int(i) for i in zs[zone])

    return membership


# --------------------------------------------------------------------------- numerics rule (03_GRAVITY s5)
def pcm_enabled_in_region(db, rname) -> bool:
    return rname is not None and _enabled_in_region(db, rname)


def _enabled_in_region(db, rname) -> bool:
    if any(e.enabled for e in SolidificationDB.entries_in_region(rname, db)):
        return True
    for e in SolidificationDB.yaml_entries(db):
        if isinstance(e, dict) and e.get('kind') == MODEL_KIND and e.get('enabled') is not False                 and e.get('region') in (None, '', rname):
            return True
    return False


def pcm_requires_simplec(db, rname) -> bool:
    """A solidificationMelting region with gravity and p_rgh needs SIMPLEC (consistent yes)."""
    if rname is None or not _enabled_in_region(db, rname):
        return False
    f = region_facts(db, rname)
    return bool(f.solver_has_gravity and f.gravity_nonzero)


def _pressure_mode_errors(db, e, facts) -> list:
    """ph_rgh writes hydrostaticInitialisation but no 0/ph_rgh on the single-phase energy family."""
    try:
        from foamflow.openfoam.v13.hydrostatic_pressure import hydrostaticPressureRequired
        if facts.solver_has_gravity and hydrostaticPressureRequired(db, e.region):
            return [f"Solidification entry '{e.name}': the hydrostatic pressure split (ph_rgh) is not "
                    "supported with a melting front; choose p_rgh in Setup > Models."]
    except Exception:
        logger.debug('pressure mode probe failed', exc_info=True)
        facts.probe_failures.append('the pressure mode could not be read, so the hydrostatic check was skipped')
    return []
