# -*- coding: utf-8 -*-
"""Dimension inference for field expressions (EXPRESSION_CONTRACTS E7).

Dimensions are the 7 OpenFOAM base exponents [kg m s K mol A cd].  A ``None``
dimension means *unknown*; it propagates and is never silently treated as
dimensionless.
"""
from __future__ import annotations

import re
from typing import Callable, Mapping

from .ast_model import ASTNode, Num, FieldRef, Component, Call, BinOp, UnaryOp
from .errors import DimensionError

_DIM_RE = re.compile(r'^\s*\[\s*(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s*\]\s*$')


class Dimensions(tuple):
    """An immutable 7-int exponent vector."""

    def __new__(cls, values=(0, 0, 0, 0, 0, 0, 0)):
        values = tuple(int(v) for v in values)
        if len(values) != 7:
            raise ValueError(f'dimensions need 7 exponents, got {len(values)}')
        return super().__new__(cls, values)

    @classmethod
    def parse(cls, text) -> 'Dimensions':
        if isinstance(text, Dimensions):
            return text
        if isinstance(text, (tuple, list)):
            return cls(text)
        m = _DIM_RE.match(str(text or ''))
        if not m:
            raise ValueError(f'invalid dimension string: {text!r}')
        return cls(int(g) for g in m.groups())

    @classmethod
    def try_parse(cls, text) -> 'Dimensions | None':
        try:
            return cls.parse(text)
        except (ValueError, TypeError):
            return None

    def __add__(self, other):  # exponent sum (multiplication of quantities)
        return Dimensions(a + b for a, b in zip(self, other))

    def __sub__(self, other):  # exponent difference (division of quantities)
        return Dimensions(a - b for a, b in zip(self, other))

    def scale(self, n: float) -> 'Dimensions':
        out = []
        for a in self:
            v = a * n
            if abs(v - round(v)) > 1e-12:
                raise ValueError('non-integer exponent')
            out.append(int(round(v)))
        return Dimensions(out)

    @property
    def dimensionless(self) -> bool:
        return all(a == 0 for a in self)

    def __str__(self):
        return '[' + ' '.join(str(a) for a in self) + ']'

    def __repr__(self):
        return f'Dimensions({str(self)})'

    def cpp(self) -> str:
        return 'dimensionSet(' + ','.join(str(a) for a in self) + ')'


DIMLESS = Dimensions()

# Reserved unit constants (E7): a literal times one of these carries units.
UNIT_CONSTANTS: dict[str, tuple[Dimensions, float]] = {
    'K_': (Dimensions((0, 0, 0, 1, 0, 0, 0)), 1.0),
    'm_': (Dimensions((0, 1, 0, 0, 0, 0, 0)), 1.0),
    's_': (Dimensions((0, 0, 1, 0, 0, 0, 0)), 1.0),
    'kg_': (Dimensions((1, 0, 0, 0, 0, 0, 0)), 1.0),
    'Pa_': (Dimensions((1, -1, -2, 0, 0, 0, 0)), 1.0),
    'mps_': (Dimensions((0, 1, -1, 0, 0, 0, 0)), 1.0),
}
CONSTANT_NAMES = frozenset({'pi'} | set(UNIT_CONSTANTS))

TRANSCENDENTAL = frozenset({'exp', 'log', 'log10', 'sin', 'cos', 'tan', 'asin', 'acos', 'atan',
                            'sinh', 'cosh', 'tanh'})
DIMLESS_RESULT_ANY_ARG = frozenset({'sign', 'pos', 'neg'})


def is_pure_number(n: ASTNode) -> bool:
    """A constant sub-tree with no unit constant (``273.15``, ``2*pi``).

    Next to a dimensioned operand of ``+``/``-`` it takes that operand's
    dimensions (spec W4-EXPR-05: ``T-273.15`` gives the literal the field's
    units).  A sub-tree carrying a unit constant (``273.15*K_``) keeps its own.
    """
    if isinstance(n, Num):
        return True
    if isinstance(n, FieldRef):
        return n.name == 'pi'
    if isinstance(n, UnaryOp):
        return is_pure_number(n.operand)
    if isinstance(n, BinOp):
        return is_pure_number(n.left) and is_pure_number(n.right)
    return False


def _literal_value(n: ASTNode):
    if isinstance(n, Num):
        return float(n.value)
    if isinstance(n, UnaryOp) and n.op == '-' and isinstance(n.operand, Num):
        return -float(n.operand.value)
    return None


def infer_dims(node: ASTNode, symbols=None, *, dims_of: Callable[[str], 'Dimensions | None'] | None = None,
               functions: Mapping | None = None, _env: Mapping | None = None,
               _stack: tuple = ()) -> 'Dimensions | None':
    """Infer the dimensions of ``node``.

    ``symbols`` is a :class:`SymbolTable` (anything with ``dims_of(name)`` and
    ``functions``).  ``dims_of``/``functions`` may be given instead.  Raises
    :class:`DimensionError` on any rule violation where both sides are known.
    """
    if dims_of is None and symbols is not None:
        dims_of = symbols.dims_of
    if functions is None and symbols is not None:
        functions = getattr(symbols, 'functions', None) or {}
    functions = functions or {}
    env = dict(_env or {})

    def lookup(name):
        if name in env:
            return env[name]
        if name == 'pi':
            return DIMLESS
        if name in UNIT_CONSTANTS:
            return UNIT_CONSTANTS[name][0]
        return dims_of(name) if dims_of else None

    def same(a, b, span, what):
        if a is None or b is None:
            return None
        if a != b:
            raise DimensionError(f'{what}: dimensions {a} and {b} differ', span, expected=a, got=b)
        return a

    def infer(n):
        span = (n.col_offset, n.end_col_offset)
        if isinstance(n, Num):
            return DIMLESS
        if isinstance(n, FieldRef):
            return lookup(n.name)
        if isinstance(n, Component):
            return infer(n.field)
        if isinstance(n, UnaryOp):
            return infer(n.operand)
        if isinstance(n, BinOp):
            a, b = infer(n.left), infer(n.right)
            if n.op in ('+', '-'):
                lp, rp = is_pure_number(n.left), is_pure_number(n.right)
                if lp != rp:
                    return b if lp else a           # the literal takes the field's units
                return same(a, b, span, f"'{n.op}'")
            if a is None or b is None:
                return None
            return a + b if n.op == '*' else a - b
        if isinstance(n, Call):
            fn = n.fn
            if fn in functions:
                return _user_call(n, span)
            args = [infer(a) for a in n.args]
            if fn in ('mag',):
                return args[0]
            if fn == 'magSqr':
                return None if args[0] is None else args[0].scale(2)
            if fn == 'sqrt':
                if args[0] is None:
                    return None
                try:
                    return args[0].scale(0.5)
                except ValueError:
                    raise DimensionError(f'sqrt of {args[0]} has a non-integer exponent', span, got=args[0])
            if fn == 'pow':
                base, expo = args
                if expo is not None and not expo.dimensionless:
                    raise DimensionError(f'pow exponent must be dimensionless, got {expo}', span, got=expo)
                if base is None:
                    return None
                if base.dimensionless:
                    return DIMLESS
                lit = _literal_value(n.args[1])
                if lit is None:
                    raise DimensionError('pow of a dimensioned base needs a literal exponent', span, got=base)
                try:
                    return base.scale(lit)
                except ValueError:
                    raise DimensionError(f'pow({base}, {lit:g}) has a non-integer exponent', span, got=base)
            if fn in TRANSCENDENTAL:
                if args[0] is not None and not args[0].dimensionless:
                    raise DimensionError(f'{fn} needs a dimensionless argument, got {args[0]}', span,
                                         expected=DIMLESS, got=args[0])
                return DIMLESS
            if fn == 'atan2':
                same(args[0], args[1], span, 'atan2')
                return DIMLESS
            if fn in ('min', 'max'):
                return same(args[0], args[1], span, fn)
            if fn in DIMLESS_RESULT_ANY_ARG:
                return DIMLESS
            return _context_call_dims(n, span, args, symbols)   # E10 context functions, else no rule
        raise DimensionError('unsupported AST node', span)

    def _user_call(n, span):
        fdef = functions[n.fn]
        if n.fn in _stack:
            from .errors import CycleError
            raise CycleError(list(_stack[_stack.index(n.fn):]) + [n.fn])
        arg_dims = [infer(a) for a in n.args]
        bound = {}
        for p, d in zip(fdef.params, arg_dims):
            pd = Dimensions.try_parse(p.dims) if p.dims else None
            if pd is not None and d is not None and pd != d:
                raise DimensionError(f"argument '{p.name}' of {fdef.name}() needs {pd}, got {d}", span,
                                     expected=pd, got=d)
            bound[p.name] = pd if pd is not None else d
        declared = Dimensions.try_parse(fdef.result_dims) if fdef.result_dims else None
        from .parser import parse as _parse
        body = _parse(fdef.body, functions=functions, constants=CONSTANT_NAMES | set(bound))
        inferred = infer_dims(body, dims_of=lambda _n: None, functions=functions, _env=bound,
                              _stack=_stack + (n.fn,))
        if declared is not None and inferred is not None and declared != inferred:
            raise DimensionError(f'{fdef.name}() returns {inferred}, declared {declared}', span,
                                 expected=declared, got=inferred)
        return declared if declared is not None else inferred

    return infer(node)


# ------------------------------------------------------------------ W4 BC hook (P-BC-2, E10 cellValue)
def _context_call_dims(n, span, args, symbols):
    """``cellValue(f)`` has ``f``'s dimensions; any other unknown function has no rule."""
    from .parser import context_functions
    from .parser import PATCH_STAT_FUNCTIONS
    if n.fn in PATCH_STAT_FUNCTIONS and n.fn in context_functions(symbols) and len(args) == 2:
        return args[0]                        # X1b: patchAverage(f, patch) has f's dimensions
    if n.fn in context_functions(symbols) and n.fn not in PATCH_STAT_FUNCTIONS and len(args) == 1:
        return args[0]
    raise DimensionError(f'no dimension rule for function {n.fn}', span)
