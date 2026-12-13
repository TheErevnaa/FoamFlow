# -*- coding: utf-8 -*-
"""Zone discovery (G1-T1): parse cellZones / faceZones names from
constant/polyMesh. Pure python — no VTK, unit-testable."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List


def _stripComments(text: str) -> str:
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//.*', '', text)


def parseZoneNames(zoneFile: Path) -> List[str]:
    """Names from an OpenFOAM cellZones/faceZones file.

    Format: count '(' then entries 'name { type cellZone; ... }'."""
    if not Path(zoneFile).is_file():
        return []
    text = _stripComments(Path(zoneFile).read_text(encoding='latin-1'))
    m = re.search(r'FoamFile\s*\{.*?\}', text, flags=re.S)
    if m:
        text = text[m.end():]
    # zone entries are 'name { ... }' dictionaries at brace-depth 0
    # (the surrounding list uses parentheses, not braces)
    names = []
    depth = 0
    for match in re.finditer(r'([A-Za-z_][\w.\-:]*)\s*\{|\{|\}', text):
        token = match.group(0)
        if token == '}':
            depth -= 1
        elif token.endswith('{'):
            if match.group(1) and depth == 0:
                names.append(match.group(1))
            depth += 1
    return names


def discoverZones(caseDir: Path, region: str = '') -> Dict[str, List[str]]:
    """{'cellZones': [...], 'faceZones': [...]} for a case (or region)."""
    base = Path(caseDir) / 'constant' / region / 'polyMesh' if region \
        else Path(caseDir) / 'constant' / 'polyMesh'
    return {
        'cellZones': parseZoneNames(base / 'cellZones'),
        'faceZones': parseZoneNames(base / 'faceZones'),
    }


def discoverAllRegionZones(caseDir: Path) -> Dict[str, Dict[str, List[str]]]:
    """Zones per region; single-region cases use key ''."""
    constant = Path(caseDir) / 'constant'
    result = {}
    if (constant / 'polyMesh').is_dir():
        zones = discoverZones(caseDir)
        if zones['cellZones'] or zones['faceZones']:
            result[''] = zones
    if constant.is_dir():
        for d in constant.iterdir():
            if d.is_dir() and (d / 'polyMesh').is_dir():
                zones = discoverZones(caseDir, d.name)
                if zones['cellZones'] or zones['faceZones']:
                    result[d.name] = zones
    return result
