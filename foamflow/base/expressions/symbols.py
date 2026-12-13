# -*- coding: utf-8 -*-
"""Symbol table, user functions, dependency graph (EXPRESSION_CONTRACTS E1-E6).

Pure Python: no Qt, no view imports.  The table is the one place that knows
which names an expression may use in a region: case fields, saved expressions,
user functions, constants and (patch context) reserved patch symbols.

Frozen shared contract (PACKAGE_INTERFACES §3): ``SymbolTable``, ``Symbol``,
``parse(text, symbols)``, ``infer_dims(ast, symbols)``, ``closure(ids)``,
``topo_order(ids)``.
"""
from __future__ import annotations

import keyword
import re
import zlib
from dataclasses import dataclass, field as dc_field, replace
from typing import Callable, Iterable, Mapping
from uuid import UUID, uuid4

from . import ExpressionError, ExpressionSyntaxError, ExpressionTypeError
from .ast_model import ASTNode, Num, FieldRef, Component, Call, BinOp, UnaryOp, FType
from .dimensions import Dimensions, CONSTANT_NAMES, UNIT_CONSTANTS, infer_dims
from .errors import (CycleError, NameCollisionError, DependencyError, InlineSizeError,
                     FunctionDefinitionError, DimensionError, InactiveFieldError, ExpressionTypeErr)

NAME_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
INLINE_NODE_LIMIT = 10000

#: Reserved in patch context (E10); reserved in every namespace (E5).
RESERVED_PATCH_SYMBOLS = frozenset({'x', 'y', 'z', 'pos', 'nf', 'magSf', 't', 'deltaT', 'patchArea',
                                    'cellValue', 'patchAverage', 'patchMin', 'patchMax'})

CPP_KEYWORDS = frozenset({
    'alignas', 'alignof', 'and', 'and_eq', 'asm', 'auto', 'bitand', 'bitor', 'bool', 'break', 'case',
    'catch', 'char', 'char8_t', 'char16_t', 'char32_t', 'class', 'compl', 'concept', 'const', 'consteval',
    'constexpr', 'constinit', 'const_cast', 'continue', 'co_await', 'co_return', 'co_yield', 'decltype',
    'default', 'delete', 'do', 'double', 'dynamic_cast', 'else', 'enum', 'explicit', 'export', 'extern',
    'false', 'float', 'for', 'friend', 'goto', 'if', 'inline', 'int', 'long', 'mutable', 'namespace', 'new',
    'noexcept', 'not', 'not_eq', 'nullptr', 'operator', 'or', 'or_eq', 'private', 'protected', 'public',
    'register', 'reinterpret_cast', 'requires', 'return', 'short', 'signed', 'sizeof', 'static',
    'static_assert', 'static_cast', 'struct', 'switch', 'template', 'this', 'thread_local', 'throw', 'true',
    'try', 'typedef', 'typeid', 'typename', 'union', 'unsigned', 'using', 'virtual', 'void', 'volatile',
    'wchar_t', 'while', 'xor', 'xor_eq',
    # OpenFOAM names that would shadow types/functions inside generated code
    'mesh', 'result', 'scalar', 'vector', 'label', 'word', 'Foam'})


def builtin_functions() -> frozenset:
    from .parser import WHITELIST_FUNCTIONS
    return frozenset(WHITELIST_FUNCTIONS)


# --------------------------------------------------------------------------- #
# C++ identifier safety (E11; shared with BC as ``cpp_safe_lookup``)
# --------------------------------------------------------------------------- #
def cpp_safe_lookup(name: str) -> str:
    """A C++ identifier for the OpenFOAM object ``name``.

    Never the raw name (``alpha.water`` is not an identifier, ``mesh`` would
    shadow).  Deterministic and collision-safe: a name that had to be altered
    gets a CRC suffix, so ``alpha.water`` and ``alpha_water`` stay distinct.
    """
    stem = re.sub(r'[^A-Za-z0-9_]', '_', name)
    if stem == name and NAME_RE.match(name):
        return f'f_{name}'
    return f'f_{stem}_{zlib.crc32(name.encode("utf-8")) & 0xffffffff:08x}'


# --------------------------------------------------------------------------- #
# User functions (E1)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Param:
    name: str
    type: str = 'scalar'            # 'scalar' | 'vector'
    dims: str | None = None         # '[0 1 -1 0 0 0 0]' or None (any)


@dataclass
class FunctionDef:
    uuid: UUID
    name: str
    params: tuple
    body: str
    result_type: str = 'scalar'
    result_dims: str | None = None
    description: str = ''

    @classmethod
    def new(cls, name: str, params, body: str, result_type='scalar', result_dims=None, description=''):
        return cls(uuid4(), name, tuple(p if isinstance(p, Param) else Param(*p) for p in params), body,
                   result_type, result_dims, description)

    def signature(self) -> str:
        args = ', '.join(f'{p.type} {p.name}' + (f' {p.dims}' if p.dims else '') for p in self.params)
        return f'{self.result_type} {self.name}({args})'


# --------------------------------------------------------------------------- #
# Symbols
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Symbol:
    name: str
    kind: str                       # field|expression|function|patch|constant|param
    ftype: FType | None
    dims: Dimensions | None
    region: str = ''
    active: bool | None = True      # None: liveness unknown (no case model)
    source: str = ''
    id: UUID | None = None
    field_name: str | None = None   # expression: effective output field name


class SymbolTable:
    """Names visible to an expression in one region and context (E2)."""

    def __init__(self, context: str = 'volume', region: str = '', time='latest', entries=None,
                 functions=None, field_resolver=None, dims_resolver=None):
        self.context = context
        self.region = region
        self.time = time
        self.entries: dict[str, Symbol] = dict(entries or {})
        self.functions: dict[str, FunctionDef] = dict(functions or {})
        self._field_resolver = field_resolver
        self._dims_resolver = dims_resolver
        self.errors: dict[str, ExpressionError] = {}     # expression name -> why its symbol is invalid
        self.collisions: list[tuple[str, str]] = []      # (name, kind) shadowed in stored data
        self.expression_texts: dict[str, str] = {}       # expression name -> text
        self.expression_regions: dict[str, str] = {}     # every saved expression name -> region

    # ---- lookup ---------------------------------------------------------- #
    @property
    def dims_known(self) -> bool:
        """True when a dims source exists (the product resolver or explicit dims)."""
        return self._dims_resolver is not None or any(
            s.dims is not None for s in self.entries.values() if s.kind == 'field')

    def lookup(self, name: str) -> Symbol | None:
        sym = self.entries.get(name)
        if sym is not None:
            return sym
        if '.' in name and any(p in ('x', 'y', 'z') for p in name.split('.')[1:]):
            return None      # `U.x` is a component, never a name (E2)
        if '.' in name and len(name.rsplit('.', 1)[1]) < 2:
            return None      # `U.w`: a bad component, not a phase-qualified field
        if name in CONSTANT_NAMES:
            d = UNIT_CONSTANTS[name][0] if name in UNIT_CONSTANTS else Dimensions()
            return Symbol(name, 'constant', FType.SCALAR, d, self.region, True, 'builtin')
        if self._field_resolver is not None:
            try:
                ft = self._field_resolver(name)
            except Exception:  # noqa: BLE001 -- an unresolvable name is unknown
                ft = None
            if ft is not None:
                sym = Symbol(name, 'field', ft, self._field_dims(name), self.region, self._field_active(name),
                             'resolver')
                self.entries[name] = sym
                return sym
        return None

    def has(self, name: str) -> bool:
        return self.lookup(name) is not None

    def __call__(self, name: str) -> FType | None:
        sym = self.lookup(name)
        if sym is None or sym.kind == 'function':
            return None
        return sym.ftype

    def dims_of(self, name: str) -> Dimensions | None:
        sym = self.lookup(name)
        return None if sym is None else sym.dims

    def is_active(self, name: str):
        sym = self.lookup(name)
        return None if sym is None else sym.active

    def _field_dims(self, name):
        if self._dims_resolver is None:
            return None
        try:
            return self._dims_resolver(name)
        except Exception:  # noqa: BLE001
            return None

    def _field_active(self, name):
        r = self._field_resolver
        state = getattr(r, 'active_state', None)
        if callable(state):
            return state(name)
        is_active = getattr(r, 'is_active', None)
        if callable(is_active):
            try:
                return bool(is_active(name))
            except Exception:  # noqa: BLE001
                return None
        return None

    def names(self) -> list[str]:
        return sorted(set(self.entries) | set(self.functions))

    def expression_symbols(self) -> list[Symbol]:
        return [s for s in self.entries.values() if s.kind == 'expression']

    def namespace_owner(self, name: str) -> Symbol | None:
        """The object occupying ``name`` in this region's single namespace (E5)."""
        if name in builtin_functions():
            return Symbol(name, 'function', None, None, self.region, True, 'builtin')
        if name in RESERVED_PATCH_SYMBOLS or name in CONSTANT_NAMES:
            return Symbol(name, 'constant', FType.SCALAR, None, self.region, True, 'reserved')
        if name in self.functions:
            f = self.functions[name]
            return Symbol(name, 'function', None, None, '', True, 'user', f.uuid)
        sym = self.lookup(name)
        if sym is not None:
            return sym
        for s in self.entries.values():
            if s.kind == 'expression' and s.field_name == name:
                return s
        return None


# --------------------------------------------------------------------------- #
# AST helpers
# --------------------------------------------------------------------------- #
def walk(node: ASTNode):
    yield node
    if isinstance(node, BinOp):
        yield from walk(node.left)
        yield from walk(node.right)
    elif isinstance(node, UnaryOp):
        yield from walk(node.operand)
    elif isinstance(node, Component):
        yield from walk(node.field)
    elif isinstance(node, Call):
        for a in node.args:
            yield from walk(a)


def referenced_names(node: ASTNode) -> list[str]:
    out = []
    for n in walk(node):
        if isinstance(n, FieldRef) and n.name not in CONSTANT_NAMES and n.name not in out:
            out.append(n.name)
    return out


def called_functions(node: ASTNode) -> list[str]:
    out = []
    for n in walk(node):
        if isinstance(n, Call) and n.fn not in out:
            out.append(n.fn)
    return out


def node_count(node: ASTNode) -> int:
    return sum(1 for _ in walk(node))


def inline_calls(node: ASTNode, functions: Mapping[str, FunctionDef], limit: int = INLINE_NODE_LIMIT,
                 _stack: tuple = ()) -> ASTNode:
    """Replace every user-function call by its body with the arguments substituted (E1)."""
    from .parser import parse

    def sub(n, env):
        if isinstance(n, FieldRef):
            return env.get(n.name, n)
        if isinstance(n, Num):
            return n
        if isinstance(n, Component):
            return replace(n, field=sub(n.field, env))
        if isinstance(n, UnaryOp):
            return replace(n, operand=sub(n.operand, env))
        if isinstance(n, BinOp):
            return replace(n, left=sub(n.left, env), right=sub(n.right, env))
        if isinstance(n, Call):
            args = tuple(sub(a, env) for a in n.args)
            if n.fn in functions:
                return expand(n, args)
            return replace(n, args=args)
        return n

    def expand(call, args, stack=_stack):
        fdef = functions[call.fn]
        if call.fn in stack:
            raise CycleError(list(stack[stack.index(call.fn):]) + [call.fn])
        if len(args) != len(fdef.params):
            raise ExpressionTypeErr(f'function {call.fn} expects {len(fdef.params)} argument(s), got {len(args)}',
                                    (call.col_offset, call.end_col_offset))
        body = parse(fdef.body, functions=functions)
        body = inline_calls(body, functions, limit, stack + (call.fn,))
        return sub(body, {p.name: a for p, a in zip(fdef.params, args)})

    out = sub(node, {})
    size = node_count(out)
    if size > limit:
        raise InlineSizeError(size, limit)
    return out


def rename_identifier(text: str, old: str, new: str, *, symbols=None, functions=None) -> str:
    """Rewrite references to ``old`` as ``new`` at AST level (E6).

    Only identifier tokens (field/expression references and user-function
    call names) are rewritten; spacing and every other token are untouched.
    """
    from .parser import parse
    node = parse(text, symbols, functions=functions)
    spans = []
    for n in walk(node):
        if isinstance(n, FieldRef) and n.name == old:
            spans.append((n.col_offset, n.col_offset + len(old)))
        elif isinstance(n, Call) and n.fn == old:
            spans.append((n.col_offset, n.col_offset + len(old)))
    for a, b in sorted(set(spans), reverse=True):
        if text[a:b] != old:
            raise ExpressionError(f"cannot locate '{old}' at column {a}")
        text = text[:a] + new + text[b:]
    return text


# --------------------------------------------------------------------------- #
# Dependency graph (E3, E4)
# --------------------------------------------------------------------------- #
class DependencyGraph:
    """Nodes are expression/function ids; an edge a -> b means a uses b (b produces for a)."""

    def __init__(self):
        self.nodes: dict[str, tuple[str, str]] = {}      # id -> (kind, name)
        self.edges: dict[str, set[str]] = {}             # id -> ids it depends on
        self.missing: dict[str, list[str]] = {}          # id -> unresolved names

    def add_node(self, nid, kind, name):
        nid = str(nid)
        self.nodes[nid] = (kind, name)
        self.edges.setdefault(nid, set())

    def add_edge(self, consumer, producer):
        self.edges.setdefault(str(consumer), set()).add(str(producer))

    def _key(self, nid):
        kind, name = self.nodes.get(nid, ('', ''))
        return (name, nid)

    def direct_deps(self, nid) -> list[str]:
        return sorted(self.edges.get(str(nid), ()), key=self._key)

    def closure(self, ids: Iterable) -> set[str]:
        seen = set()
        stack = [str(i) for i in ids]
        while stack:
            n = stack.pop()
            if n in seen:
                continue
            seen.add(n)
            stack.extend(self.edges.get(n, ()))
        return seen

    def dependants(self, nid) -> set[str]:
        """Every node that uses ``nid`` directly or transitively."""
        nid = str(nid)
        rev: dict[str, set[str]] = {}
        for a, deps in self.edges.items():
            for b in deps:
                rev.setdefault(b, set()).add(a)
        out, stack = set(), [nid]
        while stack:
            n = stack.pop()
            for m in rev.get(n, ()):
                if m not in out:
                    out.add(m)
                    stack.append(m)
        out.discard(nid)
        return out

    def cycles(self) -> list[list[str]]:
        """Tarjan SCC: every SCC with >1 node or a self edge, in path order."""
        index, low, on, stack, out = {}, {}, set(), [], []
        counter = [0]
        import sys
        sys.setrecursionlimit(max(sys.getrecursionlimit(), 10000))

        def strong(v):
            index[v] = low[v] = counter[0]
            counter[0] += 1
            stack.append(v)
            on.add(v)
            for w in sorted(self.edges.get(v, ()), key=self._key):
                if w not in index:
                    strong(w)
                    low[v] = min(low[v], low[w])
                elif w in on:
                    low[v] = min(low[v], index[w])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                if len(comp) > 1 or v in self.edges.get(v, ()):
                    out.append(self._path_order(comp))

        for v in sorted(self.nodes, key=self._key):
            if v not in index:
                strong(v)
        return out

    def _path_order(self, comp):
        members = set(comp)
        start = min(comp, key=self._key)
        path, cur = [start], start
        while True:
            nxt = [w for w in sorted(self.edges.get(cur, ()), key=self._key) if w in members]
            nxt_new = [w for w in nxt if w not in path]
            if not nxt_new:
                if start in nxt:
                    path.append(start)
                break
            cur = nxt_new[0]
            path.append(cur)
        return path

    def topo_order(self, ids: Iterable | None = None) -> list[str]:
        """Kahn's algorithm over the closure of ``ids``; producers first; ties by name then id."""
        import heapq
        nodes = self.closure(ids) if ids is not None else set(self.nodes)
        indeg = {n: 0 for n in nodes}
        users: dict[str, set[str]] = {n: set() for n in nodes}
        for n in nodes:
            for d in self.edges.get(n, ()):
                if d in nodes and d != n:
                    indeg[n] += 1
                    users[d].add(n)
        heap = [(self._key(n), n) for n in nodes if indeg[n] == 0]
        heapq.heapify(heap)
        order = []
        while heap:
            _, n = heapq.heappop(heap)
            order.append(n)
            for u in users[n]:
                indeg[u] -= 1
                if indeg[u] == 0:
                    heapq.heappush(heap, (self._key(u), u))
        if len(order) != len(nodes):
            cyc = self.cycles()
            raise CycleError([self.nodes.get(i, ('', i))[1] for i in (cyc[0] if cyc else sorted(nodes - set(order)))])
        return order


def _expression_deps(text: str, visible_expr: Mapping[str, str], functions: Mapping[str, FunctionDef], symbols=None):
    """(expression ids, function ids, unresolved names) used by ``text``."""
    from .parser import parse
    try:
        node = parse(text, symbols if symbols is not None else (lambda n: n in visible_expr),
                     functions=functions)
    except ExpressionSyntaxError:
        return [], [], []
    ex = [visible_expr[n] for n in referenced_names(node) if n in visible_expr]
    fn = [str(functions[n].uuid) for n in called_functions(node) if n in functions]
    return ex, fn, []


def build_dependency_graph(expressions: Iterable, functions: Iterable[FunctionDef] = ()) -> DependencyGraph:
    """Graph over saved expressions (``ExpressionConfiguration``) and user functions.

    An expression sees expressions of its own region and of region ``''``.
    """
    exprs = list(expressions)
    fdefs = {f.name: f for f in functions}
    g = DependencyGraph()
    for f in fdefs.values():
        g.add_node(f.uuid, 'function', f.name)
    for e in exprs:
        g.add_node(e.uuid, 'expression', e.name)
    for f in fdefs.values():
        from .parser import parse
        try:
            body = parse(f.body, functions=fdefs)
        except ExpressionSyntaxError:
            continue
        for name in called_functions(body):
            if name in fdefs:
                g.add_edge(f.uuid, fdefs[name].uuid)
    for e in exprs:
        region = getattr(e, 'region', '') or ''
        visible = {o.name: str(o.uuid) for o in exprs
                   if (getattr(o, 'region', '') or '') in (region, '')}
        ex, fn, _ = _expression_deps(e.expressionText, visible, fdefs)
        for d in ex + fn:
            g.add_edge(e.uuid, d)
    return g


def _load_saved():
    try:
        from foamflow.base.expression.expression import ExpressionManager
        exprs = ExpressionManager.getExpressions()
    except Exception:  # noqa: BLE001 -- no database: nothing saved
        exprs = []
    try:
        from foamflow.base.expression.expression import FunctionManager
        funcs = FunctionManager.getFunctions()
    except Exception:  # noqa: BLE001
        funcs = []
    return exprs, funcs


def closure(ids: Iterable, *, expressions=None, functions=None) -> set[str]:
    """Transitive closure (ids as str) over saved expressions/functions (E3)."""
    if expressions is None or functions is None:
        e, f = _load_saved()
        expressions = e if expressions is None else expressions
        functions = f if functions is None else functions
    return build_dependency_graph(expressions, functions).closure(ids)


def topo_order(ids: Iterable, *, expressions=None, functions=None) -> list[str]:
    """Producers-first order of the closure of ``ids`` (E3); raises CycleError (E4)."""
    if expressions is None or functions is None:
        e, f = _load_saved()
        expressions = e if expressions is None else expressions
        functions = f if functions is None else functions
    return build_dependency_graph(expressions, functions).topo_order(ids)


# --------------------------------------------------------------------------- #
# Table construction
# --------------------------------------------------------------------------- #
def _effective_field_name(e) -> str:
    try:
        from foamflow.openfoam.function_objects.expression_resolver import expression_field_name
        return expression_field_name(e)
    except Exception:  # noqa: BLE001
        name = (getattr(e, 'fieldName', '') or getattr(e, 'name', '')).strip()
        return re.sub(r'_+', '_', re.sub(r'[^A-Za-z0-9_]', '_', name)).strip('_')


def build_symbol_table(region: str = '', *, context: str = 'volume', time='latest', field_resolver=None,
                       dims_resolver=None, expressions=None, functions=None, exclude_ids=(),
                       patch_symbols: Mapping[str, Symbol] | None = None, load_saved: bool = True) -> SymbolTable:
    """Build the region table in the contract order: patch, fields, expressions, functions (E2).

    ``field_resolver`` defaults to the product ``FieldResolver`` of ``region``;
    its ``dims_of`` is the dims source.  ``expressions``/``functions`` default
    to the saved ones when ``load_saved``.  ``exclude_ids`` hides expressions
    (the one being edited).
    """
    if field_resolver is None:
        try:
            from .validation import make_field_resolver
            field_resolver = make_field_resolver(region)
        except Exception:  # noqa: BLE001 -- no case model
            field_resolver = None
    if dims_resolver is None:
        dims_resolver = getattr(field_resolver, 'dims_of', None)
    if load_saved and (expressions is None or functions is None):
        e, f = _load_saved()
        expressions = e if expressions is None else expressions
        functions = f if functions is None else functions
    expressions = list(expressions or [])
    functions = list(functions or [])

    table = SymbolTable(context, region, time, field_resolver=field_resolver, dims_resolver=dims_resolver)
    for name, sym in (patch_symbols or {}).items():
        table.entries[name] = sym
    table.functions = {f.name: f for f in functions}

    excluded = {str(i) for i in exclude_ids}
    for e in expressions:
        table.expression_regions[e.name] = getattr(e, 'region', '') or ''
    visible = [e for e in expressions
               if (getattr(e, 'region', '') or '') in (region, '') and str(e.uuid) not in excluded]
    graph = build_dependency_graph(visible, functions)
    cyclic = {n for c in graph.cycles() for n in c}
    by_id = {str(e.uuid): e for e in visible}
    try:
        order = graph.topo_order([str(e.uuid) for e in visible if str(e.uuid) not in cyclic])
    except CycleError:
        order = []
    order = [i for i in order if i in by_id] + sorted(cyclic & set(by_id), key=lambda i: by_id[i].name)
    for nid in order:
        e = by_id[nid]
        if table.entries.get(e.name) is not None or table._field_resolver_has(e.name):
            table.collisions.append((e.name, 'expression'))
            continue
        table.expression_texts[e.name] = e.expressionText
        ftype, dims, active, err = None, None, True, None
        if nid in cyclic:
            err = CycleError([graph.nodes[i][1] for i in next(c for c in graph.cycles() if nid in c)])
        else:
            try:
                ftype, dims, active = _infer_expression(e, table)
            except ExpressionError as exc:
                err = exc
        if err is not None:
            table.errors[e.name] = err
        table.entries[e.name] = Symbol(e.name, 'expression', ftype, dims, getattr(e, 'region', '') or '',
                                       active, 'saved', e.uuid, _effective_field_name(e))
    return table


def _field_resolver_has(self, name):
    r = self._field_resolver
    if r is None:
        return False
    try:
        return r(name) is not None
    except Exception:  # noqa: BLE001
        return False


SymbolTable._field_resolver_has = _field_resolver_has


def _infer_expression(e, table: SymbolTable):
    from .parser import parse
    from .type_checker import check_type
    node = parse(e.expressionText, table)
    ftype = check_type(node, table)
    dims = infer_dims(node, table) if table.dims_known else None
    declared = Dimensions.try_parse(getattr(e, 'dimensions', None))
    if declared is not None and dims is not None and declared != dims:
        raise DimensionError(f"expression '{e.name}' infers {dims}, declared {declared}", None,
                             expected=declared, got=dims)
    if declared is not None:
        dims = declared
    active = True
    for name in referenced_names(node):
        sym = table.lookup(name)
        if sym is not None and sym.active is False:
            active = False
        elif sym is not None and sym.active is None and active is True:
            active = None
    return ftype, dims, active


# --------------------------------------------------------------------------- #
# Name rules (E1, E5)
# --------------------------------------------------------------------------- #
def check_new_name(name: str, table: SymbolTable, *, kind: str, own_id=None):
    """Refuse a name that is malformed or occupied in the region namespace."""
    if not name or not name.strip():
        raise FunctionDefinitionError(f'{kind} name is required')
    if kind == 'function' or kind == 'param':
        if not NAME_RE.match(name):
            raise FunctionDefinitionError(f"{kind} name '{name}' must match [A-Za-z_][A-Za-z0-9_]*")
        if name in CPP_KEYWORDS or keyword.iskeyword(name):
            raise NameCollisionError(name, None, f"'{name}' is a reserved C++/Python keyword")
    if name.endswith(('.x', '.y', '.z')):
        raise NameCollisionError(name, None, f"'{name}' would read as a vector component")
    owner = table.namespace_owner(name)
    if owner is not None and (own_id is None or str(owner.id) != str(own_id)):
        raise NameCollisionError(name, owner)
    return True


def validate_function(fdef: FunctionDef, functions: Mapping[str, FunctionDef] | None = None,
                      table: SymbolTable | None = None) -> FunctionDef:
    """Check a user-function definition against E1; raises a typed error."""
    from .parser import parse
    from .type_checker import check_type, param_ftype
    others = {n: f for n, f in (functions or {}).items() if str(f.uuid) != str(fdef.uuid)}
    if table is None:
        table = SymbolTable(functions=others)
    else:
        table.functions = dict(others)
    check_new_name(fdef.name, table, kind='function', own_id=fdef.uuid)
    seen = set()
    for p in fdef.params:
        if p.name in seen:
            raise FunctionDefinitionError(f"parameter '{p.name}' is repeated")
        seen.add(p.name)
        if not NAME_RE.match(p.name):
            raise FunctionDefinitionError(f"parameter name '{p.name}' must match [A-Za-z_][A-Za-z0-9_]*")
        if p.name in builtin_functions() or p.name in others or p.name in CONSTANT_NAMES or p.name == fdef.name:
            raise NameCollisionError(p.name, None, f"parameter '{p.name}' shadows a function or constant")
        if str(p.type).lower() not in ('scalar', 'vector'):
            raise FunctionDefinitionError(f"parameter '{p.name}' type must be scalar or vector")
        if p.dims and Dimensions.try_parse(p.dims) is None:
            raise FunctionDefinitionError(f"parameter '{p.name}' dimensions are not 7 integers")
    if str(fdef.result_type).lower() not in ('scalar', 'vector'):
        raise FunctionDefinitionError('result type must be scalar or vector')
    if fdef.result_dims and Dimensions.try_parse(fdef.result_dims) is None:
        raise FunctionDefinitionError('result dimensions are not 7 integers')
    allf = dict(others)
    allf[fdef.name] = fdef
    body = parse(fdef.body, functions=allf)
    for n in referenced_names(body):
        if n not in seen:
            raise FunctionDefinitionError(
                f"'{n}' is not a parameter of {fdef.name}(): function bodies may use only their parameters",
                None)
    # recursion (direct or mutual) is a cycle
    g = DependencyGraph()
    for f in allf.values():
        g.add_node(f.uuid, 'function', f.name)
    for f in allf.values():
        try:
            b = parse(f.body, functions=allf)
        except ExpressionSyntaxError:
            continue
        for c in called_functions(b):
            if c in allf:
                g.add_edge(f.uuid, allf[c].uuid)
    for cyc in g.cycles():
        if str(fdef.uuid) in cyc:
            raise CycleError([g.nodes[i][1] for i in cyc])
    env = {p.name: param_ftype(p.type) for p in fdef.params}
    body_t = check_type(body, lambda _n: None, functions=allf, allow_constant=True, _env=env)
    if body_t != param_ftype(fdef.result_type):
        raise ExpressionTypeErr(f'{fdef.name}() body is {body_t.name.lower()}, declared {fdef.result_type}')
    if all(p.dims for p in fdef.params):
        denv = {p.name: Dimensions.parse(p.dims) for p in fdef.params}
        inferred = infer_dims(body, dims_of=lambda _n: None, functions=allf, _env=denv)
        declared = Dimensions.try_parse(fdef.result_dims) if fdef.result_dims else None
        if declared is not None and inferred is not None and inferred != declared:
            raise DimensionError(f'{fdef.name}() body infers {inferred}, declared {declared}',
                                 expected=declared, got=inferred)
    inline_calls(parse(f'{fdef.name}(' + ', '.join(p.name for p in fdef.params) + ')', functions=allf), allf)
    return fdef



# ------------------------------------------------------------------ P-RMEX-17 (A4 finding)
# _expression_deps parsed with ``lambda n: n in visible_expr``; parse() treats a
# callable as a resolver (``resolver(n) is not None``) and False is not None, so
# every dotted prefix counted as a symbol: ``vecx.y`` parsed as the identifier
# 'vecx.y', the dependency on expression ``vecx`` was lost, the producer was not
# planned in (or was ordered after its consumer) and v13 aborted with "request
# for volVectorField vecx ... failed".  The visible names are now passed as a
# container, so the E2 dotted-name rule sees exactly the visible expressions.
def _expression_deps(text: str, visible_expr: Mapping[str, str], functions: Mapping[str, FunctionDef],  # noqa: F811
                     symbols=None):
    """(expression ids, function ids, unresolved names) used by ``text``."""
    from .parser import parse
    try:
        node = parse(text, symbols if symbols is not None else frozenset(visible_expr), functions=functions)
    except ExpressionSyntaxError:
        return [], [], []
    ex = [visible_expr[n] for n in referenced_names(node) if n in visible_expr]
    fn = [str(functions[n].uuid) for n in called_functions(node) if n in functions]
    return ex, fn, []


# ------------------------------------------------------------------ W4 BC hook (P-BC-1, E10 amendment)
# The patch context adds the dimensionless unit vectors ex, ey, ez (to build a
# vector boundary value, e.g. ``25*(y/m_)*(2-y/m_)*mps_*ex``).  Like every E10
# symbol they are reserved in every namespace (E5).
RESERVED_PATCH_SYMBOLS = RESERVED_PATCH_SYMBOLS | frozenset({'ex', 'ey', 'ez'})
