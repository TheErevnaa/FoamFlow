# -*- coding: utf-8 -*-
from __future__ import annotations

class ExpressionError(Exception):
    """Base exception for all expression errors."""
    pass

class ExpressionSyntaxError(ExpressionError):
    """Raised when an expression has syntax errors."""
    def __init__(self, msg: str, col_offset: int | None = None):
        super().__init__(msg)
        self.msg = msg
        self.col_offset = col_offset

class ExpressionTypeError(ExpressionError):
    """Raised when there is a type error in the expression."""
    def __init__(self, msg: str, span: tuple[int, int] | None = None):
        super().__init__(msg)
        self.msg = msg
        self.span = span

from .ast_model import FType
from .parser import parse
from .type_checker import check_type
from .validation import validate, make_field_resolver
from .errors import (ExpressionTypeErr, DimensionError, CycleError, NameCollisionError,
                     InactiveFieldError, DependencyError, InlineSizeError, FunctionDefinitionError)
from .dimensions import Dimensions, infer_dims
from .symbols import (Symbol, SymbolTable, Param, FunctionDef, build_symbol_table, closure, topo_order,
                      cpp_safe_lookup)
