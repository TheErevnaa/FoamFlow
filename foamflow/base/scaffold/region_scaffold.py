#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Region scaffold (WP-40, N-24): a surface that bounds a selection of cells.

Methods (mockup ``SM.zone``): ``expr`` (cells where ``mag(U) < 0.5``),
``czone`` (a named cell zone), ``set`` (a topoSet cellSet file) and ``box``
(cells whose centre lies inside an axis-aligned box).  The data set is the
outer surface of the selected cells, carrying the mesh's fields.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from uuid import UUID

from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkCommonCore import vtkIdList
from vtkmodules.vtkCommonDataModel import vtkMultiBlockDataSet, vtkPolyData, vtkUnstructuredGrid
from vtkmodules.vtkFiltersCore import vtkExtractCells, vtkPointDataToCellData
from vtkmodules.vtkFiltersGeometry import vtkDataSetSurfaceFilter

from foamflow.base.scaffold.scaffold import Scaffold
from foamflow.base.scaffold.surface_kinds import ensureContainer, findNamedDataSet
from foamflow.coredb import coredb
from foamflow.coredb.libdb import E, nsmap
from foamflow_core.openfoam.polymesh import collectInternalMesh
from foamflow_core.vtk_threads import vtk_run_in_thread

REGION_METHODS = ('expr', 'czone', 'set', 'box')
CONTAINER = 'regionScaffolds'

_EXPR = re.compile(r'^\s*(?:mag\(\s*(?P<mag>[A-Za-z_]\w*)\s*\)|(?P<f>[A-Za-z_]\w*)(?:\[(?P<c>[0-2])\])?)'
                   r'\s*(?P<op><=|>=|==|!=|<|>)\s*(?P<v>[-+0-9.eE]+)\s*$')
_OPS = {'<': lambda a, b: a < b, '<=': lambda a, b: a <= b, '>': lambda a, b: a > b,
        '>=': lambda a, b: a >= b, '==': lambda a, b: a == b, '!=': lambda a, b: a != b}


def parseExpression(text: str):
    """(field, component | 'mag' | None, operator, value) or raise ValueError."""
    m = _EXPR.match(str(text or ''))
    if m is None:
        raise ValueError('Use "<field> <op> <number>", e.g. "mag(U) < 0.5" or "p >= 0" '
                         '(operators < <= > >= == !=; a vector component is U[0]).')
    try:
        value = float(m.group('v'))
    except ValueError:
        raise ValueError(f'"{m.group("v")}" is not a number.') from None
    if not math.isfinite(value):
        raise ValueError('The comparison value must be finite.')
    if m.group('mag'):
        return m.group('mag'), 'mag', m.group('op'), value
    comp = m.group('c')
    return m.group('f'), (None if comp is None else int(comp)), m.group('op'), value


def readCellSetLabels(path) -> list[int]:
    """Labels of an ASCII OpenFOAM cellSet file (``N ( l0 l1 ... )``)."""
    text = open(path, encoding='utf-8', errors='replace').read()
    text = re.sub(r'//[^\n]*|/\*.*?\*/', ' ', text, flags=re.S)
    m = re.search(r'\n\s*(\d+)\s*\(([^)]*)\)', text)
    if m is None:
        raise ValueError(f'{path}: no label list found (binary cellSets are not supported)')
    labels = [int(t) for t in m.group(2).split()]
    if len(labels) != int(m.group(1)):
        raise ValueError(f'{path}: label count does not match its header')
    return labels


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

    # -- VTK ---------------------------------------------------------------
    def selectCells(self, mesh: vtkUnstructuredGrid, mBlock=None, caseRoot=None):
        """Boolean numpy array over ``mesh`` cells, or (zone) a ready data set."""
        import numpy as np

        n = mesh.GetNumberOfCells()
        if self.method == 'box':
            from vtkmodules.vtkFiltersCore import vtkCellCenters
            centers = vtkCellCenters()
            centers.SetInputData(mesh)
            centers.Update()
            pts = vtk_to_numpy(centers.GetOutput().GetPoints().GetData())
            lo = np.array([float(self.boxMinX), float(self.boxMinY), float(self.boxMinZ)])
            hi = np.array([float(self.boxMaxX), float(self.boxMaxY), float(self.boxMaxZ)])
            return np.all((pts >= lo) & (pts <= hi), axis=1)

        if self.method == 'expr':
            field, comp, op, value = parseExpression(self.expression)
            cellData = mesh.GetCellData()
            arr = cellData.GetArray(field)
            if arr is None and mesh.GetPointData().GetArray(field) is not None:
                p2c = vtkPointDataToCellData()
                p2c.SetInputData(mesh)
                p2c.ProcessAllArraysOn()
                p2c.Update()
                arr = p2c.GetOutput().GetCellData().GetArray(field)
            if arr is None:
                raise ValueError(f'Field "{field}" is not in the mesh.')
            data = vtk_to_numpy(arr).astype(float)
            if data.ndim == 2:
                if comp == 'mag':
                    data = np.linalg.norm(data, axis=1)
                elif comp is None:
                    raise ValueError(f'"{field}" is a vector: use mag({field}) or {field}[0..2].')
                else:
                    data = data[:, comp]
            elif comp not in (None,):
                raise ValueError(f'"{field}" is a scalar: drop the mag()/component.')
            return _OPS[op](data, value)

        if self.method == 'set':
            from pathlib import Path
            if caseRoot is None:
                from foamflow.services.workflow_api_facade import WorkflowAPIFacade
                caseRoot = WorkflowAPIFacade.caseRoot()
            if caseRoot is None:
                raise ValueError('No case is open.')
            # FA-A58-7: topoSet writes facesInstance/<region>/polyMesh/sets (topoSet.C:128);
            # each region's labels are offset to its block of the appended mesh
            mask = np.zeros(n, dtype=bool)
            found = False
            for region, offset, count in _regionCellRanges(mBlock, n):
                path = _cellSetFile(Path(caseRoot), region, self.setName)
                if path is None:
                    continue
                found = True
                for label in readCellSetLabels(path):
                    if 0 <= label < count:
                        mask[offset + label] = True
            if not found:
                raise ValueError(f'Cell set "{self.setName}" is not in the case.')
            return mask

        raise ValueError(f'Method {self.method} selects no cells here.')

    @staticmethod
    def _surfaceOfCells(mesh, mask) -> vtkPolyData:
        import numpy as np
        ids = vtkIdList()
        for i in np.flatnonzero(mask):
            ids.InsertNextId(int(i))
        extract = vtkExtractCells()
        extract.SetInputData(mesh)
        extract.SetCellList(ids)
        surface = vtkDataSetSurfaceFilter()
        surface.SetInputConnection(extract.GetOutputPort())
        surface.Update()
        return surface.GetOutput()

    async def getDataSet(self, mBlock: vtkMultiBlockDataSet) -> vtkPolyData:
        errors = self.validationErrors()
        if errors:
            raise ValueError('\n'.join(errors))

        if self.method == 'czone':
            zone = findNamedDataSet(mBlock, self.zoneName.strip())
            if zone is None:
                raise ValueError(f'Cell zone "{self.zoneName}" is not in the loaded mesh '
                                 '(enable cell zones when reading the case).')
            surface = vtkDataSetSurfaceFilter()
            surface.SetInputData(zone)
            await vtk_run_in_thread(surface.Update)
            return surface.GetOutput()

        mesh = await collectInternalMesh(mBlock)
        mask = await vtk_run_in_thread(self.selectCells, mesh, mBlock, _setCaseRoot(self))  # P3 G-15
        return await vtk_run_in_thread(self._surfaceOfCells, mesh, mask)


# P3 G-15: selectCells (cell centres, the expression's point-to-cell pass, a
# cellSet read) ran on the Qt thread and stalled the surface editor 2-4 s on a
# large mesh; getDataSet now runs it in the VTK thread.  The case root a
# 'set' selection reads is resolved here, on the calling thread, first.
def _setCaseRoot(scaffold):
    if scaffold.method != 'set':
        return None
    from foamflow.services.workflow_api_facade import WorkflowAPIFacade
    return WorkflowAPIFacade.caseRoot()


# --------------------------------------------------------------------------- #
# FA-A58-7: a cell set of the region it was made on, from the mesh's faces
# instance (topoSet.C:128: mesh.facesInstance()/mesh.dbDir()/polyMesh/sets).
# --------------------------------------------------------------------------- #
def _facesInstance(caseRoot, region: str):
    """The latest time directory holding ``[<region>/]polyMesh/faces``, else constant."""
    from pathlib import Path
    caseRoot = Path(caseRoot)
    times = []
    try:
        entries = list(caseRoot.iterdir())
    except OSError:
        entries = []
    for d in entries:
        try:
            times.append((float(d.name), d))
        except ValueError:
            continue
    for _t, d in sorted(times, key=lambda item: item[0], reverse=True):
        mesh = d / region / 'polyMesh' if region else d / 'polyMesh'
        if (mesh / 'faces').is_file() or (mesh / 'faces.gz').is_file():
            return d
    return caseRoot / 'constant'


def _cellSetFile(caseRoot, region: str, name: str):
    """The cell set file of ``region``: under the faces instance, else constant; None."""
    candidates = [_facesInstance(caseRoot, region), caseRoot / 'constant']
    for base in candidates:
        path = (base / region if region else base) / 'polyMesh' / 'sets' / name
        if path.is_file():
            return path
    return None


def _regionCellRanges(mBlock, n: int) -> list:
    """``[(region, offset, count)]`` of the internal meshes in the order
    ``collectInternalMesh`` appends them; one default-region range without a
    block (or when the counts do not add up to ``n``)."""
    if mBlock is None:
        return [('', 0, n)]
    try:
        from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet
        from foamflow.openfoam.field_macros import _regionBlocks
        regionOf = {}
        for region, block in _regionBlocks(mBlock):
            for i in range(block.GetNumberOfBlocks()):
                meta = block.GetMetaData(i) if block.HasMetaData(i) else None
                if meta is not None and meta.Get(vtkCompositeDataSet.NAME()) == 'internalMesh'                         and block.GetBlock(i) is not None:
                    regionOf[block.GetBlock(i).GetAddressAsString('vtkObject')] = region
        ranges, offset = [], 0
        iterator = mBlock.NewIterator()
        while not iterator.IsDoneWithTraversal():
            if iterator.HasCurrentMetaData() and                     iterator.GetCurrentMetaData().Get(vtkCompositeDataSet.NAME()) == 'internalMesh':
                data = iterator.GetCurrentDataObject()
                if data is not None:
                    count = data.GetNumberOfCells()
                    ranges.append((regionOf.get(data.GetAddressAsString('vtkObject'), ''), offset, count))
                    offset += count
            iterator.GoToNextItem()
        if offset == n and ranges:
            return ranges
    except Exception:   # noqa: BLE001 - DFX-A2: an unreadable block layout is logged, then reads the default region
        import logging
        logging.getLogger(__name__).warning('cell set: the region block layout could not be read; '
                                            'the set is read from the default region', exc_info=True)
    return [('', 0, n)]
