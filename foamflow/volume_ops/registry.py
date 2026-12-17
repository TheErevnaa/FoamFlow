#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The registry of volume operations (R11.14 A2.4 P1).

A compute function registers itself with ``@volume_op('scaffold.plane')``.
``discover()`` finds the functions by importing every public module of this
package, so no shared list file exists and two work packages (P2-P5) never edit
one file: each adds its own ``*_ops.py`` module.

Shape of a function: ``fn(view: VolumeView, params: dict) -> Result``.
``params`` is plain data (numbers, strings, lists, dicts of those); never a
scaffold object, Qt or CoreDB.
"""
from __future__ import annotations

import importlib
import pkgutil
import threading
from typing import Callable

_REGISTRY: dict[str, Callable] = {}
_discovered = False
_lock = threading.Lock()

#: Modules of the package that hold no operations (the contract itself).
_CORE_MODULES = frozenset({'registry', 'ref', 'view', 'result', 'client', 'rules', 'errors',
                            'serving'})


class DuplicateVolumeOp(RuntimeError):
    """Two functions registered one request kind."""


class UnknownVolumeOp(LookupError):
    """No function is registered for a request kind."""


def volume_op(kind: str):
    """Register ``fn`` as the compute function of request ``kind``."""
    if not isinstance(kind, str) or '.' not in kind:
        raise ValueError(f'volume_op kind must be "area.name", got {kind!r}')

    def decorate(fn: Callable) -> Callable:
        existing = _REGISTRY.get(kind)
        if existing is not None and existing is not fn and _qualname(existing) != _qualname(fn):
            raise DuplicateVolumeOp(
                f'volume_op {kind!r} is registered twice: {_qualname(existing)} and {_qualname(fn)}')
        _REGISTRY[kind] = fn
        fn.volume_op_kind = kind
        return fn
    return decorate


def _qualname(fn) -> str:
    return f'{getattr(fn, "__module__", "?")}.{getattr(fn, "__qualname__", "?")}'


def discover() -> dict[str, Callable]:
    """Import every operations module of the package once; the registry."""
    global _discovered
    if _discovered:
        return _REGISTRY
    with _lock:
        if not _discovered:
            package = importlib.import_module(__package__)
            for info in pkgutil.iter_modules(package.__path__):
                name = info.name
                if name.startswith('_') or name in _CORE_MODULES:
                    continue
                importlib.import_module(f'{__package__}.{name}')
            _discovered = True
    return _REGISTRY


def lookup(kind: str) -> Callable:
    fn = discover().get(kind)
    if fn is None:
        raise UnknownVolumeOp(f'no volume_op is registered for {kind!r}; known: {sorted(_REGISTRY)}')
    return fn


def kinds() -> list[str]:
    return sorted(discover())
