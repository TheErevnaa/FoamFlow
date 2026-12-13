"""OpenFOAM-13 support table (T9-V): which options v13 supports for which solver module.

The data is ``v13_support.yaml`` beside this file, generated from the v13 source (tag 20260212)
by ``tools/v13_support/build_table.py``. Each row is (kind, module, name) with:

    supported   bool    v13 accepts this option in this module
    citation    str     v13 ``path:line`` (relative to $WM_PROJECT_DIR) that shows it
    reason      str     unsupported rows: why, and what makes the option accepted
    verified    str     'source' (checked by hand), 'derived' (mechanical scan), 'unverified'

``module`` is a v13 solver module name or '*' (every module). ``name`` is ``category:value``.

Readers must only refuse or hide when :func:`is_supported` is False. That happens only for a
row with ``supported: false`` whose ``verified`` is not 'unverified'; an unknown option or an
unverified row never refuses (behaviour unchanged).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Optional

import yaml

_HERE = Path(__file__).resolve().parent
TABLE_PATH = _HERE / 'v13_support.yaml'
CITATIONS_PATH = _HERE / 'v13_support_citations.json'
OFFERED_PATH = _HERE.parents[1] / 'tools' / 'v13_support' / 'offered.json'

KINDS = ('model', 'boundary_type', 'cloud_type', 'scheme', 'linear_solver_pair')
VERIFIED = ('source', 'derived', 'unverified')


@dataclass(frozen=True)
class SupportRow:
    kind: str
    module: str
    name: str
    supported: bool
    citation: str
    reason: str
    verified: str
    category: str
    value: str
    v13name: str = ''
    counterpart: bool = True
    note: str = ''
    extra: dict = field(default_factory=dict, compare=False, hash=False)

    @property
    def refuses(self) -> bool:
        """True when a reader may hide or refuse this option."""
        return (not self.supported) and self.verified != 'unverified'


_FIELDS = {'kind', 'module', 'name', 'supported', 'citation', 'reason', 'verified',
           'category', 'value', 'v13name', 'counterpart', 'note'}


def _loader():
    return getattr(yaml, 'CSafeLoader', yaml.SafeLoader)


@lru_cache(maxsize=1)
def _table() -> dict:
    with TABLE_PATH.open(encoding='utf-8') as f:
        data = yaml.load(f, Loader=_loader())
    rows = []
    for r in data.get('rows') or []:
        rows.append(SupportRow(
            kind=r['kind'], module=r['module'], name=r['name'], supported=bool(r['supported']),
            citation=r.get('citation') or '', reason=r.get('reason') or '', verified=r['verified'],
            category=r.get('category') or r['name'].split(':', 1)[0],
            value=r.get('value', r['name'].split(':', 1)[-1]),
            v13name=r.get('v13name') or '', counterpart=bool(r.get('counterpart', True)),
            note=r.get('note') or '',
            extra={k: v for k, v in r.items() if k not in _FIELDS}))
    by_key: dict = {}
    by_value: dict = {}
    for row in rows:
        by_key[(row.kind, row.module, row.name)] = row
        by_value.setdefault((row.kind, row.module, row.value), []).append(row)
    meta = {k: v for k, v in data.items() if k != 'rows'}
    return {'rows': tuple(rows), 'by_key': by_key, 'by_value': by_value, 'meta': meta}


def meta() -> dict:
    """Table header: v13_root, v13_build, v13_tag, modules, generator."""
    return dict(_table()['meta'])


def rows() -> tuple:
    return _table()['rows']


def modules() -> list:
    return list(_table()['meta'].get('modules') or [])


def lookup(kind: str, module: Optional[str], name: str) -> Optional[SupportRow]:
    """The row for (kind, module, name); the module's own row first, then the '*' row.

    ``name`` is ``category:value``; a bare value is accepted when it is unique for the kind and
    module. Returns None when the table has no row (unknown).
    """
    t = _table()
    mods = ([module] if module else []) + ['*']
    if ':' in name:
        for m in mods:
            row = t['by_key'].get((kind, m, name))
            if row is not None:
                return row
        return None
    for m in mods:
        found = t['by_value'].get((kind, m, name)) or []
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            return None
    return None


def is_supported(kind: str, module: Optional[str], name: str) -> bool:
    """False only for a verified (source/derived) row that says v13 has no support; else True."""
    row = lookup(kind, module, name)
    return not (row is not None and row.refuses)


def refusal_reason(kind: str, module: Optional[str], name: str) -> str:
    """The row's reason when :func:`is_supported` is False, else ''."""
    row = lookup(kind, module, name)
    if row is None or not row.refuses:
        return ''
    cite = f' (OpenFOAM v13: {row.citation})' if row.citation else ''
    return f'{row.reason}{cite}'


def filter_supported(kind: str, module: Optional[str], category: str, values) -> list:
    """``values`` without the ones v13 does not support in ``module`` (order kept)."""
    return [v for v in values if is_supported(kind, module, f'{category}:{v}')]


def active_module(rname: Optional[str] = None) -> Optional[str]:
    """The solver module of the open case (of region rname, MRMP), or None when it cannot be determined."""
    try:
        from foamflow.openfoam.solver import findSolver
        solver = findSolver(rname)
        return getattr(solver, 'solver_module', None) or None
    except Exception:   # no case open, or an incomplete model: unknown module, nothing refused
        return None


@lru_cache(maxsize=1)
def citations() -> dict:
    """Cached v13 citation check: {path:line: {exists, lines, text}}."""
    if not CITATIONS_PATH.exists():
        return {}
    return json.loads(CITATIONS_PATH.read_text(encoding='utf-8')).get('citations', {})


@lru_cache(maxsize=1)
def offered_options() -> tuple:
    """Every option FoamFlow offers, as enumerated by tools/v13_support/enumerate_offered.py."""
    if not OFFERED_PATH.exists():
        return ()
    data = json.loads(OFFERED_PATH.read_text(encoding='utf-8'))
    return tuple((o['kind'], o['category'], o['name']) for o in data.get('options', []))
