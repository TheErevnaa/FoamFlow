# -*- coding: utf-8 -*-
"""FF-0207: carry a patch-type change into the case's own system/blockMeshDict.

The GUI rewrites constant/polyMesh/boundary and every 0/* file, but a case
that re-meshes itself (Allrun: blockMesh) regenerates the boundary from
system/blockMeshDict and so reverts the user's choice (symmetry vs
symmetryPlane, patch vs wall ...); foamRun then stops on the inconsistent
patch / patchField types.  After the boundary file is written, the declared
type of each plain patch in blockMeshDict is brought in line with it.

Only the plain constraint/patch types are touched; coupled, mapped and other
types carry extra keywords that a text edit must not guess at.
"""
from __future__ import annotations

import re
from pathlib import Path

SIMPLE_TYPES = frozenset({'patch', 'wall', 'symmetry', 'symmetryPlane', 'empty', 'wedge'})

_BOUNDARY_RE = re.compile(r'\bboundary\b\s*\(')


def _boundaryListSpan(text: str):
    m = _BOUNDARY_RE.search(text)
    if not m:
        return None
    depth, i = 1, m.end()
    while i < len(text) and depth:
        depth += {'(': 1, ')': -1}.get(text[i], 0)
        i += 1
    return (m.end(), i - 1) if depth == 0 else None


def syncBlockMeshPatchTypes(blockMeshDict: Path, patchTypes: dict) -> bool:
    """Rewrite blockMeshDict's `boundary` entries whose type differs from `patchTypes`
    ({patch name: type}).  Returns True when the file changed."""
    blockMeshDict = Path(blockMeshDict)
    if not blockMeshDict.is_file():
        return False
    text = blockMeshDict.read_text(encoding='utf-8', errors='replace')
    span = _boundaryListSpan(text)
    if span is None:
        return False
    start, end = span
    body = text[start:end]

    def fix(name, new):
        pat = re.compile(r'(\b' + re.escape(name) + r'\s*\{\s*type\s+)(\w+)(\s*;)')

        def sub(m):
            old = m.group(2)
            if old == new or old not in SIMPLE_TYPES or new not in SIMPLE_TYPES:
                return m.group(0)
            return m.group(1) + new + m.group(3)
        return pat.sub(sub, body, count=1)

    for name, ptype in patchTypes.items():
        body = fix(name, ptype)
    if body == text[start:end]:
        return False
    blockMeshDict.write_text(text[:start] + body + text[end:], encoding='utf-8')
    return True
