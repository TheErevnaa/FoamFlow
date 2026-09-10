# -*- coding: utf-8 -*-
from __future__ import annotations

from typing import Callable
from .ast_model import ASTNode, Num, FieldRef, Component, Call, BinOp, UnaryOp, FType
from . import ExpressionTypeError

def check_type(node: ASTNode, resolve_field: Callable[[str], FType | None]) -> FType:
    has_field_ref = [False]

    def infer(n: ASTNode) -> FType:
        span = (n.col_offset, n.end_col_offset)

        if isinstance(n, Num):
            return FType.SCALAR

        elif isinstance(n, FieldRef):
            if n.name == 'pi':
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

            raise ExpressionTypeError(f"unknown function: {n.fn}", span)

        else:
            raise ExpressionTypeError("unsupported AST node", span)

    res_type = infer(node)
    if not has_field_ref[0]:
        raise ExpressionTypeError("Expression must reference at least one active OpenFOAM field.", (node.col_offset, node.end_col_offset))
    
    return res_type
