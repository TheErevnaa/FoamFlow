# -*- coding: utf-8 -*-
"""Scaffold -> OpenFOAM v13 sampling function object plan (Wave 4 SCF, SCF-13).

Seam S-COPY (API_CONTRACTS §3): the planner of
``view/results/workspace/surface_function_objects.py`` (0 cited, baseline
ce54139f) -- ``safeName`` :66, ``_f`` :71, ``_vec`` :75, ``_bool`` :79,
``_isoFieldFor`` :117, ``_diskPolyData`` :137, ``_spherePolyData`` :163,
``_parallelogramPolyData`` :174, ``_boundedPlanePolyData`` :185,
``functionObjectsFor`` :218, ``supportsFunctionObject`` :305 -- and
``view/results/scaffolds/surface_preview_controller.boundedPlanePolygon`` :47.
The view module imports two view helpers, so it cannot be imported here; the
parity test ``tests/test_w4_scf_api.py::test_fo_plan_matches_the_editor_planner``
pins ``view == service`` for every kind.  The integrator later re-points the
view at this module.

Pure: plans only.  Writing the plan into a case (controlDict, STL files,
UserFunctionObjectsDB) stays with the editor's ``addFunctionObject``.
"""
from __future__ import annotations

import math
import re

from ._geometry import unit

LIBS = ('"libsampling.so"',)
from foamflow.openfoam.function_objects.surface_options import SurfaceOptionsError, applySurfaceOptions  # noqa: E402
FIELD_LIBS = ('"libfieldFunctionObjects.so"',)


class UnsupportedSurface(ValueError):
    """The scaffold has no v13 sampling function object; the text says why."""


def safeName(name: str) -> str:
    text = re.sub(r'[^A-Za-z0-9_]', '_', str(name or 'surface'))
    return text if text[:1].isalpha() else 's_' + text


def _f(value) -> float:
    return float(str(value).strip())


def _vec(s, prefix) -> list:
    return [_f(getattr(s, prefix + a)) for a in 'XYZ']


def _bool(on: bool) -> str:
    return 'true' if on else 'false'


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


def _diskPolyData(s):
    from vtkmodules.vtkCommonTransforms import vtkTransform
    from vtkmodules.vtkFiltersGeneral import vtkTransformPolyDataFilter
    from vtkmodules.vtkFiltersSources import vtkDiskSource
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


def boundedPlanePolygon(origin, normal, box):
    """surface_preview_controller.boundedPlanePolygon :47: the plane clipped to the
    axis-aligned ``box`` (xmin, xmax, ymin, ymax, zmin, zmax)."""
    from vtkmodules.vtkCommonDataModel import vtkImageData, vtkPlane
    from vtkmodules.vtkFiltersCore import vtkCutter
    voxel = vtkImageData()
    voxel.SetDimensions(2, 2, 2)
    voxel.SetOrigin(box[0], box[2], box[4])
    voxel.SetSpacing(box[1] - box[0], box[3] - box[2], box[5] - box[4])
    plane = vtkPlane()
    plane.SetOrigin(*origin)
    plane.SetNormal(*normal)
    cutter = vtkCutter()
    cutter.SetInputData(voxel)
    cutter.SetCutFunction(plane)
    cutter.Update()
    return cutter.GetOutput()


def _boundedPlanePolyData(s):
    box = (_f(s.boundsMinX), _f(s.boundsMaxX), _f(s.boundsMinY), _f(s.boundsMaxY),
           _f(s.boundsMinZ), _f(s.boundsMaxZ))
    return boundedPlanePolygon(_vec(s, 'origin'), _vec(s, 'normal'), box)


def functionObjectsFor(scaffold, *, interpolate: bool = False, fields=None, options=None):
    """``(functions, geometry)`` for one scaffold (surface_function_objects :218).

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
    try:
        return applySurfaceOptions(functions, options), geometry
    except SurfaceOptionsError as e:  # R2-fix3 T GG-320
        raise UnsupportedSurface(str(e)) from None


def supportsFunctionObject(scaffold) -> bool:
    """GW.7 r3: every kind here has a v13 function object (points: probes, regions:
    volFieldValue); a region by expression is refused when it is written, with the reason."""
    return scaffold is not None



def _withLibraries(planned):
    """The point / region function objects with their ``libs`` (None kept), as the surfaces / sets ones carry them."""
    from foamflow.openfoam.function_objects.point_region_sampling import LIBRARIES
    return planned and {n: {'type': fo['type'], 'libs': [LIBRARIES[fo['type']]], **fo} for n, fo in planned.items()}
