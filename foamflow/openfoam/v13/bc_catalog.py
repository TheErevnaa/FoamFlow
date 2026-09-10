#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""OpenFOAM v13 (Foundation) boundary-condition catalog.

Single source of truth for "what patch-field types are legal in OpenFOAM v13".
Backed by ``resources/configurations/bc_database_v13.yaml`` (vetted against the
Foundation v13 source tree at ``/opt/openfoam13/src``; see WS-G of the BC v13
cleanup plan). Used by:

  * the config-validation / allow-list invariant test (no writer may emit a
    patch type outside this catalog),
  * the Custom BC editor (field-filtered patch-type picker + templated insert),
  * any pre-launch lint of generated dictionaries.

This module is read-only and cached; it never mutates the YAML.
"""

import logging
import threading

import yaml

from resources import resource

logger = logging.getLogger(__name__)

_RESOURCE = 'configurations/bc_database_v13.yaml'

_lock = threading.Lock()
_entries = None          # list[dict] as loaded from YAML
_by_name = None          # dict[str, dict]


def _load():
    global _entries, _by_name
    if _entries is not None:
        return
    with _lock:
        if _entries is not None:
            return
        entries = []
        try:
            path = resource.file(_RESOURCE)
            with open(path, 'r', encoding='utf-8') as f:
                data = yaml.safe_load(f) or {}
            entries = data.get('boundary_conditions', []) or []
        except Exception:
            logger.exception('Failed to load v13 BC catalog from %s', _RESOURCE)
            entries = []
        _entries = entries
        _by_name = {e.get('name'): e for e in entries if e.get('name')}


def all_entries():
    """Return the full list of catalog entries (list of dicts)."""
    _load()
    return list(_entries)


def names():
    """Return the set of all valid v13 patch-field type names."""
    _load()
    return set(_by_name.keys())


def is_valid_patchfield(name):
    """True if ``name`` is a patch-field type valid in OpenFOAM v13.

    Handles namespaced names (e.g. ``compressible::alphatWallFunction``) by
    matching either the full name or its un-namespaced tail.
    """
    if not name:
        return False
    _load()
    if name in _by_name:
        return True
    # tolerate namespace prefixes/absences both ways
    tail = name.split('::')[-1]
    if tail in _by_name:
        return True
    for known in _by_name:
        if known.split('::')[-1] == tail:
            return True
    return False


def describe(name):
    """Return the human-readable description for ``name`` (or '')."""
    _load()
    entry = _by_name.get(name)
    return entry.get('description', '') if entry else ''


def parameters(name):
    """Return the example/required parameters dict for ``name`` (or {})."""
    _load()
    entry = _by_name.get(name)
    return dict(entry.get('parameters', {})) if entry else {}


def _applies_to_solver(entry, solver_module):
    """True if ``entry`` applies to ``solver_module``.

    Entries with no ``solver_modules`` list, or one containing the literal
    'all', apply to every solver. ``solver_module`` of None/'' disables the
    filter (all entries pass).
    """
    if not solver_module:
        return True
    mods = entry.get('solver_modules')
    if not mods or 'all' in mods:
        return True
    return solver_module in mods


def entries_for_field(field, solver_module=None):
    """Return catalog entries applicable to ``field`` (e.g. 'U', 'p', 'k').

    Entries with no ``fields`` list, or containing the literal 'all', are
    treated as applicable to every field. ``field`` of None/'' returns all
    fields. When ``solver_module`` is given, entries whose ``solver_modules``
    list excludes it (and is not 'all') are filtered out — so the Custom BC
    editor can show only patch types valid for the active solver.
    """
    _load()
    out = []
    for e in _entries:
        fields = e.get('fields')
        if field and not (not fields or 'all' in fields or field in fields):
            continue
        if not _applies_to_solver(e, solver_module):
            continue
        out.append(e)
    return out


def example_text(name):
    """Build a ready-to-edit OpenFOAM dictionary skeleton for ``name``.

    e.g. ``{\\n    type  inletOutlet;\\n    inletValue  uniform 0;\\n}``
    """
    _load()
    if name not in _by_name:
        return '{\n    type  %s;\n}' % name
    lines = ['{', '    type  %s;' % name]
    for k, v in parameters(name).items():
        lines.append('    %s  %s;' % (k, v))
    lines.append('}')
    return '\n'.join(lines)


def reload():
    """Drop the cache (e.g. for tests that patch the YAML)."""
    global _entries, _by_name
    with _lock:
        _entries = None
        _by_name = None
