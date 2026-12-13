# -*- coding: utf-8 -*-
"""The boundary dialogs' write steps: the shared step forms
(``foamflow.commands.inputs._steps``) plus the two the type dialogs need.

* ``set`` with ``note`` -- the leaf's text written with the field's label, so a
  refused value names the field exactly as the dialog's message did
  (``CoreDB.setValue(xpath, value, note)``);
* ``{'op': 'replace', 'xpath', 'xml', 'label'}`` -- one element replaced in
  place (``CoreDB.replaceElement``; the element keeps its position);
* ``{'op': 'place', 'xpath', 'xml', 'label'}`` -- one element replaced in the
  live tree without a check of its own (as the model classes'
  ``element.replace`` did): the transaction's end checks the document;
* ``{'op': 'validate'}`` -- the whole document checked against the schema and
  the configuration count raised (``CoreDB.increaseConfigCount``).
* ``{'op': 'fan_curve', 'bcid', 'rows'}`` -- a fan curve put in the project's
  file DB under a new name, which the boundary's ``fanCurveName`` takes
  (``TableDataForFileDB.applyToDB``);
* ``{'op': 'writer', 'writer'}`` -- a dialog's batch writer applied in the
  steps' transaction (``CoreDBWriter.updateInDB``): the values another rule
  queued on it (the turbulence widgets' ``boundary.turbulence`` steps). A
  dialog-only step: a command never builds one.

``apply_to_db`` runs the steps in the caller's open transaction (the host
dialog's), ``apply_now`` in a transaction of their own, ``apply_in_command``
in a command's transaction (a store refusal becomes ``validation_failed``).
"""
from __future__ import annotations

from ..inputs import _steps

setValue = _steps.setValue
add = _steps.add
remove = _steps.remove


def setNoted(xpath: str, value: str, label: str, note) -> dict:
    """A leaf written with ``note`` (the dialog's label; None: the store names the address)."""
    return {'op': 'set', 'xpath': xpath, 'value': value, 'label': label, 'note': note}


def replace(xpath: str, xml: str, label=None, bare: bool = False) -> dict:
    """``replaceElement`` (checked). ``bare``: the element carries no source
    line, as a model class's built element, so a refusal reads the same."""
    out = {'op': 'replace', 'xpath': xpath, 'xml': xml, 'label': label}
    if bare:
        out['bare'] = True
    return out


def place(xpath: str, xml: str, label=None) -> dict:
    return {'op': 'place', 'xpath': xpath, 'xml': xml, 'label': label}


def validate() -> dict:
    return {'op': 'validate', 'xpath': '', 'label': None}


def writer(w) -> dict:
    return {'op': 'writer', 'xpath': '', 'writer': w, 'label': None}


def apply_step(db, s) -> None:
    op = s['op']
    if op == 'set' and 'note' in s:
        if s['note'] is None:
            db.setValue(s['xpath'], s['value'])
        else:
            db.setValue(s['xpath'], s['value'], s['note'])
    elif op == 'replace':
        from lxml import etree
        new = etree.fromstring(s['xml'])
        if s.get('bare'):
            for e in new.iter():
                e.sourceline = 0
        db.replaceElement(s['xpath'], new)
    elif op == 'place':
        from lxml import etree
        old = db.getElement(s['xpath'])
        new = etree.fromstring(s['xml'])
        for e in new.iter():         # no source line, as the model classes' built elements: a refusal reads the same
            e.sourceline = 0
        old.getparent().replace(old, new)
    elif op == 'validate':
        db.increaseConfigCount()
    elif op == 'fan_curve':          # the curve put in the project's file DB, its name on the boundary
        from foamflow.base.file_data_manager import TableDataForFileDB
        TableDataForFileDB(data=s['rows']).applyToDB(db, s['bcid'])
    elif op == 'writer':
        s['writer'].updateInDB(db)
    else:
        _steps.apply_step(db, s)


def apply_steps(db, steps) -> None:
    """The steps applied in ``db``'s open transaction, in order (no operation)."""
    for s in steps:
        apply_step(db, s)


def apply_to_db(db, steps) -> None:
    """A window's save in its host's open transaction: through the operation
    ``boundary.window.save`` when a project is open (window_save.py)."""
    if not steps:
        return
    from . import window_save
    window_save.save(db, steps)


def apply_now(steps) -> None:
    """A window's save in a transaction of its own: through ``boundary.window.save``
    when a project is open (window_save.py)."""
    if not steps:
        return
    from . import window_save
    window_save.save(None, steps)


def apply_in_command(db, steps) -> None:
    from ..errors import FieldError, ValidationFailed, field_refusal, is_store_refusal, store_message
    for s in steps:
        try:
            apply_step(db, s)
        except Exception as exc:                     # noqa: BLE001 - mapped below
            name = s.get('label') or s['xpath'] or 'document'
            if is_store_refusal(exc):
                raise ValidationFailed(errors=[field_refusal(name, exc)]) from exc
            if isinstance(exc, (LookupError, ValueError)):
                raise ValidationFailed(errors=[FieldError(name, 'schema_refused', store_message(exc),
                                                          cause=exc)]) from exc
            raise


__all__ = ['setValue', 'setNoted', 'add', 'remove', 'replace', 'place', 'validate', 'writer', 'apply_step', 'apply_to_db',
           'apply_now', 'apply_in_command', 'apply_steps']


# FF-0307: a place step may name ``keep``: child tags of the element it
# replaces that are carried over from the stored element when the new one
# does not give them (appended, so only the last leaves of the element's
# sequence may be named). The other steps run as before.
_apply_step_plain = apply_step


def apply_step(db, s) -> None:                                 # noqa: F811 - wraps the apply_step above
    keep = s.get('keep') if s.get('op') == 'place' else None
    if not keep:
        _apply_step_plain(db, s)
        return
    import copy
    from lxml import etree
    old = db.getElement(s['xpath'])
    kept = [copy.deepcopy(c) for c in old if isinstance(c.tag, str) and etree.QName(c).localname in keep]
    _apply_step_plain(db, s)
    new = db.getElement(s['xpath'])
    given = {etree.QName(c).localname for c in new if isinstance(c.tag, str)}
    for c in kept:
        if etree.QName(c).localname not in given:
            new.append(c)


apply_step.__wrapped__ = _apply_step_plain


# FF-0332: a fan_curve step may name ``also``: bcids whose ``fanCurveName``
# takes the name the curve was put under, so a fan and its partner name one
# copy (one put per save). The other steps run as before.
_apply_step_keep = apply_step


def apply_step(db, s) -> None:                                 # noqa: F811 - wraps the apply_step above
    _apply_step_keep(db, s)
    if s.get('op') == 'fan_curve' and s.get('also'):
        from foamflow.coredb.boundary_db import BoundaryDB
        name = db.getValue(BoundaryDB.getXPath(str(s['bcid'])) + '/fanCurveName')
        for other in s['also']:
            db.setValue(BoundaryDB.getXPath(str(other)) + '/fanCurveName', name)


apply_step.__wrapped__ = _apply_step_keep


# ------------------------------------------------------- BND2 Q2 (owner, 2026-11-19; module tail)
def later(fn, label=None) -> dict:
    """A step whose steps ``fn(db)`` builds inside the transaction, from the store as the steps before
    it left it, and applies there: a window's dependent part (an optional element created after the
    values it follows) saved in the same transaction instead of a second one."""
    from foamflow.coredb.coredb_writer import CoreDBWriter
    w = CoreDBWriter()
    w.callFunction(_apply_later, (fn,), label)
    return writer(w)


def _apply_later(fn, db=None):
    for s in fn(db) or []:
        apply_step(db, s)
