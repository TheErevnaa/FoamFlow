#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Macro expansion for field files that vtkOpenFOAMReader cannot read (PLT-03).

vtkOpenFOAMReader 9.5 refuses ``internalField uniform $pInit;`` (and any
``uniform $var`` on a patch) with "Expected number, string or ( for uniform
entry" and drops the whole field without a warning, so every plot and view of
that field is empty.  OpenFOAM itself expands such macros when it reads the
file.  This module does the same for the fields the reader dropped:

* ``$var`` / ``${var}`` looked up in the enclosing dictionaries (innermost
  first, as OpenFOAM does), ``$a/b`` and ``$/a/b`` scoped paths, ``$../x``;
* ``#include`` / ``#includeIfPresent`` / ``#sinclude`` of another file (for
  example ``#include "initialConditions"``), relative to the including file,
  ``$FOAM_CASE`` and ``<case>`` / ``<system>`` / ``<constant>`` resolved;
* the expanded entry must then be ``uniform <value>``; the value is written
  into the reader output as a uniform cell (and point) array, on the internal
  mesh and on every patch (the patch's own ``value`` when it is a uniform one).

It never writes a file and never runs code: ``#calc`` / ``#codeStream`` stay
unresolved.  Includes are read only inside the case directory, at most
``MAX_DEPTH`` deep and ``MAX_BYTES`` each.  A field that still cannot be
resolved is reported once in the log ("field p skipped: ...").
"""
import logging
import math
import re
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

MAX_DEPTH = 8            # include / macro nesting
MAX_BYTES = 4 * 1024 * 1024
_HEAD_BYTES = 4096

_TOKEN = re.compile(r'''\s+|//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\$\{[^}]*\}|[{}();\[\]]|[^\s{}();\[\]"]+''',
                    re.S)
_INCLUDES = ('#include', '#includeIfPresent', '#sinclude')
_COMPONENTS = (1, 3, 6, 9)
_reported: set = set()


class Unresolved(ValueError):
    """A macro or directive that cannot be expanded."""


class _Dict:
    def __init__(self, parent=None):
        self.parent = parent
        self.entries: dict = {}

    def root(self):
        scope = self
        while scope.parent is not None:
            scope = scope.parent
        return scope


def tokenize(text: str) -> list:
    out = []
    for m in _TOKEN.finditer(text):
        t = m.group(0)
        if t[0].isspace() or t.startswith('//') or t.startswith('/*'):
            continue
        out.append(t)
    return out


def _unquote(t: str) -> str:
    return t[1:-1] if len(t) >= 2 and t[0] == t[-1] == '"' else t


class _Parser:
    def __init__(self, caseRoot: Path):
        self.caseRoot = Path(caseRoot).resolve()

    def parseFile(self, path: Path, scope: _Dict, depth: int = 0) -> _Dict:
        tokens = tokenize(path.read_text(encoding='utf-8', errors='replace'))
        self._parse(tokens, 0, scope, Path(path).parent, depth)
        return scope

    def _parse(self, tokens, i, scope, here, depth):
        n = len(tokens)
        while i < n:
            t = tokens[i]
            if t == '}':
                return i + 1
            if t == ';':
                i += 1
                continue
            if t.startswith('#'):
                arg = _unquote(tokens[i + 1]) if i + 1 < n else ''
                if t in _INCLUDES:
                    self._include(arg, scope, here, depth, required=(t == '#include'))
                elif t == '#remove':
                    scope.entries.pop(arg, None)
                i += 2
                continue
            key = _unquote(t)
            if i + 1 < n and tokens[i + 1] == '{':
                sub = _Dict(scope)
                i = self._parse(tokens, i + 2, sub, here, depth)
                scope.entries[key] = sub
                continue
            j, level = i + 1, 0
            while j < n:
                if tokens[j] in ('(', '['):
                    level += 1
                elif tokens[j] in (')', ']'):
                    level -= 1
                elif level <= 0 and tokens[j] in (';', '}'):
                    break
                j += 1
            value = tokens[i + 1:j]
            if key.startswith('$') and not value:     # "$dict;" merges a dictionary
                try:
                    found = lookup(scope, key)
                except Unresolved:
                    found = None
                if isinstance(found, _Dict):
                    scope.entries.update(found.entries)
            else:
                scope.entries[key] = (value, scope)
            i = j + 1 if j < n and tokens[j] == ';' else j
        return i

    def _include(self, name, scope, here, depth, required):
        if depth >= MAX_DEPTH:
            raise Unresolved(f'#include nested deeper than {MAX_DEPTH}')
        root = str(self.caseRoot)
        for token in ('$FOAM_CASE', '${FOAM_CASE}', '<case>'):
            name = name.replace(token, root)
        name = name.replace('<system>', str(self.caseRoot / 'system'))
        name = name.replace('<constant>', str(self.caseRoot / 'constant'))
        if '$' in name:
            raise Unresolved(f'#include "{name}"')
        path = Path(name)
        if not path.is_absolute():
            path = Path(here) / path
        try:
            path = path.resolve()
            path.relative_to(self.caseRoot)
        except (OSError, ValueError):
            raise Unresolved(f'#include "{name}" is outside the case')
        if not path.is_file():
            if required:
                raise Unresolved(f'#include "{name}" not found')
            return
        if path.stat().st_size > MAX_BYTES:
            raise Unresolved(f'#include "{name}" is too large')
        self.parseFile(path, scope, depth + 1)


def lookup(scope: _Dict, ref: str):
    """The entry ``$ref`` names, seen from ``scope``: a ``_Dict`` or a
    ``(tokens, defining scope)`` pair."""
    name = ref[1:] if ref.startswith('$') else ref
    if name.startswith('{') and name.endswith('}'):
        name = name[1:-1]
    if not name:
        raise Unresolved(ref)
    s = scope
    while s is not None:                       # plain name: innermost dictionary first
        if name in s.entries:
            return s.entries[name]
        s = s.parent
    if '/' not in name and not name.startswith(':'):
        raise Unresolved(f'${name}')
    if name.startswith(':'):                   # old top-level form $:a.b
        s, parts = scope.root(), name[1:].split('.')
    elif name.startswith('/'):
        s, parts = scope.root(), name[1:].split('/')
    else:
        s, parts = scope, name.split('/')
    value = s
    for k, part in enumerate(parts):
        if part in ('', '.'):
            continue
        if part == '..':
            s = s.parent if s.parent is not None else s
            value = s
            continue
        found = None
        probe = s
        while probe is not None:
            if part in probe.entries:
                found = probe.entries[part]
                break
            if k > 0:                          # only the first part searches upwards
                break
            probe = probe.parent
        if found is None:
            raise Unresolved(f'${name}')
        value = found
        if isinstance(found, _Dict):
            s = found
        elif k != len(parts) - 1:
            raise Unresolved(f'${name}')
    return value


def expand(tokens: list, scope: _Dict, depth: int = 0) -> list:
    if depth > 4 * MAX_DEPTH:
        raise Unresolved('macro recursion')
    out = []
    for t in tokens:
        if t.startswith('$') and len(t) > 1:
            found = lookup(scope, t)
            value, where = found if isinstance(found, tuple) and len(found) == 2 and \
                not isinstance(found[0], str) else (found, scope)
            if isinstance(value, _Dict):
                raise Unresolved(f'{t} is a dictionary')
            if isinstance(value, tuple):          # (tokens, defining scope)
                value, where = value
            out.extend(expand(value, where, depth + 1))
        elif t.startswith('#'):
            raise Unresolved(t)
        else:
            out.append(t)
    return out


def uniformValue(tokens: list):
    """The components of an expanded ``uniform <value>`` entry, or raise."""
    if not tokens or tokens[0] != 'uniform':
        raise Unresolved(' '.join(tokens[:3]) or 'empty entry')
    rest = tokens[1:]
    try:
        if len(rest) == 1:
            values = [float(rest[0])]
        elif len(rest) >= 2 and rest[0] == '(' and rest[-1] == ')':
            values = [float(v) for v in rest[1:-1]]
        else:
            raise ValueError
    except ValueError:
        raise Unresolved('uniform ' + ' '.join(rest))
    if len(values) not in _COMPONENTS or not all(math.isfinite(v) for v in values):
        raise Unresolved('uniform ' + ' '.join(rest))
    return np.array(values, dtype=float)


def _entry(scope: _Dict, key: str):
    value = scope.entries.get(key)
    if value is None or isinstance(value, _Dict):
        return None
    return value


def resolveField(path, caseRoot) -> dict:
    """``{'internal': array, 'patches': {name: array}, 'patterns': [(regex, array)]}``
    for a field file whose entries are uniform once expanded; raises Unresolved."""
    top = _Parser(caseRoot).parseFile(Path(path), _Dict())
    entry = _entry(top, 'internalField')
    if entry is None:
        raise Unresolved('no internalField')
    internal = uniformValue(expand(*entry))
    patches, patterns = {}, []
    boundary = top.entries.get('boundaryField')
    if isinstance(boundary, _Dict):
        for name, sub in boundary.entries.items():
            if not isinstance(sub, _Dict):
                continue
            value = _entry(sub, 'value')
            try:
                array = uniformValue(expand(*value)) if value is not None else internal
            except Unresolved:
                array = internal
            if array.size != internal.size:
                array = internal
            if re.fullmatch(r'[\w.:-]+', name):
                patches[name] = array
            else:
                patterns.append((name, array))
    return {'internal': internal, 'patches': patches, 'patterns': patterns}


# ---------------------------------------------------------------- reader output
def _children(block):
    from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet
    out = {}
    for i in range(block.GetNumberOfBlocks()):
        if block.HasMetaData(i):
            out[block.GetMetaData(i).Get(vtkCompositeDataSet.NAME())] = block.GetBlock(i)
    return out


def _regionBlocks(output):
    """``[(region dir, block holding internalMesh/boundary)]``."""
    from vtkmodules.vtkCommonDataModel import vtkMultiBlockDataSet
    children = _children(output)
    out = []
    if 'internalMesh' in children or 'boundary' in children:
        out.append(('', output))
    for name, block in children.items():
        if not isinstance(block, vtkMultiBlockDataSet) or name in ('boundary', 'zones', 'lagrangian'):
            continue
        sub = _children(block)
        if 'internalMesh' in sub or 'boundary' in sub:
            out.append(('' if name == 'defaultRegion' else name, block))
    return out


def _timeDir(base: Path, value: float):
    try:
        entries = list(base.iterdir())
    except OSError:
        return None
    for d in entries:
        try:
            t = float(d.name)
        except ValueError:
            continue
        if d.is_dir() and math.isclose(t, value, rel_tol=1e-9, abs_tol=1e-12):
            return d
    return None


def _needsExpansion(path: Path) -> bool:
    try:
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            return False
        with open(path, 'rb') as f:
            head = f.read(_HEAD_BYTES).decode('utf-8', errors='replace')
    except OSError:
        return False
    if not re.search(r'\bclass\s+vol\w*Field\s*;', head):
        return False
    with open(path, 'rb') as f:
        text = f.read().decode('utf-8', errors='replace')
    return '$' in text or '#include' in text or '#sinclude' in text


def _uniformArray(name, value, count, dtype):
    from vtkmodules.util.numpy_support import numpy_to_vtk
    data = np.ascontiguousarray(np.tile(value.astype(dtype), (count, 1)))
    if value.size == 1:
        data = data.reshape(count)
    array = numpy_to_vtk(data, deep=True)
    array.SetName(name)
    return array


def _fill(block, name, value, dtype, points):
    if block is None or block.GetCellData() is None:
        return
    if block.GetCellData().GetArray(name) is None:
        block.GetCellData().AddArray(_uniformArray(name, value, block.GetNumberOfCells(), dtype))
    if points and block.GetPointData().GetArray(name) is None:
        block.GetPointData().AddArray(_uniformArray(name, value, block.GetNumberOfPoints(), dtype))


def expandMacroFields(reader, caseRoot=None) -> list:
    """Add to ``reader``'s output the fields of the loaded time that the reader
    dropped because they use macros.  Returns ``[(region, field)]`` added."""
    output = reader.GetOutput()
    if output is None:
        return []
    fileName = reader.GetFileName()
    if not fileName:
        return []
    caseRoot = Path(caseRoot or Path(fileName).parent)
    decomposed = reader.GetCaseType() == 0           # vtkOpenFOAMReader.DECOMPOSED_CASE
    base = caseRoot / 'processor0' if decomposed else caseRoot
    timeDir = _timeDir(base, reader.GetTimeValue())
    if timeDir is None:
        return []
    dtype = np.float64 if reader.GetUse64BitFloats() else np.float32
    points = bool(reader.GetCreateCellToPoint())
    added = []
    for region, block in _regionBlocks(output):
        children = _children(block)
        internal = children.get('internalMesh')
        if internal is None or internal.GetCellData() is None:
            continue
        folder = timeDir / region if region else timeDir
        try:
            files = sorted(p for p in folder.iterdir() if p.is_file())
        except OSError:
            continue
        for path in files:
            name = path.name
            if internal.GetCellData().GetArray(name) is not None or not _needsExpansion(path):
                continue
            try:
                field = resolveField(path, caseRoot)
            except (Unresolved, OSError, UnicodeError) as exc:
                key = (str(path), str(exc))
                if key not in _reported:
                    _reported.add(key)
                    logger.warning('field %s skipped: unresolved macro (%s) in %s', name, exc, path)
                continue
            _fill(internal, name, field['internal'], dtype, points)
            boundary = children.get('boundary')
            if boundary is not None:
                for patch, pblock in _children(boundary).items():
                    value = field['patches'].get(patch)
                    if value is None:
                        value = next((v for pattern, v in field['patterns']
                                      if _matches(pattern, patch)), field['internal'])
                    _fill(pblock, name, value, dtype, points)
            added.append((region, name))
    if added:
        logger.info('expanded macro fields: %s', ', '.join(f'{r}/{f}' if r else f for r, f in added))
    return added


def _matches(pattern: str, name: str) -> bool:
    try:
        return re.fullmatch(pattern, name) is not None
    except re.error:
        return False
