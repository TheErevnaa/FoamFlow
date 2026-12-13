# -*- coding: utf-8 -*-
"""Typed expression errors (EXPRESSION_CONTRACTS E1-E8).

Every error carries a machine-readable ``code`` so callers (the results API,
the dialogs, config validation) can refuse with a reason instead of a string.
"""
from __future__ import annotations

from . import ExpressionError, ExpressionTypeError


class ExpressionTypeErr(ExpressionTypeError):
    """Arity / argument-type mismatch at a user-function call site (E1)."""
    code = 'type'


class DimensionError(ExpressionError):
    """Inferred dimensions disagree with an operator rule or a declaration (E7)."""
    code = 'dimensions'

    def __init__(self, msg: str, span: tuple[int, int] | None = None, *, expected=None, got=None):
        super().__init__(msg)
        self.msg = msg
        self.span = span
        self.expected = expected
        self.got = got


class CycleError(ExpressionError):
    """A dependency cycle among expressions or among user functions (E4)."""
    code = 'cycle'

    def __init__(self, cycle: list, msg: str | None = None):
        self.cycle = list(cycle)
        self.msg = msg or ('dependency cycle: ' + ' -> '.join(str(c) for c in self.cycle))
        super().__init__(self.msg)


class NameCollisionError(ExpressionError):
    """A new or renamed object takes a name already used in the region namespace (E5)."""
    code = 'name_collision'

    def __init__(self, name: str, existing=None, msg: str | None = None):
        self.name = name
        self.existing = existing
        kind = getattr(existing, 'kind', None)
        self.msg = msg or (f"name '{name}' is already used" + (f' by a {kind}' if kind else ''))
        super().__init__(self.msg)


class InactiveFieldError(ExpressionError):
    """A referenced field (directly or through a saved expression) is not active (E8)."""
    code = 'inactive_field'

    def __init__(self, field: str, reason: str = '', via: str | None = None):
        self.field = field
        self.reason = reason
        self.via = via
        where = f" (through '{via}')" if via else ''
        self.msg = f"field '{field}' is not active for the current models{where}" + (f': {reason}' if reason else '')
        super().__init__(self.msg)


class DependencyError(ExpressionError):
    """A referenced saved expression/function is missing, invalid, or would be invalidated."""
    code = 'dependency'

    def __init__(self, msg: str, dependants: list | None = None):
        self.msg = msg
        self.dependants = list(dependants or [])
        super().__init__(msg)


class InlineSizeError(ExpressionError):
    """The inlined AST exceeds the node limit (E1)."""
    code = 'inline_size'

    def __init__(self, size: int, limit: int):
        self.size = size
        self.limit = limit
        self.msg = f'inlined expression has {size} nodes (limit {limit})'
        super().__init__(self.msg)


class FunctionDefinitionError(ExpressionError):
    """A user-function definition is malformed (name, params, body free identifiers)."""
    code = 'function_definition'

    def __init__(self, msg: str, span: tuple[int, int] | None = None):
        self.msg = msg
        self.span = span
        super().__init__(msg)
