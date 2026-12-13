# -*- coding: utf-8 -*-
"""Field registry entries: one named value of the project, read and written
through the registry.

A field id names its parameters in braces, for example
``boundary.{bcid}.velocity_outlet.velocity.x``; the CoreDB xpath template uses
the same names (``/boundaryConditions/boundaryCondition[@bcid="{bcid}"]/...``).

The store stays the validator. :func:`write` hands the text to
``CoreDB.setValue``, which checks it against the schema; a refusal is reported
with the store's own message (``errors.field_refusal``). The limits and
choices declared on a field are its published description; a family test
checks they agree with the schema. The only checks made here are the ones the
store cannot make: the JSON type, read-only, "applies when", and declared
choices of a field the schema types as free text.

A field whose value is not one store leaf (a structured value kept by an
existing service) declares ``reader`` / ``writer`` instead of ``xpath``.
"""
from __future__ import annotations

import re
import string
from dataclasses import dataclass, field as _dc_field
from typing import Any, Callable, Optional

from .errors import FieldError, NotApplicable, ValidationFailed

NUMBER, INTEGER, BOOL, CHOICE, TEXT, VECTOR, OBJECT = ('number', 'integer', 'bool', 'choice', 'text',
                                                       'vector', 'object')
TYPES = (NUMBER, INTEGER, BOOL, CHOICE, TEXT, VECTOR, OBJECT)
ID_RE = re.compile(r'^[a-z][a-z0-9_]*(\.([a-z][a-z0-9_]*|\{[a-z][a-z0-9_]*\}))+$')
_NS = 'https://foamflow.org'


def placeholders(template: str) -> tuple:
    return tuple(name for _lit, name, _spec, _conv in string.Formatter().parse(template) if name)


@dataclass(frozen=True)
class Field:
    id: str
    type: str
    label: str                                 # English name used in refusal messages
    xpath: str = ''                            # store template; '' when reader/writer are given
    unit: str = ''
    minimum: Optional[float] = None            # inclusive, published (the store enforces)
    maximum: Optional[float] = None
    choices: tuple = ()
    applies_when: str = 'always'               # the rule in words (catalogue)
    # applies(db, params) -> None when the field applies, else the reason text
    applies: Optional[Callable[[Any, dict], Optional[str]]] = _dc_field(default=None, compare=False)
    # (parent xpath template, element name): a leaf the schema lets be absent;
    # created on first write; for CHOICE/TEXT, '' removes it
    optional_leaf: Optional[tuple] = None
    read_only: bool = False
    operation: str = 'fields.set'              # the operation that writes it
    refused_while_solver_runs: bool = False
    reader: Optional[Callable[[Any, dict], Any]] = _dc_field(default=None, compare=False)
    writer: Optional[Callable[[Any, dict, Any], None]] = _dc_field(default=None, compare=False)
    # validator(db, params, value) -> [FieldError]: a dry run for a service field
    validator: Optional[Callable[[Any, dict, Any], list]] = _dc_field(default=None, compare=False)
    value_schema: str = ''                     # for OBJECT fields: the shape in words, or 'open'
    source: str = ''                           # where the rule lives (module or contract id)

    def __post_init__(self):
        if not ID_RE.match(self.id):
            raise ValueError(f'field id {self.id!r} does not follow the naming rule')
        if self.type not in TYPES:
            raise ValueError(f'{self.id}: unknown type {self.type!r}')
        if not self.xpath and self.reader is None:
            raise ValueError(f'{self.id}: give an xpath or a reader')
        if self.xpath and self.reader is not None:
            raise ValueError(f'{self.id}: give an xpath or a reader, not both')
        if self.writer is not None and self.validator is None:
            raise ValueError(f'{self.id}: a service field that writes needs a validator (dry run)')
        extra = set(placeholders(self.xpath)) - set(self.params)
        if extra:
            raise ValueError(f'{self.id}: xpath uses {sorted(extra)} which the id does not name')

    @property
    def params(self) -> tuple:
        return placeholders(self.id)

    def path(self, params: dict) -> str:
        return self.xpath.format(**params)

    def describe(self) -> dict:
        """The JSON-able catalogue entry."""
        return {'id': self.id, 'type': self.type, 'label': self.label, 'unit': self.unit,
                'minimum': self.minimum, 'maximum': self.maximum, 'choices': list(self.choices),
                'applies_when': self.applies_when, 'params': list(self.params), 'xpath': self.xpath,
                'optional': self.optional_leaf is not None, 'read_only': self.read_only,
                'operation': self.operation, 'refused_while_solver_runs': self.refused_while_solver_runs,
                'store': 'service' if self.reader is not None else 'xpath',
                'value_schema': self.value_schema or ('open' if self.type == OBJECT else ''),
                'source': self.source}


def _check_params(f: Field, params: dict) -> None:
    missing = [p for p in f.params if p not in params]
    if missing:
        raise ValidationFailed(errors=[FieldError(f.id, 'missing', f'{f.id} needs the parameter {p!r}')
                                       for p in missing])


def applicability(f: Field, db, params: dict) -> Optional[str]:
    """None when ``f`` applies at ``params``, else the reason."""
    if f.applies is None:
        return None
    return f.applies(db, params)


def to_text(f: Field, value) -> str:
    """The store text of ``value``; ``TypeError`` for a wrong JSON type."""
    if f.type == BOOL:
        if isinstance(value, bool):
            return 'true' if value else 'false'
        raise TypeError(value)
    if isinstance(value, bool) or value is None or isinstance(value, (dict, list, tuple)):
        raise TypeError(value)
    if f.type in (NUMBER, INTEGER) and not isinstance(value, (int, float, str)):
        raise TypeError(value)
    return value if isinstance(value, str) else str(value)


def read(f: Field, db, params: dict):
    """The stored value (bool fields as bool, others as the store text). An
    absent optional leaf reads as its "not set" value ('' or False)."""
    _check_params(f, params)
    if f.reader is not None:
        return f.reader(db, params)
    path = f.path(params)
    if f.optional_leaf is not None and not db.exists(path):
        return False if f.type == BOOL else ''
    text = db.getValue(path)
    return text == 'true' if f.type == BOOL else text


def write(f: Field, db, params: dict, value, label: Optional[str] = None) -> None:
    """Write one field inside the caller's transaction.

    Raises ``FieldError``-carrying ``ValidationFailed`` for what is checked
    here, ``NotApplicable`` when the field does not apply, and the store's own
    exception (``ValueException``, ``RefusedValue``, ``DocumentInvalid``) when
    the store refuses -- the caller turns that into ``errors.field_refusal``.
    """
    _check_params(f, params)
    if f.read_only:
        raise ValidationFailed(errors=[FieldError(f.id, 'read_only', f'{f.label} cannot be written')])
    reason = applicability(f, db, params)
    if reason:
        raise NotApplicable(reason, field=f.id, params=params)
    if f.writer is not None:
        f.writer(db, params, value)
        return
    try:
        text = to_text(f, value)
    except TypeError:
        raise ValidationFailed(errors=[FieldError(f.id, 'wrong_type',
                                                  f'{value!r} is not a valid {f.type} for {f.label}')])
    if f.type == CHOICE and f.choices and text not in f.choices and not (f.optional_leaf and text == ''):
        raise ValidationFailed(errors=[FieldError(f.id, 'not_a_choice',
                                                  f'{text!r} is not one of {list(f.choices)} for {f.label}',
                                                  choices=list(f.choices))])
    path = f.path(params)
    if f.optional_leaf is not None:
        parent, name = f.optional_leaf
        parent = parent.format(**params)
        exists = db.exists(path)
        if f.type in (CHOICE, TEXT) and text == '':
            if exists:
                db.removeElement(path)
            return
        if not exists:
            body = text if f.type == BOOL else ''
            db.addElementFromString(parent, f'<{name} xmlns="{_NS}">{body}</{name}>' if body
                                    else f'<{name} xmlns="{_NS}"/>')
            if body:
                return
    db.setValue(path, text, label or f.label)


__all__ = ['Field', 'TYPES', 'NUMBER', 'INTEGER', 'BOOL', 'CHOICE', 'TEXT', 'VECTOR', 'OBJECT', 'ID_RE',
           'placeholders', 'applicability', 'to_text', 'read', 'write']
