#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Curve scaffold (WP-40, N-24): a polyline, spline, arc or patch feature edge.

Methods (mockup ``SM.curve``): ``spline`` and ``poly`` through the typed
points, ``arc`` through three points, and ``edge`` (feature edges of a named
patch above a feature angle).  The data set is a vtkPolyData of line cells
probed onto the mesh, so every field is available along the curve.
"""
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from vtkmodules.vtkCommonDataModel import vtkMultiBlockDataSet, vtkPolyData

from foamflow.base.scaffold.scaffold import Scaffold
from foamflow.base.scaffold.surface_kinds import ensureContainer, parsePoints
from foamflow.coredb import coredb
from foamflow.coredb.libdb import E, nsmap
from foamflow.volume_ops import scaffold_ops

CURVE_METHODS = ('spline', 'poly', 'arc', 'edge')
CONTAINER = 'curveScaffolds'
MIN_POINTS = {'spline': 3, 'poly': 2, 'arc': 3}


# R11.14 A2.4 P2: the geometry helpers live in volume_ops.scaffold_ops.
arcPoints = scaffold_ops.arcPoints
_polyline = scaffold_ops.polyline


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

    def requestParams(self) -> dict:
        """The plain inputs of ``scaffold.probe`` with shape 'curve' (R11.14 A2.4 P2)."""
        params = {'shape': 'curve', 'method': self.method, 'samples': int(self.numberOfSamples)}
        if self.method == 'edge':
            params['patch'] = self.patch.strip()
            params['featureAngle'] = float(self.featureAngle)
        else:
            params['points'] = [list(p) for p in parsePoints(self.points)]
        return params

    def buildCurve(self, mBlock=None) -> vtkPolyData:
        """The bare curve (line cells, no fields) (``scaffold_ops.curveLine``)."""
        errors = self.validationErrors()
        if errors:
            raise ValueError('\n'.join(errors))
        patch = None
        if self.method == 'edge' and mBlock is not None:
            patch = scaffold_ops.findNamed(mBlock, self.patch.strip())
        return scaffold_ops.curveLine(self.requestParams(), patch)

    async def getDataSet(self, mBlock: vtkMultiBlockDataSet) -> vtkPolyData:
        errors = self.validationErrors()
        if errors:
            raise ValueError('\n'.join(errors))
        # R11.14 A2.4 P2: the curve is built and probed where the volume is
        # (volume_ops request scaffold.probe; P3 G-15: never on the Qt thread).
        return await scaffold_ops.dataSet('scaffold.probe', self.requestParams(), mBlock)
