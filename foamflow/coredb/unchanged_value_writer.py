#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""A CoreDBWriter that skips value writes whose text is already stored (F2-2).

Every `CoreDB.setValue` validates the whole document against the XSD, even
when the value does not change. A page that writes back every field on leave
(the Numerical Conditions page writes about a hundred) then blocks the GUI
thread for seconds on a large project (4.7 s at 20 M cells / 294 patches).

The check runs when the item is applied, inside the writer's transaction, so
it sees the effect of earlier items in the same writer. A write is skipped
only when it would be a no-op for `setValue`: the element exists, carries no
batch parameter, the new value is plain text (not a `$parameter` reference)
and, stripped as `validate` strips it, equals the stored text. Anything else
goes through `setValue` with its full validation, as before.
"""

from xml.sax.saxutils import escape

from foamflow.coredb.coredb_writer import CoreDBWriter, ValueSet

_NS = 'https://foamflow.org'


def isUnchangedValue(db, xpath, value) -> bool:
    if not isinstance(value, str):
        return False
    text = value.strip()
    if text.startswith('$'):
        return False
    try:
        element = db.getElement(xpath)
    except LookupError:
        return False
    if element.get('batchParameter') is not None:
        return False
    return (element.text or '') == text


class _ValueSetIfChanged(ValueSet):
    def apply(self, db):
        if isUnchangedValue(db, self._xpath, self._value):
            return None
        return super().apply(db)


class _OptionalValueSet(_ValueSetIfChanged):
    """A5-01. A minOccurs="0" leaf that a project saved before the leaf existed
    does not have. setValue on it raised LookupError, so the whole page save
    failed. When the element is missing, a value in `absent` (what "no
    element" already means) is not written at all; any other value adds the
    leaf in schema order, and its missing parent when that is optional too.
    """

    def __init__(self, xpath, value, label, absent):
        super().__init__(xpath, value, label)
        self._absent = absent

    def apply(self, db):
        if db.exists(self._xpath):
            return super().apply(db)
        text = self._value.strip() if isinstance(self._value, str) else self._value
        if text is None or text in self._absent:
            return None
        parent, _, leaf = self._xpath.rpartition('/')
        if not db.exists(parent):
            grandParent, _, parentTag = parent.rpartition('/')
            db.addElementFromString(grandParent, f'<{parentTag} xmlns="{_NS}"/>')
        db.addElementFromString(
            parent, f'<{leaf} xmlns="{_NS}">{escape(str(text))}</{leaf}>')
        return None


class UnchangedValueSkippingWriter(CoreDBWriter):
    """CoreDBWriter whose `append` writes only values that change."""

    def append(self, xpath, value, label):
        self._items.append(_ValueSetIfChanged(xpath, value, label))

    def appendOptional(self, xpath, value, label, absent=('',)):
        """`append` for a minOccurs="0" leaf: see _OptionalValueSet."""
        self._items.append(_OptionalValueSet(xpath, value, label, tuple(absent)))
