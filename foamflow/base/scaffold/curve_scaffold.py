#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Curve scaffold (WP-40, N-24): a polyline, spline, arc or patch feature edge.

Methods (mockup ``SM.curve``): ``spline`` and ``poly`` through the typed
points, ``arc`` through three points, and ``edge`` (feature edges of a named
patch above a feature angle).  The data set is a vtkPolyData of line cells
probed onto the mesh, so every field is available along the curve.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from uuid import UUID

from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkMultiBlockDataSet, vtkPolyData, vtkPolyLine
from vtkmodules.vtkFiltersCore import vtkProbeFilter
from vtkmodules.vtkFiltersGeneral import vtkSplineFilter
from vtkmodules.vtkFiltersCore import vtkFeatureEdges
from vtkmodules.vtkFiltersGeometry import vtkDataSetSurfaceFilter

from foamflow.base.scaffold.scaffold import Scaffold
from foamflow.base.scaffold.surface_kinds import ensureContainer, findNamedDataSet, parsePoints
from foamflow.coredb import coredb
from foamflow.coredb.libdb import E, nsmap
from foamflow_core.openfoam.polymesh import collectInternalMesh
from foamflow_core.vtk_threads import vtk_run_in_thread

CURVE_METHODS = ('spline', 'poly', 'arc', 'edge')
CONTAINER = 'curveScaffolds'
MIN_POINTS = {'spline': 3, 'poly': 2, 'arc': 3}


def arcPoints(p1, p2, p3, samples: int) -> list[tuple[float, float, float]]:
    """Points along the circular arc p1 -> p2 -> p3 (p2 lies on the arc).

    Raises ValueError when the three points are collinear or coincident.
    """
    import numpy as np
    a, b, c = (np.array(p, dtype=float) for p in (p1, p2, p3))
    ab, ac = b - a, c - a
    n = np.cross(ab, ac)
    n2 = float(np.dot(n, n))
    if n2 <= 1e-24 * max(1.0, float(np.dot(ab, ab)) * float(np.dot(ac, ac))):
        raise ValueError('The three arc points must not be collinear or coincident.')
    centre = a + (np.cross(n, ab) * float(np.dot(ac, ac)) + np.cross(ac, n) * float(np.dot(ab, ab))) / (2.0 * n2)
    r = np.linalg.norm(a - centre)
    u = (a - centre) / r
    w = n / math.sqrt(n2)
    v = np.cross(w, u)

    def angle(p):
        d = p - centre
        return math.atan2(float(np.dot(d, v)), float(np.dot(d, u)))

    ab_ang, cb_ang = angle(b), angle(c)
    two_pi = 2.0 * math.pi
    ab_ang %= two_pi
    cb_ang %= two_pi
    # Sweep counter-clockwise from a (angle 0); if b is not reached before c, go clockwise.
    total = cb_ang if ab_ang <= cb_ang else cb_ang - two_pi
    out = []
    for i in range(max(2, samples) + 1):
        t = total * i / max(2, samples)
        p = centre + r * (math.cos(t) * u + math.sin(t) * v)
        out.append((float(p[0]), float(p[1]), float(p[2])))
    return out


def _polyline(points) -> vtkPolyData:
    pts = vtkPoints()
    for p in points:
        pts.InsertNextPoint(*p)
    line = vtkPolyLine()
    line.GetPointIds().SetNumberOfIds(len(points))
    for i in range(len(points)):
        line.GetPointIds().SetId(i, i)
    cells = vtkCellArray()
    cells.InsertNextCell(line)
    poly = vtkPolyData()
    poly.SetPoints(pts)
    poly.SetLines(cells)
    return poly


@dataclass
class CurveScaffold(Scaffold):
    method: str = 'spline'
    points: str = '0 0 0; 1 0 0; 2 0 0'
    numberOfSamples: int = 100
    patch: str = ''
    featureAngle: str = '30'

    @classmethod
    def parseScaffolds(cls) -> dict[UUID, Scaffold]:
        scaffolds: dict[UUID, Scaffold] = {}
        for e in coredb.CoreDB().getElements(Scaffold.SCAFFOLDS_PATH + f'/{CONTAINER}/curveScaffold'):
            s = CurveScaffold.fromElement(e)
            scaffolds[s.uuid] = s
        return scaffolds

    @classmethod
    def fromElement(cls, e):
        def t(path):
            return e.find(path, namespaces=nsmap).text or ''
        return CurveScaffold(uuid=UUID(t('uuid')), name=t('name'), method=t('method'),
                             points=t('points'), numberOfSamples=int(t('numberOfSamples')),
                             patch=t('patch'), featureAngle=t('featureAngle'))

    def toElement(self):
        return E('curveScaffold',
                 E('uuid', str(self.uuid)),
                 E('name', self.name),
                 E('method', self.method),
                 E('points', self.points),
                 E('numberOfSamples', str(self.numberOfSamples)),
                 E('patch', self.patch),
                 E('featureAngle', self.featureAngle))

    def xpath(self):
        return f'/curveScaffold[uuid="{str(self.uuid)}"]'

    def addElement(self):
        ensureContainer(Scaffold.SCAFFOLDS_PATH, CONTAINER)
        coredb.CoreDB().addElement(Scaffold.SCAFFOLDS_PATH + f'/{CONTAINER}', self.toElement())

    def removeElement(self):
        coredb.CoreDB().removeElement(Scaffold.SCAFFOLDS_PATH + f'/{CONTAINER}' + self.xpath())

    def validationErrors(self) -> list[str]:
        errors: list[str] = []
        if self.method not in CURVE_METHODS:
            return [f'Unknown curve method "{self.method}".']
        try:
            samples = int(self.numberOfSamples)
        except (TypeError, ValueError):
            samples = 0
        if samples < 2:
            errors.append('Number of samples must be a whole number of at least 2.')
        if self.method == 'edge':
            if not self.patch.strip():
                errors.append('Enter the patch name.')
            try:
                if not 0.0 <= float(self.featureAngle) <= 180.0:
                    raise ValueError
            except ValueError:
                errors.append('Feature angle must be a number between 0 and 180.')
            return errors
        try:
            pts = parsePoints(self.points)
        except ValueError as e:
            return errors + [str(e)]
        need = MIN_POINTS[self.method]
        if len(pts) < need or (self.method == 'arc' and len(pts) != 3):
            errors.append(f'A {self.method} needs {"exactly 3" if self.method == "arc" else f"at least {need}"} points.')
        elif self.method == 'arc':
            try:
                arcPoints(*pts, 4)
            except ValueError as e:
                errors.append(str(e))
        elif len(set(pts)) < 2:
            errors.append('The points must not all coincide.')
        return errors

    def buildCurve(self, mBlock=None) -> vtkPolyData:
        """The bare curve (line cells, no fields)."""
        errors = self.validationErrors()
        if errors:
            raise ValueError('\n'.join(errors))
        samples = int(self.numberOfSamples)
        if self.method == 'edge':
            patch = findNamedDataSet(mBlock, self.patch.strip()) if mBlock is not None else None
            if patch is None:
                raise ValueError(f'Patch "{self.patch}" is not in the loaded mesh.')
            surface = vtkDataSetSurfaceFilter()
            surface.SetInputData(patch)
            edges = vtkFeatureEdges()
            edges.SetInputConnection(surface.GetOutputPort())
            edges.BoundaryEdgesOn()
            edges.FeatureEdgesOn()
            edges.NonManifoldEdgesOff()
            edges.ManifoldEdgesOff()
            edges.SetFeatureAngle(float(self.featureAngle))
            edges.Update()
            return edges.GetOutput()
        pts = parsePoints(self.points)
        if self.method == 'poly':
            return _polyline(pts)
        if self.method == 'arc':
            return _polyline(arcPoints(*pts, samples))
        spline = vtkSplineFilter()
        spline.SetInputData(_polyline(pts))
        spline.SetSubdivideToSpecified()
        spline.SetNumberOfSubdivisions(samples)
        spline.Update()
        return spline.GetOutput()

    async def getDataSet(self, mBlock: vtkMultiBlockDataSet) -> vtkPolyData:
        curve = await vtk_run_in_thread(self.buildCurve, mBlock)  # P3 G-15
        mesh = await collectInternalMesh(mBlock)

        probe = vtkProbeFilter()
        probe.SetInputData(curve)
        probe.SetSourceData(mesh)
        probe.PassPointArraysOn()
        probe.PassFieldArraysOn()

        await vtk_run_in_thread(probe.Update)
        return probe.GetOutput()
