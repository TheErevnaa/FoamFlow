#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Create the liquid-film region by extrusion (GAP-V03-72, user decision 15 Nov 2026:
FoamMesh makes no film region, so FoamFlow runs OpenFOAM 13 ``extrudeToRegionMesh``).

The run reuses the mesh-repair machinery (``foamflow.services.mesh_repair``): the argv
builder, the injectable runner ``runner(argv, cwd, onOutput) -> returncode`` (default: the
Solver Environment process layer), the backup of the source region's polyMesh and its
byte-exact restore.  The GUI reloads the mesh afterwards through
``foamflow.mesh.mesh_change.publishMeshChangeOnDisk``.

OpenFOAM 13 (tag 20260212) facts this module follows:
- extrudeToRegionMesh.C:1034-1037 options -mesh, -region, -noOverwrite, -dict.  Overwrite is
  the default, the meshes go to the points instance (:1187-1196), so the argv is
  ``extrudeToRegionMesh -region <source> -case <case>`` (multiRegion/film/cylinder/Allrun:9).
- systemDict.C:82-83 the dictionary is read from system/<region>/extrudeToRegionMeshDict.
- :1060 ``region`` names the new region; :1065-1071 it may not be the mesh region.
- :1329-1330 ``mesh.boundaryMesh()[name]``: a source patch that does not exist is fatal.
- linearNormal.C:52-56 thickness must be positive; extrudeModel.C:40 nLayers is read.

FILM-F1 (user decision 16 Nov 2026): a case with one unnamed region (constant/polyMesh) is first
converted to the named-region layout FoamFlow writes for a multi-region case
(case_generator._gatherFiles, FileSystem.initRegionDirs): the region's files move to
constant/<name>/, system/<name>/ and <time>/<name>/, and constant/regionProperties lists it.
Per region (read through the region's mesh registry): every constant/ entry but the global ones
(physicalProperties.C:47-51, momentumTransportModel.C:53-57, fvModels.C:45-49,
fvMeshMoverNew.C:33-40, buoyancy.C:36-46 g; tutorials/multiRegion/film/cylinder/constant/fluid/);
the fields of the start time and 0 (tutorials/multiRegion/film/cylinder/0/fluid/); the system
dicts read with the region (fvSchemes.C:305-316, solution.C:126-136, fvConstraints.C:42-52,
systemDict.C:78-87).  Global: constant/regionProperties (regionSolvers.C:56-65),
constant/geometry and triSurface (searchableSurface.C:90-110), <time>/uniform (TimeIO.C:228-236),
system/controlDict, system/decomposeParDict (decompositionMethod.C:242-256,
tutorials/multiRegion/film/cylinder/system/decomposeParDict); system/fvSolution is copied, as it
is also the global PIMPLE dict of foamMultiRun (tutorials/multiRegion/film/cylinder/system/fvSolution).
"""

import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from foamflow.services import mesh_repair as mr

PROGRAM = 'extrudeToRegionMesh'
TAIL_LINES = 15
REGION_PROPERTIES = 'regionProperties'
DEFAULT_FILM_REGION = 'film'
DEFAULT_PRIMARY_REGION = 'fluid'   # FILM-F1: the name an unnamed region gets by default
# a folder-safe OpenFOAM word: no blanks, quotes, slashes, colon, ;{}(), and not only dots
_WORD = re.compile(r'(?!\.+$)[^\s"\'/\\;:{}()]+')
# FILM-F1: what stays at the case level when an unnamed region gets a name (see the module doc)
_GLOBAL_CONSTANT = frozenset({REGION_PROPERTIES, 'geometry', 'triSurface'})
_GLOBAL_TIME = frozenset({'uniform'})
_REGION_SYSTEM = ('fvSchemes', 'fvConstraints', 'setFieldsDict', 'topoSetDict', 'createBafflesDict',
                  'createPatchDict', 'blockMeshDict', 'snappyHexMeshDict', 'extrudeToRegionMeshDict',
                  'setAtmBoundaryLayerDict', 'collapseDict', 'refineMeshDict', 'changeDictionaryDict')
_COPIED_SYSTEM = ('fvSolution',)


def parsePatches(text):
    """Source patches as the dict writer splits them (FF-0050: commas and blanks)."""
    return (text or '').replace(',', ' ').split()


# FILM-F5: the patches extrudeToRegionMesh creates (extrudeToRegionMesh.C:556-728).
# Outward: new cells outside the primary mesh, which gets mapped walls (adaptMesh yes,
# rivuletPanel / rivuletBox); the film wall is mappedFilmWall, the top patch (the v13
# default, :719-723) or empty.  Into the primary region: intrude yes, adaptMesh no, the
# primary mesh is not changed (:1485) and each source patch must already be a
# mappedExtrudedWall (cylinder/system/fluid/blockMeshDict:102-107); the film wall is
# filmWall (unmapped, :662-664), the top mappedFilmSurface mapped back to the source patch.
OUTWARD = 'outward'
INTO_PRIMARY = 'intoPrimary'
FILM_WALL_TYPE = {OUTWARD: 'mappedFilmWall', INTO_PRIMARY: 'filmWall'}
TOP_TYPES = {OUTWARD: ('patch', 'empty'), INTO_PRIMARY: ('mappedFilmSurface',)}


def parsePatchMap(text):
    """FILM-F5: 'wallA=w wallB=x' (the stored per-source-patch values) as a dict."""
    out = {}
    for item in (text or '').split():
        key, sep, value = item.partition('=')
        if sep and key and value:
            out[key] = value
    return out


def formatPatchMap(values):
    return ' '.join('%s=%s' % (k, v) for k, v in (values or {}).items() if k and v)


def defaultFilmWallName(film, primary, patch):
    return '%s_to_%s_%s' % (film, primary, patch)     # extrudeToRegionMesh.C:605-606, 636


def defaultTopName(patch):
    return '%s_top' % patch                           # extrudeToRegionMesh.C:638


def createdPatchEntries(patches, film, primary, direction=OUTWARD, wallNames=None,
                        topTypes=None, topNames=None):
    """FILM-F5: the extrudeToRegionMeshDict entries for the created patches, only those
    that differ from what FoamFlow wrote before (adaptMesh yes, regionPatchTypes
    mappedFilmWall).  The lists are indexed by source patch (extrudeToRegionMesh.C:641-655)."""
    patches = list(patches)
    n = len(patches)
    wallNames, topTypes, topNames = wallNames or {}, topTypes or {}, topNames or {}
    direction = INTO_PRIMARY if direction == INTO_PRIMARY else OUTWARD
    entries = {}
    if direction == INTO_PRIMARY:
        # the order of the cylinder tutorial's dict
        entries['intrude'] = 'yes'
        entries['adaptMesh'] = 'no'
        entries['patchTypes'] = ['mappedExtrudedWall'] * n
        # the neighbourPatch of the mapped top (:688-693 with :564-567)
        entries['patchNames'] = list(patches)
    else:
        entries['adaptMesh'] = 'yes'
    entries['regionPatchTypes'] = [FILM_WALL_TYPE[direction]] * n
    if any(wallNames.get(p) for p in patches):
        entries['regionPatchNames'] = [wallNames.get(p) or defaultFilmWallName(film, primary, p)
                                       for p in patches]
    allowed = TOP_TYPES[direction]
    tops = [topTypes.get(p) if topTypes.get(p) in allowed else allowed[0] for p in patches]
    if direction == INTO_PRIMARY or any(t != allowed[0] for t in tops):
        entries['regionOppositePatchTypes'] = tops
    if any(topNames.get(p) for p in patches):
        entries['regionOppositePatchNames'] = [topNames.get(p) or defaultTopName(p)
                                               for p in patches]
    return entries


_BOUNDARY_ENTRY = re.compile(r'([^\s{}();]+)\s*\{([^{}]*)\}')


def boundaryEntries(path):
    """{patch: {keyword: value}} of an ASCII polyMesh/boundary file; {} when unreadable."""
    try:
        text = Path(path).read_text(errors='replace')
    except OSError:
        return {}
    out = {}
    for name, body in _BOUNDARY_ENTRY.findall(text):
        if name == 'FoamFile':
            continue
        entry = {}
        for line in body.split(';'):
            words = line.split(None, 1)
            if len(words) == 2:
                entry[words[0]] = words[1].strip()
        out[name] = entry
    return out


# FILM-F5: what the film surface BCs need on a mapped top (cylinder/0/film/U, p, T);
# filmSurfaceVelocity and mappedFilmPressure read the map (filmSurfaceVelocity
# FvPatchVectorField.C:103-105, mappedFilmPressureFvPatchScalarField.C:76-77), so they go
# on mappedFilmSurface only.  Every other film patch keeps FoamFlow's defaults; an empty
# top is written empty in every field (the constraint type).
# FILM-F7: per patch role, from the tutorials, for the roles FoamFlow offers the types of:
# * mappedFilmWall: rivuletBox/0/film/delta:41-55 (filmContactAngle, gravitational theta0 70
#   thetaAdv 90 thetaRec 50 gTheta 0.1), U:38-41 noSlip, p:37-40 zeroGradient, T:38-42
#   coupledTemperature (rivuletPanel/0/film/* the same).
# * mappedFilmSurface: rivuletBox/0/film/delta:57-60 zeroGradient, U:43-48
#   filmSurfaceVelocity Cs 0.005, p:42-46 mappedFilmPressure, T:44-48 coupledTemperature
#   (rivuletBox's `surface` is extruded as patch but is mappedFilmSurface when it runs,
#   Allrun:23-28).
# * filmWall (intrude): cylinder/0/film/delta:30-41 (filmContactAngle constant theta0 70),
#   U:32-35 noSlip, p:31-34 zeroGradient.
# A plain `patch` top runs in no tutorial (every surface value needs the map) and keeps
# FoamFlow's defaults, as do the sides (rivuletBox/0/film sides: U:33-36 noSlip,
# delta:36-39, p:32-35, T:33-36 zeroGradient -- the same values).
_ROLE_DEFAULTS = {
    'mappedFilmWall': {
        'delta': 'filmContactAngle', 'contactAngleModel': 'gravitational',
        'contactAngle': 70.0, 'advancingContactAngle': 90.0, 'recedingContactAngle': 50.0,
        'gTheta': 0.1, 'U': 'noSlip', 'p': 'zeroGradient', 'T': 'coupledTemperature'},
    'mappedFilmSurface': {
        'delta': 'zeroGradient', 'U': 'filmSurfaceVelocity', 'surfaceVelocityCs': 0.005,
        'p': 'mappedFilmPressure', 'T': 'coupledTemperature'},
    'filmWall': {
        'delta': 'constantContactAngle', 'contactAngle': 70.0, 'U': 'noSlip',
        'p': 'zeroGradient'},
}


# FILM-F7: the values a film patch has before anyone sets it (ModelsDB.getFilmBoundary's
# fallbacks, the same as _ensureFilmBoundaryNodes and the xsd defaults)
_UNSET_FILM_BOUNDARY = {
    'delta': 'zeroGradient', 'U': 'noSlip', 'p': 'zeroGradient', 'T': 'zeroGradient',
    'contactAngle': 90.0, 'contactAngleModel': 'constant', 'advancingContactAngle': 90.0,
    'recedingContactAngle': 90.0, 'gTheta': 0.1, 'surfaceVelocityCs': 0.0}


def isUntouchedFilmBoundary(film_bc):
    """FILM-F7: True when no film BC value of the patch differs from the unset defaults,
    so assigning the role defaults overwrites nothing the user set."""
    return all(film_bc.get(k, v) == v for k, v in _UNSET_FILM_BOUNDARY.items())


def filmPatchDefaults(case, film):
    """FILM-F5 / F7: {patch: film BC defaults} for the film region's patches after the run."""
    entries = boundaryEntries(Path(case) / 'constant' / film / mr.POLY_MESH / 'boundary')
    return {name: dict(_ROLE_DEFAULTS[e.get('type')]) for name, e in entries.items()
            if e.get('type') in _ROLE_DEFAULTS}


@dataclass
class ExtrudeRequest:
    case: Path
    sourceRegion: str
    filmRegion: str
    patches: tuple
    nLayers: object
    thickness: object
    # FILM-F1: the name an unnamed region (sourceRegion '') gets before the run; the start
    # time whose fields move with it (besides 0).  Ignored for a named-region case.
    primaryName: str = DEFAULT_PRIMARY_REGION
    startTime: str = '0'
    # FILM-F5: the created patches (createdPatchEntries); names / types per source patch
    direction: str = OUTWARD
    wallNames: dict = field(default_factory=dict)
    topTypes: dict = field(default_factory=dict)
    topNames: dict = field(default_factory=dict)

    def __post_init__(self):
        # FILM-F3: an empty name is the film region "film", as ExtrudeToRegionMeshDict
        # writes it (ModelsDB.getFilmParams defaults filmRegionName to film).
        self.filmRegion = (self.filmRegion or '').strip() or DEFAULT_FILM_REGION
        self.primaryName = (self.primaryName or '').strip() or DEFAULT_PRIMARY_REGION

    def argv(self):
        return mr.buildArgv(PROGRAM, self.case, (), False, self.sourceRegion or self.primaryName)


@dataclass
class ExtrudeResult:
    ok: bool = False
    status: str = ''           # 'ok' | 'refused' | 'failed' | 'cancelled' (FILM-F2, the dialog)
    message: str = ''
    returncode: int = None
    argv: list = field(default_factory=list)
    backupPath: Path = None
    log: str = ''


def _int(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _float(value):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def isUnnamedCase(request, regions):
    """FILM-F1: the case has one unnamed region (constant/polyMesh), to be named first."""
    return not (request.sourceRegion or '') and list(regions or []) == ['']


def refusal(request, regions, patchNames, checkName=True):
    """The user-presentable reason the run cannot start, or None.  ``regions`` are the
    project's regions, ``patchNames`` the patches of the source region.  ``checkName=False``
    leaves out the checks of the primary name an unnamed region gets (asked for later)."""
    case = Path(request.case)
    regions = list(regions or [])
    source = request.sourceRegion or ''
    film = (request.filmRegion or '').strip()
    if not regions:
        return 'No mesh is loaded. Load the mesh before creating the film region.'
    if isUnnamedCase(request, regions):
        # FILM-F1: the region is named before the run; the name rules are the film name's
        if not mr.polyMeshDir(case).is_dir():
            return 'No mesh is loaded: constant/polyMesh is missing.'
        name = request.primaryName
        if checkName and not _WORD.fullmatch(name):
            return 'Enter a primary region name (one word, no spaces).'
        if checkName and name == film:
            return ('The primary region and the film region need different names ("%s").'
                    % name)
        taken = [d for d in _namedRegionDirs(case, name, request.startTime) if os.path.lexists(d)]
        if checkName and taken:
            return ('%s already exists. Choose another primary region name.'
                    % Path(taken[0]).relative_to(case).as_posix())
        source, regions = name, []
    elif not source:
        return 'Choose the Primary Region the source patches belong to.'
    elif source not in regions:
        return ('Choose the Primary Region the source patches belong to ("%s" is not a region '
                'of this case).' % source)
    elif not mr.polyMeshDir(case, source).is_dir():
        return 'No mesh is loaded: constant/%s/polyMesh is missing.' % source
    if not request.patches:
        return 'Choose at least one source patch to extrude the film from.'
    missing = [p for p in request.patches if p not in set(patchNames or ())]
    if missing:
        return ('Source patch%s %s %s not in region "%s".'
                % ('es' if len(missing) > 1 else '', ', '.join('"%s"' % p for p in missing),
                   'are' if len(missing) > 1 else 'is', source))
    if not film or not _WORD.fullmatch(film):
        return 'Enter a film region name (one word, no spaces).'
    # FILM-F4: a constant/<film> folder of property files only is kept; extrudeToRegionMesh
    # writes polyMesh into it (extrudeToRegionMesh.C:1872).  A mesh there, a region of that
    # name, or a plain file / link in its place refuses the run.
    filmDir = case / 'constant' / film
    if (film in regions or os.path.lexists(filmDir / mr.POLY_MESH)
            or (os.path.lexists(filmDir) and (_isLink(filmDir) or not filmDir.is_dir()))):
        return 'The case already has a region "%s". Choose another film region name.' % film
    n = _int(request.nLayers)
    if n is None or n < 1:
        return 'The number of layers must be a whole number of at least 1.'
    t = _float(request.thickness)
    if t is None or not t > 0:
        return 'The film thickness must be greater than 0.'
    return _createdPatchRefusal(request, case, source)


def _createdPatchRefusal(request, case, source):
    """FILM-F5: names of the created patches are words, each used once (addPatch,
    extrudeToRegionMesh.C:149-173, merges a repeated name or stops on a type clash); into
    the primary region, each source patch is a mappedExtrudedWall whose neighbour is the
    film top (cylinder/system/fluid/blockMeshDict:102-107)."""
    film, patches = request.filmRegion, list(request.patches)
    walls = [request.wallNames.get(p) or defaultFilmWallName(film, source, p) for p in patches]
    tops = [request.topNames.get(p) or defaultTopName(p) for p in patches]
    for name in walls + tops:
        if not _WORD.fullmatch(name):
            return 'Created patch name "%s": enter one word, no spaces.' % name
    seen = set()
    for name in walls + tops:
        if name in seen:
            return ('Each created patch needs its own name: "%s" is used twice.' % name)
        seen.add(name)
    if request.direction != INTO_PRIMARY:
        return None
    # the source mesh is constant/polyMesh until an unnamed region is named
    bfile = mr.polyMeshDir(case, request.sourceRegion) / 'boundary'
    entries = boundaryEntries(bfile)
    for p, top in zip(patches, tops):
        e = entries.get(p, {})
        problem = None
        if e.get('type') != 'mappedExtrudedWall':
            problem = 'is of type %s, not mappedExtrudedWall' % (e.get('type') or 'unknown')
        elif e.get('neighbourRegion') != film:
            problem = 'needs neighbourRegion %s' % film
        elif e.get('neighbourPatch') != top:
            problem = 'needs neighbourPatch %s (the film top patch)' % top
        if problem:
            return ('Extruding into the primary region needs each source patch to be a '
                    'mappedExtrudedWall of the primary mesh mapped to the film top patch. '
                    'Source patch "%s" %s. Extrude outward instead, or set the patch in the '
                    'mesh.' % (p, problem))
    return None


def addRegionToRegionProperties(case, region):
    """Add ``region`` to the fluid list of constant/regionProperties when the file exists
    (FoamFlow's region loader reads only the regions it lists).  Returns True if written."""
    path = Path(case) / 'constant' / REGION_PROPERTIES
    if not path.is_file():
        return False
    from PyFoam.RunDictionary.ParsedParameterFile import ParsedParameterFile
    groups = list(ParsedParameterFile(str(path)).content['regions'])
    pairs = [(str(groups[i]), [str(r) for r in groups[i + 1]]) for i in range(0, len(groups) - 1, 2)]
    if not any(name == 'fluid' for name, _ in pairs):
        pairs.insert(0, ('fluid', []))
    pairs = [(name, members + [region] if name == 'fluid' and region not in members else members)
             for name, members in pairs]
    path.write_text(_regionPropertiesText(pairs))
    return True


def _regionPropertiesText(pairs):
    body = ''.join('    %-11s (%s)\n' % (name, ' '.join(members)) for name, members in pairs)
    return mr._FOAM_HEADER % REGION_PROPERTIES + 'regions\n(\n' + body + ');\n'


# --------------------------------------------------------------------------- FILM-F1

def _timeDirs(case, startTime='0'):
    names = ['0'] + ([startTime] if startTime and startTime != '0' else [])
    return [Path(case) / t for t in names]


def _namedRegionDirs(case, name, startTime='0'):
    """The folders the conversion creates for region ``name`` (FileSystem.initRegionDirs)."""
    case = Path(case)
    return ([case / 'constant' / name, case / 'system' / name]
            + [t / name for t in _timeDirs(case, startTime)])


def _isLink(path):
    p = Path(path)
    return p.is_symlink() or p.is_junction()


def _move(src, dst):
    os.rename(src, dst)   # never over an existing path: a taken name is refused first


def _removeCreated(path):
    """Remove a path this run created.  A link or junction inside is removed itself, never
    followed (lstat), so nothing outside what this run made is deleted."""
    p = Path(path)
    if _isLink(p):
        try:
            os.unlink(p)
        except OSError:
            os.rmdir(p)       # a directory junction / symlink on Windows
    elif p.is_dir():
        for child in p.iterdir():
            _removeCreated(child)
        p.rmdir()
    elif p.exists():
        p.unlink()


def convertToNamedRegion(case, name, startTime='0', journal=None):
    """FILM-F1: move the unnamed region's files into the named-region layout and write
    constant/regionProperties listing ``name``.  Every step is appended to ``journal`` so
    ``undoConversion`` can put the case back; a failure raises after the steps done so far."""
    case = Path(case)
    journal = [] if journal is None else journal

    def mkdir(d):
        if not os.path.lexists(d):
            if not os.path.lexists(d.parent):
                mkdir(d.parent)
            d.mkdir()
            journal.append(('made', d))

    def move(src, dst):
        _move(src, dst)
        journal.append(('moved', src, dst))

    constant, system = case / 'constant', case / 'system'
    mkdir(constant / name)
    for entry in sorted(constant.iterdir()):
        if entry.name not in _GLOBAL_CONSTANT and entry.name != name:
            move(entry, constant / name / entry.name)
    for t in _timeDirs(case, startTime):
        if t.is_dir() and not _isLink(t):
            mkdir(t / name)
            for entry in sorted(t.iterdir()):
                if entry.name not in _GLOBAL_TIME and entry.name != name:
                    move(entry, t / name / entry.name)
    mkdir(system / name)
    for f in _REGION_SYSTEM:
        if os.path.lexists(system / f):
            move(system / f, system / name / f)
    for f in _COPIED_SYSTEM:
        if (system / f).is_file():
            journal.append(('made', system / name / f))
            shutil.copy2(system / f, system / name / f)
    path = constant / REGION_PROPERTIES
    journal.append(('written', path, path.read_bytes() if path.is_file() else None))
    path.write_text(_regionPropertiesText([('fluid', [name]), ('solid', [])]))
    return journal


def undoConversion(journal):
    """Reverse ``convertToNamedRegion`` step by step, the last step first."""
    for op in reversed(journal):
        if op[0] == 'moved':
            if os.path.lexists(op[2]):
                os.rename(op[2], op[1])
        elif op[0] == 'made':
            if os.path.lexists(op[1]):
                _removeCreated(op[1])
        elif op[0] == 'written':
            if op[2] is None:
                if os.path.lexists(op[1]):
                    os.unlink(op[1])
            else:
                Path(op[1]).write_bytes(op[2])
    journal.clear()


def _tail(lines, n=TAIL_LINES):
    text = '\n'.join(lines).splitlines()
    return '\n'.join(text[-n:])


def _filmSnapshot(case, film):
    """FILM-F4: what constant/<film> held before the run (None: no folder): relative path ->
    bytes for a file, None for a folder or link."""
    root = Path(case) / 'constant' / film
    if not film or _isLink(root) or not root.is_dir():
        return None
    out = {}
    stack = [root]
    while stack:
        for p in stack.pop().iterdir():
            rel = p.relative_to(root).as_posix()
            if _isLink(p):
                out[rel] = None
            elif p.is_dir():
                out[rel] = None
                stack.append(p)
            else:
                out[rel] = p.read_bytes()
    return out


def _restoreFilm(case, film, before):
    """FILM-F4: remove what the run created in constant/<film> (the whole folder when it did
    not exist), put earlier files back byte for byte; links are never followed."""
    root = Path(case) / 'constant' / film
    if not film or not os.path.lexists(root):
        return
    if before is None:
        _removeCreated(root)
        return
    stack = [root]
    while stack:
        for p in stack.pop().iterdir():
            rel = p.relative_to(root).as_posix()
            if rel not in before:
                _removeCreated(p)
            elif not _isLink(p) and p.is_dir():
                stack.append(p)
            elif before[rel] is not None and p.read_bytes() != before[rel]:
                p.write_bytes(before[rel])
    for rel, data in before.items():
        if data is not None and not os.path.lexists(root / rel):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_bytes(data)


def _undo(case, request, backup, original, filmBefore=None):
    """Put the case back: the source polyMesh from the backup, what the run made of the film
    region away (FILM-F4: an earlier folder and its files stay), the backup itself removed (it
    was this run's)."""
    mesh = mr.polyMeshDir(case, request.sourceRegion)
    if backup is not None:
        if mr.treeHash(mesh) != original:
            mr.restoreBackup(case, backup, request.sourceRegion)
        shutil.rmtree(backup, ignore_errors=True)
    _restoreFilm(case, request.filmRegion.strip(), filmBefore)


async def runExtrude(request, regions, patchNames, runner=None, console=None, writeDict=None):
    """Refuse, or write the dict (``writeDict()``), back up, run, and on failure put the case
    back.  Never raises for an expected refusal or failure: the outcome is in the result."""
    runner = runner or mr.defaultRunner
    case = Path(request.case)
    res = ExtrudeResult(argv=request.argv())
    lines = []

    def emit(text):
        lines.append(text)
        if console is not None:
            console(text)

    reason = refusal(request, regions, patchNames)
    if reason:
        res.status, res.message = 'refused', reason
        emit(reason)
        res.log = '\n'.join(lines)
        return res

    journal = []
    if isUnnamedCase(request, regions):
        # FILM-F1: name the region first; from here on the run is the named-region run
        name = request.primaryName
        try:
            convertToNamedRegion(case, name, request.startTime, journal)
        except Exception as e:   # noqa: BLE001 - any step failing puts the case back
            undoConversion(journal)
            res.status = 'failed'
            res.message = ('The case could not be converted to the region "%s" (%s). The case was '
                           'left as it was.' % (name, e))
            emit(res.message)
            res.log = '\n'.join(lines)
            return res
        request.sourceRegion = name
        emit('Converted the case to the named region "%s": constant/%s -> constant/%s/%s, '
             'and constant/%s lists it.' % (name, mr.POLY_MESH, name, mr.POLY_MESH, REGION_PROPERTIES))
        dictPath = case / 'system' / name / 'extrudeToRegionMeshDict'
        journal.append(('written', dictPath, dictPath.read_bytes() if dictPath.is_file() else None))

    mesh = mr.polyMeshDir(case, request.sourceRegion)
    try:
        if writeDict is not None:
            writeDict()
        res.backupPath = mr.makeBackup(case, mr.EXISTING_NUMBERED, request.sourceRegion)
    except Exception as e:   # noqa: BLE001 - a dict or backup failure refuses the run
        undoConversion(journal)
        res.status, res.message = 'refused', str(e)
        emit(res.message)
        res.log = '\n'.join(lines)
        return res
    emit('Backup: constant/%s/%s -> %s' % (request.sourceRegion, mr.POLY_MESH, res.backupPath.name))
    original = mr.treeHash(mesh)
    filmBefore = _filmSnapshot(case, request.filmRegion.strip())   # FILM-F4

    out = []
    emit('$ ' + mr._shell(res.argv))
    try:
        rc = await mr._call(runner, res.argv, case, lambda t: (out.append(t), emit(t)))
        res.returncode = rc
        failure = None if rc in (0, None) else 'exited with code %s' % rc
    except Exception as e:   # noqa: BLE001 - cancelled / crashed utility
        failure = 'did not finish (%s)' % (e or type(e).__name__)
    film = request.filmRegion.strip()
    if failure is None and any('FOAM FATAL' in str(t) for t in out):
        failure = 'stopped with a FOAM FATAL ERROR'
    if failure is None and not (mr.polyMeshDir(case, film) / 'boundary').is_file():
        failure = 'finished but wrote no constant/%s/polyMesh' % film

    if failure:
        _undo(case, request, res.backupPath, original, filmBefore)
        undoConversion(journal)   # FILM-F1: the unnamed layout back (nothing for a named case)
        res.backupPath = None
        res.status = 'failed'
        res.message = ('%s %s. The case was left as it was.\nLast lines of the output:\n%s'
                       % (PROGRAM, failure, _tail(out)))
        emit('%s %s. The case was left as it was.' % (PROGRAM, failure))
        res.log = '\n'.join(lines)
        return res

    if addRegionToRegionProperties(case, film):
        emit('Added "%s" to constant/%s.' % (film, REGION_PROPERTIES))
    res.ok, res.status = True, 'ok'
    res.message = ('%s created the film region "%s". The source mesh before the run is kept in '
                   'constant/%s/%s.' % (PROGRAM, film, request.sourceRegion, res.backupPath.name))
    if journal:
        res.message = ('The case now has two regions: "%s" (the mesh moved from constant/%s to '
                       'constant/%s/%s) and the film. ' % (request.sourceRegion, mr.POLY_MESH,
                                                          request.sourceRegion, mr.POLY_MESH)
                       + res.message)
    emit(res.message)
    res.log = '\n'.join(lines)
    return res


# FILM-F8: mesh patch types that carry a map (mappedPatchBase); the DB stores the film ones
# as `patch`, so the boundary-condition choices read the type from the mesh file.
# OpenFOAM 13: mappedFilmWallPolyPatch.H:74, mappedFilmSurfacePolyPatch.H:75 (mapped);
# filmWallPolyPatch.H:56, filmSurfacePolyPatch.H:56 (not mapped).
MAPPED_PATCH_TYPES = ('mappedFilmWall', 'mappedFilmSurface', 'mappedWall', 'mappedExtrudedWall',
                      'mapped', 'mappedPatch', 'nonConformalMappedWall')


def meshPatchTypes(case, region):
    """{patch: type} from constant/<region>/polyMesh/boundary ({} when unreadable)."""
    entries = boundaryEntries(mr.polyMeshDir(Path(case), region or "") / 'boundary')
    return {name: e.get('type', '') for name, e in entries.items()}
