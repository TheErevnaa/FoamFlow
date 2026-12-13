# -*- coding: utf-8 -*-
"""codedFixedValue generation for executable boundary expressions (Decision D-5, E10/E11).

Pure Python (no Qt, no file I/O).  Owner: BC.

Input is a validated, fully inlined patch-context AST (see
:func:`foamflow.base.expressions.patch_context.validate_patch_expression`).
Output is the patch-entry text the product already knows how to write: the
custom-BC text that :class:`CustomBCModel` stores and
``BoundaryCondition._parse_custom_bc_text`` turns into the ``0/<field>``
``boundaryField`` entry.  D-5: every binding -- spatial, temporal or both --
compiles to ``codedFixedValue``; there is no uniformFixedValue shortcut.

The C++ works on plain ``Field<Type>`` values (dimension checking happened in
Python, E7), so every literal is emitted as ``scalar(<repr>)`` and unit
constants as their SI factor.  Case fields are read as the *patch values* of
the volume field (``patch().lookupPatchField<volScalarField, scalar>("p")`` --
v13 declares ``template<class GeometricField, class Type> lookupPatchField``,
so both arguments are spelled out; the one-argument form does not compile),
and ``cellValue(f)`` as the adjacent cell values
(``...lookupPatchField<...>("f").patchInternalField()``).
Generation is deterministic: the same inputs give byte-identical text.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from .ast_model import ASTNode, BinOp, Call, Component, FieldRef, FType, Num, UnaryOp

CODEGEN_VERSION = 1

_FIELD_CLASS = {FType.SCALAR: 'volScalarField', FType.VECTOR: 'volVectorField'}
_PATCH_CLASS = {FType.SCALAR: 'fvPatchScalarField', FType.VECTOR: 'fvPatchVectorField'}
_RESULT_CLASS = {FType.SCALAR: 'scalarField', FType.VECTOR: 'vectorField'}
_VALUE_TYPE = {FType.SCALAR: 'scalar', FType.VECTOR: 'vector'}
_ZERO_VALUE = {FType.SCALAR: 'uniform 0', FType.VECTOR: 'uniform (0 0 0)'}
#: whitelist function -> OpenFOAM spelling (identical names; kept explicit so a
#: new parser function cannot reach C++ unmapped).
CPP_FUNCTIONS = {f: f for f in ('sqrt', 'exp', 'log', 'log10', 'sin', 'cos', 'tan', 'asin', 'acos', 'atan',
                                'sinh', 'cosh', 'tanh', 'pos', 'neg', 'sign', 'mag', 'magSqr', 'pow', 'min',
                                'max', 'atan2')}


@dataclass(frozen=True)
class BoundaryCode:
    text: str               # the custom-BC patch-entry text (CustomBCModel / 0/<field>)
    sha256: str             # sha256 of ``text`` (utf-8)
    name: str               # the codedFixedValue ``name`` (dynamic-code class/library)
    body: str               # the C++ placed in ``code #{ ... #}``
    cpp_expression: str     # the C++ right-hand side
    codegen_version: int = CODEGEN_VERSION


def _safe(s: str) -> str:
    s = re.sub(r'[^A-Za-z0-9_]', '_', str(s))
    return s or '_'


def code_name(field: str, bcid, patch: str, expression_text: str) -> str:
    """``ff_<field>_<bcidHex>_<shortSha>`` (E11): C++-safe, unique per patch/field/codegen."""
    h = hashlib.sha256(f'{CODEGEN_VERSION}|{field}|{bcid}|{patch}|{expression_text}'
                       .encode('utf-8')).hexdigest()[:8]
    try:
        bc = format(int(bcid), 'x')
    except (TypeError, ValueError):
        bc = _safe(patch)
    return f'ff_{_safe(field)}_{bc}_{h}'


def cell_value_key(n) -> str | None:
    """``'cellValue(f)'`` for a ``cellValue(f)`` call (the ``idents`` / oracle ``env`` key), else None."""
    if isinstance(n, Call) and n.fn == 'cellValue' and len(n.args) == 1 and isinstance(n.args[0], FieldRef):
        return f'cellValue({n.args[0].name})'
    return None


def patch_stat_key(n) -> str | None:
    """``'patchAverage(T,hotWall)'`` for a ``patchAverage/Min/Max(f, patch)`` call (the ``idents`` / oracle key)."""
    from .parser import PATCH_STAT_FUNCTIONS
    if (isinstance(n, Call) and n.fn in PATCH_STAT_FUNCTIONS and len(n.args) == 2
            and all(isinstance(a, FieldRef) for a in n.args)):
        return f'{n.fn}({n.args[0].name},{n.args[1].name})'
    return None


_STAT_REDUCE = {'patchMin': 'gMin({v})', 'patchMax': 'gMax({v})'}


def _stat_decls(fn: str, f: str, patch: str, ft, local: str) -> list:
    """C++ declarations of one feedback read (X1b): the live boundary values of ``f`` on ANOTHER patch.

    ``lookupObject<vol..Field>`` is objectRegistry.H:217 and ``polyBoundaryMesh::findIndex(word)`` is
    polyBoundaryMesh.H:176; ``gSum/gMin/gMax`` reduce over processors so the result is decomposition-free.
    The area weights are ``fvPatch::magSf()``.
    """
    from .symbols import cpp_safe_lookup
    pn, fn_ = _safe(patch), cpp_safe_lookup(f)
    cls, res = _FIELD_CLASS[ft], _RESULT_CLASS[ft]
    out = []
    out += [f'const label ff_pi_{pn} = ff_mesh.boundaryMesh().findIndex("{patch}");',
            f'if (ff_pi_{pn} < 0) {{ FatalErrorInFunction << "patch {patch} is not a patch of region " '
            f'<< ff_mesh.name() << exit(FatalError); }}',
            f'const {res}& ff_pf_{fn_}_{pn} = ff_mesh.lookupObject<{cls}>("{f}").boundaryField()[ff_pi_{pn}];']
    if fn == 'patchAverage':
        out += [f'const scalarField& ff_sf_{pn} = ff_mesh.boundary()[ff_pi_{pn}].magSf();',
                f'const {_VALUE_TYPE[ft]} {local} = '
                f'gSum({res}(ff_sf_{pn}*ff_pf_{fn_}_{pn}))/max(gSum(ff_sf_{pn}), vSmall);']
    else:
        out += [f'const scalar {local} = {_STAT_REDUCE[fn].format(v=f"ff_pf_{fn_}_{pn}")};']
    return out


def _lookup(f: str, ft) -> str:
    return f'patch().lookupPatchField<{_FIELD_CLASS[ft]}, {_VALUE_TYPE[ft]}>("{f}")'


def emit_patch_cpp(node: ASTNode, idents: dict) -> str:
    """C++ for a patch-context AST; ``idents`` maps every FieldRef name to C++."""
    from .dimensions import UNIT_CONSTANTS

    def emit(n):
        if isinstance(n, Num):
            return f'scalar({float(n.value)!r})'
        if isinstance(n, FieldRef):
            if n.name == 'pi':
                return 'constant::mathematical::pi'
            if n.name in UNIT_CONSTANTS:
                return f'scalar({float(UNIT_CONSTANTS[n.name][1])!r})'
            if n.name not in idents:
                raise KeyError(f'no C++ binding for symbol {n.name!r}')
            return idents[n.name]
        if isinstance(n, Component):
            axis = {'x': 'X', 'y': 'Y', 'z': 'Z'}[n.axis]
            return f'({emit(n.field)}).component(vector::{axis})'
        if isinstance(n, BinOp):
            if n.op not in ('+', '-', '*', '/'):
                raise ValueError(f'operator {n.op!r} has no patch C++ form')
            # vector*vector in the expression language is not defined (the type
            # checker refuses it), so '*' is always a scalar product here.
            return f'({emit(n.left)} {n.op} {emit(n.right)})'
        if isinstance(n, UnaryOp):
            return f'(-{emit(n.operand)})'
        if isinstance(n, Call):
            key = cell_value_key(n) or patch_stat_key(n)
            if key is not None:
                if key not in idents:
                    raise KeyError(f'no C++ binding for {key}')
                return idents[key]
            if n.fn not in CPP_FUNCTIONS:
                raise ValueError(f'function {n.fn!r} has no C++ form (user functions must be inlined first)')
            return f'{CPP_FUNCTIONS[n.fn]}({", ".join(emit(a) for a in n.args)})'
        raise TypeError(f'unsupported AST node {type(n).__name__}')

    return emit(node)


def generate_boundary_code(validation, *, field: str, patch: str, target_type: FType, expression_text: str,
                           field_types: dict | None = None, bcid=None) -> BoundaryCode:
    """The codedFixedValue entry for one validated binding.

    ``validation`` is an ok :class:`PatchValidation`; ``field_types`` maps each
    case field the expression reads to its FType (defaults to scalar).
    """
    from .patch_context import PATCH_SYMBOLS
    from .symbols import cpp_safe_lookup

    if not getattr(validation, 'ok', False) or validation.ast is None:
        raise ValueError('generate_boundary_code needs a successful validation')
    field_types = dict(field_types or {})
    idents, decls = {}, []
    for s in validation.patch_symbols:
        spec = PATCH_SYMBOLS[s]
        idents[s] = spec.cpp_local
        if spec.cpp_init:
            decls.append(spec.cpp_init)
    for f in validation.fields:
        ft = field_types.get(f, FType.SCALAR)
        local = cpp_safe_lookup(f)
        idents[f] = local
        decls.append(f'const {_PATCH_CLASS[ft]}& {local} = {_lookup(f, ft)};')
    for f in getattr(validation, 'cell_fields', ()):
        ft = field_types.get(f, FType.SCALAR)
        local = 'ff_c_' + cpp_safe_lookup(f)
        idents[f'cellValue({f})'] = local
        decls.append(f'const {_RESULT_CLASS[ft]} {local}({_lookup(f, ft)}.patchInternalField());')
    stats = tuple(getattr(validation, 'patch_stats', ()))
    if stats:
        decls.append('const fvMesh& ff_mesh = patch().boundaryMesh().mesh();')
    for fn, f, pname in stats:
        ft = field_types.get(f, FType.SCALAR)
        local = f'ff_ps_{fn}_{cpp_safe_lookup(f)}_{_safe(pname)}'
        idents[f'{fn}({f},{pname})'] = local
        decls += [d for d in _stat_decls(fn, f, pname, ft, local) if d not in decls]   # shared patch/field lines once
    rhs = emit_patch_cpp(validation.ast, idents)
    one_line = ' '.join(str(expression_text).split())
    lines = [f'// FoamFlow boundary expression (codegen v{CODEGEN_VERSION}): {field} on {patch}',
             f'// {one_line}']
    lines += decls
    lines += [f'{_RESULT_CLASS[target_type]} ff_result(patch().size(), Zero);',
              f'ff_result = {rhs};',
              'operator==(ff_result);']
    body = '\n'.join('    ' + ln for ln in lines)
    name = code_name(field, bcid, patch, expression_text)
    text = (f'type            codedFixedValue;\n'
            f'value           {_ZERO_VALUE[target_type]};\n'
            f'name            {name};\n'
            f'code\n#{{\n{body}\n#}};\n')
    sha = hashlib.sha256(text.encode('utf-8')).hexdigest()
    return BoundaryCode(text=text, sha256=sha, name=name, body=body, cpp_expression=rhs)


def evaluate_ast(node: ASTNode, env: dict):
    """Independent NumPy evaluation of a patch AST (the A3/A4 oracle).

    ``env`` maps symbol names to arrays: scalars ``(n,)`` or floats, vectors
    ``(n, 3)`` or ``(3,)``; ``cellValue(f)`` is ``env['cellValue(f)']``.  Mirrors the OpenFOAM semantics the codegen uses:
    ``pos`` is s>0, ``neg`` s<0, ``sign(0)`` = 1.
    """
    import numpy as np
    from .dimensions import UNIT_CONSTANTS

    def ev(n):
        if isinstance(n, Num):
            return float(n.value)
        if isinstance(n, FieldRef):
            if n.name == 'pi':
                return float(np.pi)
            if n.name in UNIT_CONSTANTS:
                return float(UNIT_CONSTANTS[n.name][1])
            return env[n.name]
        if isinstance(n, Component):
            v = np.asarray(ev(n.field), dtype=float)
            return v[..., {'x': 0, 'y': 1, 'z': 2}[n.axis]]
        if isinstance(n, BinOp):
            a, b = np.asarray(ev(n.left), dtype=float), np.asarray(ev(n.right), dtype=float)
            if a.ndim == 1 and a.shape[-1:] != (3,) and b.shape[-1:] == (3,):
                a = a[:, None]
            if b.ndim == 1 and b.shape[-1:] != (3,) and a.shape[-1:] == (3,) and a.ndim == 2:
                b = b[:, None]
            return {'+': np.add, '-': np.subtract, '*': np.multiply, '/': np.divide}[n.op](a, b)
        if isinstance(n, UnaryOp):
            return -np.asarray(ev(n.operand), dtype=float)
        if isinstance(n, Call):
            key = cell_value_key(n) or patch_stat_key(n)
            if key is not None:
                return env[key]
            args = [np.asarray(ev(a), dtype=float) for a in n.args]
            fn = n.fn
            if fn == 'mag':
                a = args[0]
                return np.linalg.norm(a, axis=-1) if a.shape[-1:] == (3,) else np.abs(a)
            if fn == 'magSqr':
                a = args[0]
                return np.sum(a * a, axis=-1) if a.shape[-1:] == (3,) else a * a
            if fn == 'pos':
                return (args[0] > 0).astype(float)
            if fn == 'neg':
                return (args[0] < 0).astype(float)
            if fn == 'sign':
                return np.where(args[0] >= 0, 1.0, -1.0)
            simple = {'sqrt': np.sqrt, 'exp': np.exp, 'log': np.log, 'log10': np.log10, 'sin': np.sin,
                      'cos': np.cos, 'tan': np.tan, 'asin': np.arcsin, 'acos': np.arccos, 'atan': np.arctan,
                      'sinh': np.sinh, 'cosh': np.cosh, 'tanh': np.tanh}
            if fn in simple:
                return simple[fn](args[0])
            two = {'pow': np.power, 'min': np.minimum, 'max': np.maximum, 'atan2': np.arctan2}
            if fn in two:
                return two[fn](args[0], args[1])
            raise ValueError(f'no evaluation for {fn}')
        raise TypeError(type(n).__name__)

    return ev(node)


__all__ = ['CODEGEN_VERSION', 'BoundaryCode', 'code_name', 'emit_patch_cpp', 'generate_boundary_code',
           'evaluate_ast', 'CPP_FUNCTIONS', 'cell_value_key', 'patch_stat_key']
