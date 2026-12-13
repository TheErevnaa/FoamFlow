# -*- coding: utf-8 -*-
"""The error vocabulary of the family ``materials`` (planning/app_api/
API_CONVENTIONS.md 4): the refusal kinds the dialogs name are mapped onto the
field codes of ``errors.FIELD_CODES``; the dialog's own kind is kept in the
field error as ``reason``. A taken name is the operation code ``conflict``
(reason ``duplicate_name``), not a field code.
"""
from __future__ import annotations

from ..errors import Conflict, FieldError, ValidationFailed

DUPLICATE_NAME = 'duplicate_name'

# a dialog's refusal kind -> field code
FIELD_CODE = {
    'refused': 'schema_refused',          # the store or a dialog rule refused the value
    'invalid': 'schema_refused',          # not a form the reader takes (xml, spec data)
    'configuration': 'schema_refused',    # a ConfigurationException ("Model Change Failed")
    'not_addable': 'schema_refused',      # the library entry cannot be built for this case
    'zero_coefficients': 'out_of_range',  # every density coefficient is zero
    'in_use': 'referenced',               # the material is used by a region or a zone
    'last_material': 'empty',             # the list would be left without a material
    'last_specie': 'empty',               # the mixture would be left without a specie
    'required': 'missing',
}


def field_error(field: str, code: str, message: str, cause=None) -> FieldError:
    """The FieldError for a dialog refusal kind ``code`` (mapped; the kind kept as ``reason``)."""
    mapped = FIELD_CODE.get(code, code)
    extra = {'reason': code} if mapped != code else {}
    return FieldError(field, mapped, message, cause=cause, **extra)


def refusal(field: str, code: str, message: str, *, cause=None, reason: str = 'refused'):
    """The error of a refused material write: ``conflict`` for a taken name,
    else ``validation_failed`` with one field error (top-level ``reason`` kept)."""
    if code == 'taken':
        return Conflict(message, field=field, cause=cause, reason=DUPLICATE_NAME, refusal=reason)
    return ValidationFailed(message, errors=[field_error(field, code, message, cause)], reason=reason)


__all__ = ['FIELD_CODE', 'DUPLICATE_NAME', 'field_error', 'refusal']
