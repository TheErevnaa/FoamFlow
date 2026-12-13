# -*- coding: utf-8 -*-
"""Optional ``if_match`` on writes (FF-0294, owner's yes 2026-11-18; decision 19;
API_CONVENTIONS.md section 9).

A write can be refused when what it changes was changed by someone else since
the caller read it (the window and an local API client writing the same object):

* the ``etag`` of a value is :func:`etag` of the result of its ``get``: an
  opaque text that changes whenever that result changes;
* a successful ``execute`` of a ``get`` that some write is paired with carries
  ``etag`` next to ``result`` in its envelope (``call`` returns the result only;
  an in-process caller takes ``concurrency.etag(result)``, the same text);
* the write accepts an optional ``if_match`` (string or null). Given, the
  session reads the paired ``get`` with the write's own identifying parameters
  just before the write and refuses ``conflict`` (reason ``stale``,
  ``details.etag`` the current one) when they differ; nothing is written.
  Omitted or null: no check, exactly as before.

Pairing: a write ``<base>.<verb>`` is paired with ``<base>.get`` when that
operation exists, writes nothing, and every parameter it requires is also a
parameter of the write (they are passed on by name). ``Registry`` callers can
pair any other write explicitly (:func:`pair`). An operation that declares its
own ``if_match`` parameter (the Results expressions and monitors) keeps its own
check and is never paired.
"""
from __future__ import annotations

import hashlib
import json
from typing import Optional

from ._json import to_jsonable

IF_MATCH = 'if_match'
ETAG_LEN = 32


def etag(value) -> str:
    """The etag of a ``get`` result (its canonical JSON, hashed)."""
    text = json.dumps(to_jsonable(value), sort_keys=True, separators=(',', ':'), ensure_ascii=True,
                      default=str)
    return hashlib.sha256(text.encode('ascii')).hexdigest()[:ETAG_LEN]


def _explicit(reg) -> dict:
    got = reg.__dict__.get('etag_reads')
    if got is None:
        got = reg.__dict__['etag_reads'] = {}
    return got


def pair(reg, write_id: str, read_id: str) -> None:
    """Pair the write ``write_id`` with the read ``read_id`` (shared parameter names pass on)."""
    _explicit(reg)[write_id] = read_id
    reg.__dict__.pop('_etag_cache', None)


def _own_if_match(op) -> bool:
    return any(p.name == IF_MATCH for p in op.params)


def read_of(reg, op) -> Optional[tuple]:
    """``(read_op, names)`` paired with the write ``op``, or None (no ``if_match``)."""
    if not op.writes or _own_if_match(op):
        return None
    rid = _explicit(reg).get(op.id) or op.id.rsplit('.', 1)[0] + '.get'
    rd = reg.operations.get(rid)
    if rd is None or rd.writes or rd is op:
        return None
    # FF-0867: a parameter the read shares by name but not by type is not the same value (boundary.custom_fields
    # .set's ``fields`` is a dict of values, .get's an array of names): it is not passed to the read
    types = {p.name: p.type for p in op.params}
    same = {p.name for p in rd.params
            if p.name in types and (p.type == types[p.name] or 'any' in (p.type, types[p.name]))}
    if any(p.required and p.name not in same for p in rd.params):
        return None
    return rd, tuple(p.name for p in rd.params if p.name in same)


def _cache(reg) -> dict:
    """``{'writes': {write_id: read_id}, 'reads': {read_id}}`` for ``reg`` (rebuilt
    when the number of operations changes)."""
    key = len(reg.operations)
    got = reg.__dict__.get('_etag_cache')
    if got is None or got['key'] != key:
        writes = {}
        for op in reg.operations.values():
            found = read_of(reg, op)
            if found is not None:
                writes[op.id] = found[0].id
        got = reg.__dict__['_etag_cache'] = {'key': key, 'writes': writes, 'reads': set(writes.values())}
    return got


def guarded_writes(reg) -> dict:
    return dict(_cache(reg)['writes'])


def is_etag_read(reg, op_id: str) -> bool:
    return op_id in _cache(reg)['reads']


def current_etag(reg, op, params: dict) -> str:
    """The etag of the value the write ``op`` would change now (``params``: its own)."""
    rd, names = read_of(reg, op)
    read_params = {n: params[n] for n in names if n in params}
    return etag(rd.fn(**rd.bind(read_params)))


def describe_into(reg, cat: dict) -> dict:
    """Catalogue: a paired write lists the optional ``if_match`` parameter and
    ``etag_from`` (its read); a paired read says ``etag: true``."""
    cache = _cache(reg)
    if not cache['writes']:
        return cat
    for entry in cat.get('operations', ()):
        rid = cache['writes'].get(entry['id'])
        if rid is not None:
            entry['params'] = list(entry['params']) + [{
                'name': IF_MATCH, 'type': 'string', 'required': False, 'default': None, 'nullable': True,
                'choices': [], 'open': False,
                'description': f'the etag {rid} answered (refused conflict/stale when it changed since); '
                               'null: no check'}]
            entry['etag_from'] = rid
        if entry['id'] in cache['reads']:
            entry['etag'] = True
    return cat


__all__ = ['IF_MATCH', 'etag', 'pair', 'read_of', 'guarded_writes', 'is_etag_read', 'current_etag',
           'describe_into']


# ---- local API review G-S1 (step 4, S2 phase 2): an operation declares its etag read --------------------------------
# By default a paired write's etag is the etag of its ``get`` called with the write's shared parameter
# names, and a ``get`` envelope carries the etag of its own result. That is wrong where the shared names
# select a different view than the stored value (models.turbulence.save's ``model`` picks a model to
# show, so the etag was taken over a value nobody read), or where the ``get`` shows only part of what the
# write changes (models.solidification.get shows one region, the save writes every region;
# models.species_combustion.get shows the workflow and mixture, the save writes the whole species /
# combustion / chemistry / fvModels setup and region assignments).
#
# ``etag_of(read_id, value)`` declares, for the read ``read_id``, the value its etag is taken over:
# ``value()`` (no parameters: the stored state) is hashed both for the read's envelope (whatever
# parameters the read was called with) and for every write paired with it. An operation without a
# declaration keeps the behaviour above unchanged.
ETAG_OF: dict = {}


def etag_of(read_id: str, value) -> None:
    """Declare the value (a no-argument callable) the etag of ``read_id`` and its paired writes covers."""
    ETAG_OF[read_id] = value


def read_etag(read_id: str, result) -> str:
    """The etag a successful ``read_id`` answers: of its declared value, else of ``result``."""
    value = ETAG_OF.get(read_id)
    return etag(value() if value is not None else result)


_current_etag_shared_names = current_etag


def current_etag(reg, op, params: dict) -> str:  # noqa: F811 - see above
    rd, _names = read_of(reg, op)
    value = ETAG_OF.get(rd.id)
    if value is None:
        return _current_etag_shared_names(reg, op, params)
    return etag(value())


current_etag.__wrapped__ = _current_etag_shared_names

__all__ += ['ETAG_OF', 'etag_of', 'read_etag']
