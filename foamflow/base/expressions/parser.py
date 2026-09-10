# -*- coding: utf-8 -*-
from __future__ import annotations

import ast
from . import ExpressionSyntaxError
from .ast_model import ASTNode, Num, FieldRef, Component, Call, BinOp, UnaryOp

WHITELIST_FUNCTIONS = {
    'sqrt', 'exp', 'log', 'log10', 'sin', 'cos', 'tan', 'asin', 'acos', 'atan',
    'sinh', 'cosh', 'tanh', 'pos', 'neg', 'sign', 'mag', 'magSqr', 'pow', 'min', 'max', 'atan2'
}

def parse(text: str) -> ASTNode:
    if not text.strip():
        raise ExpressionSyntaxError("Empty expression", 0)
    if '#' in text:
        raise ExpressionSyntaxError("comments are not supported in v1", text.index('#'))

    try:
        tree = ast.parse(text, mode='eval')
    except SyntaxError as e:
        col = (e.offset - 1) if e.offset is not None else 0
        raise ExpressionSyntaxError(f"Syntax error: {e.msg}", col)

    def visit(node: ast.AST) -> ASTNode:
        if isinstance(node, ast.Expression):
            return visit(node.body)

        elif isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
                return Num(
                    col_offset=node.col_offset,
                    end_col_offset=node.end_col_offset,
                    value=node.value
                )
            else:
                raise ExpressionSyntaxError("Only numeric constants are allowed", node.col_offset)

        elif isinstance(node, ast.Name):
            return FieldRef(
                col_offset=node.col_offset,
                end_col_offset=node.end_col_offset,
                name=node.id
            )

        elif isinstance(node, ast.BinOp):
            if isinstance(node.op, (ast.Pow, ast.BitXor)):
                idx = text.find('^', node.col_offset, node.end_col_offset)
                if idx == -1:
                    idx = text.find('**', node.col_offset, node.end_col_offset)
                col = idx if idx != -1 else node.col_offset
                raise ExpressionSyntaxError("use pow(a,b) instead of ^", col)
            
            op_map = {
                ast.Add: "+",
                ast.Sub: "-",
                ast.Mult: "*",
                ast.Div: "/"
            }
            op_class = type(node.op)
            if op_class in op_map:
                return BinOp(
                    col_offset=node.col_offset,
                    end_col_offset=node.end_col_offset,
                    op=op_map[op_class],
                    left=visit(node.left),
                    right=visit(node.right)
                )
            else:
                raise ExpressionSyntaxError("operator not supported in v1", node.col_offset)

        elif isinstance(node, ast.UnaryOp):
            if isinstance(node.op, ast.USub):
                return UnaryOp(
                    col_offset=node.col_offset,
                    end_col_offset=node.end_col_offset,
                    op="-",
                    operand=visit(node.operand)
                )
            elif isinstance(node.op, ast.UAdd):
                # Just return the operand (e.g. +p is just p)
                return visit(node.operand)
            else:
                raise ExpressionSyntaxError("operator not supported in v1", node.col_offset)

        elif isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name):
                raise ExpressionSyntaxError("invalid function call", node.col_offset)
            fn_name = node.func.id
            if fn_name not in WHITELIST_FUNCTIONS:
                raise ExpressionSyntaxError(f"unknown function: {fn_name}", node.func.col_offset)
            if node.keywords:
                raise ExpressionSyntaxError("keyword arguments are not supported in v1", node.col_offset)
            
            visited_args = tuple(visit(arg) for arg in node.args)
            return Call(
                col_offset=node.col_offset,
                end_col_offset=node.end_col_offset,
                fn=fn_name,
                args=visited_args
            )

        elif isinstance(node, ast.Attribute):
            if not isinstance(node.value, ast.Name):
                raise ExpressionSyntaxError("component access restricted to vector fields", node.col_offset)
            if node.attr not in {'x', 'y', 'z'}:
                idx = text.find('.', node.col_offset, node.end_col_offset)
                col = idx if idx != -1 else node.col_offset
                raise ExpressionSyntaxError("component access restricted to .x, .y, or .z", col)
            return Component(
                col_offset=node.col_offset,
                end_col_offset=node.end_col_offset,
                field=visit(node.value),
                axis=node.attr
            )

        elif isinstance(node, (ast.Compare, ast.BoolOp)):
            operators = ['>=', '<=', '==', '!=', '>', '<', 'and', 'or', 'not', 'in', 'is']
            col = node.col_offset
            for op in operators:
                idx = text.find(op, node.col_offset, node.end_col_offset)
                if idx != -1:
                    col = idx
                    break
            raise ExpressionSyntaxError("comparison and boolean operations are not supported in v1", col)

        else:
            raise ExpressionSyntaxError("syntax not supported in v1", node.col_offset)

    return visit(tree)
