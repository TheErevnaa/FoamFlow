#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Mine Custom Boundary Presets from the OpenFOAM v13 tutorials (WS-H0).

A tutorial patch's set of per-field ``patchField`` dictionaries is a real,
solver-validated boundary recipe (decision D11: tutorial usage is the promotion
corpus). This script walks a tutorials tree, extracts each case's ``0/`` (or
``0.orig/``) boundary fields, groups them per patch into recipes, filters out
pure mesh-constraint patches, de-duplicates by (solver family, field→type
signature), and writes a bundled YAML library
(``resources/configurations/tutorial_presets.yaml``) consumed by
``preset_library`` and surfaced (provenance ``tutorial``) in the picker.

Run manually after a tutorials refresh:

    python -m foamflow.openfoam.v13.mine_tutorial_presets [TUTORIALS_DIR]
"""

import os
import re
import sys
from collections import OrderedDict
from pathlib import Path

import yaml

# Patch-field types that are pure mesh constraints / derived placeholders — a
# patch made up of only these is not a meaningful boundary recipe.
CONSTRAINT_TYPES = {
    'empty', 'symmetry', 'symmetryPlane', 'wedge', 'cyclic',
    'nonConformalCyclic', 'processor', 'processorCyclic',
    'calculated', 'nonConformalError',
}

# Wall-defining velocity BCs → the patch is a wall.
WALL_U_TYPES = {
    'noSlip', 'slip', 'movingWallVelocity', 'rotatingWallVelocity',
    'translatingWallVelocity', 'partialSlip',
}

_COMMENT_BLOCK = re.compile(r'/\*.*?\*/', re.DOTALL)
_COMMENT_LINE = re.compile(r'//[^\n]*')
_TYPE_RE = re.compile(r'\btype\s+([A-Za-z0-9_:]+)\s*;')  # FA-A26-5: compressible::alphatWallFunction

# A real, single named patch (not a regex/catch-all boundaryField rule like
# "(inlet|outlet)" or ".*").
_PATCH_NAME_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')

# Field-file suffixes that are templates/backups, not live 0/ fields.
_SKIP_FIELD_SUFFIXES = ('.orig', '.gz', '.template')


def _strip_comments(text: str) -> str:
    return _COMMENT_LINE.sub('', _COMMENT_BLOCK.sub('', text))


def _match_block(text: str, open_idx: int):
    """Given index of a '{', return (inner_text, index_after_matching_brace)."""
    depth = 0
    quoted = False  # FA-A26-5: braces inside "${FOAM_CASE}/..." are not block braces
    for i in range(open_idx, len(text)):
        c = text[i]
        if c == '"':
            quoted = not quoted
        elif quoted:
            continue
        elif c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return text[open_idx + 1:i], i + 1
    return None, len(text)


def parse_boundary_field(text: str) -> "OrderedDict[str, str]":
    """Return {patch_name: inner_dict_text} for a field file's boundaryField."""
    text = _strip_comments(text)
    m = re.search(r'\bboundaryField\b', text)
    if not m:
        return OrderedDict()
    brace = text.find('{', m.end())
    if brace < 0:
        return OrderedDict()
    block, _ = _match_block(text, brace)
    if block is None:
        return OrderedDict()

    patches = OrderedDict()
    i = 0
    n = len(block)
    name_re = re.compile(r'([A-Za-z0-9_."()|*]+)\s*')
    while i < n:
        while i < n and block[i] in ' \t\r\n':
            i += 1
        if i >= n:
            break
        nm = name_re.match(block, i)
        if not nm:  # FA-A26-5: a directive line (#includeEtc ...) or macro: skip the line, not the rest
            nl = block.find('\n', i)
            i = nl + 1 if nl >= 0 else n
            continue
        name = nm.group(1).strip('"')
        j = nm.end()
        while j < n and block[j] in ' \t\r\n':
            j += 1
        if j >= n or block[j] != '{':
            # Not a dict entry (macro / include / scalar) — skip to next line.
            nl = block.find('\n', i)
            i = nl + 1 if nl >= 0 else n
            continue
        inner, after = _match_block(block, j)
        if inner is not None:
            patches[name] = inner.strip()
        i = after
    return patches


def _patch_field_type(inner: str):
    m = _TYPE_RE.search(inner)
    return m.group(1) if m else None


def _clean_inner(inner: str) -> str:
    """Normalise a patch dict's inner text into a compact, stored form."""
    lines = [ln.strip() for ln in inner.splitlines()]
    return '\n'.join(ln for ln in lines if ln)


def _case_zero_dir(case: Path):
    for name in ('0.orig', '0'):
        d = case / name
        if d.is_dir():
            return d
    return None


def _iter_cases(root: Path):
    """Yield (case_path, solver_family, zero_dir) for every tutorial case."""
    for zero in list(root.rglob('0')) + list(root.rglob('0.orig')):
        if not zero.is_dir():
            continue
        case = zero.parent
        if not (case / 'system').is_dir():
            continue  # not a real case
        rel = case.relative_to(root)
        family = rel.parts[0] if rel.parts else ''
        # Prefer 0.orig when both exist (avoid double-count).
        if zero.name == '0' and (case / '0.orig').is_dir():
            continue
        yield case, family, zero


def _derive_geometry(field_types: dict) -> list:
    u = field_types.get('U')
    if u in WALL_U_TYPES:
        return ['wall']
    if _hasWallOnlyType(field_types):  # FA-A26-1
        return ['wall']
    return ['patch']


def _applyPatternRules(recipes, types, rules):
    """FA-A26-5: a field that sets a patch through a pattern ("(inlet|outlet)", ".*") sets it too.

    v13 dictionary lookup tries the exact keyword first, then the pattern entries last-first
    (dictionary.C:180-200 walks patternEntries_, which insert() fills at the head, :1050-1051).
    """
    for field, field_rules in rules.items():
        for patch in recipes:
            if field in recipes[patch]:
                continue
            for key, inner in reversed(field_rules):
                try:
                    hit = re.fullmatch(key.strip('"'), patch)
                except re.error:
                    hit = None
                ptype = _patch_field_type(inner) if hit else None
                if ptype:
                    recipes[patch][field] = _clean_inner(inner)
                    types[patch][field] = ptype
                    break
                if hit:
                    break


def catalog_types(path: Path = None) -> set:
    """S12-D17: the patch-field types the v13 BC catalog (bc_database_v13.yaml) offers."""
    path = path or output_path().with_name('bc_database_v13.yaml')
    with open(path, encoding='utf-8') as f:
        return {e['name'] for e in yaml.safe_load(f)['boundary_conditions']}


def mine(root: Path, catalog: set = None) -> dict:
    """Return {preset_name: preset_dict} mined from the tutorials at *root*."""
    catalog = catalog_types() if catalog is None else catalog
    # signature -> preset record (dedup by solver family + field/type signature)
    by_sig = OrderedDict()
    name_counts = {}

    for case, family, zero in _iter_cases(root):
        rel = case.relative_to(root).as_posix()
        # patch -> {field: inner_text}, and patch -> {field: type}
        recipes = {}
        types = {}
        rules = {}  # field -> [(pattern, inner)], in file order
        # FA-A27-10: v13 keeps a pristine field as 0/<field>.orig; it is read when 0/<field> is absent
        zeroFiles = {p.name: p for p in zero.iterdir() if p.is_file()}
        for name in [n for n in zeroFiles if n.endswith('.orig')]:
            zeroFiles.setdefault(name[:-len('.orig')], zeroFiles[name])
        for field in sorted(zeroFiles):
            field_file = zeroFiles[field]
            if field.endswith(_SKIP_FIELD_SUFFIXES):
                continue
            try:
                text = field_file.read_text(encoding='utf-8', errors='ignore')
            except OSError:
                continue
            for patch, inner in parse_boundary_field(text).items():
                if not _PATCH_NAME_RE.match(patch):
                    rules.setdefault(field, []).append((patch, inner))  # FA-A26-5: applied below
                    continue
                ptype = _patch_field_type(inner)
                if not ptype:
                    continue
                recipes.setdefault(patch, {})[field] = _clean_inner(inner)
                types.setdefault(patch, {})[field] = ptype

        _applyPatternRules(recipes, types, rules)

        for patch, field_bcs in recipes.items():
            ftypes = types[patch]
            # Skip mesh-constraint patches — not real boundary recipes (FA-RG4-4: any field).
            if is_constraint_recipe(ftypes):
                continue
            # FA-RG4-3: a recipe that needs the tutorial's own data is not portable.
            if needs_external_data(field_bcs):
                continue
            signature = (family, tuple(sorted(ftypes.items())))
            if signature in by_sig:
                continue
            base_name = f'{family}: {patch}'
            count = name_counts.get(base_name, 0) + 1
            name_counts[base_name] = count
            name = base_name if count == 1 else f'{base_name} ({count})'
            # S12-D17: a type the v13 catalog does not offer (5dd5e798: dynamicPressure, the legacy
            # adjoint outlet types) cannot be picked, so its recipe is not a preset either. It is
            # dropped after naming, so the other presets keep the names projects already store.
            if not set(ftypes.values()) <= catalog:
                continue

            by_sig[signature] = {
                'name': name,
                'provenance': 'tutorial',
                'origin': rel,
                'field_bcs': dict(sorted(field_bcs.items())),
                'required_fields': sorted(field_bcs.keys()),
                'optional_fields': [],
                'allowed_geometry': _derive_geometry(ftypes),
                'allowed_solver_modules': [family] if family else [],
            }

    return {rec['name']: {k: v for k, v in rec.items() if k != 'name'}
            for rec in by_sig.values()}


# The tagged OpenFOAM-13 tutorials (0/ and 0.orig/ as shipped), not a tree with Allrun outputs: the first
# argument, else the environment variable below. There is no built-in default path.
TUTORIALS_ENV = 'FOAMFLOW_V13_TUTORIALS'


def default_tutorials():
    """The tutorials tree named by ``FOAMFLOW_V13_TUTORIALS``, or None when it is not set."""
    value = os.environ.get(TUTORIALS_ENV, '').strip()
    return Path(value) if value else None


def output_path() -> Path:
    # <repo>/resources/configurations/ — the same tree resource.file() resolves
    # ( .../FoamFlow_V1.0/resources ), i.e. three parents above foamflow/.
    return (Path(__file__).resolve().parents[3]
            / 'resources' / 'configurations' / 'tutorial_presets.yaml')


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    root = Path(argv[0]) if argv else default_tutorials()
    if root is None:
        print('no tutorials dir: pass the tagged OpenFOAM-13 tutorials folder as the first argument '
              f'or set {TUTORIALS_ENV}', file=sys.stderr)
        return 2
    if not root.is_dir():
        print(f'tutorials dir not found: {root}', file=sys.stderr)
        return 1
    presets = mine(root)
    out = output_path()
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, 'w', encoding='utf-8') as f:
        yaml.dump({'version': '13', 'presets': presets}, f,
                  default_flow_style=False, sort_keys=True, allow_unicode=True)
    print(f'Mined {len(presets)} presets -> {out}')
    return 0


# FA-A26-1. A wall function in any field (phase fields included) makes the
# patch a wall: nutWallFunctionFvPatchScalarField.C:43-48 stops on any other
# patch type, and the epsilon/omega/alphat wall functions read the nut wall
# function of the same patch. Wall-defining U types count in phase U fields too.
_WALL_ONLY_TYPE_RE = re.compile(
    r'^(nut\w*WallFunction|epsilonWallFunction|omegaWallFunction|alphat\w*WallFunction)$')


def _hasWallOnlyType(field_types: dict) -> bool:
    for field, t in field_types.items():
        if _WALL_ONLY_TYPE_RE.match(str(t or '')):
            return True
        if str(field).split('.')[0] == 'U' and t in WALL_U_TYPES:
            return True
    return False


if __name__ == '__main__':
    raise SystemExit(main())


_EXTERNAL_VAR_RE = re.compile(r'\$[\w:./{}!]+')


def needs_external_data(field_bcs: dict) -> bool:
    """True when a recipe cannot be written into another case (FA-RG4-3).

    OpenFOAM 13 primitiveEntry.C:87-97 fails on an undefined ``$var``; only
    ``$internalField`` resolves inside the field file itself. ``#include`` /
    ``#calc`` need the tutorial's files, timeVaryingMapped* needs
    constant/boundaryData and externalCoupled* needs an external partner.
    """
    for text in (field_bcs or {}).values():
        text = str(text)
        if any(v != '$internalField' for v in _EXTERNAL_VAR_RE.findall(text)):
            return True
        if '#' in text or 'timeVaryingMapped' in text or 'externalCoupled' in text:
            return True
    return False


def is_constraint_recipe(ftypes: dict) -> bool:
    """True when a patch recipe belongs to a constraint patch (FA-RG4-4).

    All-constraint recipes (empty, symmetry, ...) are not boundary recipes, and a recipe with ANY
    field of a geometric constraint type (cyclic, wedge, ...) only works on that patch type:
    OpenFOAM 13 cyclicFvPatchField.C:55-65 stops on a patch that is not cyclic.  `calculated` is
    an ordinary derived-field type and does not count on its own.
    """
    types = list((ftypes or {}).values())
    if types and all(t in CONSTRAINT_TYPES for t in types):
        return True
    return any(t in CONSTRAINT_TYPES and t != 'calculated' for t in types)
