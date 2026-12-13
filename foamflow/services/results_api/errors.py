# -*- coding: utf-8 -*-
"""Frozen error taxonomy of the Results/Setup options API (API_CONTRACTS §2.3).

Every API failure is raised as one of these classes, never logged and
continued.  Each error carries a machine-readable ``code`` (stable, used by A2
parity against the refusal a dialog shows), a human ``message`` and a
JSON-able ``details`` dict.  ``to_json()`` is the evidence-record form.

The tree is FROZEN at Gate 1: a package adds a subclass only through an
integrator-approved amendment of API_CONTRACTS.md.  ``ERROR_TREE`` below is the
pinned shape; tests/test_w4_api_guard.py compares the live classes with it.
"""
from __future__ import annotations

from typing import Any, Iterable, Optional


def _jsonable(value: Any) -> Any:
    """A JSON-safe copy of ``value`` (paths, decimals, uuids become text)."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(v) for v in value]
    to_json = getattr(value, 'to_json', None)
    if callable(to_json):
        return to_json()
    return str(value)


class ResultsApiError(Exception):
    """Root of every API error.  ``code`` defaults to the class's ``CODE``."""

    CODE = 'results_api_error'

    def __init__(self, message: str = '', *, code: Optional[str] = None, **details: Any):
        self.code: str = code or self.CODE
        self.message: str = message or self.code
        self.details: dict = {k: _jsonable(v) for k, v in details.items()}
        super().__init__(self.message)

    def to_json(self) -> dict:
        return {'type': type(self).__name__, 'code': self.code,
                'message': self.message, 'details': dict(self.details)}

    def __repr__(self) -> str:
        return f'{type(self).__name__}(code={self.code!r}, message={self.message!r})'


# --------------------------------------------------------------------- validation
class ValidationError(ResultsApiError):
    """Input refused.  ``errors`` is the full list ``[{path, code, message, span?}]``
    collected before raising (guard order step 3, §2.2)."""

    CODE = 'validation'

    def __init__(self, message: str = '', *, errors: Iterable[dict] = (), code: Optional[str] = None,
                 **details: Any):
        errs = []
        for e in errors:
            e = dict(e)
            errs.append({'path': str(e.pop('path', '')), 'code': str(e.pop('code', code or self.CODE)),
                         'message': str(e.pop('message', '')), **_jsonable(e)})
        if not errs and (message or code):
            errs.append({'path': str(details.get('path', '')), 'code': code or self.CODE,
                         'message': message or (code or self.CODE)})
        self.errors: list = errs
        if not message:
            message = '; '.join(f"{e['path'] or '<input>'}: {e['message'] or e['code']}" for e in errs) \
                or 'invalid input'
        super().__init__(message, code=code or (errs[0]['code'] if len(errs) == 1 else None),
                         errors=errs, **details)


class ExpressionSyntaxErr(ValidationError):
    CODE = 'expression_syntax'


class ExpressionTypeErr(ValidationError):
    CODE = 'expression_type'


class DimensionError(ValidationError):
    CODE = 'dimensions'


class InactiveFieldError(ValidationError):
    CODE = 'inactive_field'


class NameCollisionError(ValidationError):
    CODE = 'name_collision'


# --------------------------------------------------------------------- identity / refs
class NotFoundError(ResultsApiError):
    CODE = 'not_found'


class ConflictError(ResultsApiError):
    """etag mismatch (``code='etag_mismatch'``) or duplicate name (``'duplicate_name'``)."""
    CODE = 'conflict'


class ReferencedError(ResultsApiError):
    CODE = 'referenced'

    def __init__(self, message: str = '', *, references: Iterable = (), **details: Any):
        self.references: tuple = tuple(references)
        super().__init__(message or f'referenced by {len(self.references)} object(s)',
                         references=list(self.references), **details)


class DependencyError(ResultsApiError):
    CODE = 'dependency'

    def __init__(self, message: str = '', *, missing: Iterable = (), **details: Any):
        self.missing: tuple = tuple(missing)
        super().__init__(message or 'unresolved dependency', missing=list(self.missing), **details)


class CycleError(DependencyError):
    CODE = 'cycle'

    def __init__(self, message: str = '', *, cycle: Iterable = (), **details: Any):
        self.cycle: list = list(cycle)
        super().__init__(message or ('dependency cycle: ' + ' -> '.join(map(str, self.cycle))),
                         cycle=self.cycle, **details)


class UnsupportedError(ResultsApiError):
    """``reason`` is one of 'kind', 'backend', 'carrier', 'not_offered' (plus the
    API-internal 'not_registered' for a sub-API no package has landed)."""
    CODE = 'unsupported'

    def __init__(self, message: str = '', *, reason: str = 'kind', **details: Any):
        self.reason = reason
        super().__init__(message or f'unsupported ({reason})', reason=reason, **details)


# --------------------------------------------------------------------- context
class ContextError(ResultsApiError):
    CODE = 'context'


class NoCaseError(ContextError):
    CODE = 'no_case'


class StaleContextError(ContextError):
    CODE = 'stale_context'


class TimeUnavailableError(ContextError):
    CODE = 'time_unavailable'


class AmbiguousTimeError(ContextError):
    CODE = 'ambiguous_time'


class RegionUnavailableError(ContextError):
    CODE = 'region_unavailable'


class FieldUnavailableError(ContextError):
    CODE = 'field_unavailable'


# --------------------------------------------------------------------- execution
class BusyError(ResultsApiError):
    """``reason``: 'workflow', 'solver_running' (D-1) or 'job_running'."""
    CODE = 'busy'

    def __init__(self, message: str = '', *, reason: str = 'workflow', **details: Any):
        self.reason = reason
        super().__init__(message or f'busy ({reason})', reason=reason, **details)


class RuntimeExecutionError(ResultsApiError):
    CODE = 'runtime_execution'
    LOG_TAIL_BYTES = 4096

    def __init__(self, message: str = '', *, exit_code: Optional[int] = None, log_tail: str = '',
                 command: str = '', **details: Any):
        tail = log_tail or ''
        raw = tail.encode('utf-8', 'replace')
        if len(raw) > self.LOG_TAIL_BYTES:
            tail = raw[-self.LOG_TAIL_BYTES:].decode('utf-8', 'ignore')
        self.exit_code = exit_code
        self.log_tail = tail
        self.command = command
        super().__init__(message or f'process failed (exit {exit_code})', exit_code=exit_code,
                         log_tail=tail, command=command, **details)


class CompileError(RuntimeExecutionError):
    CODE = 'compile'

    def __init__(self, message: str = '', *, compiler_log_tail: str = '', **details: Any):
        self.compiler_log_tail = compiler_log_tail[-RuntimeExecutionError.LOG_TAIL_BYTES:]
        super().__init__(message or 'compilation failed', compiler_log_tail=self.compiler_log_tail,
                         **details)


class RenderContextRequired(ResultsApiError):
    CODE = 'render_context_required'


class PersistenceError(ResultsApiError):
    """A CoreDB/XSD/JSON write failed; the transaction was rolled back."""
    CODE = 'persistence'


class ResultsCancelledError(ResultsApiError):
    CODE = 'cancelled'


class StaleResultError(ResultsApiError):
    CODE = 'stale_result'

    def __init__(self, message: str = '', *, started_generation: int = -1, current_generation: int = -1,
                 scope: Any = None, **details: Any):
        self.started_generation = started_generation
        self.current_generation = current_generation
        self.scope = scope
        super().__init__(message or (f'result of generation {started_generation} is stale '
                                     f'(now {current_generation}, scope {scope})'),
                         started_generation=started_generation, current_generation=current_generation,
                         scope=scope, **details)


# The frozen shape (parent of each class).  Pinned by test_w4_api_guard.
ERROR_TREE = {
    'ResultsApiError': 'Exception',
    'ValidationError': 'ResultsApiError',
    'ExpressionSyntaxErr': 'ValidationError',
    'ExpressionTypeErr': 'ValidationError',
    'DimensionError': 'ValidationError',
    'InactiveFieldError': 'ValidationError',
    'NameCollisionError': 'ValidationError',
    'NotFoundError': 'ResultsApiError',
    'ConflictError': 'ResultsApiError',
    'ReferencedError': 'ResultsApiError',
    'DependencyError': 'ResultsApiError',
    'CycleError': 'DependencyError',
    'UnsupportedError': 'ResultsApiError',
    'ContextError': 'ResultsApiError',
    'NoCaseError': 'ContextError',
    'StaleContextError': 'ContextError',
    'TimeUnavailableError': 'ContextError',
    'AmbiguousTimeError': 'ContextError',
    'RegionUnavailableError': 'ContextError',
    'FieldUnavailableError': 'ContextError',
    'BusyError': 'ResultsApiError',
    'RuntimeExecutionError': 'ResultsApiError',
    'CompileError': 'RuntimeExecutionError',
    'RenderContextRequired': 'ResultsApiError',
    'PersistenceError': 'ResultsApiError',
    'ResultsCancelledError': 'ResultsApiError',
    'StaleResultError': 'ResultsApiError',
}

__all__ = sorted(ERROR_TREE)
