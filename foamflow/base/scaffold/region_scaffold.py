#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Region scaffold (WP-40, N-24): a surface that bounds a selection of cells.

Methods (mockup ``SM.zone``): ``expr`` (cells where ``mag(U) < 0.5``),
``czone`` (a named cell zone), ``set`` (a topoSet cellSet file) and ``box``
(cells whose centre lies inside an axis-aligned box).  The data set is the
outer surface of the selected cells, carrying the mesh's fields.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from uuid import UUID

from vtkmodules.vtkCommonDataModel import vtkMultiBlockDataSet, vtkPolyData, vtkUnstructuredGrid

from foamflow.base.scaffold.scaffold import Scaffold
from foamflow.base.scaffold.surface_kinds import ensureContainer
from foamflow.coredb import coredb
from foamflow.coredb.libdb import E, nsmap
from foamflow.volume_ops import scaffold_ops

REGION_METHODS = ('expr', 'czone', 'set', 'box')
CONTAINER = 'regionScaffolds'

# R11.14 A2.4 P2: the selection runs in volume_ops (scaffold_ops); the pure
# helpers live there and are re-exported here for their callers.
parseExpression = scaffold_ops.parseExpression
readCellSetLabels = scaffold_ops.readCellSetLabels


@dataclass
class RegionScaffold(Scaffold):
    method: str = 'expr'
    expression: str = 'mag(U) < 0.5'
    zoneName: str = ''
    setName: str = ''
    boxMinX: str = '0'
    boxMinY: str = '0'
    boxMinZ: str = '0'
    boxMaxX: str = '1'
    boxMaxY: str = '1'
    boxMaxZ: str = '1'

    @classmethod
    def parseScaffolds(cls) -> dict[UUID, Scaffold]:
        scaffolds: dict[UUID, Scaffold] = {}
        for e in coredb.CoreDB().getElements(Scaffold.SCAFFOLDS_PATH + f'/{CONTAINER}/regionScaffold'):
            s = RegionScaffold.fromElement(e)
            scaffolds[s.uuid] = s
        return scaffolds

    @classmethod
    def fromElement(cls, e):
        def t(path):
            return e.find(path, namespaces=nsmap).text or ''
        return RegionScaffold(uuid=UUID(t('uuid')), name=t('name'), method=t('method'),
                              expression=t('expression'), zoneName=t('zoneName'), setName=t('setName'),
                              boxMinX=t('boxMin/x'), boxMinY=t('boxMin/y'), boxMinZ=t('boxMin/z'),
                              boxMaxX=t('boxMax/x'), boxMaxY=t('boxMax/y'), boxMaxZ=t('boxMax/z'))

    def toElement(self):
        return E('regionScaffold',
                 E('uuid', str(self.uuid)),
                 E('name', self.name),
                 E('method', self.method),
                 E('expression', self.expression),
                 E('zoneName', self.zoneName),
                 E('setName', self.setName),
                 E('boxMin', E('x', self.boxMinX), E('y', self.boxMinY), E('z', self.boxMinZ)),
                 E('boxMax', E('x', self.boxMaxX), E('y', self.boxMaxY), E('z', self.boxMaxZ)))

    def xpath(self):
        return f'/regionScaffold[uuid="{str(self.uuid)}"]'

    def addElement(self):
        ensureContainer(Scaffold.SCAFFOLDS_PATH, CONTAINER)
        coredb.CoreDB().addElement(Scaffold.SCAFFOLDS_PATH + f'/{CONTAINER}', self.toElement())

    def removeElement(self):
        coredb.CoreDB().removeElement(Scaffold.SCAFFOLDS_PATH + f'/{CONTAINER}' + self.xpath())

    def validationErrors(self) -> list[str]:
        errors: list[str] = []
        if self.method not in REGION_METHODS:
            return [f'Unknown region method "{self.method}".']
        if self.method == 'expr':
            try:
                parseExpression(self.expression)
            except ValueError as e:
                errors.append(str(e))
        elif self.method == 'czone' and not self.zoneName.strip():
            errors.append('Enter the cell zone name.')
        elif self.method == 'set' and not self.setName.strip():
            errors.append('Enter the cell set name.')
        elif self.method == 'box':
            lo, hi = [], []
            for axis in 'XYZ':
                for store, prefix in ((lo, 'boxMin'), (hi, 'boxMax')):
                    try:
                        v = float(getattr(self, prefix + axis))
                    except ValueError:
                        v = math.nan
                    if not math.isfinite(v):
                        errors.append(f'Box {"min" if prefix == "boxMin" else "max"} {axis} must be a finite number.')
                    store.append(v)
            if not errors and any(a >= b for a, b in zip(lo, hi)):
                errors.append('Each box max must be greater than the box min.')
        return errors

    # -- volume_ops (R11.14 A2.4 P2) ---------------------------------------
    def requestParams(self, caseRoot=None) -> dict:
        """The plain inputs of ``scaffold.region``.  A 'set' selection carries the
        case root, resolved here on the calling thread (P3 G-15)."""
        params = {'method': self.method}
        if self.method == 'expr':
            params['expression'] = self.expression
        elif self.method == 'czone':
            params['zone'] = self.zoneName.strip()
        elif self.method == 'set':
            root = caseRoot if caseRoot is not None else _setCaseRoot(self)
            params['set'] = self.setName
            params['caseRoot'] = None if root is None else str(root)
        elif self.method == 'box':
            params['boxMin'] = [float(self.boxMinX), float(self.boxMinY), float(self.boxMinZ)]
            params['boxMax'] = [float(self.boxMaxX), float(self.boxMaxY), float(self.boxMaxZ)]
        return params

    def selectCells(self, mesh: vtkUnstructuredGrid, mBlock=None, caseRoot=None):
        """Boolean numpy array over ``mesh`` cells (``scaffold_ops.selectCells``)."""
        return scaffold_ops.selectCells(mesh, self.requestParams(caseRoot), mBlock)

    @staticmethod
    def _surfaceOfCells(mesh, mask) -> vtkPolyData:
        """The outer surface of the cells where ``mask`` (``scaffold_ops.surfaceOfCells``)."""
        return scaffold_ops.surfaceOfCells(mesh, mask)

    async def getDataSet(self, mBlock: vtkMultiBlockDataSet) -> vtkPolyData:
        errors = self.validationErrors()
        if errors:
            raise ValueError('\n'.join(errors))
        # R11.14 A2.4 P2: selection + outer surface run where the volume is
        # (volume_ops request scaffold.region; P3 G-15: never on the Qt thread).
        return await scaffold_ops.dataSet('scaffold.region', self.requestParams(), mBlock)


# P3 G-15: the case root a 'set' selection reads is resolved on the calling
# thread (the workflow facade), then travels in the request params.
def _setCaseRoot(scaffold):
    if scaffold.method != 'set':
        return None
    from foamflow.services.workflow_api_facade import WorkflowAPIFacade
    return WorkflowAPIFacade.caseRoot()


# FA-A58-7: a cell set of the region it was made on, from the mesh's faces
# instance (topoSet.C:128); the code is in volume_ops.scaffold_ops.
_facesInstance = scaffold_ops.facesInstance
_cellSetFile = scaffold_ops.cellSetFile


def _regionCellRanges(mBlock, n: int) -> list:
    """``[(region, offset, count)]`` of the internal meshes in append order
    (``scaffold_ops.regionCellRanges``; DFX-A2: a layout it cannot read is logged here)."""
    return scaffold_ops.regionCellRanges(mBlock, n, logging.getLogger(__name__))
