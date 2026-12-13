# -*- coding: utf-8 -*-
"""Rules of the mesh import (work package S5-4 part B), as plain dicts.

* ``FORMATS`` -- the File > Import menu's mesh formats: what the window's file
  picker asks for (a folder, a file with these suffixes, a list of polyMesh
  folders) and the converter it runs.
* ``fluent_regions`` -- the Fluent regions dialog's OK: the regions the user
  made of the cell zones, refused with the dialog's own sentences.
* ``poly_meshes`` -- the polyMesh list dialog's entries (region name and
  folder), refused with the selection dialog's own sentences.
* ``import_request`` -- one whole import request, checked before the window
  runs it.

A rule takes plain values and raises ``ImportInputError`` (``field``, ``code``,
the sentence the dialog shows). No widget here."""
from __future__ import annotations

import re
from pathlib import Path

# A letter, then letters, digits, '_' or '.': inside OpenFOAM 13 word::valid (wordI.H:115) and safe as
# the constant/<region> folder name (IdentifierEdit's rule, the region name edits of both dialogs).
REGION_NAME = re.compile(r'[A-Za-z][A-Za-z0-9_.]*')
RESERVED_REGION_NAMES = ('region0',)
PHASES = ('fluid', 'solid')

# format -> what the window's menu offers. ``mesh_type``: foamflow.mesh.mesh_manager.MeshType member.
FORMATS = {
    # HO3 G2/G10: FoamMesh's single hand-over file, first in the list (plan FOAMCAD_HANDOFF_3 G2).
    'foammesh': {'label': 'FoamMesh file', 'input': 'file', 'suffixes': ['.foammesh'], 'mesh_type': 'FOAMMESH'},
    'openfoam': {'label': 'OpenFOAM', 'input': 'folder', 'suffixes': [], 'mesh_type': 'POLY_MESH'},
    'polymeshes': {'label': 'OpenFOAM multiple polyMesh', 'input': 'meshes', 'suffixes': [],
                   'mesh_type': 'POLY_MESH'},
    'fluent': {'label': 'Fluent', 'input': 'file', 'suffixes': ['.cas', '.msh'], 'mesh_type': 'FLUENT'},
    'starccm': {'label': 'StarCCM+', 'input': 'file', 'suffixes': ['.ccm'], 'mesh_type': 'STAR_CCM'},
    'gmsh': {'label': 'Gmsh', 'input': 'file', 'suffixes': ['.msh'], 'mesh_type': 'GMSH'},
    'ideas': {'label': 'Ideas', 'input': 'file', 'suffixes': ['.unv'], 'mesh_type': 'IDEAS'},
    'plot3d': {'label': 'Plot3d', 'input': 'file', 'suffixes': ['.p3d', '.xyz', '.x', '.g', '.grd'],
               'mesh_type': 'NAMS_PLOT3D'},
}
_BY_MESH_TYPE = {v['mesh_type']: k for k, v in FORMATS.items() if k not in ('openfoam', 'polymeshes', 'foammesh')}


def file_filter(fmt: str) -> str:
    """The file picker's filter of a file format, from ``FORMATS``: 'FoamMesh file (*.foammesh)'.

    HO3 G10: one source for the window's import filters, so the drift test checks them against FORMATS."""
    spec = FORMATS[fmt]
    if spec['input'] != 'file':
        raise ValueError(f'{fmt} is not imported from a file')
    return f"{spec['label']} ({' '.join('*' + s for s in spec['suffixes'])})"


class ImportInputError(ValueError):
    def __init__(self, field: str, code: str, message: str):
        super().__init__(message)
        self.field = field
        self.code = code


def format_of(mesh_type_name: str) -> str:
    """The format key of a converter's MeshType member name (FLUENT -> fluent)."""
    return _BY_MESH_TYPE[mesh_type_name]


# --------------------------------------------------------------------------- Fluent regions

def region_name_problem(names):
    """The first problem of the region names of the visible columns, or None."""
    seen = set()
    for name in names:
        if not name:
            return 'A region name is empty'
        if name in seen:
            return f'{name} is used for more than one region'
        seen.add(name)
    return None


def fluent_regions(cell_zones, regions):
    """The Fluent regions dialog's OK. ``cell_zones``: the zone names in the
    file's order; ``regions``: ``[{'name', 'phase': 'fluid'|'solid',
    'cell_zones': [...]}]`` in column order. Returns ``(cellZones, regions)``
    as ``CellZonesToRegions.setCellZoneRegions`` takes them: every zone's phase
    (the phase of its region), and each region with at least one zone.

    The dialog's refusals come first, in its order (empty or repeated name,
    then a reserved name). Then what its widgets cannot produce: an unknown
    phase or zone, a zone in no region or in two."""
    zones = [str(z) for z in cell_zones]
    if not isinstance(regions, (list, tuple)):
        raise ImportInputError('regions', 'wrong_type', 'regions must be a list')
    names = []
    for i, r in enumerate(regions):
        if not isinstance(r, dict):
            raise ImportInputError(f'regions[{i}]', 'wrong_type', 'a region is an object')
        names.append(str(r.get('name') or '').strip())
    problem = region_name_problem(names)
    if problem:
        raise ImportInputError('regions', 'schema_refused', problem)
    for name in names:
        if name in RESERVED_REGION_NAMES:
            raise ImportInputError('regions', 'schema_refused', f'{name} is an unavailable region name')
    owner = {}
    for i, (name, r) in enumerate(zip(names, regions)):
        if not REGION_NAME.fullmatch(name):
            raise ImportInputError(f'regions[{i}].name', 'schema_refused',
                                   f'{name} is not a valid region name')
        phase = r.get('phase', 'fluid')
        if phase not in PHASES:
            raise ImportInputError(f'regions[{i}].phase', 'not_a_choice', f'phase must be one of {list(PHASES)}')
        for cz in r.get('cell_zones') or []:
            if cz not in zones:
                raise ImportInputError(f'regions[{i}].cell_zones', 'not_a_choice', f'{cz} is not a cell zone')
            if cz in owner:
                raise ImportInputError(f'regions[{i}].cell_zones', 'schema_refused',
                                       f'{cz} is in more than one region')
            owner[cz] = i
    missing = [cz for cz in zones if cz not in owner]
    if missing:
        raise ImportInputError('regions', 'missing', f'{missing[0]} is in no region')

    cellZones = {cz: 'fluid' for cz in zones}
    out = {}
    for i, (name, r) in enumerate(zip(names, regions)):
        regionCellZones = [cz for cz in zones if owner[cz] == i]
        for cz in regionCellZones:
            cellZones[cz] = r.get('phase', 'fluid')
        if regionCellZones:
            out[name] = {'cellZones': regionCellZones, 'type': r.get('phase', 'fluid')}
    return cellZones, out


def write_fluent_regions(cellZones, regions):
    """Write constant/cellZonesToRegions (the file fluentMeshToFoam's region split reads)."""
    from foamflow.openfoam.constant.cell_zones_to_regions import CellZonesToRegions
    CellZonesToRegions().setCellZoneRegions(cellZones, regions).write()


# --------------------------------------------------------------------------- polyMesh list

def poly_mesh_name_ok(name, taken) -> bool:
    """The selection dialog's name rule: an OpenFOAM word, not already in the list."""
    name = str(name).strip()
    return bool(REGION_NAME.fullmatch(name)) and name not in {str(n) for n in taken}


def poly_meshes(entries, is_poly_mesh=None):
    """The polyMesh list dialog's OK: ``[{'name', 'path'}]`` -> ``[(name, Path)]``.
    At least two entries (OK is disabled below two), each name an OpenFOAM word
    used once, each folder a polyMesh folder (the selection dialog's sentence)."""
    if is_poly_mesh is None:
        from foamflow_core.openfoam.polymesh import isPolyMesh as is_poly_mesh
    if not isinstance(entries, (list, tuple)):
        raise ImportInputError('meshes', 'wrong_type', 'meshes must be a list')
    if len(entries) < 2:
        raise ImportInputError('meshes', 'out_of_range', 'Select at least two polyMesh folders')
    out, taken = [], []
    for i, e in enumerate(entries):
        if not isinstance(e, dict):
            raise ImportInputError(f'meshes[{i}]', 'wrong_type', 'an entry is {name, path}')
        name, path = str(e.get('name') or '').strip(), str(e.get('path') or '')
        if name in taken:
            raise ImportInputError(f'meshes[{i}].name', 'schema_refused', 'This region is already in the list.')
        if not poly_mesh_name_ok(name, taken):
            raise ImportInputError(f'meshes[{i}].name', 'schema_refused', f'{name} is not a valid region name')
        if not path or not is_poly_mesh(Path(path)):
            raise ImportInputError(f'meshes[{i}].path', 'schema_refused', f'{path} is not a polyMesh directory.')
        taken.append(name)
        out.append((name, Path(path)))
    return out


# --------------------------------------------------------------------------- one request

def import_request(request, is_poly_mesh=None) -> dict:
    """Check one import request and return it normalised:
    ``{'format', 'path'}`` (openfoam: a folder; the converters: a file with one
    of the format's suffixes), or ``{'format': 'polymeshes', 'meshes'}``; plus
    ``fluent_regions`` (Fluent, needed when the file has more than one cell zone
    or a solid zone) and ``accept_handoff_failures``."""
    if not isinstance(request, dict):
        raise ImportInputError('request', 'wrong_type', 'request must be an object')
    fmt = request.get('format')
    if fmt not in FORMATS:
        raise ImportInputError('format', 'not_a_choice', f'format must be one of {sorted(FORMATS)}')
    out = {'format': fmt, 'accept_handoff_failures': bool(request.get('accept_handoff_failures', False))}
    spec = FORMATS[fmt]
    if spec['input'] == 'meshes':
        out['meshes'] = [{'name': n, 'path': str(p)} for n, p in poly_meshes(request.get('meshes'), is_poly_mesh)]
        return out
    path = str(request.get('path') or '')
    if not path:
        raise ImportInputError('path', 'empty', 'path is empty')
    p = Path(path)
    if spec['input'] == 'folder':
        if not p.is_dir():
            raise ImportInputError('path', 'schema_refused', f'{path} is not a folder')
    else:
        if not p.is_file():
            raise ImportInputError('path', 'schema_refused', f'{path} is not a file')
        if p.suffix.lower() not in spec['suffixes']:
            raise ImportInputError('path', 'schema_refused',
                                   f'a {spec["label"]} mesh file ends with one of {spec["suffixes"]}')
    out['path'] = path
    if fmt == 'fluent' and request.get('fluent_regions') is not None:
        regions = request['fluent_regions']
        if not isinstance(regions, (list, tuple)):
            raise ImportInputError('fluent_regions', 'wrong_type', 'fluent_regions must be a list')
        out['fluent_regions'] = [dict(r) if isinstance(r, dict) else r for r in regions]
    return out


# ---- R11.8 F1 (MCP pass on 1.1.0, 2026-12-13): an OpenFOAM case folder is taken as its constant folder.
# The format's description says "a case or constant folder", but only constant/ and polyMesh/ were read:
# a case folder passed check and plan and failed at run ('PolyMesh not found ... select its constant
# folder'). A folder that holds no mesh itself (no polyMesh files, no polyMesh/, no regionProperties)
# but has constant/ is a case folder: the request names its constant/ (one polyMesh, or the regions of
# its regionProperties, as the window reads a constant folder); a case whose constant/ holds no mesh is
# refused here, so check, plan and run answer alike. Appended so no register-cited line moves (FF-H712).
NO_MESH_IN_CASE = ('{path} is a case folder, but its constant folder holds no mesh (no constant/polyMesh and no '
                   'constant/regionProperties)')


def _mesh_at(folder: Path, is_poly_mesh) -> bool:
    """``folder`` is a polyMesh, a folder with polyMesh/, or a multi-region constant (regionProperties)."""
    return bool(is_poly_mesh(folder) or is_poly_mesh(folder / 'polyMesh')
                or (folder / 'regionProperties').is_file())


def case_constant_folder(path, is_poly_mesh=None):
    """The constant folder to import for ``path``: ``path`` itself when it holds the mesh (or is no case
    folder), ``<path>/constant`` for a case folder. Raises ImportInputError for a case folder whose
    constant/ holds no mesh."""
    if is_poly_mesh is None:
        from foamflow_core.openfoam.polymesh import isPolyMesh as is_poly_mesh
    p = Path(path)
    constant = p / 'constant'
    if _mesh_at(p, is_poly_mesh) or not constant.is_dir():
        return p
    if not _mesh_at(constant, is_poly_mesh):
        raise ImportInputError('path', 'schema_refused', NO_MESH_IN_CASE.format(path=path))
    return constant


_import_request_constant_only = import_request


def import_request(request, is_poly_mesh=None) -> dict:      # noqa: F811
    out = _import_request_constant_only(request, is_poly_mesh)
    if out['format'] == 'openfoam':
        folder = case_constant_folder(out['path'], is_poly_mesh)
        if folder != Path(out['path']):          # a case folder: its constant/ (else the path as given)
            out['path'] = str(folder)
    return out


import_request.__wrapped__ = _import_request_constant_only
