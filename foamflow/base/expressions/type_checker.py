# -*- coding: utf-8 -*-
from __future__ import annotations

from typing import Callable
from .ast_model import ASTNode, Num, FieldRef, Component, Call, BinOp, UnaryOp, FType
from . import ExpressionTypeError

_PTYPE = {'scalar': FType.SCALAR, 'vector': FType.VECTOR}


def param_ftype(t) -> FType:
    if isinstance(t, FType):
        return t
    return _PTYPE[str(t).lower()]


def check_type(node: ASTNode, resolve_field: Callable[[str], FType | None], *, functions=None,
               allow_constant: bool = False, _env=None, _stack: tuple = ()) -> FType:
    """Type-check ``node``.

    ``functions`` maps user-function names to FunctionDef (E1); by default they
    come from ``resolve_field.functions`` when the resolver is a SymbolTable.
    ``allow_constant`` relaxes the "at least one field" rule (patch context,
    function bodies).  ``_env`` binds function parameters to types.
    """
    from .dimensions import UNIT_CONSTANTS
    if functions is None:
        functions = getattr(resolve_field, 'functions', None) or {}
    env = dict(_env or {})
    has_field_ref = [False]

    def infer(n: ASTNode) -> FType:
        span = (n.col_offset, n.end_col_offset)

        if isinstance(n, Num):
            return FType.SCALAR

        elif isinstance(n, FieldRef):
            if n.name in env:
                return env[n.name]
            if n.name == 'pi' or n.name in UNIT_CONSTANTS:
                return FType.SCALAR
            
            t = resolve_field(n.name)
            if t is None:
                raise ExpressionTypeError(f"unknown identifier: {n.name}", span)
            
            has_field_ref[0] = True
            object.__setattr__(n, 'ftype', t)
            return t

        elif isinstance(n, Component):
            t = infer(n.field)
            if t != FType.VECTOR:
                raise ExpressionTypeError("component access only allowed on vector fields", span)
            return FType.SCALAR

        elif isinstance(n, UnaryOp):
            return infer(n.operand)

        elif isinstance(n, BinOp):
            lt = infer(n.left)
            rt = infer(n.right)

            if n.op in ('+', '-'):
                if lt == FType.SCALAR and rt == FType.SCALAR:
                    return FType.SCALAR
                elif lt == FType.VECTOR and rt == FType.VECTOR:
                    return FType.VECTOR
                else:
                    raise ExpressionTypeError("mixed addition/subtraction of scalar and vector is not allowed", span)

            elif n.op == '*':
                if lt == FType.SCALAR and rt == FType.SCALAR:
                    return FType.SCALAR
                elif lt == FType.SCALAR and rt == FType.VECTOR:
                    return FType.VECTOR
                elif lt == FType.VECTOR and rt == FType.SCALAR:
                    return FType.VECTOR
                else:
                    raise ExpressionTypeError("ambiguous — use magSqr() or components", span)

            elif n.op == '/':
                if lt == FType.SCALAR and rt == FType.SCALAR:
                    return FType.SCALAR
                elif lt == FType.VECTOR and rt == FType.SCALAR:
                    return FType.VECTOR
                elif lt == FType.SCALAR and rt == FType.VECTOR:
                    raise ExpressionTypeError("division of scalar by vector is not allowed", span)
                else:
                    raise ExpressionTypeError("ambiguous — use magSqr() or components", span)

            else:
                raise ExpressionTypeError(f"unknown binary operator: {n.op}", span)

        elif isinstance(n, Call):
            if n.fn in functions:
                return _user_call(n, span)
            if n.fn in ('mag', 'magSqr'):
                if len(n.args) != 1:
                    raise ExpressionTypeError(f"function {n.fn} expects exactly 1 argument", span)
                infer(n.args[0])
                return FType.SCALAR

            scalar_1arg = {
                'sqrt', 'exp', 'log', 'log10', 'sin', 'cos', 'tan', 'asin', 'acos', 'atan',
                'sinh', 'cosh', 'tanh', 'pos', 'neg', 'sign'
            }
            if n.fn in scalar_1arg:
                if len(n.args) != 1:
                    raise ExpressionTypeError(f"function {n.fn} expects exactly 1 argument", span)
                arg_t = infer(n.args[0])
                if arg_t != FType.SCALAR:
                    raise ExpressionTypeError(f"function {n.fn} expects a scalar argument", span)
                return FType.SCALAR

            scalar_2arg = {'pow', 'min', 'max', 'atan2'}
            if n.fn in scalar_2arg:
                if len(n.args) != 2:
                    raise ExpressionTypeError(f"function {n.fn} expects exactly 2 arguments", span)
                arg1_t = infer(n.args[0])
                arg2_t = infer(n.args[1])
                if arg1_t != FType.SCALAR or arg2_t != FType.SCALAR:
                    raise ExpressionTypeError(f"function {n.fn} expects scalar arguments", span)
                return FType.SCALAR

            return _context_call_type(n, span, infer, resolve_field)   # E10 context functions, else unknown

        else:
            raise ExpressionTypeError("unsupported AST node", span)

    def _user_call(n, span):
        from .errors import ExpressionTypeErr, CycleError
        fdef = functions[n.fn]
        if n.fn in _stack:
            raise CycleError(list(_stack[_stack.index(n.fn):]) + [n.fn])
        if len(n.args) != len(fdef.params):
            raise ExpressionTypeErr(
                f"function {n.fn} expects {len(fdef.params)} argument(s), got {len(n.args)}", span)
        bound = {}
        for p, a in zip(fdef.params, n.args):
            at = infer(a)
            pt = param_ftype(p.type)
            if at != pt:
                raise ExpressionTypeErr(
                    f"argument '{p.name}' of {n.fn} must be {pt.name.lower()}, got {at.name.lower()}", span)
            bound[p.name] = pt
        from .parser import parse as _parse
        body = _parse(fdef.body, functions=functions)
        body_t = check_type(body, lambda _name: None, functions=functions, allow_constant=True,
                            _env=bound, _stack=_stack + (n.fn,))
        declared = param_ftype(fdef.result_type) if fdef.result_type else body_t
        if body_t != declared:
            raise ExpressionTypeErr(
                f"function {n.fn} body is {body_t.name.lower()}, declared {declared.name.lower()}", span)
        return declared

    res_type = infer(node)
    if not has_field_ref[0] and not allow_constant:
        raise ExpressionTypeError("Expression must reference at least one active OpenFOAM field.", (node.col_offset, node.end_col_offset))
    
    return res_type


# ------------------------------------------------------------------ W4 BC hook (P-BC-2, E10 cellValue)
def _context_call_type(n, span, infer, resolve_field):
    """The type of a context-only call (``cellValue(f)`` in the patch context is ``f``'s type)."""
    from .parser import context_functions
    if n.fn not in context_functions(resolve_field):
        raise ExpressionTypeError(f"unknown function: {n.fn}", span)
    lookup = getattr(resolve_field, 'lookup', None)
    from .parser import PATCH_STAT_FUNCTIONS
    if n.fn in PATCH_STAT_FUNCTIONS:      # X1b: patchAverage(field, patch)
        if len(n.args) != 2 or not all(isinstance(a, FieldRef) for a in n.args):
            raise ExpressionTypeError(f"{n.fn}() takes a field and a patch name, e.g. {n.fn}(T, hotWall)", span)
        fsym = lookup(n.args[0].name) if callable(lookup) else None
        psym = lookup(n.args[1].name) if callable(lookup) else None
        if fsym is None or fsym.kind != 'field':
            raise ExpressionTypeError(f"{n.fn}() needs a field of the region as its first argument, got "
                                      f"'{n.args[0].name}'", span)
        if psym is None or psym.kind != 'patchname':
            raise ExpressionTypeError(f"{n.fn}() needs a patch of the region as its second argument, got "
                                      f"'{n.args[1].name}'", span)
        t = infer(n.args[0])
        if n.fn != 'patchAverage' and t != FType.SCALAR:
            raise ExpressionTypeError(f"{n.fn}() is defined for scalar fields only; use patchAverage for a "
                                      f"vector", span)
        return t
    if len(n.args) != 1 or not isinstance(n.args[0], FieldRef):
        raise ExpressionTypeError(f"{n.fn}() takes exactly one field name, e.g. {n.fn}(T)", span)
    name = n.args[0].name
    sym = lookup(name) if callable(lookup) else None
    if sym is None or sym.kind != 'field':
        raise ExpressionTypeError(f"{n.fn}() needs a field of the region, got '{name}'", span)
    return infer(n.args[0])
