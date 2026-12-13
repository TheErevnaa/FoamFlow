# -*- coding: utf-8 -*-
"""The catalogue: a deterministic export of every registered field and
operation, and its sha256.

The JSON is sorted (ids, keys) and holds no address, time or path of the
machine, so two processes on the same source give the same bytes and the
same hash. A client compares ``catalogue_hash()`` with the hash it was built
against to know whether the command set changed.

``counts`` holds the number of fields and operations and how many operations
have an open, a derived or an attached schema (``Registry.schema_counts``).
"""
from __future__ import annotations

import hashlib
import json
from typing import Optional

from .errors import CODES, FIELD_CODES

FORMAT = 1


def catalogue(registry=None) -> dict:
    if registry is None:
        from .registry import default_registry
        registry = default_registry()
    return {
        'format': FORMAT,
        'families': sorted(registry.families),
        'errors': [{'code': c, 'meaning': m} for c, m in CODES.items()],
        'field_errors': [{'code': c, 'meaning': m} for c, m in FIELD_CODES.items()],
        'fields': [registry.fields[k].describe() for k in sorted(registry.fields)],
        'operations': [registry.operations[k].describe() for k in sorted(registry.operations)],
        'counts': registry.schema_counts(),
    }


def catalogue_json(registry=None) -> str:
    return json.dumps(catalogue(registry), sort_keys=True, separators=(',', ':'), ensure_ascii=True)


_hash: Optional[str] = None


def catalogue_hash(registry=None) -> str:
    """sha256 (hex) of :func:`catalogue_json` (cached for the default registry)."""
    global _hash
    if registry is not None:
        return hashlib.sha256(catalogue_json(registry).encode('ascii')).hexdigest()
    if _hash is None:
        _hash = hashlib.sha256(catalogue_json().encode('ascii')).hexdigest()
    return _hash


__all__ = ['catalogue', 'catalogue_json', 'catalogue_hash', 'FORMAT']


# FF-0294: the aliases of the registry (old operation and parameter names that
# still work), listed only when there is at least one (foamflow/commands/aliases.py).
_catalogue_without_aliases = catalogue


def catalogue(registry=None) -> dict:      # noqa: F811
    if registry is None:
        from .registry import default_registry
        registry = default_registry()
    from .aliases import describe_into
    from .concurrency import describe_into as if_match_into     # FF-0294: if_match / etag
    return if_match_into(registry, describe_into(registry, _catalogue_without_aliases(registry)))


catalogue.__doc__ = _catalogue_without_aliases.__doc__
catalogue.__wrapped__ = _catalogue_without_aliases


# T6-K4: the catalogue an API client is served (GET /v1/catalogue, catalogue.get
# through the Local API) leaves out the people-only operations (person_only.py,
# Q-KRW-3), so ``catalogue_hash`` (over the full registry, kept as it is) cannot
# verify it. ``served`` is the one filter both the runner and the hash use, and
# ``served_catalogue_hash`` hashes its canonical JSON exactly as catalogue_hash
# hashes the full catalogue; /v1/health reports it as ``served_catalogue_hash``.
def served(full: dict) -> dict:
    """``full`` (catalogue.get's result) as the Local API serves it."""
    from .person_only import offered
    return offered(full)


def served_catalogue_hash(registry=None) -> str:
    """sha256 (hex) of the canonical JSON of ``served(catalogue(registry))``."""
    text = json.dumps(served(catalogue(registry)), sort_keys=True, separators=(',', ':'), ensure_ascii=True)
    return hashlib.sha256(text.encode('ascii')).hexdigest()


__all__ += ['served', 'served_catalogue_hash']
