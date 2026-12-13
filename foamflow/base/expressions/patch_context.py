# -*- coding: utf-8 -*-
"""Patch evaluation context for executable boundary expressions (EXPRESSION_CONTRACTS E10).

Pure Python: no Qt, no view imports, no file writes.  Owner: BC.

A boundary expression is evaluated once per time step on every face of one
patch.  This module defines

* the reserved patch symbols (face centres ``x/y/z/pos``, the outward unit
  normal ``nf``, face areas ``magSf``, run time ``t``/``deltaT``, ``patchArea``
  and the unit vectors ``ex/ey/ez`` -- see the table below), each with a type,
  dimensions and the C++ it compiles to;
* :func:`patch_symbol_table` -- the MON-EXPR :class:`SymbolTable` built in the
  patch context (patch symbols first, then case fields as *patch values*,
  saved expressions, user functions);
* :func:`binding_offer` -- the ONE place that decides whether a boundary type
  accepts an expression (the SETUP offer rule SET-05 is consulted when it
  exists, the Gate 0 inventory rule otherwise);
* :func:`validate_patch_expression` -- the pre-run refusal of invalid syntax,
  dimensions, wrong field type, missing symbol, cyclic dependency and
  inactive fields, returning the inlined AST that codegen and the oracle use.

Reserved symbols (E10, plus the BC amendment ``ex/ey/ez``, see
register_proposals.md W4BC-A1):

=========  ======  ========  =====================================
symbol     type    dims      C++ (inside the codedFixedValue code)
=========  ======  ========  =====================================
x, y, z    scalar  [m]       ``patch().Cf().component(vector::X)``
pos        vector  [m]       ``patch().Cf()``
nf         vector  []        ``patch().nf()``
magSf      scalar  [m2]      ``patch().magSf()``
t          scalar  [s]       ``this->db().time().value()``
deltaT     scalar  [s]       ``this->db().time().deltaTValue()``
patchArea  scalar  [m2]      ``gSum(patch().magSf())``
ex, ey, ez vector  []        ``vector(1, 0, 0)`` ...
=========  ======  ========  =====================================

A case field ``f`` named directly is its *patch value*; ``cellValue(f)`` (E10
context function, MON-EXPR parser P-BC-2) is the value in the cell next to
each face, ``...lookupPatchField<...>("f").patchInternalField()``.  Unlike a
patch value, ``cellValue`` of the prescribed field itself is allowed (it reads
the internal field, not the value being prescribed).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field as dc_field
from typing import Callable, Mapping, Optional

from . import ExpressionError, ExpressionSyntaxError, ExpressionTypeError
from .ast_model import ASTNode, BinOp, Call, Component, FieldRef, FType, Num, UnaryOp
from .dimensions import Dimensions, DIMLESS

_M = Dimensions((0, 1, 0, 0, 0, 0, 0))
_M2 = Dimensions((0, 2, 0, 0, 0, 0, 0))
_S = Dimensions((0, 0, 1, 0, 0, 0, 0))


@dataclass(frozen=True)
class PatchSymbolSpec:
    name: str
    ftype: FType
    dims: Dimensions
    cpp_local: str          # the generated C++ local (or literal) the symbol compiles to
    cpp_init: str           # declaration emitted when the symbol is used ('' = literal)
    uniform: bool           # one value for the whole patch (not a per-face Field)
    doc: str


PATCH_SYMBOL_SPECS: tuple = (
    PatchSymbolSpec('x', FType.SCALAR, _M, 'ff_x', 'const scalarField ff_x(patch().Cf().component(vector::X));',
                    False, 'face-centre x coordinate'),
    PatchSymbolSpec('y', FType.SCALAR, _M, 'ff_y', 'const scalarField ff_y(patch().Cf().component(vector::Y));',
                    False, 'face-centre y coordinate'),
    PatchSymbolSpec('z', FType.SCALAR, _M, 'ff_z', 'const scalarField ff_z(patch().Cf().component(vector::Z));',
                    False, 'face-centre z coordinate'),
    PatchSymbolSpec('pos', FType.VECTOR, _M, 'ff_Cf', 'const vectorField& ff_Cf = patch().Cf();',
                    False, 'face-centre position vector'),
    PatchSymbolSpec('nf', FType.VECTOR, DIMLESS, 'ff_nf', 'const vectorField ff_nf(patch().nf());',
                    False, 'outward unit face normal'),
    PatchSymbolSpec('magSf', FType.SCALAR, _M2, 'ff_magSf', 'const scalarField& ff_magSf = patch().magSf();',
                    False, 'face area'),
    PatchSymbolSpec('t', FType.SCALAR, _S, 'ff_t', 'const scalar ff_t = this->db().time().value();',
                    True, 'current run time'),
    PatchSymbolSpec('deltaT', FType.SCALAR, _S, 'ff_deltaT',
                    'const scalar ff_deltaT = this->db().time().deltaTValue();', True, 'current time step'),
    PatchSymbolSpec('patchArea', FType.SCALAR, _M2, 'ff_patchArea',
                    'const scalar ff_patchArea = gSum(patch().magSf());', True, 'total patch area'),
    PatchSymbolSpec('ex', FType.VECTOR, DIMLESS, 'vector(1, 0, 0)', '', True, 'unit vector x (BC amendment)'),
    PatchSymbolSpec('ey', FType.VECTOR, DIMLESS, 'vector(0, 1, 0)', '', True, 'unit vector y (BC amendment)'),
    PatchSymbolSpec('ez', FType.VECTOR, DIMLESS, 'vector(0, 0, 1)', '', True, 'unit vector z (BC amendment)'),
)
PATCH_SYMBOLS = {s.name: s for s in PATCH_SYMBOL_SPECS}

#: Physical boundary types whose patch field is an OpenFOAM constraint type and
#: so carries no prescribed value (inventory rows BC.APPLY.<type>.*: 16/66 not
#: applicable).
CONSTRAINT_BOUNDARY_TYPES = frozenset({
    'cyclic', 'cyclicACMI', 'empty', 'interface', 'nonConformalCyclic', 'nonConformalError', 'symmetry',
    'wedge'})
#: Mesh (geometric) patch types that are constraint types: a codedFixedValue
#: there is an "inconsistent patch and patchField types" FatalError.
CONSTRAINT_MESH_TYPES = frozenset({
    'cyclic', 'cyclicAMI', 'cyclicACMI', 'cyclicSlip', 'cyclicTransform', 'nonConformalCyclic',
    'nonConformalError', 'nonConformalMappedWall', 'empty', 'symmetry', 'symmetryPlane', 'wedge', 'processor',
    'processorCyclic', 'internal'})

#: Field classes a binding can target (E10: scalar / vector patch fields).
TARGET_CLASSES = {'volScalarField': FType.SCALAR, 'volVectorField': FType.VECTOR}


# --------------------------------------------------------------------------- #
# Offer rule (the single SETUP dependency; API_CONTRACTS §12.2 BCX-01, SET-05)
# --------------------------------------------------------------------------- #
def binding_offer(boundary_type: str, mesh_type: str | None = None, field: str | None = None) -> tuple:
    """``(offered, reason)`` for binding an expression on a patch.

    This is the ONE function that depends on the SETUP package's boundary
    "offer rule" (SET-05, ``foamflow.services.setup_api.rules``): a boundary
    type the picker does not offer in this case state (e.g. Free Stream in a
    multiphase case, P-SET-1) is refused.  On top of it the Gate 0 inventory
    rule applies: the 50/66 ``BC.APPLY.<type>.*`` rows (constraint physical
    types are not applicable), tightened by the mesh patch type (a
    cyclic/empty/symmetry/wedge MESH patch cannot carry a fixed value even
    under a non-constraint physical type, e.g. ``fan``/``porousJump`` which
    are cyclic geometric patches).
    """
    bt = str(boundary_type or '')
    try:
        from foamflow.services.setup_api import rules as _setup_rules
        offered_now = _setup_rules.offered_boundary_types_now() if bt in _setup_rules.PICKER_TYPES else None
    except Exception:  # noqa: BLE001 -- no CoreDB (planning without a case): the type is not judged
        _setup_rules, offered_now = None, None
    if offered_now is not None and bt not in offered_now:
        why = _setup_rules.free_stream_refusal() if bt == 'freeStream' else ''
        return False, why or f"the boundary type '{bt}' is not offered for this case's models"
    if bt in CONSTRAINT_BOUNDARY_TYPES:
        return False, f"'{bt}' is a constraint boundary type: its patch field carries no prescribed value"
    if mesh_type and str(mesh_type) in CONSTRAINT_MESH_TYPES:
        return False, (f"the mesh patch type is '{mesh_type}' (a constraint type): a codedFixedValue "
                       f"there is an inconsistent patch/patchField pair")
    return True, ''


# --------------------------------------------------------------------------- #
# Symbol table
# --------------------------------------------------------------------------- #
def patch_symbol_entries(region: str = '') -> dict:
    from .symbols import Symbol
    return {s.name: Symbol(s.name, 'patch', s.ftype, s.dims, region, True, 'patch') for s in PATCH_SYMBOL_SPECS}


def patch_symbols(region: str = '', patch=None) -> dict:
    """The E10 reserved symbols of ``region`` (MON-EXPR ``symbols(context='patch', patch=...)``).

    Every patch of a region has the same reserved symbols (types and
    dimensions do not depend on the patch), so ``patch`` only names the
    patch the caller asks about.
    """
    return patch_symbol_entries(region)


#: E10 context functions this module validates and generates (MON-EXPR parser CONTEXT_FUNCTIONS['patch']).
CELL_VALUE = 'cellValue'


def patch_symbol_table(region: str = '', *, field_resolver=None, dims_resolver=None, expressions=None,
                       functions=None, load_saved: bool = True, time='latest', patch_names=()):
    """The MON-EXPR symbol table in the patch context (E2 build order, E10 symbols).

    ``patch_names`` (X1b): the patches of the region, visible as ``patchname`` symbols so that
    ``patchAverage(T, hotWall)`` can name them; a patch whose name is a reserved patch symbol is skipped.
    """
    from .symbols import build_symbol_table, Symbol
    entries = patch_symbol_entries(region)
    for pn in patch_names or ():
        if pn not in entries and re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', str(pn)):
            entries[pn] = Symbol(pn, 'patchname', FType.SCALAR, DIMLESS, region, True, 'patchname')
    return build_symbol_table(region, context='patch', time=time, field_resolver=field_resolver,
                              dims_resolver=dims_resolver, expressions=expressions, functions=functions,
                              patch_symbols=entries, load_saved=load_saved)


# --------------------------------------------------------------------------- #
# Validation (pre-run refusal)
# --------------------------------------------------------------------------- #
@dataclass
class PatchValidation:
    ok: bool
    errors: list = dc_field(default_factory=list)       # [{path, code, message, span?}]
    warnings: list = dc_field(default_factory=list)
    result_type: Optional[FType] = None
    dims: Optional[Dimensions] = None
    ast: Optional[ASTNode] = None                       # expressions + functions inlined
    fields: tuple = ()                                  # case fields read (patch values)
    cell_fields: tuple = ()                             # case fields read through cellValue(f)
    patch_stats: tuple = ()                             # (fn, field, patch) read through patchAverage/Min/Max
    patch_symbols: tuple = ()                         # reserved symbols used
    expression_names: tuple = ()                        # saved expressions reached
    function_names: tuple = ()                          # user functions inlined

    def first_code(self) -> str:
        return self.errors[0]['code'] if self.errors else ''


def _err(code, message, span=None, path='expression'):
    e = {'path': path, 'code': code, 'message': str(message)}
    if span is not None:
        e['span'] = list(span)
    return e


def _walk(node):
    yield node
    if isinstance(node, BinOp):
        yield from _walk(node.left)
        yield from _walk(node.right)
    elif isinstance(node, UnaryOp):
        yield from _walk(node.operand)
    elif isinstance(node, Component):
        yield from _walk(node.field)
    elif isinstance(node, Call):
        for a in node.args:
            yield from _walk(a)


def _walk_values(node, cell_fields: list, stats: list = None):
    """:func:`_walk`, except that ``cellValue(f)`` is recorded in ``cell_fields`` and its
    argument is not yielded (it is a cell value, not the patch value of ``f``); X1b: a
    ``patchAverage/Min/Max(f, patch)`` call is recorded in ``stats`` as ``(fn, f, patch)`` and its arguments
    are not yielded either (``f`` is read on ANOTHER patch, ``patch`` is a name)."""
    from .parser import PATCH_STAT_FUNCTIONS
    if isinstance(node, Call) and node.fn in PATCH_STAT_FUNCTIONS:
        if stats is not None and len(node.args) == 2 and all(isinstance(a, FieldRef) for a in node.args):
            rec = (node.fn, node.args[0].name, node.args[1].name)
            if rec not in stats:
                stats.append(rec)
        yield node           # a malformed call is left to the type checker (no field is counted as read)
        return
    if (isinstance(node, Call) and node.fn == CELL_VALUE and len(node.args) == 1
            and isinstance(node.args[0], FieldRef)):
        if node.args[0].name not in cell_fields:
            cell_fields.append(node.args[0].name)
        yield node
        return
    yield node
    if isinstance(node, BinOp):
        yield from _walk_values(node.left, cell_fields, stats)
        yield from _walk_values(node.right, cell_fields, stats)
    elif isinstance(node, UnaryOp):
        yield from _walk_values(node.operand, cell_fields, stats)
    elif isinstance(node, Component):
        yield from _walk_values(node.field, cell_fields, stats)
    elif isinstance(node, Call):
        for a in node.args:
            yield from _walk_values(a, cell_fields, stats)


def _inline_expressions(node, table, stack=()):
    """Replace every saved-expression reference by its (patch-context) AST."""
    from dataclasses import replace
    from .parser import parse
    from .errors import CycleError, DependencyError

    def sub(n):
        if isinstance(n, FieldRef):
            sym = table.lookup(n.name)
            if sym is not None and sym.kind == 'expression':
                if n.name in stack:
                    raise CycleError(list(stack[stack.index(n.name):]) + [n.name])
                if n.name in table.errors:
                    err = table.errors[n.name]
                    if isinstance(err, CycleError):
                        raise err
                    raise DependencyError(f"expression '{n.name}' is invalid in the patch context: {err}",
                                          [n.name])
                body = parse(table.expression_texts.get(n.name, ''), table)
                return _inline_expressions(body, table, stack + (n.name,))
            return n
        if isinstance(n, Num):
            return n
        if isinstance(n, Component):
            return replace(n, field=sub(n.field))
        if isinstance(n, UnaryOp):
            return replace(n, operand=sub(n.operand))
        if isinstance(n, BinOp):
            return replace(n, left=sub(n.left), right=sub(n.right))
        if isinstance(n, Call):
            return replace(n, args=tuple(sub(a) for a in n.args))
        return n

    return sub(node)


def validate_patch_expression(text: str, table, *, target_field: str, target_type: FType,
                              target_dims: Optional[Dimensions], declared_dims=None,
                              target_patch: Optional[str] = None) -> PatchValidation:
    """Every pre-run refusal for one binding (E10, W4-BC-03).

    ``table`` is a patch-context :class:`SymbolTable`.  Errors are collected
    in contract order and typed by ``code``: ``expression_syntax``,
    ``missing_symbol``, ``type``, ``wrong_field_type``, ``dimensions``,
    ``cycle``, ``dependency``, ``inactive_field``.
    """
    from .parser import parse
    from .type_checker import check_type
    from .dimensions import infer_dims
    from .symbols import inline_calls, referenced_names, called_functions
    from .errors import CycleError, DependencyError, DimensionError, InlineSizeError

    out = PatchValidation(ok=False)
    if text is None or not str(text).strip():
        out.errors.append(_err('expression_syntax', 'the boundary expression is empty'))
        return out
    try:
        node = parse(text, table)
    except ExpressionSyntaxError as e:
        out.errors.append(_err('expression_syntax', e.msg, (e.col_offset, e.col_offset) if e.col_offset is not None
                               else None))
        return out

    # names that resolve to nothing (fields, expressions, patch symbols, constants)
    missing = []
    for n in referenced_names(node):
        if table.lookup(n) is None and n not in table.functions:
            missing.append(n)
    from .parser import PATCH_STAT_FUNCTIONS
    stat_patch_args = {c.args[1].name for c in _walk(node) if isinstance(c, Call) and c.fn in PATCH_STAT_FUNCTIONS
                       and len(c.args) == 2 and isinstance(c.args[1], FieldRef)}
    for n in missing:
        hint = ''
        if n in table.expression_regions:
            hint = f" (a saved expression of region '{table.expression_regions[n]}')"
        if n in stat_patch_args:        # X1b: name the patches the call may use
            names = sorted(k for k, v in table.entries.items() if v.kind == 'patchname')
            out.errors.append(_err('missing_symbol', f"unknown patch '{n}' in patchAverage/patchMin/patchMax; "
                                   f"patches of region '{table.region}' that can be named: "
                                   + (', '.join(names) or '(none)')))
            continue
        out.errors.append(_err('missing_symbol', f"unknown symbol '{n}'{hint}; patch symbols are "
                               + ', '.join(s.name for s in PATCH_SYMBOL_SPECS)))
    if missing:
        return out

    # the target field must not feed itself (directly or through an expression)
    try:
        inlined = _inline_expressions(node, table)
        inlined = inline_calls(inlined, table.functions)
    except CycleError as e:
        out.errors.append(_err('cycle', e.msg))
        return out
    except DependencyError as e:
        out.errors.append(_err('dependency', e.msg))
        return out
    except InlineSizeError as e:
        out.errors.append(_err('inline_size', e.msg))
        return out
    except ExpressionTypeError as e:
        out.errors.append(_err('type', e.msg, getattr(e, 'span', None)))
        return out
    except ExpressionError as e:
        out.errors.append(_err(getattr(e, 'code', 'expression'), str(e)))
        return out
    fields = []
    cell_fields = []
    stats = []
    used_patch = []
    for n in _walk_values(inlined, cell_fields, stats):
        if isinstance(n, FieldRef):
            sym = table.lookup(n.name)
            if sym is not None and sym.kind == 'patch' and n.name not in used_patch:
                used_patch.append(n.name)
            elif sym is not None and sym.kind == 'field' and n.name not in fields:
                fields.append(n.name)
    for fn_, f_, p_ in stats:
        if f_ == target_field and target_patch is not None and p_ == target_patch:
            out.errors.append(_err('cycle', f"{fn_}({f_}, {p_}) reads '{f_}' on '{p_}', the patch it prescribes "
                                   f"(a boundary value cannot depend on itself); name another patch"))
            return out
    if target_field in fields:
        out.errors.append(_err('cycle', f"the expression reads '{target_field}', the field it prescribes "
                               f"(a boundary value cannot depend on itself)"))
        return out

    # types
    try:
        rtype = check_type(inlined, table, allow_constant=True)
    except ExpressionTypeError as e:
        out.errors.append(_err('type', e.msg, getattr(e, 'span', None)))
        return out
    except ExpressionError as e:
        out.errors.append(_err(getattr(e, 'code', 'type'), str(e)))
        return out
    out.result_type = rtype
    if rtype != target_type:
        out.errors.append(_err('wrong_field_type',
                               f"'{target_field}' is a {target_type.name.lower()} field but the expression is "
                               f"{rtype.name.lower()}" + (' (use ex/ey/ez or nf to build a vector)'
                                                          if target_type == FType.VECTOR else '')))
        return out

    # dimensions
    try:
        dims = infer_dims(inlined, table)
    except DimensionError as e:
        out.errors.append(_err('dimensions', e.msg, e.span))
        return out
    except ExpressionError as e:
        out.errors.append(_err('dimensions', str(e)))
        return out
    out.dims = dims
    declared = Dimensions.try_parse(declared_dims) if declared_dims else None
    if declared_dims and declared is None:
        out.errors.append(_err('dimensions', f'declared dimensions {declared_dims!r} are not 7 integers',
                               path='declared_dims'))
        return out
    if dims is None:
        out.errors.append(_err('dimensions', 'the dimensions of a referenced field are unknown, so the result '
                               'cannot be checked against the target field'))
        return out
    if declared is not None and declared != dims:
        out.errors.append(_err('dimensions', f'expression has dimensions {dims}, declared {declared}'))
        return out
    if target_dims is not None and dims != target_dims:
        out.errors.append(_err('dimensions', f"expression has dimensions {dims}; '{target_field}' has "
                               f"{target_dims}"))
        return out

    # inactive fields refuse (E8 / E10)
    for f in fields + [c for c in cell_fields + [s[1] for s in stats] if c not in fields]:
        if table.is_active(f) is False:
            out.errors.append(_err('inactive_field', f"field '{f}' is not active for the current models"))
    if out.errors:
        return out

    out.ok = True
    out.ast = inlined
    out.fields = tuple(fields)
    out.cell_fields = tuple(cell_fields)
    out.patch_stats = tuple(stats)
    out.patch_symbols = tuple(used_patch)
    out.expression_names = tuple(n for n in referenced_names(node)
                                 if (table.lookup(n) is not None and table.lookup(n).kind == 'expression'))
    out.function_names = tuple(f for f in called_functions(node) if f in table.functions)
    return out


def field_class_from_header(text: str) -> tuple:
    """``(class, Dimensions|None)`` from an OpenFOAM field file's head."""
    import re
    m = re.search(r'\bclass\s+(\w+)\s*;', text)
    d = re.search(r'^\s*dimensions\s+(\[[^\]]*\])\s*;', text, re.M)
    return (m.group(1) if m else None), (Dimensions.try_parse(d.group(1)) if d else None)


__all__ = ['PATCH_SYMBOLS', 'PATCH_SYMBOL_SPECS', 'PatchSymbolSpec', 'CONSTRAINT_BOUNDARY_TYPES',
           'CONSTRAINT_MESH_TYPES', 'TARGET_CLASSES', 'binding_offer', 'patch_symbol_entries', 'patch_symbols', 'CELL_VALUE',
           'patch_symbol_table', 'PatchValidation', 'validate_patch_expression', 'field_class_from_header']
