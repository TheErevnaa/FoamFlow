# -*- coding: utf-8 -*-
"""Stable error codes of the command layer.

One taxonomy for every caller (the window, a script, the local API). It reuses
the Results/Setup options API taxonomy (``foamflow.services.results_api.errors``):
every class here derives from ``ResultsApiError``, so ``except ResultsApiError``
still catches everything, and every Results error maps onto exactly one code
below (:func:`from_exception`, table ``RESULTS_CLASS_MAP``). The original
fine-grained code is kept in ``details['source_code']``; no meaning is lost.

Every error carries ``code``, ``message``, ``field`` (a field id, when one
field is at fault) and a JSON-able ``details`` dict. ``to_json()`` is the wire
form. A refusal by the store keeps the store's own text as ``message`` and the
store's exception object as ``cause`` (not serialised), so the window can show
the refusal exactly as it always has.
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

from foamflow.services.results_api.errors import ResultsApiError, _jsonable

# code -> meaning. The order is the documented order (COMMAND_LAYER.md).
CODES = {
    'validation_failed': 'an input value was refused; nothing was written',
    'not_found': 'the operation, field or object named does not exist',
    'conflict': 'the object changed or the name is taken (etag, duplicate name, stale result)',
    'precondition_failed': 'the operation cannot run in the current state (reason says which rule)',
    'not_applicable': 'the field or operation does not apply to this case (the window hides it)',
    'no_case': 'no project is open',
    'busy': 'a workflow, solver or job is running (reason says which)',
    'confirm_required': 'a destructive operation was called without confirm=True',
    'persistence_failed': 'the store refused or rolled back the write; nothing was saved',
    'cancelled': 'the operation or job was cancelled',
    'execution_failed': 'an external process failed (solver, utility, compiler)',
    'not_ready': 'the application has not finished starting',
    'internal_error': 'an unexpected error; details name the exception',
    'timeout': 'the window did not answer within the call limit (details.started says whether it ran)',
}

# Field-level codes inside ValidationFailed.errors[*].code
FIELD_CODES = {
    'out_of_range': 'the number is outside the limits the store allows',
    'not_a_number': 'the text is not a number',
    'not_an_integer': 'the text is not an integer',
    'empty': 'a value is required',
    'referenced': 'the value is referenced by other settings',
    'not_a_choice': 'the value is not one of the allowed choices',
    'schema_refused': 'the store schema refused the value',
    'wrong_type': 'the value has the wrong JSON type',
    'unknown_field': 'no such field or parameter',
    'missing': 'a required parameter is missing',
    'read_only': 'the field cannot be written',
    'not_applicable': 'the field does not apply to this case',
    'cross_field': 'the value breaks a rule that joins two or more fields (rule and fields name them)',
}


class CommandError(ResultsApiError):
    """Root of every command-layer error."""

    CODE = 'internal_error'

    def __init__(self, message: str = '', *, code: Optional[str] = None, field: Optional[str] = None,
                 cause: Optional[BaseException] = None, **details: Any):
        self.field = field
        self.cause = cause
        super().__init__(message, code=code, **details)

    def to_json(self) -> dict:
        out = {'code': self.code, 'message': self.message, 'details': dict(self.details)}
        if self.field is not None:
            out['field'] = self.field
        return out


class FieldError(dict):
    """One refused field: a JSON-able dict ``{field, code, message, ...}`` that
    also keeps the store's exception in ``cause``."""

    def __init__(self, field: str, code: str, message: str, cause: Optional[BaseException] = None,
                 **extra: Any):
        super().__init__(field=field, code=code, message=message, **_jsonable(extra))
        self.cause = cause


class ValidationFailed(CommandError):
    CODE = 'validation_failed'

    def __init__(self, message: str = '', *, errors: Iterable[dict] = (), field: Optional[str] = None,
                 **details: Any):
        self.errors: list = [e if isinstance(e, FieldError) else
                             FieldError(str(e.get('field', e.get('path', ''))), str(e.get('code', '')),
                                        str(e.get('message', '')))
                             for e in errors]
        if not message:
            message = '; '.join(f"{e['field'] or '<input>'}: {e['message']}" for e in self.errors) \
                or 'invalid input'
        if field is None and len(self.errors) == 1:
            field = self.errors[0]['field'] or None
        cause = details.pop('cause', None) or (self.errors[0].cause if self.errors else None)
        super().__init__(message, field=field, cause=cause, errors=[dict(e) for e in self.errors],
                         **details)


class NotFound(CommandError):
    CODE = 'not_found'


class Conflict(CommandError):
    CODE = 'conflict'


class PreconditionFailed(CommandError):
    """``reason`` names the rule that refused (for example ``referenced``)."""
    CODE = 'precondition_failed'

    def __init__(self, message: str = '', *, reason: str = '', **details: Any):
        self.reason = reason
        super().__init__(message or reason or self.CODE, reason=reason, **details)


class NotApplicable(CommandError):
    CODE = 'not_applicable'


class NoCase(CommandError):
    CODE = 'no_case'


class Busy(CommandError):
    """``reason``: ``workflow``, ``solver_running`` or ``job_running``."""
    CODE = 'busy'

    def __init__(self, message: str = '', *, reason: str = 'workflow', **details: Any):
        self.reason = reason
        super().__init__(message or f'busy ({reason})', reason=reason, **details)


class ConfirmRequired(CommandError):
    CODE = 'confirm_required'


class PersistenceFailed(CommandError):
    CODE = 'persistence_failed'


class Cancelled(CommandError):
    CODE = 'cancelled'


class ExecutionFailed(CommandError):
    CODE = 'execution_failed'


class NotReady(CommandError):
    CODE = 'not_ready'


class InternalError(CommandError):
    CODE = 'internal_error'


class Timeout(CommandError):
    """Raised by a caller that waits for the window (the local API's bridge
    answers it with HTTP 504); ``details.started`` says whether the call ran."""
    CODE = 'timeout'


ERROR_CLASSES = (ValidationFailed, NotFound, Conflict, PreconditionFailed, NotApplicable, NoCase, Busy,
                 ConfirmRequired, PersistenceFailed, Cancelled, ExecutionFailed, NotReady, InternalError, Timeout)
_BY_CODE = {c.CODE: c for c in ERROR_CLASSES}
assert tuple(_BY_CODE) == tuple(CODES), 'CODES and ERROR_CLASSES disagree'

# Results/Setup options API class name -> command code. Most specific class
# first wins (the lookup walks the exception's MRO). Every class of
# results_api.errors.ERROR_TREE has a row (a test checks it).
RESULTS_CLASS_MAP = {
    'ResultsApiError': 'internal_error',
    'ValidationError': 'validation_failed',
    'ExpressionSyntaxErr': 'validation_failed',
    'ExpressionTypeErr': 'validation_failed',
    'DimensionError': 'validation_failed',
    'InactiveFieldError': 'validation_failed',
    'NameCollisionError': 'validation_failed',
    'NotFoundError': 'not_found',
    'ConflictError': 'conflict',
    'ReferencedError': 'precondition_failed',
    'DependencyError': 'precondition_failed',
    'CycleError': 'validation_failed',
    'UnsupportedError': 'not_applicable',
    'ContextError': 'precondition_failed',
    'NoCaseError': 'no_case',
    'StaleContextError': 'conflict',
    'TimeUnavailableError': 'precondition_failed',
    'AmbiguousTimeError': 'validation_failed',
    'RegionUnavailableError': 'not_found',
    'FieldUnavailableError': 'not_found',
    'BusyError': 'busy',
    'RuntimeExecutionError': 'execution_failed',
    'CompileError': 'execution_failed',
    'RenderContextRequired': 'precondition_failed',
    'PersistenceError': 'persistence_failed',
    'ResultsCancelledError': 'cancelled',
    'StaleResultError': 'conflict',
}

# Store refusal (coredb.libdb.DBError name) -> field code
_DB_ERROR_CODES = {
    'OUT_OF_RANGE': 'out_of_range',
    'FLOAT_ONLY': 'not_a_number',
    'INTEGER_ONLY': 'not_an_integer',
    'EMPTY': 'empty',
    'REFERENCED': 'referenced',
}


def error_class(code: str) -> type:
    return _BY_CODE[code]


def store_message(exc: BaseException) -> str:
    """The store's own text for a refusal, as the window shows it."""
    try:
        from foamflow.coredb.libdb import validationErrorToMessage
        return validationErrorToMessage(exc)
    except Exception:                                  # noqa: BLE001 - the code is the contract
        return str(exc) or type(exc).__name__


def is_store_refusal(exc: BaseException) -> bool:
    from foamflow.coredb.libdb import DocumentInvalid, ValueException
    return isinstance(exc, (ValueException, DocumentInvalid))


def field_refusal(field_id: str, exc: BaseException) -> FieldError:
    """The FieldError for a store refusal of one field; keeps the store's text
    and exception."""
    from foamflow.coredb.libdb import RefusedValue, ValueException
    if isinstance(exc, RefusedValue):
        code = 'not_a_choice'
    elif isinstance(exc, ValueException):
        code = _DB_ERROR_CODES.get(getattr(exc.args[0], 'name', ''), 'schema_refused')
    else:
        code = 'schema_refused'
    return FieldError(field_id, code, store_message(exc), cause=exc, store_error=type(exc).__name__)


def cross_field_error(field: str, message: str, *, rule: str, fields: Iterable[str] = (),
                      **extra: Any) -> FieldError:
    """The FieldError (code ``cross_field``) for a rule that joins two or more fields: ``rule``
    names the rule (for example ``sum_to_one``), ``fields`` every field it joins; ``field`` is the
    one the refusal is shown on."""
    return FieldError(field, 'cross_field', message, rule=rule, fields=list(fields), **extra)


# FF-0741: a results-API field code -> the published field code; the results-API code is kept as ``reason``.
# A code not named here is a refusal of the value as given (``schema_refused``).
RESULTS_FIELD_CODE = {
    'type': 'wrong_type', 'not_a_bool': 'wrong_type', 'not_a_vector': 'wrong_type', 'shape': 'wrong_type',
    'enum': 'not_a_choice', 'choice': 'not_a_choice', 'unknown_option': 'not_a_choice', 'kind': 'not_a_choice',
    'unknown_kind': 'not_a_choice', 'not_offered': 'not_a_choice', 'not_for_kind': 'not_a_choice',
    'not_found': 'not_a_choice', 'unknown_zone': 'not_a_choice', 'unknown_region': 'not_a_choice',
    'unknown_expression': 'not_a_choice', 'field_unavailable': 'not_a_choice', 'unavailable': 'not_a_choice',
    'stale_or_missing_reference': 'not_a_choice',
    'required': 'missing', 'component_required': 'missing', 'coefficient_required': 'missing',
    'polynomial_required': 'missing',
    'non_finite': 'not_a_number', 'range': 'out_of_range',
    'unknown_key': 'unknown_field', 'unknown_param': 'unknown_field',
    'immutable': 'read_only',
}


def _results_field_error(e: dict) -> FieldError:
    code = str(e.get('code', ''))
    if code in FIELD_CODES:
        return FieldError(str(e.get('path', '')), code, str(e.get('message', '')))
    return FieldError(str(e.get('path', '')), RESULTS_FIELD_CODE.get(code, 'schema_refused'),
                      str(e.get('message', '')), reason=code)


def from_exception(exc: BaseException, *, field: Optional[str] = None) -> CommandError:
    """Map any exception onto the taxonomy (identity for a CommandError)."""
    if isinstance(exc, CommandError):
        return exc
    if isinstance(exc, ResultsApiError):
        code = 'internal_error'
        for klass in type(exc).__mro__:
            if klass.__name__ in RESULTS_CLASS_MAP:
                code = RESULTS_CLASS_MAP[klass.__name__]
                break
        details = dict(exc.details)
        details['source_code'] = exc.code
        details['source_type'] = type(exc).__name__
        if code == 'validation_failed':
            errs = [_results_field_error(e) for e in getattr(exc, 'errors', ())]
            details.pop('errors', None)
            out = ValidationFailed(exc.message, errors=errs, field=field, **details)
        elif code in ('precondition_failed', 'busy'):
            reason = str(details.pop('reason', '') or exc.code)
            out = error_class(code)(exc.message, reason=reason, field=field, **details)
        else:
            out = error_class(code)(exc.message, field=field, **details)
        out.cause = exc
        return out
    if is_store_refusal(exc):
        return ValidationFailed(errors=[field_refusal(field or '', exc)], field=field)
    out = InternalError(f'{type(exc).__name__}: {exc}', field=field, exception=type(exc).__name__)
    out.cause = exc
    return out


__all__ = ['CODES', 'FIELD_CODES', 'CommandError', 'FieldError', 'ValidationFailed', 'NotFound', 'Conflict',
           'PreconditionFailed', 'NotApplicable', 'NoCase', 'Busy', 'ConfirmRequired', 'PersistenceFailed',
           'Cancelled', 'ExecutionFailed', 'NotReady', 'InternalError', 'Timeout', 'ERROR_CLASSES',
           'RESULTS_CLASS_MAP', 'error_class', 'store_message', 'is_store_refusal', 'field_refusal',
           'from_exception', 'cross_field_error']


# FF-0294 (owner's yes 2026-11-18): every "no window" refusal answers ONE code,
# ``not_ready`` (reason ``no_window``), as API_CONVENTIONS.md lists it. Raise
# sites that still raise ``precondition_failed`` with reason ``no_window`` (the
# window parts in foamflow/view) are mapped here, on the one path every failure
# takes to the caller.
NO_WINDOW = 'no_window'


def no_window_not_ready(err: CommandError) -> CommandError:
    """``err`` as ``not_ready`` when it is a ``precondition_failed`` "no window"."""
    if isinstance(err, PreconditionFailed) and err.details.get('reason') == NO_WINDOW:
        details = {k: v for k, v in err.details.items() if k != 'reason'}
        out = NotReady(err.message, field=err.field, cause=err.cause or err, reason=NO_WINDOW, **details)
        out.__traceback__ = err.__traceback__
        return out
    return err


_from_exception_any_code = from_exception


def from_exception(exc: BaseException, *, field: Optional[str] = None) -> CommandError:   # noqa: F811
    """As before; a "no window" refusal answers ``not_ready``."""
    return no_window_not_ready(_from_exception_any_code(exc, field=field))


from_exception.__wrapped__ = _from_exception_any_code
__all__ += ['NO_WINDOW', 'no_window_not_ready']
