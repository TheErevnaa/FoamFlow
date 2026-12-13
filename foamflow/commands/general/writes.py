# -*- coding: utf-8 -*-
"""The window's writer rule (``CoreDBWriter``) inside a command's transaction.

The pages of stream S3 saved a group of values with ``CoreDBWriter``: every
item is tried in order; a refused value (``ValueException``) is collected and
the next item is tried; a missing element (``LookupError``) is collected as
"referenced"; any other exception is collected and ends the list. When any
item was refused nothing is kept, and the page shows the first refusal in
the writer's words (``DBWriterError.toMessage``: the item's label and the
store's reason).

``Writes`` keeps that rule for a command: the items are applied in the
caller's transaction (the command's), the refusals become ``FieldError``s
whose message is the writer's sentence and whose ``cause`` is the store's
exception, and ``raise_if_refused`` ends the command with
``ValidationFailed`` (the session then rolls the transaction back).
"""
from __future__ import annotations

from ..errors import FieldError, ValidationFailed

_CODES = {'OUT_OF_RANGE': 'out_of_range', 'FLOAT_ONLY': 'not_a_number', 'INTEGER_ONLY': 'not_an_integer',
          'EMPTY': 'empty', 'REFERENCED': 'referenced'}


def writer_message(label, error, message=None) -> str:
    """The window writer's sentence for one refused item."""
    from foamflow.coredb.coredb_writer import DBWriterError
    return DBWriterError(label, error, message).toMessage()


class Writes:
    def __init__(self, db):
        self.db = db
        self.errors: list = []
        self.stopped = False

    def _apply(self, field: str, label, xpath, fn) -> None:
        if self.stopped:
            return
        from foamflow.coredb.libdb import DBError, ValueException
        try:
            fn()
        except ValueException as ex:
            error, message = ex.args
            self.errors.append(FieldError(field, _CODES.get(getattr(error, 'name', ''), 'schema_refused'),
                                          writer_message(label, error, message), cause=ex))
        except LookupError as ex:
            self.errors.append(FieldError(field, 'referenced', writer_message(
                label or str(xpath), DBError.REFERENCED, str(ex) or 'Invalid configuration path.'), cause=ex))
        except Exception as ex:                       # noqa: BLE001 - the writer's rule: collect, then stop
            self.errors.append(FieldError(field, 'schema_refused', writer_message(
                label or str(xpath), DBError.REFERENCED, str(ex) or ex.__class__.__name__), cause=ex))
            self.stopped = True

    def value(self, field: str, xpath: str, text, label) -> None:
        """``CoreDBWriter.append``: set one value (the store is not given the label,
        as the writer does not give it)."""
        self._apply(field, label, xpath, lambda: self.db.setValue(xpath, text))

    def add(self, field: str, xpath: str, element: str, label=None) -> None:
        """``CoreDBWriter.addElement``: add a child given as XML text."""
        self._apply(field, label, xpath, lambda: self.db.addElementFromString(xpath, element))

    def raise_if_refused(self) -> None:
        if self.errors:
            raise ValidationFailed(errors=self.errors)


def labels_param_description(keys) -> str:
    return ('optional {key: label}: the words a refusal names the value by (the window passes its '
            'translated labels); keys: ' + ', '.join(keys))
