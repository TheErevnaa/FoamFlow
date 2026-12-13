# -*- coding: utf-8 -*-
"""Item 24 (owner 2026-12-08): the Film Wall / Film Surface Patches of a film region whose mesh was
imported (Thin Film > Region Configuration, mesh mode "Existing mesh").

OpenFOAM 13 has no dictionary key that lists these patches. isothermalFilm finds the film wall and
the film surface by the patch TYPE in the film region's mesh:

* every patch that isA<filmWallPolyPatch> is a film wall (isothermalFilm.C:65-71); mappedFilmWall
  derives from it (mappedFilmWallPolyPatch.H:52-55), so both types count;
* the film wall faces must number the film cells (isothermalFilm.C:74-82) and there must be some
  ("There are no filmWall faces in the mesh", isothermalFilm.C:84-89);
* at most one patch isA<filmSurfacePolyPatch> (isothermalFilm.C:97-113); mappedFilmSurface derives
  from it (mappedFilmSurfacePolyPatch.H:53-56).

So the two lists set those patches' ``type`` in the film region's constant/polyMesh/boundary when the
case is written (Boundary.build). The entries each type reads (no other entry is added):

* filmWall (filmWallPolyPatch.H:56) and filmSurface (filmSurfacePolyPatch.H:56): only the polyPatch
  entries (filmWallPolyPatch.C:61-76, filmSurfacePolyPatch.C:61-75);
* mappedFilmWall (mappedFilmWallPolyPatch.H:74): mappedPatchBase (mappedFilmWallPolyPatch.C:132-133),
  which needs neighbourPatch (alias samplePatch), or samePatch, or a coupleGroup; neighbourRegion
  defaults to the patch's own region (mappedPatchBaseBase.C:79-94);
* mappedFilmSurface (mappedFilmSurfacePolyPatch.H:75): mappedExtrudedPatchBase
  (mappedFilmSurfacePolyPatch.C:135-136), the same entries plus isExtrudedRegion with no default
  (mappedExtrudedPatchBase.C:377-383).

A listed patch that already carries the mapping entries (it maps to the primary region, as the
outward extrusion's mappedFilmWall does, film_extrude.FILM_WALL_TYPE) gets the mapped film type;
any other gets the plain one (the into-primary extrusion's filmWall). A patch that already has a
film type of the right kind keeps it.

The film FoamFlow extrudes itself (mesh mode "Generate from wall patches") is typed by
extrudeToRegionMesh (extrude_to_region_mesh_dict.py, film_extrude.createdPatchEntries); the lists
do not touch it.
"""
from __future__ import annotations

import re
from pathlib import Path

FILM_WALL = 'filmWall'                        # filmWallPolyPatch.H:56
MAPPED_FILM_WALL = 'mappedFilmWall'           # mappedFilmWallPolyPatch.H:74
FILM_SURFACE = 'filmSurface'                  # filmSurfacePolyPatch.H:56
MAPPED_FILM_SURFACE = 'mappedFilmSurface'     # mappedFilmSurfacePolyPatch.H:75
WALL_TYPES = (FILM_WALL, MAPPED_FILM_WALL)
SURFACE_TYPES = (FILM_SURFACE, MAPPED_FILM_SURFACE)
# what mappedPatchBaseBase reads to find the neighbour (mappedPatchBaseBase.C:79-94, 117-123)
MAPPING_KEYS = ('neighbourPatch', 'samplePatch', 'samePatch', 'coupleGroup')
EXTRUDED_KEY = 'isExtrudedRegion'             # mappedExtrudedPatchBase.C:383, no default

EXISTING = 'existing'
WHERE = 'Thin Film > Region Configuration'


# ---------------------------------------------------------------------------- the stored lists
def parse(text) -> list:
    """The stored list as names, in order, without repeats (commas and blanks split, as the picker
    writes them and film_extrude.parsePatches reads the source patches)."""
    out = []
    for name in (text or '').replace(',', ' ').split():
        if name not in out:
            out.append(name)
    return out


def lists(params: dict) -> tuple:
    return parse(params.get('filmWallPatches')), parse(params.get('filmSurfacePatches'))


def listsApply(params: dict) -> bool:
    """The lists type an imported film mesh only; an extruded film is typed by extrudeToRegionMesh.
    (The caller asks whether the film is on.)"""
    return (params.get('meshMode') or EXISTING) == EXISTING


def filmRegion(params: dict, regions) -> str | None:
    """The film region among ``regions``: the named one, or, for an imported mesh, the only region of
    a one-region case (a standalone film; the coupling follows the region count, FF-0190). None when
    absent. (A one-region case in mesh mode "Generate from wall patches" holds the primary mesh the
    film is extruded from, FILM-F1, never the film.)"""
    regions = list(regions or [])
    name = (params.get('filmRegionName') or '').strip() or 'film'
    if name in regions:
        return name
    if regions == [''] and listsApply(params):
        return ''
    return None


def _label(rname) -> str:
    return f'"{rname}"' if rname else '(the case\'s one region)'


# ---------------------------------------------------------------------------- refusals
WALL_KEY, SURFACE_KEY = 'filmWallPatches', 'filmSurfacePatches'


def listProblems(params: dict, patchNames=None, rname=None) -> list:
    """What is wrong with the two lists themselves, as (params key, sentence). ``patchNames``: the
    film region's patches, or None when the film region is not in the case yet (only the
    region-free checks run)."""
    if not listsApply(params):
        return []
    walls, surfaces = lists(params)
    out = []
    for name in walls:
        if name in surfaces:
            out.append((SURFACE_KEY, f'Patch "{name}" is listed under both Film wall patches and Film surface '
                        'patches. A patch has one type in the mesh, so OpenFOAM 13 sees it as one or the '
                        f'other (isothermalFilm.C:65-71, 97-106). Remove it from one of the two lists ({WHERE}).'))
    if len(surfaces) > 1:
        out.append((SURFACE_KEY, 'Film surface patches lists ' + ', '.join(f'"{n}"' for n in surfaces)
                    + '. OpenFOAM 13 takes at most one film surface patch and stops with "More than one '
                    'filmSurface patch defined" (isothermalFilm.C:101-112). Keep one patch in Film surface '
                    f'patches ({WHERE}).'))
    if patchNames is not None:
        known = list(patchNames)
        shown = ', '.join(known) or 'none'
        for key, label, names in ((WALL_KEY, 'Film wall patches', walls),
                                  (SURFACE_KEY, 'Film surface patches', surfaces)):
            for name in names:
                if name not in known:
                    out.append((key, f'{label} names "{name}", which is not a patch of the film region '
                                f'{_label(rname)} (its patches: {shown}). Pick the patch from the film '
                                f'region\'s patches ({WHERE}).'))
    return out


def listRefusals(params: dict, patchNames=None, rname=None) -> list:
    return [text for _key, text in listProblems(params, patchNames, rname)]


def _nFaces(entry) -> int:
    try:
        return int(entry.get('nFaces', 0) or 0)
    except (TypeError, ValueError):
        return 0


def _hasMapping(entry) -> bool:
    return any(key in entry for key in MAPPING_KEYS)


def meshRefusals(params: dict, content: dict, rname, nCells=None) -> list:
    """What OpenFOAM 13 would stop on in the film region's boundary ``content`` (name -> entry) once
    the lists are applied (the content is not changed). ``nCells``: the film region's cell count,
    or None when it could not be read."""
    out = []
    applies = listsApply(params)
    walls, surfaces = lists(params) if applies else ([], [])
    for name in surfaces:
        entry = content.get(name)
        if (entry is not None and entry.get('type') not in SURFACE_TYPES
                and _hasMapping(entry) and EXTRUDED_KEY not in entry):
            out.append(f'Film surface patch "{name}" maps to another patch ({entry.get("type")}), so it '
                       f'would be a mappedFilmSurface, which needs isExtrudedRegion with no default '
                       f'(mappedExtrudedPatchBase.C:377-383) and the mesh does not give it. Extrude the film '
                       f'with FoamFlow (mesh mode "Generate from wall patches"), or remove "{name}" from '
                       f'Film surface patches ({WHERE}).')
    typed = {}
    for name, entry in content.items():
        if not hasattr(entry, 'get'):
            continue
        kind = entry.get('type')
        if name in walls:
            kind = FILM_WALL
        elif name in surfaces:
            kind = FILM_SURFACE
        typed[name] = kind
    wallFaces = sum(_nFaces(content[n]) for n, k in typed.items() if k in WALL_TYPES)
    if wallFaces == 0:
        out.append(f'The film region {_label(rname)} has no film wall faces: no patch of its mesh is a '
                   'filmWall or mappedFilmWall, and OpenFOAM 13 stops with "There are no filmWall faces in '
                   'the mesh" (isothermalFilm.C:74-89). List the patch the film lies on under Film wall '
                   f'patches ({WHERE}).')
    elif nCells is not None and wallFaces != nCells:
        names = ', '.join(f'"{n}"' for n, k in typed.items() if k in WALL_TYPES)
        out.append(f'The film wall patches of the film region {_label(rname)} ({names}) have {wallFaces} '
                   f'faces, but the region has {nCells} cells. OpenFOAM 13 needs one film wall face per '
                   'film cell and stops otherwise (isothermalFilm.C:74-82). List under Film wall patches '
                   f'exactly the patches the film lies on ({WHERE}).')
    surfacesTyped = [n for n, k in typed.items() if k in SURFACE_TYPES]
    if len(surfacesTyped) > 1 and len(surfaces) <= 1:   # two listed: listRefusals said it
        out.append('The film region ' + _label(rname) + ' has more than one film surface patch ('
                   + ', '.join(f'"{n}"' for n in surfacesTyped) + '). OpenFOAM 13 stops with "More than '
                   'one filmSurface patch defined" (isothermalFilm.C:101-112). Keep one of them as the film '
                   f'surface ({WHERE}).')
    return out


# ---------------------------------------------------------------------------- the writer
def apply(content: dict, params: dict) -> list:
    """Set the listed patches' type in ``content`` (a boundary file's name -> entry). Returns the
    names whose type changed. A name the content does not hold is skipped (refused at Generate)."""
    if not listsApply(params):
        return []
    walls, surfaces = lists(params)
    changed = []
    for names, plain, mapped, kinds in ((walls, FILM_WALL, MAPPED_FILM_WALL, WALL_TYPES),
                                        (surfaces, FILM_SURFACE, MAPPED_FILM_SURFACE, SURFACE_TYPES)):
        for name in names:
            if name in walls and name in surfaces:
                continue                         # refused (listRefusals); never guessed
            entry = content.get(name)
            if entry is None or not hasattr(entry, 'get') or entry.get('type') in kinds:
                continue
            if not _hasMapping(entry):
                target = plain
            elif mapped == MAPPED_FILM_SURFACE and EXTRUDED_KEY not in entry:
                continue                         # refused (meshRefusals); no entry is invented
            else:
                target = mapped
            entry['type'] = target
            changed.append(name)
    return changed


# ---------------------------------------------------------------------------- reading the case
def readCellCount(polyMeshDir) -> int | None:
    """nCells from the owner file's header note (as checkMesh and alpha_blockage read it)."""
    try:
        with open(Path(polyMeshDir) / 'owner', 'rb') as f:
            head = f.read(4000).decode('utf-8', errors='replace')
    except OSError:
        return None
    m = re.search(r'nCells:\s*(\d+)', head)
    return int(m.group(1)) if m else None


def caseRefusals(db=None) -> list:
    """Generate's check: the stored lists against the film region's serial mesh."""
    from foamflow.coredb import coredb
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.openfoam.file_system import FileSystem
    from .polymesh_loader import PolyMeshLoader
    db = db or coredb.CoreDB()
    if not ModelsDB.isFilmModelOn(db):
        return []
    params = ModelsDB.getFilmParams()   # the editable singleton, as every caller outside models_db
    rname = filmRegion(params, db.getRegions())
    if rname is None:
        return []
    path = FileSystem.boundaryFilePath(rname)
    if not Path(path).is_file():
        return listRefusals(params)
    content = PolyMeshLoader.loadBoundaryDict(str(path)).content
    names = [n for n, e in content.items() if hasattr(e, 'get')]
    out = listRefusals(params, names, rname)
    if out:
        return out
    return meshRefusals(params, content, rname, readCellCount(Path(path).parent))
