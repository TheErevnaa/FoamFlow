# -*- coding: utf-8 -*-
from __future__ import annotations

import ast
from . import ExpressionSyntaxError
from .ast_model import ASTNode, Num, FieldRef, Component, Call, BinOp, UnaryOp

WHITELIST_FUNCTIONS = {
    'sqrt', 'exp', 'log', 'log10', 'sin', 'cos', 'tan', 'asin', 'acos', 'atan',
    'sinh', 'cosh', 'tanh', 'pos', 'neg', 'sign', 'mag', 'magSqr', 'pow', 'min', 'max', 'atan2'
}

def _symbol_lookup(symbols):
    """A predicate name -> bool for the dotted-name rule (E2), or None."""
    if symbols is None:
        return None
    has = getattr(symbols, 'has', None)
    if callable(has):
        return has
    if callable(symbols):
        return lambda n: symbols(n) is not None
    return lambda n: n in symbols


def parse(text: str, symbols=None, *, functions=None, constants=None) -> ASTNode:
    """Parse ``text`` into the expression AST.

    ``symbols`` (a SymbolTable, a resolver callable, or a name container) makes
    dotted identifiers exact: the longest dotted prefix that is a symbol is the
    name and a remaining ``.x/.y/.z`` is a component (E2).  ``functions`` adds
    user-function names to the callable set (E1); by default they come from
    ``symbols.functions``.
    """
    if functions is None:
        functions = getattr(symbols, 'functions', None) or ()
    is_symbol = _symbol_lookup(symbols)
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
            if fn_name not in WHITELIST_FUNCTIONS and fn_name not in functions and fn_name not in context_functions(symbols):
                if fn_name in CONTEXT_FUNCTIONS['patch']:   # FF-0815: say where it can be written
                    raise ExpressionSyntaxError(boundary_only_message(fn_name), node.func.col_offset)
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
            parts = []
            cur = node
            while isinstance(cur, ast.Attribute):
                parts.append(cur.attr)
                cur = cur.value
            if not isinstance(cur, ast.Name):
                raise ExpressionSyntaxError("component access restricted to vector fields", node.col_offset)
            parts.append(cur.id)
            parts.reverse()
            return _dotted(node, parts)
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

    def _bad_component(node):
        idx = text.rfind('.', node.col_offset, node.end_col_offset)
        col = idx if idx != -1 else node.col_offset
        raise ExpressionSyntaxError("component access restricted to .x, .y, or .z", col)

    def _name_node(node, name):
        return FieldRef(col_offset=node.col_offset, end_col_offset=node.col_offset + len(name), name=name)

    def _dotted(node, parts):
        """E2 dotted-name rule: `alpha.water` is one name, `U.x` a component."""
        if is_symbol is not None:
            for k in range(len(parts), 0, -1):
                name = '.'.join(parts[:k])
                if is_symbol(name):
                    rest = parts[k:]
                    if not rest:
                        return _name_node(node, name)
                    if len(rest) == 1 and rest[0] in _AXES:
                        return Component(col_offset=node.col_offset, end_col_offset=node.end_col_offset,
                                         field=_name_node(node, name), axis=rest[0])
                    _bad_component(node)
        # No symbol table (or no prefix is a symbol): a trailing .x/.y/.z is a
        # component; a multi-letter suffix is a qualified field name
        # (alpha.water, U.air); any other single letter is a bad component.
        last = parts[-1]
        if any(p in _AXES for p in parts[1:-1]):    # U.x.y: a component of a component
            _bad_component(node)
        if len(parts) > 1 and last in _AXES:
            return Component(col_offset=node.col_offset, end_col_offset=node.end_col_offset,
                             field=_name_node(node, '.'.join(parts[:-1])), axis=last)
        if len(last) == 1:
            _bad_component(node)
        return _name_node(node, '.'.join(parts))

    return visit(tree)


_AXES = frozenset({'x', 'y', 'z'})


# ------------------------------------------------------------------ W4 BC hook (P-BC-2, E10 cellValue)
#: Functions callable only in one expression context (E10).  ``cellValue(f)``
#: -- the value of field ``f`` in the cell next to the patch face -- exists
#: only in the patch context; the volume context still refuses it as an
#: unknown function.  The context is the SymbolTable's ``context``.
#: X1b: ``patchAverage(f, patch)`` / ``patchMin`` / ``patchMax`` read ANOTHER patch of the region (feedback).
PATCH_STAT_FUNCTIONS = frozenset({'patchAverage', 'patchMin', 'patchMax'})
CONTEXT_FUNCTIONS = {'patch': frozenset({'cellValue'}) | PATCH_STAT_FUNCTIONS}


def boundary_only_message(fn_name: str) -> str:
    """FF-0815: the refusal for a patch-only function outside the patch context names
    the place that accepts it."""
    return (f"`{fn_name}` is a boundary-only function: write it in the boundary condition's "
            "expression (Boundary Conditions > field > Expression)")


def context_functions(symbols) -> frozenset:
    """The context-only functions callable with ``symbols`` (empty without a context)."""
    return CONTEXT_FUNCTIONS.get(getattr(symbols, 'context', None), frozenset())
