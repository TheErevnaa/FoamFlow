# -*- coding: utf-8 -*-
"""The merged material catalog: shipped library + user library + FoamFlow classic.

* ``index.json`` of the shipped library is read once, lazily (first access).
* User entries (``<settings home>/material_library_user/*.json``) are merged
  over it; a user entry with the same id SHADOWS the shipped one and is
  labelled so (``item.shadows == 'shipped'``).
* FoamFlow classic (``materials.yaml``) entries appear as ``classic:<name>``.

Entries themselves are loaded on demand (``load_entry``). No CoolProp, no Qt.
See API.md for the contract.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from . import paths
from .bibtex import BibEntry, parse_bibtex_files
from .classic import classic_entry_data, classic_id, load_classic_yaml
from .entry import (FLUID_PHASES, GRADES, GROUPS, SHADOW_LABEL, SOURCE_CLASSIC, SOURCE_LABELS,
                    SOURCE_SHIPPED, SOURCE_USER, LibraryDataError, LibraryModel, MaterialEntry, classify,
                    normalise_formula, group_of)

log = logging.getLogger(__name__)

INDEX_SCHEMA = 'foamflow-material-index/1'

# Solver families, the vocabulary of foamflow.openfoam.feature_availability.solver_family()
# plus 'solid' (a solid region: CHT / solid solvers).
SOLVER_FAMILIES = ('incompressible', 'compressible', 'multiphase', 'combustion', 'solid')


@dataclass(frozen=True)
class CatalogItem:
    """One row of the catalog (cheap; built from index.json / a user JSON / materials.yaml)."""
    id: str
    name: str
    source: str                         # 'shipped' | 'user' | 'classic'
    category: str                       # browser category, see entry.classify
    library_category: str               # category as written in the JSON
    group: str                          # browser tree group (entry.GROUPS)
    phases: tuple = ()
    aliases: tuple = ()
    subcategory: str | None = None
    grade: str = 'unrated'
    labels: tuple = ()
    shadows: str | None = None          # 'shipped' when a user entry overrides a shipped id
    file: Path | None = None
    has_grid: bool = False
    molWeight: float | None = None
    T_range: tuple | None = None
    fraction: dict | None = None        # solutions: {'basis', 'min', 'max'}
    flags: dict = field(default_factory=dict, compare=False, hash=False)

    @property
    def source_label(self) -> str:
        return SOURCE_LABELS.get(self.source, self.source)

    @property
    def key(self) -> tuple:
        return self.source, self.id


def _grade_rank(grade: str | None) -> int:
    try:
        return GRADES.index(grade)
    except ValueError:
        return len(GRADES)


class MaterialCatalog:
    """Merged, searchable catalog. Thread-safe lazy loading; cheap to construct."""

    def __init__(self, shipped_path: Path | None = None, user_path: Path | None = None,
                 classic_path: Path | None = None, *, include_user: bool = True,
                 include_classic: bool = True, entry_cache_size: int = 64):
        self._shipped_path = Path(shipped_path) if shipped_path else None
        self._user_path = Path(user_path) if user_path else None
        self._classic_path = Path(classic_path) if classic_path else None
        self._include_user = include_user
        self._include_classic = include_classic
        self._lock = threading.RLock()
        self._index: dict | None = None
        self._index_sha: str | None = None
        self._shipped: dict[str, CatalogItem] | None = None
        self._user: dict[str, CatalogItem] | None = None
        self._user_data: dict[str, dict] = {}
        self._classic: dict[str, CatalogItem] | None = None
        self._classic_raw: dict[str, dict] = {}
        self._merged: dict[str, CatalogItem] | None = None
        self._bib: dict[str, BibEntry] | None = None
        self._search_extra: dict[tuple, tuple] | None = None
        self._summaries: dict[tuple, dict] = {}
        self._entries: OrderedDict = OrderedDict()
        self._entry_cache_size = entry_cache_size
        self.load_errors: list[str] = []

    # ------------------------------------------------------------- paths
    @property
    def shipped_path(self) -> Path:
        return self._shipped_path or paths.shipped_library_path()

    @property
    def user_path(self) -> Path:
        return self._user_path or paths.user_library_path()

    @property
    def classic_path(self) -> Path:
        return self._classic_path or paths.classic_materials_path()

    # ------------------------------------------------------------- loading
    def _load_shipped(self):
        items: dict[str, CatalogItem] = {}
        index_path = self.shipped_path / 'index.json'
        try:
            raw = index_path.read_bytes()
            index = json.loads(raw.decode('utf-8'))
        except (OSError, ValueError) as e:
            self.load_errors.append(f'shipped library index not readable: {index_path} ({e})')
            self._index, self._index_sha = {}, None
            return items
        if index.get('schema') != INDEX_SCHEMA:
            self.load_errors.append(f'{index_path}: schema {index.get("schema")!r} is not {INDEX_SCHEMA!r}')
        self._index, self._index_sha = index, hashlib.sha256(raw).hexdigest()
        for rec in index.get('materials') or []:
            flags = rec.get('flags') or {}
            place = classify(rec.get('category'), rec.get('subcategory'), rec.get('phases'), flags,
                             flags.get('source_tool'))
            tr = (rec['Tmin'], rec['Tmax']) if rec.get('Tmin') is not None and rec.get('Tmax') is not None else None
            items[rec['id']] = CatalogItem(
                id=rec['id'], name=rec.get('name') or rec['id'], source=SOURCE_SHIPPED,
                category=place['category'], library_category=rec.get('category'), group=place['group'],
                phases=tuple(place['phases']), aliases=tuple(rec.get('aliases') or ()),
                subcategory=rec.get('subcategory'), grade=rec.get('quality_overall') or 'unrated',
                labels=tuple(place['labels']), file=self.shipped_path / rec['file'],
                has_grid=bool(rec.get('has_grid')), molWeight=rec.get('molWeight'), T_range=tr,
                fraction=rec.get('fraction'), flags=flags)
        return items

    def _load_user(self):
        items: dict[str, CatalogItem] = {}
        self._user_data = {}
        if not self._include_user:
            return items
        root = self.user_path
        if not root.is_dir():
            return items
        for path in sorted(root.glob('*.json')):
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError) as e:
                self.load_errors.append(f'user entry not readable: {path} ({e})')
                continue
            if data.get('schema') != 'foamflow-material/1' or not data.get('id'):
                self.load_errors.append(f'user entry skipped (not foamflow-material/1): {path}')
                continue
            if path.stem != data['id']:
                self.load_errors.append(f'user entry skipped (file name {path.name} != id {data["id"]}): {path}')
                continue
            phases = data.get('phases') or []
            place = classify(data.get('category'), data.get('subcategory'), phases, data.get('flags') or {},
                             (data.get('source') or {}).get('tool'))
            if not place['phases']:
                from .entry import _infer_phases
                place['phases'] = _infer_phases(data)
            consts = data.get('constants') or {}
            tr = (consts['Tmin'], consts['Tmax']) if consts.get('Tmin') is not None and consts.get('Tmax') is not None else None
            items[data['id']] = CatalogItem(
                id=data['id'], name=data.get('name') or data['id'], source=SOURCE_USER,
                category=place['category'], library_category=data.get('category'), group=place['group'],
                phases=tuple(place['phases']), aliases=tuple(data.get('aliases') or ()),
                subcategory=data.get('subcategory'),
                grade=(data.get('quality') or {}).get('overall') or 'user', labels=tuple(place['labels']),
                file=path, has_grid=bool((data.get('grid') or {}).get('file')),
                molWeight=consts.get('molWeight'), T_range=tr, fraction=data.get('fraction'),
                flags=_userFlags(data))
            self._user_data[data['id']] = data
        return items

    def _load_classic(self):
        items: dict[str, CatalogItem] = {}
        self._classic_raw = {}
        if not self._include_classic:
            return items
        path = self.classic_path
        try:
            raw = load_classic_yaml(path)
        except Exception as e:                 # noqa: BLE001 - OSError or yaml.YAMLError
            self.load_errors.append(f'classic materials not readable: {path} ({e})')
            return items
        for name, values in raw.items():
            if not isinstance(values, dict):
                continue
            data = classic_entry_data(str(name), values)
            self._classic_raw[data['id']] = data
            items[data['id']] = CatalogItem(
                id=data['id'], name=data['name'], source=SOURCE_CLASSIC, category='classic',
                library_category='classic', group=group_of('classic'), phases=tuple(data['phases']),
                aliases=tuple(data['aliases']), subcategory=data.get('subcategory'), grade='unrated',
                labels=(), file=path, molWeight=data['constants'].get('molWeight'))
        return items

    def _ensure(self) -> dict[str, CatalogItem]:
        with self._lock:
            if self._shipped is None:
                self._shipped = self._load_shipped()
            if self._user is None:
                self._user = self._load_user()
            if self._classic is None:
                self._classic = self._load_classic()
            if self._merged is None:
                merged: dict[str, CatalogItem] = dict(self._shipped)
                for uid, item in self._user.items():
                    if uid in self._shipped:
                        item = CatalogItem(**{**item.__dict__, 'shadows': SOURCE_SHIPPED,
                                              'labels': tuple(item.labels) + (SHADOW_LABEL,)})
                        self._user[uid] = item
                    merged[uid] = item
                merged.update(self._classic)
                self._merged = merged
            return self._merged

    def refresh(self):
        """Re-read the user library and the classic file (shipped index is kept)."""
        with self._lock:
            self._user = None
            self._classic = None
            self._merged = None
            self._search_extra = None
            self._summaries = {k: v for k, v in self._summaries.items() if k[0] == SOURCE_SHIPPED}
            self._entries = OrderedDict((k, v) for k, v in self._entries.items() if k[0] == SOURCE_SHIPPED)
            self.load_errors = [e for e in self.load_errors if e.startswith('shipped')]

    refresh_user = refresh

    # ------------------------------------------------------------- basic access
    def items(self) -> list[CatalogItem]:
        """Every visible item (shipped entries shadowed by a user entry are hidden)."""
        return list(self._ensure().values())

    def __len__(self):
        return len(self._ensure())

    def __iter__(self):
        return iter(self.items())

    def __contains__(self, item_id):
        return item_id in self._ensure()

    def get(self, item_id: str, source: str | None = None) -> CatalogItem | None:
        merged = self._ensure()
        if source is None:
            return merged.get(item_id)
        layer = {SOURCE_SHIPPED: self._shipped, SOURCE_USER: self._user, SOURCE_CLASSIC: self._classic}.get(source)
        return (layer or {}).get(item_id)

    def shadowed(self) -> list[CatalogItem]:
        """Shipped items hidden by a user entry with the same id."""
        self._ensure()
        return [self._shipped[i] for i in self._user if i in self._shipped]

    @property
    def index(self) -> dict:
        self._ensure()
        return self._index or {}

    @property
    def index_sha256(self) -> str | None:
        self._ensure()
        return self._index_sha

    @property
    def library_version(self) -> str:
        """``foamflow-material-index/1@<first 12 hex of sha256(index.json)>``."""
        self._ensure()
        schema = (self._index or {}).get('schema') or INDEX_SCHEMA
        return f'{schema}@{(self._index_sha or "missing")[:12]}'

    def categories(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for it in self.items():
            out[it.category] = out.get(it.category, 0) + 1
        return out

    def groups(self) -> dict[str, int]:
        """Browser tree groups in display order, with counts (empty groups omitted)."""
        counts: dict[str, int] = {}
        for it in self.items():
            counts[it.group] = counts.get(it.group, 0) + 1
        return {g: counts[g] for g in GROUPS if g in counts}

    # ------------------------------------------------------------- references
    @property
    def bib(self) -> dict[str, BibEntry]:
        with self._lock:
            if self._bib is None:
                root = self.shipped_path
                files = [root / 'references.bib'] + sorted((root / 'condensed').glob('_references_*.bib'))
                self._bib = parse_bibtex_files(files)
            return self._bib

    def reference(self, key: str) -> BibEntry | None:
        return self.bib.get(key)

    # ------------------------------------------------------------- entries
    def load_entry(self, item_or_id, source: str | None = None) -> MaterialEntry:
        item = item_or_id if isinstance(item_or_id, CatalogItem) else self.get(item_or_id, source)
        if item is None:
            raise KeyError(f'no material {item_or_id!r}' + (f' in source {source!r}' if source else ''))
        ck = item.key
        with self._lock:
            if ck in self._entries:
                self._entries.move_to_end(ck)
                return self._entries[ck]
        placement = {'category': item.category, 'phases': list(item.phases), 'group': item.group,
                     'labels': [l for l in item.labels if l != SHADOW_LABEL]}
        if item.source == SOURCE_CLASSIC:
            entry = MaterialEntry(self._classic_raw[item.id], source=SOURCE_CLASSIC, placement=placement)
        else:
            entry = MaterialEntry.from_file(item.file, source=item.source, bib_lookup=self.reference,
                                            placement=placement, shadows=item.shadows)
        with self._lock:
            self._entries[ck] = entry
            while len(self._entries) > self._entry_cache_size:
                self._entries.popitem(last=False)
        return entry

    def _raw_for(self, item: CatalogItem) -> dict:
        if item.source == SOURCE_CLASSIC:
            return self._classic_raw[item.id]
        if item.source == SOURCE_USER:
            return self._user_data[item.id]
        return json.loads(Path(item.file).read_text(encoding='utf-8'))

    # ------------------------------------------------------------- search
    def _extras(self) -> dict[tuple, tuple]:
        """(formula as written, plain formula, CAS) per item, read lazily from the JSONs."""
        with self._lock:
            if self._search_extra is None:
                extra = {}
                for it in self._ensure().values():
                    try:
                        data = self._raw_for(it)
                    except (OSError, ValueError):
                        continue
                    formula = data.get('formula')
                    extra[it.key] = (formula, normalise_formula(formula), data.get('cas'))
                self._search_extra = extra
            return self._search_extra

    def search(self, text: str, items: Iterable[CatalogItem] | None = None) -> list[CatalogItem]:
        """Match by id, name, alias, chemical formula or CAS number, best match first.

        Ranking: exact id/name/alias/CAS/formula (formula exact is case-
        sensitive: 'CO' is not 'Co'), then prefix, then substring, then a
        case-insensitive formula match.
        """
        pool = list(items) if items is not None else self.items()
        q = (text or '').strip()
        if not q:
            return pool
        qf = q.casefold()
        extras = None
        scored = []
        for it in pool:
            names = [it.id, it.name, *it.aliases]
            folded = [n.casefold() for n in names if n]
            score = None
            if qf in folded:
                score = 0
            elif any(n.startswith(qf) for n in folded):
                score = 1
            elif any(qf in n for n in folded):
                score = 2
            if score is None or score > 0:
                if extras is None:
                    extras = self._extras()
                formula, plain, cas = extras.get(it.key, (None, None, None))
                if cas and q == cas:
                    score = 0
                elif q in (formula, plain):
                    score = 0
                elif score is None and plain and qf == plain.casefold():
                    score = 3
            if score is not None:
                scored.append((score, _group_rank(it.group), it.name.casefold(), it))
        scored.sort(key=lambda t: t[:3])
        return [t[3] for t in scored]

    # ------------------------------------------------------------- suitability
    def model_summary(self, item: CatalogItem) -> dict:
        """{(phase, category): [(precompiled, meets_tolerance, fraction), ...]} of usable models.

        Built from the entry JSON flags (cheap; no npz read). Invalid models
        are left out.
        """
        ck = item.key
        if ck in self._summaries:
            return self._summaries[ck]
        try:
            data = self._raw_for(item)
        except (OSError, ValueError) as e:
            self.load_errors.append(f'entry not readable: {item.file} ({e})')
            data = {}
        solid = data.get('category') in ('solid',) or item.category in ('solid', 'solid/layer')
        generic_fluid = item.category == 'fluid/generic'
        summary: dict = {}
        for key, m in (data.get('models') or {}).items():
            if not isinstance(m, dict):
                continue
            lm = LibraryModel(key, m, None, solid_entry=solid)
            if not lm.usable or (generic_fluid and lm.phase == 'solid'):
                continue
            summary.setdefault((lm.phase, lm.category), []).append(
                (lm.precompiled, bool(lm.meets_tolerance), lm.fraction, lm.form))
        if solid and 'rho' in (data.get('constants') or {}) and (data.get('constants') or {}).get('rho') is not None:
            summary.setdefault(('solid', 'eos'), []).append((True, True, None, 'rhoConst'))
        self._summaries[ck] = summary
        return summary

    def suitable(self, item: CatalogItem, solver_family: str, precompiled_only: bool = False) -> bool:
        """Can this material be used by ``solver_family`` (see API.md for the rules)?"""
        if solver_family not in SOLVER_FAMILIES:
            raise ValueError(f'unknown solver family {solver_family!r}; one of {SOLVER_FAMILIES}')
        if item.category == 'fluid/humid-air':
            return solver_family in ('incompressible', 'compressible', 'multiphase')
        s = self.model_summary(item)

        def has(phase, category, form=None, fraction='any'):
            for pre, _ok, frac, f in s.get((phase, category), ()):
                if precompiled_only and not pre:
                    continue
                if form is not None and f != form:
                    continue
                if fraction != 'any' and frac != fraction:
                    continue
                return True
            return False

        def fractions(phase):
            fr = set()
            for (ph, _c), rows in s.items():
                if ph == phase:
                    fr.update(r[2] for r in rows)
            return fr or {None}

        def incompressible():
            for ph in ('liquid', 'gas'):
                for fr in fractions(ph):
                    if has(ph, 'eos', 'rhoConst', fr) and has(ph, 'transport', 'const', fr):
                        return True
            return False

        def compressible():
            for ph in FLUID_PHASES:
                for fr in fractions(ph):
                    if has(ph, 'eos', None, fr) and has(ph, 'thermo', None, fr) and has(ph, 'transport', None, fr):
                        return True
            return False

        if solver_family == 'solid':
            return has('solid', 'thermo') and has('solid', 'transport') and has('solid', 'eos')
        if solver_family == 'combustion':
            return has('gas', 'thermo', 'janaf')
        if solver_family == 'incompressible':
            return incompressible()
        if solver_family == 'compressible':
            return compressible()
        return incompressible() or compressible()          # multiphase

    # ------------------------------------------------------------- filter
    def filter(self, *, text: str | None = None, category=None, group=None, phase=None, grade=None,
               min_grade: str | None = None, source=None, precompiled_only: bool = False,
               solver_family: str | None = None, pcm: bool | None = None) -> list[CatalogItem]:
        """Search + filters. Every argument is optional; multi-valued ones take a str or an iterable.

        ``category``: exact browser category ('fluid/pure') or a top-level
        prefix ('fluid', 'solid', 'species'). ``precompiled_only`` without a
        family keeps entries usable by at least one family with precompiled
        models only. ``pcm=True`` keeps entries with a complete solid/liquid block usable in a
        liquid region (flag ``pcm``), ``pcm=False`` the others. Results keep search ranking when ``text`` is given, else
        group order then name.
        """
        cats = _as_set(category)
        groups = _as_set(group)
        phases = _as_set(phase)
        grades = _as_set(grade)
        sources = _as_set(source)
        out = []
        for it in self.items():
            if cats and not (it.category in cats or it.category.split('/')[0] in cats):
                continue
            if groups and it.group not in groups:
                continue
            if phases and not phases.intersection(it.phases):
                continue
            if grades and it.grade not in grades:
                continue
            if min_grade is not None and _grade_rank(it.grade) > _grade_rank(min_grade):
                continue
            if sources and it.source not in sources:
                continue
            if pcm is not None and bool(it.flags.get('pcm')) != pcm:
                continue
            out.append(it)
        if solver_family is not None:
            out = [it for it in out if self.suitable(it, solver_family, precompiled_only)]
        elif precompiled_only:
            out = [it for it in out
                   if any(self.suitable(it, fam, True) for fam in SOLVER_FAMILIES)]
        if text:
            return self.search(text, out)
        out.sort(key=lambda it: (_group_rank(it.group), it.name.casefold()))
        return out

    # ------------------------------------------------------------- user library
    def user_library(self):
        """A :class:`UserLibrary` on this catalog's user path; edits refresh the catalog."""
        from .user_library import UserLibrary
        return UserLibrary(self.user_path, on_change=self.refresh, shipped_path=self.shipped_path)


def _userFlags(data: dict) -> dict:
    """A user entry's flags plus ``pcm`` when it carries a complete solid/liquid block and a liquid phase."""
    flags = dict(data.get('flags') or {})
    try:
        from . import phase_change as PC
        sl = PC.solid_liquid(data)
        if sl is not None and sl.complete and 'liquid' in (data.get('phases') or _phasesOf(data)):
            flags['pcm'] = True
    except Exception:          # noqa: BLE001 - a malformed block must not hide the entry
        log.warning('Malformed solid/liquid block in user entry %r; phase-change flag not set',
                    data.get('id') or data.get('name'), exc_info=True)
    return flags


def _phasesOf(data: dict) -> list:
    from .entry import _infer_phases
    return list(_infer_phases(data))


def _group_rank(group: str) -> int:
    try:
        return GROUPS.index(group)
    except ValueError:
        return len(GROUPS)


def _as_set(value) -> set:
    if value is None:
        return set()
    if isinstance(value, str):
        return {value}
    return set(value)


# ----------------------------------------------------------------------------- shared instance
_default: MaterialCatalog | None = None
_default_lock = threading.Lock()


def default_catalog() -> MaterialCatalog:
    """The process-wide catalog on the default paths (created lazily)."""
    global _default
    with _default_lock:
        if _default is None:
            _default = MaterialCatalog()
        return _default


def reset_default_catalog():
    global _default
    with _default_lock:
        _default = None
