#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Scaffold reference registry (Wave 4 SCF; API_CONTRACTS §1.5, SCF-10/11,
PACKAGE_INTERFACES §3 ``register_reference_slot``).

Who refers to a scaffold?  ``ScaffoldsDB.scaffoldReferences`` (:254) knows two
built-in slots: graphic display items and saved report-definition options.
Every other consumer that holds a scaffold uuid (image recipes, plot-created
line scaffolds, surface function objects, ...) REGISTERS a slot here instead of
editing ``scaffoldReferences``:

    from foamflow.base.scaffold.scaffold_references import register_reference_slot
    register_reference_slot('plot', lambda uuid: [...SlotReference...],
                            detach=lambda uuid, ref: ..., on_rename=None)

Contract (names are labels, the uuid is the identity):

* ``references(uuid)`` = the built-in slots + every registered slot, as
  :class:`SlotReference` ``(kind, uuid, name, slot)``; ``slot`` names the persisted
  leaf holding the uuid (e.g. ``displayItems[<scaffold>]``, ``report.options``).
* Delete: the caller refuses while ``references`` is non-empty (policy
  ``refuse``).  Policy ``detach`` is offered only when EVERY reference's slot has
  a ``detach`` callable (``detachable``); the caller runs them inside its own
  transaction (``detach_all``), so a detach failure rolls the whole delete back.
* Rename: references are by uuid, so nothing is rewritten.  Slots that display a
  cached label may pass ``on_rename(uuid, old, new)``; ``notify_rename`` calls them
  after the rename has committed.  A raising hook does not undo the rename; its
  error is returned to the caller.
* A slot function must be read-only and must not raise for an unknown uuid.  A
  raising slot is NOT swallowed: references() propagates the error, because a
  reference check that silently drops a consumer would let a delete orphan it.

Qt-free; no ``foamflow.view`` import.
"""
from __future__ import annotations

from threading import RLock
from typing import Callable, Iterable, NamedTuple, Optional
from uuid import UUID


class SlotReference(NamedTuple):
    kind: str        # owner kind of the referring object: 'graphic', 'report', 'plot', ...
    uuid: object     # id of the referring object (UUID, or str for JSON-store owners)
    name: str        # its label (display only)
    slot: str        # persisted leaf that holds the scaffold uuid


class _Slot(NamedTuple):
    owner_kind: str
    fn: Callable[[UUID], Iterable]
    detach: Optional[Callable[[UUID, SlotReference], None]]
    on_rename: Optional[Callable[[UUID, str, str], None]]


# Built-in slots provided by ScaffoldsDB itself (scaffoldReferences :254).
BUILTIN_SLOTS = {'graphic': 'displayItems[<scaffold>]', 'report': 'report.options'}

_lock = RLock()
_slots: dict[str, _Slot] = {}


class SlotRegistrationError(ValueError):
    """A second registration for one owner kind (or a built-in kind)."""


def register_reference_slot(owner_kind: str, fn: Callable[[UUID], Iterable], *,
                            detach: Optional[Callable[[UUID, SlotReference], None]] = None,
                            on_rename: Optional[Callable[[UUID, str, str], None]] = None,
                            replace: bool = False, supersede_builtin: bool = False) -> Callable[[], None]:
    """Register ``fn(scaffold_uuid) -> iterable of SlotReference`` for ``owner_kind``.
    Returns an unregister callable.  A duplicate kind raises unless ``replace``.
    A built-in kind ('graphic', 'report') is refused unless ``supersede_builtin``:
    then this slot answers for that kind instead of ScaffoldsDB's built-in query
    (the owner package knows its own slots; e.g. REP's per-option report slot)."""
    if not owner_kind or not callable(fn):
        raise SlotRegistrationError('owner_kind and a callable fn are required')
    if owner_kind in BUILTIN_SLOTS and not supersede_builtin:
        raise SlotRegistrationError(f'{owner_kind!r} is a built-in scaffold reference slot')
    with _lock:
        if owner_kind in _slots and not replace:
            raise SlotRegistrationError(f'reference slot {owner_kind!r} is already registered')
        slot = _Slot(owner_kind, fn, detach, on_rename)
        _slots[owner_kind] = slot

    def unregister():
        with _lock:
            if _slots.get(owner_kind) is slot:
                del _slots[owner_kind]
    return unregister


def unregister_reference_slot(owner_kind: str) -> None:
    with _lock:
        _slots.pop(owner_kind, None)


def registered_kinds() -> tuple[str, ...]:
    with _lock:
        return tuple(_slots)


def _coerce(owner_kind: str, item) -> SlotReference:
    if isinstance(item, SlotReference):
        return item
    kind, uuid, name, slot = item          # a 4-tuple; anything else is a slot bug
    return SlotReference(str(kind or owner_kind), uuid, str(name), str(slot))


def registered_references(uuid: UUID) -> list[SlotReference]:
    """References reported by the registered (non built-in) slots, in
    registration order."""
    with _lock:
        slots = list(_slots.values())
    out: list[SlotReference] = []
    for slot in slots:
        for item in slot.fn(uuid) or ():
            out.append(_coerce(slot.owner_kind, item))
    return out


def builtin_references(legacy) -> list[SlotReference]:
    """``ScaffoldReference`` rows from the built-in query, with their slot."""
    return [SlotReference(r.kind, r.uuid, r.name, BUILTIN_SLOTS.get(r.kind, r.kind)) for r in legacy]


def detachable(references: Iterable[SlotReference]) -> tuple[bool, list[SlotReference]]:
    """(all detachable, the references whose slot has no detach)."""
    with _lock:
        slots = dict(_slots)
    blocked = [r for r in references if slots.get(r.kind) is None or slots[r.kind].detach is None]
    return (not blocked, blocked)


def detach_all(uuid: UUID, references: Iterable[SlotReference]) -> None:
    """Run each registered slot's detach for ``references`` (caller holds the
    transaction; the first error propagates)."""
    with _lock:
        slots = dict(_slots)
    for ref in references:
        slot = slots.get(ref.kind)
        if slot is None or slot.detach is None:
            raise SlotRegistrationError(f'no detach for reference slot {ref.kind!r}')
        slot.detach(uuid, ref)


def notify_rename(uuid: UUID, old: str, new: str) -> list[tuple[str, Exception]]:
    """Call every ``on_rename`` hook after a committed rename; returns
    [(owner_kind, error)] for hooks that raised."""
    with _lock:
        slots = list(_slots.values())
    errors = []
    for slot in slots:
        if slot.on_rename is None:
            continue
        try:
            slot.on_rename(uuid, old, new)
        except Exception as exc:  # reported to the caller, never logged-and-dropped
            errors.append((slot.owner_kind, exc))
    return errors


def set_detach(owner_kind: str, detach: Optional[Callable[[UUID, SlotReference], None]]) -> None:
    """Give an already registered slot its ``detach`` (results API ``detach_slot``);
    ``None`` withdraws it, so policy ``detach`` refuses that slot again."""
    if detach is not None and not callable(detach):
        raise SlotRegistrationError('detach must be callable or None')
    with _lock:
        slot = _slots.get(owner_kind)
        if slot is None:
            raise SlotRegistrationError(f'no reference slot {owner_kind!r} is registered')
        _slots[owner_kind] = slot._replace(detach=detach)


def superseded_kinds() -> frozenset:
    """Built-in kinds a registered slot answers for (``supersede_builtin``)."""
    with _lock:
        return frozenset(k for k in _slots if k in BUILTIN_SLOTS)
