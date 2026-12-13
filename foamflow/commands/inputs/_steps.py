# -*- coding: utf-8 -*-
"""Write plans: the ordered steps a rule of this family returns, and the three
ways they are applied.

A step is a plain dict:

* ``{'op': 'set', 'xpath', 'value', 'label'}`` -- one leaf's text;
* ``{'op': 'add', 'xpath', 'xml', 'label'}`` -- a child element given as XML text;
* ``{'op': 'remove', 'xpath'}`` -- remove one element;
* ``{'op': 'set_attribute', 'xpath', 'name', 'value', 'tolerate'}`` -- an
  attribute; ``tolerate`` means a store that has no such attribute on that
  element skips the step (the window has always done so).

``apply_to_writer`` queues the steps on a window's batch writer (a
``CoreDBWriter`` or any object with the same methods: only the methods the
steps need are called). ``apply_to_db`` runs them in an open transaction.
``apply_now`` runs them in a transaction of their own.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def setValue(xpath: str, value: str, label: str) -> dict:
    return {'op': 'set', 'xpath': xpath, 'value': value, 'label': label}


def add(xpath: str, xml: str, label=None) -> dict:
    return {'op': 'add', 'xpath': xpath, 'xml': xml, 'label': label}


def remove(xpath: str) -> dict:
    return {'op': 'remove', 'xpath': xpath}


def set_attribute(xpath: str, name: str, value: str, tolerate: bool = False) -> dict:
    return {'op': 'set_attribute', 'xpath': xpath, 'name': name, 'value': value, 'tolerate': tolerate}


def apply_to_writer(writer, steps) -> None:
    """Queue ``steps`` on a batch writer, in order."""
    for s in steps:
        op = s['op']
        if op == 'set':
            writer.append(s['xpath'], s['value'], s['label'])
        elif op == 'add':
            if s.get('label') is None:
                writer.addElement(s['xpath'], s['xml'])
            else:
                writer.addElement(s['xpath'], s['xml'], s['label'])
        elif op == 'remove':
            writer.removeElement(s['xpath'])
        elif op == 'set_attribute':
            writer.setAttribute(s['xpath'], s['name'], s['value'])
        else:
            raise ValueError(f'unknown step {op!r}')


def apply_step(db, s) -> None:
    op = s['op']
    if op == 'set':
        db.setValue(s['xpath'], s['value'])
    elif op == 'add':
        db.addElementFromString(s['xpath'], s['xml'])
    elif op == 'remove':
        db.removeElement(s['xpath'])
    elif op == 'set_attribute':
        if not s.get('tolerate'):
            db.setAttribute(s['xpath'], s['name'], s['value'])
            return
        try:
            db.setAttribute(s['xpath'], s['name'], s['value'])
        except Exception as e:                       # noqa: BLE001 - the element has no such attribute
            logger.debug(f'mixture {s["name"]} attribute skipped: {e}')
    else:
        raise ValueError(f'unknown step {op!r}')


def apply_to_db(db, steps) -> None:
    """Run ``steps`` in the caller's open transaction, in order."""
    for s in steps:
        apply_step(db, s)


def apply_now(steps) -> None:
    """Run ``steps`` in a transaction of their own (nothing when empty)."""
    if not steps:
        return
    from foamflow.coredb import coredb
    with coredb.CoreDB() as db:
        apply_to_db(db, steps)


def apply_in_command(db, steps) -> None:
    """Run ``steps`` inside a command's transaction; a store refusal of one
    step becomes ``validation_failed`` naming that step's label."""
    from ..errors import FieldError, ValidationFailed, field_refusal, is_store_refusal, store_message
    for s in steps:
        try:
            apply_step(db, s)
        except Exception as exc:                     # noqa: BLE001 - mapped below
            name = s.get('label') or s['xpath']
            if is_store_refusal(exc):
                raise ValidationFailed(errors=[field_refusal(name, exc)]) from exc
            if isinstance(exc, (LookupError, ValueError)):
                raise ValidationFailed(errors=[FieldError(name, 'schema_refused', store_message(exc),
                                                          cause=exc)]) from exc
            raise


__all__ = ['setValue', 'add', 'remove', 'set_attribute', 'apply_to_writer', 'apply_to_db', 'apply_now',
           'apply_in_command', 'apply_step']


# FF-0282: the note step and the replace step, in the shapes boundary/_bsteps.py uses:
# ``{'op': 'set', 'xpath', 'value', 'label', 'note'}`` -- a leaf written with ``note``
# (``CoreDB.setValue(xpath, value, note)``; None: the store names the address);
# ``{'op': 'replace', 'xpath', 'xml', 'label'[, 'bare']}`` -- one element replaced in place
# (``CoreDB.replaceElement``; ``bare``: the element carries no source line). Appended at the
# tail so no cited line moves; ``apply_step`` / ``apply_to_writer`` are rebound here and the
# functions above call them through the module.
def setNoted(xpath: str, value: str, label: str, note) -> dict:
    return {'op': 'set', 'xpath': xpath, 'value': value, 'label': label, 'note': note}


def replace(xpath: str, xml: str, label=None, bare: bool = False) -> dict:
    out = {'op': 'replace', 'xpath': xpath, 'xml': xml, 'label': label}
    if bare:
        out['bare'] = True
    return out


def _replace_in(db, s) -> None:
    from lxml import etree
    new = etree.fromstring(s['xml'])
    if s.get('bare'):
        for e in new.iter():
            e.sourceline = 0
    db.replaceElement(s['xpath'], new)


_apply_step_base = apply_step
_apply_to_writer_base = apply_to_writer


def apply_step(db, s) -> None:                              # noqa: F811 - FF-0282, see above
    if s['op'] == 'set' and 'note' in s:
        if s['note'] is None:
            db.setValue(s['xpath'], s['value'])
        else:
            db.setValue(s['xpath'], s['value'], s['note'])
    elif s['op'] == 'replace':
        _replace_in(db, s)
    else:
        _apply_step_base(db, s)


def _replace_by_writer(xpath, xml, bare=False, db=None) -> None:
    _replace_in(db, {'xpath': xpath, 'xml': xml, 'bare': bare})


def apply_to_writer(writer, steps) -> None:                 # noqa: F811 - FF-0282, see above
    """Queue ``steps`` on a batch writer, in order. A noted set is queued with its note as
    the writer's label (the writer names a refusal by it); a replace as a function call."""
    for s in steps:
        if s['op'] == 'set' and 'note' in s:
            writer.append(s['xpath'], s['value'], s['note'] if s['note'] is not None else s['label'])
        elif s['op'] == 'replace':
            writer.callFunction(_replace_by_writer, (s['xpath'], s['xml'], bool(s.get('bare'))), s['label'])
        else:
            _apply_to_writer_base(writer, [s])


apply_step.__wrapped__ = _apply_step_base
apply_to_writer.__wrapped__ = _apply_to_writer_base
__all__ += ['setNoted', 'replace']


# F4S2 (2026-11-20; module tail): the widgets hold no store write. A step list a widget
# queues on its host's batch writer (to run inside the host's store transaction) is queued
# here, in the command layer: ``apply`` is called with the steps when the writer commits.
def queue_on_writer(writer, apply, steps) -> None:
    writer.callFunction(apply, (list(steps),))


__all__ += ['queue_on_writer']


# FF-0462 (2026-11-21; module tail): the function a widget queues on its host's batch writer with
# queue_on_writer to run a rule's step list in the writer's transaction (the species widget's creation
# steps of an optional mixture, commands/inputs/species.plan 'now'). It lives here, in the command layer,
# so the widget file holds no store write of its own.
def apply_queued(steps, db=None) -> None:
    apply_to_db(db, steps)


__all__ += ['apply_queued']
