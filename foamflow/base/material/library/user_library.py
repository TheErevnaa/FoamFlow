# -*- coding: utf-8 -*-
"""The user's own material library: ``<settings home>/material_library_user/``.

Same format as the shipped library (``foamflow-material/1``): one
``<id>.json`` per entry and, when it has tables or data points, one
``<id>.models.npz`` next to it. Export/import move exactly those files.
The shipped library is never written: a UserLibrary refuses a root inside it.

A user entry with the same id as a shipped entry shadows it in the catalog.
"""
from __future__ import annotations

import copy
import json
import math
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

import numpy as np

from . import paths
from .bibtex import BibEntry, parse_bibtex
from .entry import (CATEGORIES, DEFAULT_TOLERANCE, FLUID_PHASES, PARAMETERS, PRECOMPILED, SCHEMA,
                    SOURCE_CLASSIC, SOURCE_USER, DataPoints, LibraryDataError, LibraryModel, MaterialEntry,
                    Table1D, Table2D, _TOP_LEVEL_TABLE, _X_PREFIX)

ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.+-]{0,127}$')
USER_CATEGORIES = tuple(c for c in CATEGORIES if c != 'classic')
GENERATOR = 'foamflow.base.material.library.user_library'

# Model metadata a caller may pass along with the v13 keywords.
MODEL_META_KEYS = ('T_range', 'p', 'max_rel_err', 'rms_rel_err', 'meets_tolerance', 'precompiled', 'origin',
                   'category', 'notes', 'note', 'order', 'mu_max_rel_err', 'kappa_max_rel_err', 'fit')


class UserLibraryError(ValueError):
    """A save/import was refused; the message says why."""


def make_id(name: str) -> str:
    """A filesystem-safe id from a display name ('My oil (2024)' -> 'My_oil_2024')."""
    s = re.sub(r'[^A-Za-z0-9_.+-]+', '_', str(name or '').strip()).strip('_.')
    s = re.sub(r'_+', '_', s)
    if not s or not s[0].isalnum():
        s = f'm_{s}' if s else 'material'
    return s[:128]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


@dataclass
class UserMaterialSpec:
    """Everything a user entry holds. ``models`` maps a model key
    (``'<phase>.<form>'``, ``'x=<x>.<phase>.<form>'`` or a solid form such as
    ``'constIsoSolid'``) to a dict of the form's v13 keywords
    (``entry.PARAMETERS[form]``) plus optional metadata (``MODEL_META_KEYS``).
    Keyword values may be numbers, coefficient lists, :class:`Table1D` /
    :class:`Table2D`, an (n, 2) array, or for ``liquidProperties`` functions
    ``{'type': 'NSRDS5', 'coeffs': {...}}`` / ``{'type': 'table', 'values': Table1D}``.
    """
    name: str
    category: str = 'fluid/pure'
    phases: list = field(default_factory=list)
    constants: dict = field(default_factory=dict)
    models: dict = field(default_factory=dict)
    data_points: list = field(default_factory=list)       # [DataPoints]
    references: dict = field(default_factory=dict)        # role -> bibkey | [bibkeys]
    bib: dict = field(default_factory=dict)               # key -> BibEntry | {'type','fields'} ; or str BibTeX
    note: str | None = None
    aliases: list = field(default_factory=list)
    formula: str | None = None
    cas: str | None = None
    subcategory: str | None = None
    grade: str | None = None                              # default 'user'
    cautions: list = field(default_factory=list)
    origin: dict | None = None                            # where it came from (library id/version/sha256, case)
    phase_change: dict | None = None

    @classmethod
    def from_entry(cls, entry: MaterialEntry, *, name: str | None = None, note: str | None = None,
                   catalog_version: str | None = None) -> 'UserMaterialSpec':
        """A spec copying a shipped, classic or user entry (invalid models are not copied)."""
        models = {}
        for key, m in entry.all_models().items():
            if not m.usable:
                continue
            params = m.parameters(resolve_tables=True)
            meta = {k: copy.deepcopy(m.raw[k]) for k in MODEL_META_KEYS if k in m.raw}
            if m.T_range is not None:
                meta['T_range'] = list(m.T_range)
            if m.p is not None and 'p' not in meta:
                meta['p'] = list(m.p) if isinstance(m.p, tuple) else m.p
            meta.setdefault('precompiled', m.precompiled)
            if m.category:
                meta.setdefault('category', m.category)
            if m.max_rel_err is not None:
                meta.setdefault('max_rel_err', m.max_rel_err)
            if m.meets_tolerance is not None:
                meta.setdefault('meets_tolerance', m.meets_tolerance)
            models[key] = {**meta, **params}
        bib = {}
        for ref in entry.references:
            if ref.entry is not None:
                bib[ref.key] = ref.entry
        category = entry.category
        if entry.source == SOURCE_CLASSIC:
            category = 'solid' if entry.phases == ['solid'] else 'fluid/pure'
        origin = {'source': entry.source, 'id': entry.id, 'sha256': entry.sha256}
        if catalog_version:
            origin['library_version'] = catalog_version
        return cls(name=name or entry.name, category=category, phases=entry.phases, constants=entry.constants,
                   models=models, data_points=list(entry.data_points.values()),
                   references=copy.deepcopy(entry.raw.get('references') or {}), bib=bib,
                   note=note if note is not None else entry.note, aliases=entry.aliases, formula=entry.formula,
                   cas=entry.cas, subcategory=entry.subcategory,
                   grade=entry.grade if entry.source == SOURCE_USER else None,
                   cautions=list(entry.cautions), origin=origin, phase_change=entry.phase_change)


class UserLibrary:
    """Read/write access to the user library directory."""

    def __init__(self, root: Path | None = None, *, on_change: Callable[[], None] | None = None,
                 shipped_path: Path | None = None):
        self._root = Path(root) if root else paths.user_library_path()
        self._on_change = on_change
        shipped = Path(shipped_path) if shipped_path else paths.shipped_library_path()
        try:
            inside = self._root.resolve().is_relative_to(shipped.resolve())
        except OSError:
            inside = False
        if inside:
            raise UserLibraryError(f'the user library may not live inside the shipped library ({shipped})')

    @property
    def root(self) -> Path:
        return self._root

    # ------------------------------------------------------------- read
    def ids(self) -> list[str]:
        if not self._root.is_dir():
            return []
        return sorted(p.stem for p in self._root.glob('*.json'))

    def exists(self, entry_id: str) -> bool:
        return self.json_path(entry_id).is_file()

    def json_path(self, entry_id: str) -> Path:
        return self._root / f'{entry_id}.json'

    def npz_path(self, entry_id: str) -> Path:
        return self._root / f'{entry_id}.models.npz'

    def load(self, entry_id: str, bib_lookup=None) -> MaterialEntry:
        path = self.json_path(entry_id)
        if not path.is_file():
            raise KeyError(f'no user material {entry_id!r}')
        return MaterialEntry.from_file(path, source=SOURCE_USER, bib_lookup=bib_lookup)

    def unique_id(self, base: str) -> str:
        base = make_id(base)
        taken = {i.casefold() for i in self.ids()}
        if base.casefold() not in taken:
            return base
        n = 2
        while f'{base}_{n}'.casefold() in taken:
            n += 1
        return f'{base}_{n}'

    # ------------------------------------------------------------- write
    def save_new(self, spec: UserMaterialSpec, *, entry_id: str | None = None,
                 overwrite: bool = False) -> MaterialEntry:
        """Write a new entry; the id defaults to ``make_id(spec.name)``."""
        entry_id = entry_id or make_id(spec.name)
        self._check_id(entry_id, allow_existing=overwrite)
        return self._write(entry_id, spec, created=None)

    def update(self, entry_id: str, spec: UserMaterialSpec) -> MaterialEntry:
        """Replace an existing entry's content (keeps its id and creation time)."""
        if not self.exists(entry_id):
            raise KeyError(f'no user material {entry_id!r}')
        created = None
        try:
            created = (json.loads(self.json_path(entry_id).read_text(encoding='utf-8')).get('source') or {}).get('created')
        except (OSError, ValueError):
            pass
        return self._write(entry_id, spec, created=created)

    def duplicate(self, entry_id: str, *, new_id: str | None = None, new_name: str | None = None) -> MaterialEntry:
        entry = self.load(entry_id)
        spec = UserMaterialSpec.from_entry(entry, name=new_name or f'{entry.name} (copy)')
        spec.origin = {'source': SOURCE_USER, 'id': entry_id, 'sha256': entry.sha256, 'duplicated': True}
        return self.save_new(spec, entry_id=new_id or self.unique_id(f'{entry_id}_copy'))

    def save_copy_of(self, entry: MaterialEntry, *, new_id: str | None = None, name: str | None = None,
                     note: str | None = None, overwrite: bool = False,
                     catalog_version: str | None = None) -> MaterialEntry:
        """Copy any entry (shipped, classic or user) into the user library.

        With ``new_id`` equal to a shipped id, the copy shadows the shipped entry.
        """
        spec = UserMaterialSpec.from_entry(entry, name=name, note=note, catalog_version=catalog_version)
        entry_id = new_id or self.unique_id(entry.id.replace('classic:', 'classic_'))
        return self.save_new(spec, entry_id=entry_id, overwrite=overwrite)

    def delete(self, entry_id: str) -> None:
        """Remove the entry's JSON and npz from the user library."""
        path = self.json_path(entry_id)
        if not path.is_file():
            raise KeyError(f'no user material {entry_id!r}')
        npz = self.npz_path(entry_id)
        path.unlink()
        if npz.is_file():
            npz.unlink()
        self._changed()

    # ------------------------------------------------------------- export / import
    def export(self, entry_id: str, dest_dir: Path) -> list[Path]:
        """Copy ``<id>.json`` (+ ``<id>.models.npz``) into ``dest_dir``; returns the written paths."""
        src = self.json_path(entry_id)
        if not src.is_file():
            raise KeyError(f'no user material {entry_id!r}')
        dest_dir = Path(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        if dest_dir.resolve() == self._root.resolve():
            raise UserLibraryError('export destination is the user library itself')
        out = [Path(shutil.copy2(src, dest_dir / src.name))]
        npz = self.npz_path(entry_id)
        if npz.is_file():
            out.append(Path(shutil.copy2(npz, dest_dir / npz.name)))
        return out

    def import_entry(self, json_path: Path, *, new_id: str | None = None, overwrite: bool = False) -> MaterialEntry:
        """Import an exported entry (its JSON plus every npz it references, from the same folder).

        Accepts user exports and shipped-library entries. ``new_id`` renames it
        (npz references are rewritten). Every table reference is checked.
        """
        json_path = Path(json_path)
        try:
            data = json.loads(json_path.read_text(encoding='utf-8'))
        except (OSError, ValueError) as e:
            raise UserLibraryError(f'{json_path}: not a readable material JSON ({e})') from e
        if data.get('schema') != SCHEMA:
            raise UserLibraryError(f'{json_path}: schema {data.get("schema")!r} is not {SCHEMA!r}')
        old_id = data.get('id')
        if not old_id:
            raise UserLibraryError(f'{json_path}: entry has no id')
        entry_id = new_id or old_id
        self._check_id(entry_id, allow_existing=overwrite)
        if data.get('category') not in USER_CATEGORIES:
            raise UserLibraryError(f'{json_path}: category {data.get("category")!r} is not one of {USER_CATEGORIES}')
        try:
            _check_finite_json(data, 'entry')
        except UserLibraryError as e:
            raise UserLibraryError(f'{json_path}: {e}') from e

        # The probe entry: every table must resolve from the source folder.
        probe = MaterialEntry(data, base_dir=json_path.parent, source=SOURCE_USER)
        arrays: dict[str, np.ndarray] = {}
        for key, m in probe.all_models().items():
            for _name, ref in m.table_refs():
                for suffix in (('',) if 'low' in ref else ('.T', '.y')):
                    arr_key = f'{ref["key"]}{suffix}'
                    try:
                        arrays[arr_key] = probe.array(ref['npz'], arr_key)
                    except LibraryDataError as e:
                        raise UserLibraryError(f'{json_path}: {e}') from e
        for dp in (data.get('data_points') or {}).values():
            for suffix in ('.T', '.y') + (('.p',) if dp.get('p_array') else ()):
                try:
                    arrays[f'{dp["key"]}{suffix}'] = probe.array(dp['npz'], f'{dp["key"]}{suffix}')
                except LibraryDataError as e:
                    raise UserLibraryError(f'{json_path}: {e}') from e
        models_npz = probe.models_npz()
        if models_npz and (data.get('derived') or {}).get('isobars'):
            for arr_key in probe.npz_keys(models_npz):
                if arr_key.startswith('isobar/'):
                    arrays[arr_key] = probe.array(models_npz, arr_key)   # NaN allowed: isobars mark gaps
        for name, arr in arrays.items():
            if name.startswith('isobar/'):
                continue
            if np.issubdtype(arr.dtype, np.floating) and not np.isfinite(arr).all():
                owner = name.rsplit('.', 1)[0]
                # only refuse when the owning model is not already flagged invalid
                flagged = any(isinstance(v, dict) and v.get('invalid') and owner.startswith(k)
                              for k, v in (data.get('models') or {}).items())
                if not flagged:
                    raise UserLibraryError(f'{json_path}: non-finite values in {name}')

        data = copy.deepcopy(data)
        data['id'] = entry_id
        npz_name = f'{entry_id}.models.npz'
        _rewrite_npz_refs(data, npz_name)
        data.pop('grid', None)                 # the (p,T) grid is not carried into the user library
        if not data.get('phases'):
            data['phases'] = probe.phases
        src = data.setdefault('source', {})
        if not isinstance(src, dict):
            data['source'] = src = {'tool': str(src)}
        src['imported'] = _now()
        src['imported_from'] = str(json_path.name)
        if old_id != entry_id:
            src['imported_id'] = old_id
        self._root.mkdir(parents=True, exist_ok=True)
        self._write_files(entry_id, data, arrays)
        self._changed()
        return self.load(entry_id)

    # ------------------------------------------------------------- internals
    def _changed(self):
        if self._on_change is not None:
            self._on_change()

    def _check_id(self, entry_id: str, *, allow_existing: bool):
        if not ID_RE.match(entry_id or ''):
            raise UserLibraryError(f'invalid id {entry_id!r}: use letters, digits and _ . + - '
                                   f'(start with a letter or digit, at most 128 characters)')
        for existing in self.ids():
            if existing.casefold() == entry_id.casefold():
                if existing != entry_id:
                    raise UserLibraryError(f'id {entry_id!r} differs only in case from the existing {existing!r}')
                if not allow_existing:
                    raise FileExistsError(f'user material {entry_id!r} already exists')

    def _write(self, entry_id: str, spec: UserMaterialSpec, created: str | None) -> MaterialEntry:
        data, arrays = build_entry(entry_id, spec, created=created)
        self._root.mkdir(parents=True, exist_ok=True)
        self._write_files(entry_id, data, arrays)
        self._changed()
        return self.load(entry_id)

    def _write_files(self, entry_id: str, data: dict, arrays: dict):
        json_path = self.json_path(entry_id)
        npz_path = self.npz_path(entry_id)
        if arrays:
            fd, tmp = tempfile.mkstemp(prefix=f'.{entry_id}.', suffix='.npz.tmp', dir=self._root)
            try:
                with os.fdopen(fd, 'wb') as f:
                    np.savez_compressed(f, **arrays)
                os.replace(tmp, npz_path)
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise
        elif npz_path.exists():
            npz_path.unlink()
        text = json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False)
        fd, tmp = tempfile.mkstemp(prefix=f'.{entry_id}.', suffix='.json.tmp', dir=self._root)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
                f.write(text + '\n')
            os.replace(tmp, json_path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


# ----------------------------------------------------------------------------- build
def build_entry(entry_id: str, spec: UserMaterialSpec, *, created: str | None = None) -> tuple[dict, dict]:
    """(entry JSON dict, npz arrays) for a spec. Raises UserLibraryError on bad input."""
    if not ID_RE.match(entry_id or ''):
        raise UserLibraryError(f'invalid id {entry_id!r}')
    if not spec.name or not str(spec.name).strip():
        raise UserLibraryError('a material needs a name')
    if spec.category not in USER_CATEGORIES:
        raise UserLibraryError(f'category {spec.category!r} is not one of {USER_CATEGORIES}')
    npz_name = f'{entry_id}.models.npz'
    arrays: dict[str, np.ndarray] = {}

    models = {}
    for key, raw in (spec.models or {}).items():
        models[key] = _build_model(key, raw, npz_name, arrays)

    data_points = {}
    for i, dp in enumerate(spec.data_points or []):
        if isinstance(dp, dict):
            dp = DataPoints(**dp)
        name = dp.name or f'{dp.property}_{i + 1}'
        if name in data_points:
            raise UserLibraryError(f'two data-point sets are named {name!r}')
        T = np.asarray(dp.T, dtype=float).ravel()
        y = np.asarray(dp.values, dtype=float).ravel()
        if T.size == 0 or T.shape != y.shape:
            raise UserLibraryError(f'data points {name!r}: T and values must be non-empty and of equal length')
        if not (np.isfinite(T).all() and np.isfinite(y).all()):
            raise UserLibraryError(f'data points {name!r}: non-finite values')
        key = f'data/{name}'
        arrays[f'{key}.T'] = T
        arrays[f'{key}.y'] = y
        meta = {'property': dp.property, 'npz': npz_name, 'key': key, 'n': int(T.size)}
        if dp.p is not None:
            p = np.asarray(dp.p, dtype=float)
            if p.ndim == 0:
                meta['p'] = float(p)
            else:
                p = p.ravel()
                if p.shape != T.shape or not np.isfinite(p).all():
                    raise UserLibraryError(f'data points {name!r}: p must be a number or match T')
                arrays[f'{key}.p'] = p
                meta['p_array'] = True
        for k in ('unit', 'source', 'note'):
            v = getattr(dp, k)
            if v:
                meta[k] = str(v)
        data_points[name] = meta

    bib = _build_bib(spec.bib)
    phases = list(spec.phases or [])
    for p in phases:
        if p not in FLUID_PHASES + ('solid',):
            raise UserLibraryError(f'unknown phase {p!r}')

    now = _now()
    data = {
        'schema': SCHEMA,
        'id': entry_id,
        'name': str(spec.name),
        'aliases': [str(a) for a in spec.aliases or []],
        'category': spec.category,
        'subcategory': spec.subcategory,
        'formula': spec.formula,
        'cas': spec.cas,
        'phases': phases,
        'source': {'tool': 'FoamFlow user library', 'generator': GENERATOR,
                   'created': created or now, 'modified': now},
        'references': copy.deepcopy(spec.references or {}),
        'constants': copy.deepcopy(spec.constants or {}),
        'models': models,
        'quality': {'overall': spec.grade or 'user', 'by_property': {}, 'cautions': list(spec.cautions or []),
                    'version': 1},
    }
    if spec.origin:
        data['source']['origin'] = copy.deepcopy(spec.origin)
    if bib:
        data['bib'] = bib
    if data_points:
        data['data_points'] = data_points
    if spec.note:
        data['note'] = str(spec.note)
    if spec.phase_change:
        data['phaseChange'] = copy.deepcopy(spec.phase_change)
    missing = [k for k in _all_ref_keys(data['references']) if k not in bib]
    if missing:
        data['references_unresolved'] = missing        # resolved against the shipped .bib at read time
    _check_finite_json(data, 'entry')
    return data, arrays


def _build_model(key: str, raw: dict, npz_name: str, arrays: dict) -> dict:
    if not isinstance(raw, dict):
        raise UserLibraryError(f'model {key!r}: expected a dict of keywords')
    m = _X_PREFIX.match(key)
    rest = m.group(2) if m else key
    form = rest.split('.', 1)[1] if '.' in rest else rest
    prefix = rest.split('.', 1)[0] if '.' in rest else None
    if form not in PARAMETERS:
        raise UserLibraryError(f'model {key!r}: unknown form {form!r}; known forms: {", ".join(sorted(PARAMETERS))}')
    if prefix is not None and prefix not in FLUID_PHASES + ('saturation', 'surfaceTension'):
        raise UserLibraryError(f'model {key!r}: unknown phase prefix {prefix!r}')
    allowed = set(PARAMETERS[form]) | set(MODEL_META_KEYS) | {'invalid'}
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise UserLibraryError(f'model {key!r}: unknown keyword(s) {unknown} for form {form!r}; '
                               f'v13 keywords are {list(PARAMETERS[form])}')
    out = {}
    top = _TOP_LEVEL_TABLE.get(form)
    for name, value in raw.items():
        if name in MODEL_META_KEYS or name == 'invalid':
            out[name] = _plain(value, f'{key}.{name}')
            continue
        path = f'{key}.{name}'
        stored = _store_value(value, path, npz_name, arrays)
        if name == top and isinstance(stored, dict) and 'npz' in stored:
            out.update(stored)                 # shipped layout: the table ref sits at the top level
        else:
            out[name] = stored
    out.setdefault('precompiled', PRECOMPILED.get(form, False))
    out.setdefault('origin', 'user')
    if 'max_rel_err' in out and 'meets_tolerance' not in out and out['max_rel_err'] is not None:
        out['meets_tolerance'] = bool(out['max_rel_err'] <= DEFAULT_TOLERANCE)
    # parse check: LibraryModel must accept it
    LibraryModel(key, out, None)
    return out


def _store_value(value, path: str, npz_name: str, arrays: dict):
    if isinstance(value, Table2D):
        if not value.finite:
            raise UserLibraryError(f'{path}: non-finite values in table')
        arrays[path] = value.values.astype(float)
        m, n = value.values.shape
        return {'low': list(value.low), 'high': list(value.high), 'm': int(m), 'n': int(n),
                'npz': npz_name, 'key': path}
    if isinstance(value, np.ndarray) and value.ndim == 2 and value.shape[1] == 2:
        value = Table1D(value[:, 0], value[:, 1])
    if isinstance(value, Table1D):
        if not value.finite:
            raise UserLibraryError(f'{path}: non-finite values in table')
        if len(value) < 2:
            raise UserLibraryError(f'{path}: a table needs at least 2 points')
        if np.any(np.diff(value.x) <= 0):
            raise UserLibraryError(f'{path}: table x values must be strictly increasing')
        arrays[f'{path}.T'] = value.x
        arrays[f'{path}.y'] = value.y
        return {'npz': npz_name, 'key': path, 'n': len(value)}
    if isinstance(value, dict) and value.get('type') == 'table' and 'values' in value:
        v = value['values']
        if not isinstance(v, Table1D):
            arr = np.asarray(v, dtype=float)
            if arr.ndim != 2 or arr.shape[1] != 2:
                raise UserLibraryError(f'{path}: table values must be (n, 2)')
            v = Table1D(arr[:, 0], arr[:, 1])
        ref = _store_value(v, path, npz_name, arrays)
        rest = {k: _plain(x, path) for k, x in value.items() if k != 'values'}
        return {**rest, **ref}
    return _plain(value, path)


def _plain(value, path: str):
    """JSON-safe copy; numpy -> python; refuses NaN/inf."""
    if isinstance(value, np.ndarray):
        value = value.tolist()
    if isinstance(value, (np.floating, np.integer)):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        raise UserLibraryError(f'{path}: non-finite value')
    if isinstance(value, (list, tuple)):
        return [_plain(v, path) for v in value]
    if isinstance(value, dict):
        return {str(k): _plain(v, path) for k, v in value.items()}
    if isinstance(value, (Table1D, Table2D)):
        raise UserLibraryError(f'{path}: tables are only allowed as model keywords')
    return value


def _build_bib(bib) -> dict:
    if not bib:
        return {}
    if isinstance(bib, str):
        bib = parse_bibtex(bib)
    out = {}
    for key, v in bib.items():
        if isinstance(v, BibEntry):
            out[key] = v.to_dict()
        elif isinstance(v, str):
            parsed = parse_bibtex(v)
            if key not in parsed:
                raise UserLibraryError(f'bib entry {key!r}: BibTeX text does not define that key')
            out[key] = parsed[key].to_dict()
        elif isinstance(v, dict):
            out[key] = BibEntry.from_dict(key, v if 'fields' in v else {'type': v.get('type', 'misc'),
                                                                     'fields': {k: x for k, x in v.items() if k != 'type'}}).to_dict()
        else:
            raise UserLibraryError(f'bib entry {key!r}: expected BibEntry, dict or BibTeX text')
    return out


def _all_ref_keys(refs: dict) -> list[str]:
    from .entry import _split_refs
    out = []
    for role, v in (refs or {}).items():
        out.extend(_split_refs(v, None, role)[0])
    return out


def _check_finite_json(obj, path: str):
    if isinstance(obj, float) and not math.isfinite(obj):
        raise UserLibraryError(f'{path}: non-finite value')
    if isinstance(obj, dict):
        for k, v in obj.items():
            _check_finite_json(v, f'{path}.{k}')
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _check_finite_json(v, f'{path}[{i}]')


def _rewrite_npz_refs(obj, npz_name: str):
    if isinstance(obj, dict):
        if 'npz' in obj and isinstance(obj['npz'], str):
            obj['npz'] = npz_name
        for v in obj.values():
            _rewrite_npz_refs(v, npz_name)
    elif isinstance(obj, list):
        for v in obj:
            _rewrite_npz_refs(v, npz_name)
