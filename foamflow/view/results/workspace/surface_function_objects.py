#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Surfaces as OpenFOAM v13 function objects, plus the surface editor's saved state
(WP-B, Results overhaul; mockup ``surfEditor`` "Values on it" and "While editing").

``functionObjectsFor(scaffold)`` maps one scaffold to the v13 sampling function
object that writes field values on it at every write time:

=================  ============================================================
Plane              ``surfaces`` / ``cutPlane`` (planeType pointAndNormal);
                   a bounded plane is the clipped polygon as a ``triSurface``
Disk, Sphere,      ``surfaces`` / ``triSurface`` (source cells) over the shape,
Parallelogram      written to constant/geometry/<name>.stl
Iso-surface        ``surfaces`` / ``isoSurface`` (isoField, isoValues)
Iso-clip           ``surfaces`` / ``thresholdCellFaces`` (field, lowerLimit, upperLimit)
Boundary group     ``surfaces`` / ``patch`` (patches)
Line, Rake         ``sets`` / ``lineUniform`` (start, end, nPoints, axis distance)
Curve              ``sets`` / ``points`` (ordered yes) along the sampled curve
Point, Region      none (the mockup offers no function object for them)
=================  ============================================================

Keywords are the ones the v13 sources read (src/sampling: sampledSurfaces.C
``fields``/``interpolationScheme``/``surfaceFormat``; sampledCutPlane.H;
sampledIsoSurface.C ``isoField``/``isoValues``; sampledThresholdCellFaces.C
``field``/``lowerLimit``/``upperLimit``; sampledPatch.C ``patches``;
sampledTriSurface.C ``surface``/``source``; sampledSets.C ``setFormat``;
lineUniform.C ``start``/``end``/``nPoints``; points.C ``points``/``ordered``).
"Sample: Cell values" is ``interpolate false`` (sets: ``interpolationScheme cell``),
"Interpolated to points" is ``interpolate true`` (sets: ``cellPoint``).  A vector
field's magnitude or component is made by a companion ``mag`` (result ``mag(U)``)
or ``components`` (results ``Ux Uy Uz``) function object listed first.

Persistence: :class:`SurfaceEditorStore` keeps, per surface uuid, the editor's
method choice and inputs (so "From a patch" reopens as "From a patch"), the
While-editing toggles and the Sample choice, and the list of surfaces that write
a function object.  It is a JSON file in the project folder
(``surface_editor.json``), carried by Save As with the rest of the project.
The function objects themselves (name, type, entries) are stored in the
project's CoreDB (``UserFunctionObjectsDB``, origin 'surface', owner the
surface uuid) by ``addFunctionObject`` and removed by ``removeFunctionObject``;
``ControlDict.build`` merges them into ``functions``, so they survive every
regeneration of controlDict.  ``writeToCase`` also writes them into the case's
system/controlDict straight away.  ``runTimeFunctionObjects()`` rebuilds them
from the CURRENT scaffolds.
"""
from __future__ import annotations

import json
import logging
import math
import re
from pathlib import Path
from typing import Optional

from foamflow.base.field_files import fieldFiles, fieldName, readHead

logger = logging.getLogger(__name__)

STORE_NAME = 'surface_editor.json'
LIBS = ['"libsampling.so"']
FIELD_LIBS = ['"libfieldFunctionObjects.so"']


class UnsupportedSurface(ValueError):
    """The scaffold has no v13 sampling function object; the text says why."""


def safeName(name: str) -> str:
    text = re.sub(r'[^A-Za-z0-9_]', '_', str(name or 'surface'))
    return text if text[:1].isalpha() else 's_' + text


def _f(value) -> float:
    return float(str(value).strip())


def _vec(s, prefix) -> list[float]:
    return [_f(getattr(s, prefix + a)) for a in 'XYZ']


def _bool(on: bool) -> str:
    return 'true' if on else 'false'


# ------------------------------------------------------------------ fields
def caseFields(caseRoot, region: str = '') -> list[str]:
    """Names of the volume fields the case has: the latest time directory, else 0/
    (``<time>/<region>/`` for a region of a multi-region case, FA-A71-1)."""
    if caseRoot is None:
        return []
    root = Path(caseRoot)
    times = []
    try:
        for child in root.iterdir():
            if child.is_dir():
                try:
                    times.append((float(child.name), child))
                except ValueError:
                    continue
    except OSError:
        return []
    times.sort()
    pattern = re.compile(r'class\s+vol\w+Field\s*;')
    for _value, folder in reversed(times):
        names = []
        folder = folder / region if region else folder
        if not folder.is_dir():
            continue
        for file in fieldFiles(folder):   # FF-0809: name or name.gz, one per field
            try:
                head = readHead(file, 2048).decode('utf-8', 'replace')
            except (OSError, EOFError):
                continue
            if pattern.search(head):
                names.append(fieldName(file.name))
        if names:
            return names
    # FF-0809: an un-reconstructed parallel run writes its fields under processor0 only
    if (root / 'processor0').is_dir() and root.name != 'processor0':
        return caseFields(root / 'processor0', region)
    return []


def _isoFieldFor(field, component):
    """(field name the FO reads, companion function objects) for a scaffold field."""
    from foamflow.base.constants import FieldType, VectorComponent
    from foamflow.openfoam.solver_field import getSolverFieldName
    name = getSolverFieldName(field)
    if getattr(field, 'type', None) != FieldType.VECTOR:
        return name, {}
    if component in (None, VectorComponent.MAGNITUDE):
        return f'mag({name})', {f'mag_{safeName(name)}': {
            'type': 'mag', 'libs': list(FIELD_LIBS), 'field': name, 'executeControl': 'writeTime',
            'writeControl': 'none'}}
    axis = {VectorComponent.X: 'x', VectorComponent.Y: 'y', VectorComponent.Z: 'z'}.get(component)
    if axis is None:
        raise UnsupportedSurface(f'The component {component} cannot be sampled.')
    return name + axis, {f'components_{safeName(name)}': {
        'type': 'components', 'libs': list(FIELD_LIBS), 'field': name,
        'executeControl': 'writeTime', 'writeControl': 'none'}}


# ---------------------------------------------------------------- geometry
def _diskPolyData(s):
    from vtkmodules.vtkFiltersSources import vtkDiskSource
    from foamflow.view.results.workspace.surface_geometry import unit
    from vtkmodules.vtkCommonTransforms import vtkTransform
    from vtkmodules.vtkFiltersGeneral import vtkTransformPolyDataFilter
    source = vtkDiskSource()
    source.SetInnerRadius(_f(s.innerRadius))
    source.SetOuterRadius(_f(s.outerRadius))
    source.SetRadialResolution(max(1, int(s.radialSamples)))
    source.SetCircumferentialResolution(max(3, int(s.circumferentialSamples)))
    n = unit(_vec(s, 'normal'))
    transform = vtkTransform()
    transform.PostMultiply()
    axis = (-n[1], n[0], 0.0)
    if math.hypot(axis[0], axis[1]) > 1e-12:
        transform.RotateWXYZ(math.degrees(math.acos(max(-1.0, min(1.0, n[2])))), *axis)
    elif n[2] < 0:
        transform.RotateX(180)
    transform.Translate(*_vec(s, 'center'))
    f = vtkTransformPolyDataFilter()
    f.SetTransform(transform)
    f.SetInputConnection(source.GetOutputPort())
    f.Update()
    return f.GetOutput()


def _spherePolyData(s):
    from vtkmodules.vtkFiltersSources import vtkSphereSource
    source = vtkSphereSource()
    source.SetCenter(*_vec(s, 'center'))
    source.SetRadius(_f(s.radius))
    source.SetThetaResolution(max(4, int(s.longitudeSamples)))
    source.SetPhiResolution(max(4, int(s.latitudeSamples)))
    source.Update()
    return source.GetOutput()


def _parallelogramPolyData(s):
    from vtkmodules.vtkFiltersSources import vtkPlaneSource
    source = vtkPlaneSource()
    source.SetOrigin(*_vec(s, 'origin'))
    source.SetPoint1(*_vec(s, 'point1'))
    source.SetPoint2(*_vec(s, 'point2'))
    source.SetResolution(max(1, int(s.point1Samples)), max(1, int(s.point2Samples)))
    source.Update()
    return source.GetOutput()


def _boundedPlanePolyData(s):
    from foamflow.view.results.scaffolds.surface_preview_controller import boundedPlanePolygon
    box = (_f(s.boundsMinX), _f(s.boundsMaxX), _f(s.boundsMinY), _f(s.boundsMaxY),
           _f(s.boundsMinZ), _f(s.boundsMaxZ))
    return boundedPlanePolygon(_vec(s, 'origin'), _vec(s, 'normal'), box)


def geometryDir(caseRoot) -> Path:
    """v13 ``searchableSurface::geometryDir``: constant/geometry, unless only
    constant/triSurface exists."""
    constant = Path(caseRoot) / 'constant'
    if not (constant / 'geometry').is_dir() and (constant / 'triSurface').is_dir():
        return constant / 'triSurface'
    return constant / 'geometry'


def writeStl(polyData, path: Path) -> Path:
    from vtkmodules.vtkFiltersCore import vtkTriangleFilter
    from vtkmodules.vtkIOGeometry import vtkSTLWriter
    tri = vtkTriangleFilter()
    tri.SetInputData(polyData)
    tri.Update()
    path.parent.mkdir(parents=True, exist_ok=True)
    writer = vtkSTLWriter()
    writer.SetFileName(str(path))
    writer.SetInputData(tri.GetOutput())
    writer.SetFileTypeToASCII()
    if not writer.Write():
        raise OSError(f'Could not write {path}')
    return path


# ----------------------------------------------------------------- builder
def functionObjectsFor(scaffold, *, interpolate: bool = False, fields=None, options=None):
    """``(functions, geometry)`` for one scaffold.

    functions  {name: v13 function-object dict}, companions first.
    geometry   {stl file name: vtkPolyData} the triSurface entries read.
    Raises UnsupportedSurface when v13 has no sampling function object for it."""
    from foamflow.base.scaffold.boundary_scaffold import BoundaryScaffold
    from foamflow.base.scaffold.curve_scaffold import CurveScaffold
    from foamflow.base.scaffold.disk_scaffold import DiskScaffold
    from foamflow.base.scaffold.iso_clip import IsoClipScaffold
    from foamflow.base.scaffold.iso_surface import IsoSurface
    from foamflow.base.scaffold.line_scaffold import LineScaffold
    from foamflow.base.scaffold.parallelogram import Parallelogram
    from foamflow.base.scaffold.plane_scaffold import PlaneScaffold
    from foamflow.base.scaffold.sphere_scaffold import SphereScaffold

    key = safeName(scaffold.name)
    fieldList = list(fields) if fields else ['U', 'p']
    companions: dict = {}
    geometry: dict = {}
    surface = None
    sample = None

    if isinstance(scaffold, PlaneScaffold):
        if scaffold.bounded:
            geometry[f'{key}.stl'] = _boundedPlanePolyData(scaffold)
            surface = {'type': 'triSurface', 'surface': f'"{key}.stl"', 'source': 'cells'}
        else:
            surface = {'type': 'cutPlane', 'planeType': 'pointAndNormal',
                       'point': _vec(scaffold, 'origin'), 'normal': _vec(scaffold, 'normal')}
    elif isinstance(scaffold, DiskScaffold):
        geometry[f'{key}.stl'] = _diskPolyData(scaffold)
        surface = {'type': 'triSurface', 'surface': f'"{key}.stl"', 'source': 'cells'}
    elif isinstance(scaffold, SphereScaffold):
        geometry[f'{key}.stl'] = _spherePolyData(scaffold)
        surface = {'type': 'triSurface', 'surface': f'"{key}.stl"', 'source': 'cells'}
    elif isinstance(scaffold, Parallelogram):
        geometry[f'{key}.stl'] = _parallelogramPolyData(scaffold)
        surface = {'type': 'triSurface', 'surface': f'"{key}.stl"', 'source': 'cells'}
    elif isinstance(scaffold, IsoSurface):
        values = [_f(v) for v in str(scaffold.isoValues).split()]
        if values:   # FA-RR4-3: the surfaces the display draws (surfacePerValue x spacing)
            values = [_f(v) for v in scaffold._getValues()]
        if not values:
            raise UnsupportedSurface('The iso-surface has no value.')
        isoField, companions = _isoFieldFor(scaffold.field, scaffold.fieldComponent)
        surface = {'type': 'isoSurface', 'isoField': isoField, 'isoValues': values}
    elif isinstance(scaffold, IsoClipScaffold):
        field, companions = _isoFieldFor(scaffold.field, scaffold.fieldComponent)
        surface = {'type': 'thresholdCellFaces', 'field': field,
                   'lowerLimit': _f(scaffold.minValue), 'upperLimit': _f(scaffold.maxValue)}
    elif isinstance(scaffold, BoundaryScaffold):
        from foamflow.coredb.boundary_db import BoundaryDB
        patches = [BoundaryDB.getBoundaryName(b) for b in scaffold.boundaries]
        if not patches:
            raise UnsupportedSurface('The boundary group has no patches.')
        surface = {'type': 'patch', 'patches': patches}
    elif isinstance(scaffold, LineScaffold):        # Rake subclasses Line
        sample = {'type': 'lineUniform', 'axis': 'distance',
                  'start': _vec(scaffold, 'point1'), 'end': _vec(scaffold, 'point2'),
                  'nPoints': int(scaffold.numberOfSamples)}
    elif isinstance(scaffold, CurveScaffold):
        if scaffold.method == 'edge':
            raise UnsupportedSurface('A feature edge is found from the mesh at display time; '
                                     'it has no fixed points to sample during the run.')
        curve = scaffold.buildCurve(None)
        points = [list(curve.GetPoint(i)) for i in range(curve.GetNumberOfPoints())]
        if len(points) < 2:
            raise UnsupportedSurface('The curve has fewer than two points.')
        sample = {'type': 'points', 'axis': 'distance', 'ordered': 'yes', 'points': points}
    else:
        # GW.7 r3: a point is sampled by v13 `probes`, a cell region reduced by `volFieldValue`
        from foamflow.openfoam.function_objects.point_region_sampling import (
            PointRegionRefusal, pointRegionFunctions)
        try:
            planned = _withLibraries(pointRegionFunctions(scaffold, key, fieldList, interpolate))
        except PointRegionRefusal as e:
            raise UnsupportedSurface(str(e)) from None
        if planned is None:
            raise UnsupportedSurface('This surface has no v13 sampling function object.')
        planned.update(companions)
        from foamflow.openfoam.function_objects.surface_options import (
            SurfaceOptionsError, applySurfaceOptions)
        try:
            return applySurfaceOptions(planned, options), geometry
        except SurfaceOptionsError as e:
            raise UnsupportedSurface(str(e)) from None

    functions = dict(companions)
    if surface is not None:
        surface['interpolate'] = _bool(interpolate)
        functions[f'{key}_surfaces'] = {
            'type': 'surfaces', 'libs': list(LIBS), 'writeControl': 'writeTime',
            'surfaceFormat': 'vtk', 'interpolationScheme': 'cellPoint',
            'fields': fieldList, 'surfaces': {key: surface}}
    else:
        functions[f'{key}_sets'] = {
            'type': 'sets', 'libs': list(LIBS), 'writeControl': 'writeTime',
            'setFormat': 'raw', 'interpolationScheme': 'cellPoint' if interpolate else 'cell',
            'fields': fieldList, 'sets': {key: sample}}
    from foamflow.openfoam.function_objects.surface_options import applySurfaceOptions
    return applySurfaceOptions(functions, options), geometry  # R2-fix3 T GG-320/GG-416


def supportsFunctionObject(scaffold) -> bool:
    """GW.7 r3: every kind here has a v13 function object (points: probes, regions:
    volFieldValue); a region by expression is refused when it is written, with the reason."""
    return scaffold is not None


# ------------------------------------------------------------------- store
class SurfaceEditorStore:
    """JSON file of per-surface editor state and requested function objects.
    ``path`` None keeps it in memory (no project open)."""

    def __init__(self, path: Optional[Path] = None):
        self._path = Path(path) if path is not None else None
        self._data = {'version': 1, 'surfaces': {}, 'functionObjects': {}}
        if self._path is not None and self._path.is_file():
            try:
                loaded = json.loads(self._path.read_text(encoding='utf-8'))
                if isinstance(loaded, dict):
                    self._data['surfaces'].update(loaded.get('surfaces') or {})
                    self._data['functionObjects'].update(loaded.get('functionObjects') or {})
            except (OSError, ValueError):
                logger.warning('surface editor store: %s unreadable; starting empty', self._path)

    @property
    def path(self) -> Optional[Path]:
        return self._path

    def _save(self):
        if self._path is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix('.tmp')
            tmp.write_text(json.dumps(self._data, indent=1, sort_keys=True), encoding='utf-8')
            tmp.replace(self._path)
        except OSError:
            logger.exception('surface editor store: could not write %s', self._path)

    def prefs(self, uuid) -> dict:
        return dict(self._data['surfaces'].get(str(uuid)) or {})

    def setPrefs(self, uuid, prefs: dict):
        self._data['surfaces'][str(uuid)] = dict(prefs)
        self._save()

    def functionObject(self, uuid) -> Optional[dict]:
        """The surface's requested function object, or None.  With a project open
        the project's CoreDB decides (``UserFunctionObjectsDB``: nothing stored is
        None, whatever this file says); the file is the answer only without one."""
        entry = self._data['functionObjects'].get(str(uuid))
        stored = _projectEntry(uuid)
        if stored is _NO_PROJECT:
            return dict(entry) if entry else None
        if stored is None:
            return None
        return {**(entry or {}), **stored}

    def functionObjects(self) -> dict:
        return {k: dict(v) for k, v in self._data['functionObjects'].items()}

    def setFunctionObject(self, uuid, entry: dict):
        self._data['functionObjects'][str(uuid)] = dict(entry)
        self._save()

    def removeFunctionObject(self, uuid) -> Optional[dict]:
        entry = self._data['functionObjects'].pop(str(uuid), None)
        self._save()
        return entry

    def forget(self, uuid):
        self._data['surfaces'].pop(str(uuid), None)
        self._data['functionObjects'].pop(str(uuid), None)
        self._save()


_stores: dict = {}


def store() -> SurfaceEditorStore:
    """The store of the open project (one per project folder), else an in-memory one."""
    path = None
    try:
        from foamflow.coredb.project import Project
        if Project.loaded():
            path = Path(Project.instance().path) / STORE_NAME
    except Exception:
        logger.debug('surface editor store: no project', exc_info=True)
    key = str(path)
    if key not in _stores:
        _stores[key] = SurfaceEditorStore(path)
    return _stores[key]


def _caseRoot():
    try:
        from foamflow.openfoam.file_system import FileSystem
        return FileSystem.caseRoot()
    except Exception:
        return None


# ---------------------------------------------------------------- the case
def _controlDict(caseRoot) -> Optional[Path]:
    if caseRoot is None:
        return None
    path = Path(caseRoot) / 'system' / 'controlDict'
    return path if path.is_file() else None


def writeToCase(caseRoot, functions: dict, geometry: dict, remove=(), keep=()) -> bool:
    """Write ``geometry`` STLs and merge ``functions`` into system/controlDict's
    ``functions`` (dropping the names in ``remove`` first, except those in
    ``keep``).  A name holding a different entry (a function object FoamFlow
    generates) is never overwritten: the entry goes to ``<name>_user``, by the
    rule ``ControlDict.build`` uses (``user_function_objects.mergeIntoCase``).
    False when the case has no controlDict yet (the entries are then written with
    the case)."""
    return writeToCaseNamed(caseRoot, functions, geometry, remove, keep) is not None


def writeToCaseNamed(caseRoot, functions: dict, geometry: dict, remove=(), keep=(),
                     shared=None):
    """``writeToCase``, returning {name: name written in the case file}, or None
    when the case has no controlDict.  ``shared`` (a dict, filled in): the names
    that went onto an entry already there (a companion computing the same field)."""
    if caseRoot is None:
        return None
    for fileName, polyData in (geometry or {}).items():
        writeStl(polyData, geometryPath(caseRoot, fileName))
    path = _controlDict(caseRoot)
    if path is None:
        return None
    from PyFoam.RunDictionary.ParsedParameterFile import ParsedParameterFile
    from foamflow.openfoam.system.user_function_objects import mergeIntoCase
    parsed = ParsedParameterFile(str(path))
    content = parsed.content
    if 'functions' not in content or not hasattr(content['functions'], 'keys'):
        content['functions'] = {}
    written = mergeIntoCase(content['functions'], functions, remove=remove, keep=keep,
                            shared=shared)
    parsed.writeFile()
    return written


def _fieldsFor(caseRoot):
    return caseFields(caseRoot) or ['U', 'p']


def geometryPath(caseRoot, fileName: str) -> Path:
    """Where a geometry STL goes: ``<region>/<file>`` (from ``caseFunctionObjects``)
    is the region's own geometry directory, which a function object with
    ``region`` reads (sampledTriSurface.C:159-168: the IOobject is registered
    on the region mesh, so constant/<region>/geometry). The folder name comes from the
    case-level constant/ (searchableSurface.C:90-117 geometryDir(time))."""
    region, _sep, name = str(fileName).rpartition('/')
    if not region:
        return geometryDir(caseRoot) / name
    return Path(caseRoot) / 'constant' / region / geometryDir(caseRoot).name / name


def caseRegions() -> list[str]:
    """Named regions of the open project; [] on a single-region case."""
    try:
        from foamflow.services.results_api import plots as api_plots
        return [r for r in api_plots.case_regions() if r]
    except Exception:   # noqa: BLE001 - no project: single region
        logger.debug('surface function object: regions not read', exc_info=True)
        return []


def _sourceField(scaffold):
    field = getattr(scaffold, 'field', None)
    if field is None:
        return None
    try:
        from foamflow.openfoam.solver_field import getSolverFieldName
        return getSolverFieldName(field)
    except Exception:   # noqa: BLE001
        return None


def caseFunctionObjects(scaffold, caseRoot, *, interpolate: bool = False, options=None,
                        regions=None):
    """``functionObjectsFor`` on the case: one set of function objects per region.

    FA-A71-1: OpenFOAM 13 looks a function object's mesh up by ``region``
    (regionFunctionObject.C:52-55, default region0), which a multi-region case
    does not have.  On such a case every region gets its own entries (names
    suffixed ``_<region>``, ``region <name>;`` in each, companions included),
    sampling the fields of ``<time>/<region>/``; a region without the fields
    an iso-surface or iso-clip needs is left out."""
    regions = caseRegions() if regions is None else [r for r in regions if r]
    if not regions:
        return functionObjectsFor(scaffold, interpolate=interpolate,
                                  fields=_fieldsFor(caseRoot), options=options)
    functions, geometry = {}, {}
    source = _sourceField(scaffold)
    for region in regions:
        fields = caseFields(caseRoot, region)
        if not fields or (source is not None and source not in fields):
            continue
        fos, geo = functionObjectsFor(scaffold, interpolate=interpolate, fields=fields,
                                      options=options)
        suffix = safeName(region)
        for name, fo in fos.items():
            fo = dict(fo)
            fo['region'] = region
            functions[f'{name}_{suffix}'] = fo
        for fileName, polyData in geo.items():
            geometry[f'{region}/{fileName}'] = polyData
    if not functions:
        raise UnsupportedSurface('No region of the case has the fields this surface samples.')
    return functions, geometry


def addFunctionObject(scaffold, interpolate: bool, caseRoot=None, theStore=None, options=None) -> list[str]:
    """Request (or refresh) the function object of ``scaffold``: store it and write it
    to the case.  Returns the function-object names."""
    theStore = theStore or store()
    caseRoot = caseRoot if caseRoot is not None else _caseRoot()
    functions, geometry = caseFunctionObjects(scaffold, caseRoot, interpolate=interpolate,
                                              options=options)  # FA-A71-1: per region
    stale = _caseNames(scaffold.uuid, theStore)
    shared = {}
    try:
        written = writeToCaseNamed(caseRoot, functions, geometry, remove=sorted(stale),
                                   keep=_otherCaseNames(scaffold.uuid, theStore), shared=shared)
    except Exception:
        logger.exception('surface function object: could not write the case file')
        raise
    written = written or {}
    _db().setOwnerFunctionObjects('surface', scaffold.uuid, functions, caseNames=written,
                                  shared=shared)
    theStore.setFunctionObject(scaffold.uuid, {
        'names': list(functions), 'interpolate': bool(interpolate), 'name': scaffold.name,
        'options': dict(options or {}),
        'caseNames': [written.get(n, n) for n in functions if n not in shared],
        'shared': sorted(set(shared.values()))})
    return list(functions)


def removeFunctionObject(uuid, caseRoot=None, theStore=None) -> bool:
    theStore = theStore or store()
    caseNames = _caseNames(uuid, theStore)
    keep = _otherCaseNames(uuid, theStore)
    entry = theStore.removeFunctionObject(uuid) or {}
    removed = _db().removeOwner(uuid)
    if not entry and not removed:
        return False
    caseRoot = caseRoot if caseRoot is not None else _caseRoot()
    try:
        writeToCase(caseRoot, {}, {}, remove=sorted(caseNames), keep=keep)
    except Exception:
        logger.exception('surface function object: could not update the case file')
        return False   # FA-A66-2: the controlDict still has it
    return True


def runTimeFunctionObjects(caseRoot=None, theStore=None) -> dict:
    """Every requested surface function object, rebuilt from the current scaffolds
    (geometry STLs rewritten).  For the controlDict writer to merge into
    ``functions``; a surface that no longer exists or no longer maps is skipped."""
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    theStore = theStore or store()
    caseRoot = caseRoot if caseRoot is not None else _caseRoot()
    out = {}
    for uuid, entry in theStore.functionObjects().items():
        scaffold = ScaffoldsDB().findScaffold(uuid)
        if scaffold is None:
            continue
        try:
            functions, geometry = caseFunctionObjects(
                scaffold, caseRoot, interpolate=bool(entry.get('interpolate')),
                options=entry.get('options') or None)
            if caseRoot is not None:
                for fileName, polyData in geometry.items():
                    writeStl(polyData, geometryPath(caseRoot, fileName))
        except Exception:
            logger.warning('surface function object for %s skipped', uuid, exc_info=True)
            continue
        out.update(functions)
    return out


# ------------------------------------------------------------- the project
def _db():
    from foamflow.coredb.user_function_objects_db import UserFunctionObjectsDB
    return UserFunctionObjectsDB


def _storedNames(uuid) -> list[str]:
    try:
        return _db().names(str(uuid))
    except Exception:
        logger.debug('surface function object: stored names unreadable', exc_info=True)
        return []


_NO_PROJECT = object()


def _projectEntry(uuid):
    """The CoreDB view of a surface's function object: ``_NO_PROJECT`` with no
    CoreDB loaded, None when nothing is stored, else {'names', 'caseNames',
    'interpolate'} (interpolate read back from the stored entries)."""
    from foamflow.coredb import coredb
    if not coredb.loaded():
        return _NO_PROJECT
    try:
        stored = _db().functionObjects(owner=str(uuid))
    except Exception:
        logger.warning('surface function object: the project store is unreadable', exc_info=True)
        return _NO_PROJECT
    if not stored:
        return None
    interpolate = False
    for fo in stored:
        if fo.type == 'sets':
            interpolate = fo.entries.get('interpolationScheme') == 'cellPoint'
        elif fo.type == 'surfaces':
            interpolate = any(str(s.get('interpolate')) == 'true'
                              for s in (fo.entries.get('surfaces') or {}).values()
                              if isinstance(s, dict))
    return {'names': [fo.name for fo in stored],
            'caseNames': [fo.caseName or fo.name for fo in stored if not fo.sharedWith],
            'interpolate': interpolate}


def _caseNames(uuid, theStore) -> set:
    """The names this surface's function objects were written under in the case file."""
    names = set()
    entry = theStore._data['functionObjects'].get(str(uuid)) or {}
    names.update(entry['caseNames'] if 'caseNames' in entry else entry.get('names') or ())
    try:
        names.update(_db().caseNames(str(uuid)))
    except Exception:
        if _projectLoaded():   # FA-A66-2: a project that cannot be read is an error
            raise
        logger.debug('surface function object: stored case names unreadable', exc_info=True)
    return names


def _otherCaseNames(uuid, theStore) -> set:
    """Case-file names other surfaces / plots still use (a shared companion stays)."""
    names = set()
    for other, entry in theStore._data['functionObjects'].items():
        if other != str(uuid):
            names.update(entry['caseNames'] if 'caseNames' in entry else entry.get('names') or ())
            names.update(entry.get('shared') or ())
    try:
        names.update(_db().otherCaseNames(str(uuid)))
    except Exception:
        if _projectLoaded():   # FA-A66-2
            raise
        logger.debug('surface function object: other case names unreadable', exc_info=True)
    return names


def _projectLoaded() -> bool:
    from foamflow.coredb import coredb
    return bool(coredb.loaded())


def _withLibraries(planned):
    from foamflow.services.results_api._fo_plan import _withLibraries as withLibraries
    return withLibraries(planned)
