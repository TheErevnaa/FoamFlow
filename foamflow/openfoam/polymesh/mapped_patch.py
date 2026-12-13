"""GG-876: a mapped / mappedInternal mesh patch's mapping, as the GUI shows it.

v13 keywords (src/meshTools/mappedPatches):
* mappedPatchBaseBase.C -- neighbourRegion (alias sampleRegion), neighbourPatch
  (alias samplePatch);
* mappedPatchBase.C -- method (alias sampleMode): nearest | matching |
  intersection | inverseDistance; absent means the octree (conformal) search;
* mappedInternalPatchBase.C -- offsetMode normal | direction with distance /
  offset; inferred from a single distance or offset entry.
"""
from __future__ import annotations

from foamflow.coredb.boundary_db import MAPPED_MESH_PATCH_TYPES

METHODS = ('', 'nearest', 'matching', 'intersection', 'inverseDistance')
OFFSET_MODES = ('direction', 'normal')


def meshPatchEntry(rname: str, bname: str) -> dict:
    """The patch's entry in the case's constant/[<region>/]polyMesh/boundary;
    {} when the mesh or the patch is not there."""
    from foamflow.openfoam.file_system import FileSystem
    try:
        path = FileSystem.constantPath(rname) / 'polyMesh' / 'boundary'
        if not path.is_file():
            return {}
        from foamflow.openfoam.polymesh.polymesh_loader import PolyMeshLoader
        entry = PolyMeshLoader.loadBoundaryDict(str(path)).content.get(bname)
        return dict(entry) if entry else {}
    except Exception:  # an unreadable mesh is "not mapped" to the picker
        return {}


def isMappedMeshPatch(entry: dict) -> bool:
    return str(entry.get('type', '')) in MAPPED_MESH_PATCH_TYPES


def _vector(value):
    try:
        return [float(v) for v in value][:3]
    except (TypeError, ValueError):
        return None


def mappingFromMesh(entry: dict) -> dict:
    """The mapping a mesh entry declares, under the v13 keywords."""
    data = {
        'meshType': str(entry.get('type', '')),
        'neighbourRegion': str(entry.get('neighbourRegion', entry.get('sampleRegion', '')) or ''),
        'neighbourPatch': str(entry.get('neighbourPatch', entry.get('samplePatch', '')) or ''),
        'method': str(entry.get('method', entry.get('sampleMode', '')) or ''),
        'offsetMode': str(entry.get('offsetMode', '') or ''),
        'offset': _vector(entry.get('offset')) or [0.0, 0.0, 0.0],
        'distance': str(entry.get('distance', '') or ''),
    }
    if data['method'] not in METHODS:
        data['method'] = 'nearest' if data['method'] == 'nearestPatchFace' else ''
    if not data['offsetMode']:
        data['offsetMode'] = 'normal' if 'distance' in entry and 'offset' not in entry else 'direction'
    return data


def mappingFromDB(db, xpath: str) -> dict | None:
    """The saved <mapped> block of a boundary, or None when it has none."""
    mx = xpath + '/mapped'
    if not db.exists(mx):
        return None

    def leaf(name):
        return (db.getValue(mx + '/' + name) or '').strip() if db.exists(mx + '/' + name) else ''

    return {
        'neighbourRegion': leaf('neighbourRegion'),
        'neighbourPatch': leaf('neighbourPatch'),
        'method': leaf('method'),
        'offsetMode': leaf('offsetMode') or 'direction',
        'offset': db.getVector(mx + '/offset') if db.exists(mx + '/offset/x') else [0.0, 0.0, 0.0],
        'distance': leaf('distance'),
    }


def mappingElement(meshType: str, data: dict) -> str:
    """The <mapped> XML a Mapped dialog saves."""
    from xml.sax.saxutils import escape
    parts = ['<mapped xmlns="https://foamflow.org">']
    if data.get('neighbourRegion'):
        parts.append(f'<neighbourRegion>{escape(data["neighbourRegion"])}</neighbourRegion>')
    if meshType == 'mappedInternal':
        mode = data.get('offsetMode') or 'direction'
        parts.append(f'<offsetMode>{mode}</offsetMode>')
        if mode == 'direction':
            x, y, z = (float(v) for v in data['offset'])
            parts.append(f'<offset><x>{x}</x><y>{y}</y><z>{z}</z></offset>')
        else:
            parts.append(f'<distance>{float(data["distance"])}</distance>')
    else:
        if data.get('neighbourPatch'):
            parts.append(f'<neighbourPatch>{escape(data["neighbourPatch"])}</neighbourPatch>')
        parts.append(f'<method>{data.get("method") or ""}</method>')
    parts.append('</mapped>')
    return ''.join(parts)
