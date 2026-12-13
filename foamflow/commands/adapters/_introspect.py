# -*- coding: utf-8 -*-
"""Read parameter and result schemas of an existing class from its source.

The source is parsed (``ast``), never imported, so registering an existing
layer loads nothing of it: the Results graphics and media modules import
QtGui, and the workflow facade imports QtWidgets through qasync. Only plain
annotations are turned into JSON types; anything else stays open and is
listed in the operation's ``open_reasons``.
"""
from __future__ import annotations

import ast
import importlib.util
import re
from functools import lru_cache
from pathlib import Path
from typing import Optional

from ..operations import Param, name_suggests_path

PLAIN = {'str': 'string', 'int': 'integer', 'float': 'number', 'bool': 'boolean', 'dict': 'object',
         'list': 'array', 'tuple': 'array', 'None': 'null'}
PATH_NAMES = ('Path', 'PurePath')


def module_path(module: str) -> Path:
    spec = importlib.util.find_spec(module)
    if spec is None or not spec.origin:
        raise ImportError(f'no source for {module}')
    return Path(spec.origin)


@lru_cache(maxsize=None)
def module_tree(module: str) -> ast.Module:
    return ast.parse(module_path(module).read_text(encoding='utf-8'))


def class_def(module: str, name: str) -> Optional[ast.ClassDef]:
    for node in module_tree(module).body:
        if isinstance(node, ast.ClassDef) and node.name == name:
            return node
    return None


def bound_name(module: str, variable: str) -> Optional[str]:
    """The class name bound to a module-level ``variable = ClassName``."""
    for node in module_tree(module).body:
        if isinstance(node, ast.Assign) and any(getattr(t, 'id', None) == variable for t in node.targets):
            if isinstance(node.value, ast.Name):
                return node.value.id
    return None


def members(cls: ast.ClassDef) -> dict:
    """name -> (kind, node); kind is 'method', 'async', 'property', 'classmethod', 'staticmethod'."""
    out = {}
    for node in cls.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            decos = {d.id if isinstance(d, ast.Name) else getattr(d, 'attr', '') for d in node.decorator_list}
            if 'property' in decos:
                kind = 'property'
            elif 'classmethod' in decos:
                kind = 'classmethod'
            elif 'staticmethod' in decos:
                kind = 'staticmethod'
            else:
                kind = 'async' if isinstance(node, ast.AsyncFunctionDef) else 'method'
            out.setdefault(node.name, (kind, node))
    return out


def _unwrap_optional(node) -> tuple:
    """(inner annotation node, nullable)."""
    if isinstance(node, ast.Subscript) and getattr(node.value, 'id', getattr(node.value, 'attr', '')) == 'Optional':
        return node.slice, True
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        for a, b in ((node.left, node.right), (node.right, node.left)):
            if isinstance(b, ast.Constant) and b.value is None:
                return a, True
    return node, False


def annotation_type(node, enums: dict = None) -> tuple:
    """(json type, nullable, open, text, choices) of an annotation node."""
    if node is None:
        return 'any', False, True, '', ()
    text = ast.unparse(node)
    inner, nullable = _unwrap_optional(node)
    base = inner.value if isinstance(inner, ast.Subscript) else inner
    name = base.id if isinstance(base, ast.Name) else getattr(base, 'attr', None)
    if isinstance(inner, ast.Constant) and inner.value is None:
        return 'null', False, False, text, ()
    if name in PLAIN:
        return PLAIN[name], nullable, False, text, ()
    if name in PATH_NAMES:
        return 'string', nullable, False, text, ()
    if enums and name in enums:
        return 'string', nullable, False, text, tuple(enums[name])
    return 'any', nullable, True, text, ()


def path_kind(name: str, annotation, jtype: str) -> str:
    """``'path'`` for a parameter annotated ``Path``/``PurePath`` (also inside
    ``Optional``), or a text / untyped / list parameter whose name the
    transport's name rule calls a path; else ``''``. The adapters thereby
    declare the kinds the name rule found before, and more."""
    if annotation is not None:
        inner, _nullable = _unwrap_optional(annotation)
        base = inner.value if isinstance(inner, ast.Subscript) else inner
        if (base.id if isinstance(base, ast.Name) else getattr(base, 'attr', None)) in PATH_NAMES:
            return 'path'
    if jtype in ('string', 'any', 'array') and name_suggests_path(name):
        return 'path'
    return ''


_SENTENCE_END = re.compile(r'(?<=[.!?])\s+')


def param_sentence(doc: str, name: str) -> str:
    """The first sentence of the docstring *doc* that names the parameter (``name`` or *name*), else ''."""
    if not doc:
        return ''
    marks = (f'``{name}``', f'*{name}*')
    for sentence in _SENTENCE_END.split(' '.join(doc.split())):
        if any(m in sentence for m in marks):
            return sentence.strip()
    return ''


def annotation_texts(fn: ast.FunctionDef) -> dict:
    """name -> the parameter's annotation as written ('' when it has none)."""
    a = fn.args
    return {arg.arg: (ast.unparse(arg.annotation) if arg.annotation is not None else '')
            for arg in list(a.posonlyargs) + list(a.args) + list(a.kwonlyargs)}


def params_of(fn: ast.FunctionDef, enums: dict = None) -> tuple:
    """(params, var_kwargs, open_reasons). The first positional (self/cls) is skipped.
    A parameter's description is what the source says of it: its default when that is not a plain
    value, else the docstring's sentence that names it, else none (the type is the parameter's
    ``type`` and ``choices``; the annotation text is not repeated as a description)."""
    a = fn.args
    doc = ast.get_docstring(fn) or ''
    positional = list(a.posonlyargs) + list(a.args)
    positional = positional[1:]
    defaults = [None] * (len(positional) - len(a.defaults)) + list(a.defaults)
    pairs = list(zip(positional, defaults)) + list(zip(a.kwonlyargs, a.kw_defaults))
    out, reasons = [], []
    for arg, default in pairs:
        jtype, nullable, is_open, text, choices = annotation_type(arg.annotation, enums)
        required = default is None
        value = None
        note = ''
        if default is not None:
            try:
                value = ast.literal_eval(default)
            except (ValueError, SyntaxError, TypeError):
                note = f'default: {ast.unparse(default)}'
            if value is None and not note:
                nullable = True
        if isinstance(value, tuple):
            value = list(value)
        if is_open:
            reasons.append(f'param {arg.arg}: ' + (f'type {text}' if text else 'no annotation'))
        out.append(Param(arg.arg, jtype, required=required, default=value, nullable=nullable,
                         choices=choices, description=note or param_sentence(doc, arg.arg),
                         open=is_open, kind=path_kind(arg.arg, arg.annotation, jtype)))
    var = a.vararg is not None or a.kwarg is not None
    if var:
        reasons.append('takes *args/**kwargs')
    return tuple(out), var, reasons


def result_of(fn: ast.FunctionDef, records: frozenset = frozenset(), enums: dict = None) -> tuple:
    """(result text, open)."""
    node = fn.returns
    if node is None:
        return 'unknown', True
    inner, _nullable = _unwrap_optional(node)
    base = inner.value if isinstance(inner, ast.Subscript) else inner
    name = base.id if isinstance(base, ast.Name) else getattr(base, 'attr', None)
    if isinstance(inner, ast.Constant) and inner.value is None:
        return 'null', False
    if name in PLAIN:
        return PLAIN[name], False
    if name in PATH_NAMES or (enums and name in enums):
        return 'string', False
    if name == 'Job':
        return 'job', False
    if name in records:
        return f'record:{name}', False
    return ast.unparse(node), True


def dataclass_names(modules) -> frozenset:
    """Names of the dataclasses (records) defined in ``modules``."""
    names = set()
    for module in modules:
        for node in ast.walk(module_tree(module)):
            if isinstance(node, ast.ClassDef) and any(
                    (getattr(d, 'id', None) or getattr(d, 'attr', None) or
                     getattr(getattr(d, 'func', None), 'id', None)) == 'dataclass' for d in node.decorator_list):
                names.add(node.name)
    return frozenset(names)


def enum_values(module: str, name: str) -> tuple:
    """String values of ``class name(Enum)`` members, in source order."""
    cls = class_def(module, name)
    out = []
    if cls is None:
        return ()
    for node in cls.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            out.append(node.value.value)
    return tuple(out)


def enum_names(module: str) -> tuple:
    out = []
    for node in module_tree(module).body:
        if isinstance(node, ast.ClassDef) and any(getattr(b, 'id', None) == 'Enum' for b in node.bases):
            out.append(node.name)
    return tuple(out)


__all__ = ['param_sentence', 'annotation_texts', 'module_tree', 'class_def', 'bound_name', 'members', 'params_of',
           'result_of', 'dataclass_names',
           'enum_values', 'enum_names', 'annotation_type']
