"""Prescribed-motion input as OpenFOAM 13 Function1 text (WP3.5).

OpenFOAM 13 ``rigidBodyMotion`` has no prescribed-translation table. What it does accept as a function of time is the
``omega`` entry of a ``rotating`` joint and the ``force`` of an ``externalForce`` restraint; both are ``Function1``.
This module builds the Function1 text for the types OpenFOAM 13 reads in
``src/OpenFOAM/primitives/functions/Function1`` that were checked in the source:

* ``constant``                  value
* ``table``                     (t value) rows, optional ``outOfBounds`` (clamp / warn / error / repeat)
* ``sine`` / ``square``         amplitude, frequency, start, level (square also markSpace)
* ``polynomial``                coeffs ((a0 0) (a1 1) ...)
* ``expression``                a restricted arithmetic expression in ``t``, sampled into a ``table``

Expressions are parsed with ``ast`` and only numbers, ``t``, ``pi``, + - * / ** and sin cos tan exp sqrt abs are
accepted; anything else is a ``MotionInputError``. No ``eval`` of free text.
"""
from __future__ import annotations

import ast
import math
from typing import Dict, Iterable, List, Sequence, Tuple


class MotionInputError(ValueError):
    pass


_FUNCS = {'sin': math.sin, 'cos': math.cos, 'tan': math.tan, 'exp': math.exp, 'sqrt': math.sqrt, 'abs': abs}
_BOUNDS = ('error', 'warn', 'clamp', 'repeat')


def _num(v) -> str:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise MotionInputError(f'not a finite number: {v!r}')
    return repr(float(v))


def _vec(v) -> str:
    if isinstance(v, (int, float)):
        return _num(v)
    if len(v) != 3:
        raise MotionInputError(f'a vector needs 3 components: {v!r}')
    return '(' + ' '.join(_num(x) for x in v) + ')'


def compile_expression(expr: str):
    """Return ``f(t)`` for a whitelisted expression in ``t``."""
    try:
        tree = ast.parse(expr.strip(), mode='eval')
    except SyntaxError as exc:
        raise MotionInputError(f'cannot parse expression {expr!r}: {exc.msg}') from None

    def check(n):
        if isinstance(n, ast.Expression):
            return check(n.body)
        if isinstance(n, ast.Constant):
            if isinstance(n.value, bool) or not isinstance(n.value, (int, float)):
                raise MotionInputError(f'constant not allowed in {expr!r}')
            return
        if isinstance(n, ast.Name):
            if n.id not in ('t', 'pi'):
                raise MotionInputError(f'name {n.id!r} not allowed (use t, pi)')
            return
        if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow)):
            check(n.left)
            check(n.right)
            return
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            return check(n.operand)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FUNCS \
                and len(n.args) == 1 and not n.keywords:
            return check(n.args[0])
        raise MotionInputError(f'{type(n).__name__} not allowed in expression {expr!r}')

    check(tree)
    code = compile(tree, '<motion>', 'eval')

    def f(t: float) -> float:
        return float(eval(code, {'__builtins__': {}}, dict(_FUNCS, t=t, pi=math.pi)))   # noqa: S307  (whitelisted AST)
    return f


def sample_expression(expr: str, t0: float, t1: float, n: int = 201) -> List[Tuple[float, float]]:
    if not (t1 > t0) or n < 2:
        raise MotionInputError('need t1 > t0 and at least 2 samples')
    f = compile_expression(expr)
    out = []
    for i in range(n):
        t = t0 + (t1 - t0) * i / (n - 1)
        try:
            out.append((t, f(t)))
        except (ArithmeticError, ValueError) as exc:
            raise MotionInputError(f'expression {expr!r} fails at t={t}: {exc}') from None
    return out


def function1_text(name: str, spec: Dict, indent: str = '    ') -> str:
    """One ``name ...;`` / ``name { type ...; }`` entry for a Function1 spec dict."""
    kind = spec.get('type')
    p = indent
    if kind == 'constant':
        return f'{p}{name} constant {_vec(spec["value"])};\n'
    if kind in ('table', 'expression'):
        rows: Sequence = spec['rows'] if kind == 'table' else sample_expression(
            spec['expr'], spec['t0'], spec['t1'], spec.get('samples', 201))
        if len(rows) < 2:
            raise MotionInputError('a table needs at least two rows')
        ts = [float(r[0]) for r in rows]
        if any(b <= a for a, b in zip(ts, ts[1:])):
            raise MotionInputError('table times must be strictly increasing')
        ob = spec.get('outOfBounds', 'clamp')
        if ob not in _BOUNDS:
            raise MotionInputError(f'outOfBounds {ob!r} not one of {_BOUNDS}')
        body = ''.join(f'{p}        ({_num(r[0])} {_vec(r[1])})\n' for r in rows)
        return (f'{p}{name}\n{p}{{\n{p}    type            table;\n{p}    outOfBounds     {ob};\n'
                f'{p}    values\n{p}    (\n{body}{p}    );\n{p}}}\n')
    if kind in ('sine', 'square'):
        extra = f'{p}    markSpace       {_num(spec.get("markSpace", 1.0))};\n' if kind == 'square' else ''
        return (f'{p}{name}\n{p}{{\n{p}    type            {kind};\n{p}    amplitude       {_vec(spec["amplitude"])};\n'
                f'{p}    frequency       {_num(spec["frequency"])};\n{p}    start           {_num(spec.get("start", 0.0))};\n'
                f'{p}    level           {_vec(spec.get("level", 0.0))};\n{extra}{p}}}\n')
    if kind == 'polynomial':
        co = spec['coeffs']
        if not co:
            raise MotionInputError('polynomial needs coefficients')
        return f'{p}{name} polynomial ({" ".join(f"({_vec(c)} {_num(i)})" for i, c in enumerate(co))});\n'
    raise MotionInputError(f'unknown motion type {kind!r}')


def rotating_joint_text(omega: Dict, indent: str = '            ') -> str:
    """A ``rotating`` joint block (OpenFOAM 13 reads ``omega`` as a vector Function1 of time, rad/s; no axis entry).

    Its angle is the integral of omega from t = 0, so a re-based restart needs the omega time-shifted (not done here).
    """
    return (f'{indent[:-4]}{{\n{indent}type            rotating;\n'
            + function1_text('omega', omega, indent) + f'{indent[:-4]}}}\n')


# --------------------------------------------------------------------------------------------------------------
# prescribed rotation as a GUI input (package A item 7)
# --------------------------------------------------------------------------------------------------------------

#: the kinds the GUI offers: every one is a Function1 type OpenFOAM 13 reads for the ``omega`` of a ``rotating`` joint
#: (checked in the OpenFOAM 13 source in WSL: ``rotating.C`` reads ``Function1<vector>::New("omega", ...)``;
#: ``Function1/{Constant,Table,Sine,Square,Polynomial1}`` exist; an expression is sampled into a table here)
KINDS = ('constant', 'table', 'sine', 'square', 'polynomial', 'expression')


def _axis(axis):
    v = [float(x) for x in axis]
    n = math.sqrt(sum(x * x for x in v))
    if len(v) != 3 or not math.isfinite(n) or n == 0.0:
        raise MotionInputError(f'the rotation axis needs a non-zero 3-vector: {axis!r}')
    return [x / n for x in v]


def vector_spec(spec: Dict, axis) -> Dict:
    """The ``Function1<vector>`` spec of a rotation about ``axis`` whose rate (rad/s) follows the scalar ``spec``
    (type constant / table / sine / square / polynomial / expression); the result feeds ``function1_text`` and
    ``function1_value``. Raises MotionInputError for an unknown kind, a bad table or expression."""
    a = _axis(axis)

    def sc(x):
        return [float(x) * c for c in a]
    kind = spec.get('type')
    if kind == 'constant':
        return {'type': 'constant', 'value': sc(spec['value'])}
    if kind in ('table', 'expression'):
        rows = spec['rows'] if kind == 'table' else sample_expression(
            spec['expr'], spec['t0'], spec['t1'], spec.get('samples', 201))
        out = {'type': 'table', 'rows': [(float(t), sc(w)) for t, w in rows]}
        if 'outOfBounds' in spec:
            out['outOfBounds'] = spec['outOfBounds']
        function1_text('omega', out)           # validates the rows and the bounds
        return out
    if kind in ('sine', 'square'):
        out = {'type': kind, 'amplitude': sc(spec['amplitude']), 'frequency': float(spec['frequency']),
               'start': float(spec.get('start', 0.0)), 'level': sc(spec.get('level', 0.0))}
        if kind == 'square':
            out['markSpace'] = float(spec.get('markSpace', 1.0))
        return out
    if kind == 'polynomial':
        if not spec.get('coeffs'):
            raise MotionInputError('polynomial needs coefficients')
        return {'type': 'polynomial', 'coeffs': [sc(c) for c in spec['coeffs']]}
    raise MotionInputError(f'unknown motion type {kind!r}')


def function1_value(vspec: Dict):
    """The value of an ``omega`` entry for the dictionary writer (PyFoam): a string for ``constant`` and
    ``polynomial``, a dictionary for the others. Same content as ``function1_text``."""
    text = function1_text('omega', vspec, indent='')
    kind = vspec['type']
    if kind in ('constant', 'polynomial'):
        return text.strip()[len('omega'):].strip().rstrip(';')
    if kind == 'table':
        return {'type': 'table', 'outOfBounds': vspec.get('outOfBounds', 'clamp'),
                'values': [[float(t), [float(x) for x in w]] for t, w in vspec['rows']]}
    out = {'type': kind, 'amplitude': [float(x) for x in vspec['amplitude']], 'frequency': float(vspec['frequency']),
           'start': float(vspec.get('start', 0.0)), 'level': [float(x) for x in vspec['level']]}
    if kind == 'square':
        out['markSpace'] = float(vspec.get('markSpace', 1.0))
    return out
