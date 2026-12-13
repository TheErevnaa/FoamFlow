# -*- coding: utf-8 -*-
"""BND2 phase 3 (owner, 2026-11-19): the one text of a number-conversion refusal of the boundary
family. A refusal names the field, says why and says what to enter:

    Turbulent Intensity: 'lots' is not a number; enter a number.
    Reference Height: no value is given; enter a number.
    Inlet Pressure: '$P0' names no batch parameter; enter a number or a defined $parameter.
    gamma: 'nan' is not a finite number; enter a finite number.

The rules build it with :func:`not_a_number_text` (``_params.pfloat``, :class:`PFloat`); the
operations of the one-operation path (boundary.fields.set, boundary.wall.set) and the windows
that call them pass every refusal through :func:`reword`, so a text an older rule still words
the Python way ("<label> - could not convert string to float: 'x'") reads the same in the
window and in the API."""
from __future__ import annotations

import math
import re
from typing import Optional

from foamflow_core.pfloat import PFloat as _CorePFloat


def not_a_number_text(label, text) -> str:
    """The refusal of ``text`` given for the number field ``label``."""
    label = str(label or 'The value')
    t = '' if text is None else str(text)
    if not t.strip():
        return f'{label}: no value is given; enter a number.'
    s = t.strip()
    if s.startswith('$'):
        return f'{label}: {s!r} names no batch parameter; enter a number or a defined $parameter.'
    try:
        if not math.isfinite(float(s)):
            return f'{label}: {s!r} is not a finite number; enter a finite number.'
    except ValueError:
        pass
    return f'{label}: {s!r} is not a number; enter a number.'


def conversion_refusal(label, text, resolve=None) -> Optional[str]:
    """The refusal when ``text`` does not convert to a number (None when it does; a range check is
    the caller's). ``resolve(name)`` gives a ``$name`` parameter's value text, or None."""
    t = '' if text is None else str(text).strip()
    if t.startswith('$') and len(t) > 1:
        value = resolve(t[1:]) if resolve is not None else None
        if value is None:
            return not_a_number_text(label, t)
        t = str(value).strip()
    try:
        float(t)
    except ValueError:
        return not_a_number_text(label, text if not str(text or '').strip().startswith('$') else t)
    return None


class PFloat(_CorePFloat):
    """``foamflow_core.pfloat.PFloat`` whose number-conversion refusal is :func:`not_a_number_text`
    (its range checks and texts are PFloat's)."""

    def __init__(self, text: str, name: str = '', *args, **kwargs):
        t = str(text).strip()
        if not t.startswith('$'):
            try:
                float(t)
            except ValueError:
                raise ValueError(not_a_number_text(name, text)) from None
        try:
            super().__init__(text, name, *args, **kwargs)
        except ValueError as e:
            raise ValueError(reword(str(e))) from None


_COULD_NOT = re.compile(r"^(?P<label>.+?) - could not convert string to float: (?P<text>'.*'|\".*\")\s*$", re.S)
_NO_PARAM = re.compile(r'^(?P<label>.+?) - (Invalid User Parameter|Invalid Parameter Name)\s*$')
_MUST_BE = re.compile(r'^(?P<label>.+?) must be an? (float|number|real number|integer)\.?\s*$')
_NOT_FINITE = re.compile(r"^(?P<label>.+?): (?P<text>'.*'|\".*\") is not a finite number\s*$")


def reword(message) -> str:
    """``message`` in the one form when it is a number-conversion refusal in an older wording;
    any other text unchanged."""
    if message is None:
        return message
    msg = str(message)
    m = _COULD_NOT.match(msg)
    if m:
        import ast
        try:
            text = ast.literal_eval(m.group('text'))
        except (ValueError, SyntaxError):
            text = m.group('text')[1:-1]
        return not_a_number_text(m.group('label'), text)
    m = _NO_PARAM.match(msg)
    if m:
        return f'{m.group("label")}: no such batch parameter; enter a number or a defined $parameter.'
    m = _MUST_BE.match(msg)
    if m:
        return f'{m.group("label")}: not a number; enter a number.'
    m = _NOT_FINITE.match(msg)
    if m:
        return f'{m.group("label")}: {m.group("text")} is not a finite number; enter a finite number.'
    return msg


def reword_errors(err):
    """``err`` (a ValidationFailed / CommandError) with every field message reworded, in place."""
    errors = getattr(err, 'errors', None)
    if errors:
        for e in errors:
            if isinstance(e, dict) and 'message' in e:
                e['message'] = reword(e['message'])
        details = getattr(err, 'details', None)
        if isinstance(details, dict) and isinstance(details.get('errors'), list):
            for e in details['errors']:
                if isinstance(e, dict) and 'message' in e:
                    e['message'] = reword(e['message'])
        if getattr(err, 'message', None):
            try:
                err.message = '; '.join(f"{e['field'] or '<input>'}: {e['message']}" for e in errors)
            except (AttributeError, KeyError, TypeError):
                pass
    return err


__all__ = ['not_a_number_text', 'conversion_refusal', 'PFloat', 'reword', 'reword_errors']


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# An older "X must be a integer." is put in its own form: a whole number, not "a number".
_reword_before_integer = reword
_MUST_BE_INTEGER = re.compile(r'^(?P<label>.+?) must be an? integer\.?\s*$')


def reword(message) -> str:      # noqa: F811
    m = _MUST_BE_INTEGER.match(str(message)) if message is not None else None
    if m:
        return f'{m.group("label")}: not a whole number; enter a whole number.'
    return _reword_before_integer(message)


reword.__wrapped__ = _reword_before_integer


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# A $name with no such batch parameter names the text it was given, as the family's resolver
# (_params.pfloat) answers it: "<field>: '$t' names no batch parameter; enter a number or a defined
# $parameter." (was "...: no such batch parameter; ..." from the view's PFloat).
_PFloatWithoutText = PFloat


class PFloat(_PFloatWithoutText):      # noqa: F811
    def __init__(self, text: str, name: str = '', *args, **kwargs):
        try:
            super().__init__(text, name, *args, **kwargs)
        except ValueError as e:
            if str(text).strip().startswith('$') and 'no such batch parameter' in str(e):
                raise ValueError(not_a_number_text(name, text)) from None
            raise
