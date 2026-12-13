#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Evaluate a cell selection on one region's mesh at one time.

Whole-cell semantics: a cell is selected or not, and a selected cell counts
with its full VTK geometric volume.  Pure module (numpy, VTK); it runs in the
VTK worker thread and touches no CoreDB, no Qt and no files except the
cell-set file it reads for a cell-set scope.

States
- ``ok``: at least one cell selected; every number is set.
- ``empty``: the selection was decided and holds no cell: count 0, volume
  0.0, fraction 0.0 (None when the scope itself has no volume).
- ``unavailable``: the selection cannot be decided (missing field, NaN in a
  condition, zone that does not map, unreadable cell set ...).  ``reason``
  says why and every quantity is None, never 0.

Comparisons use ``Bound.value`` (the field file's units) at the stored
precision of the array: a float32 array is compared against the bound cast to
float32, so a stored value exactly on a bound follows the inclusive rule.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from foamflow.base.selection.cell_selection import (CellSelectionDefinition, Condition, Quantity, describe,
                                                    quantityLabel, validate)

ExpressionResolver = Callable[[str], tuple]   # (expressionId) -> (arrayName | None, reason)

VOLUME_ARRAY = 'Volume'


@dataclass
class SelectionEvaluation:
    status: str                                  # 'ok' | 'empty' | 'unavailable'
    reason: str = ''
    cellIds: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    volumes: Optional[np.ndarray] = None         # volume of each selected cell [m3]
    scopedCount: Optional[int] = None
    scopedVolume: Optional[float] = None
    selectedCount: Optional[int] = None
    selectedVolume: Optional[float] = None
    fraction: Optional[float] = None             # selectedVolume / scopedVolume (0..1)
    meshSignature: str = ''
    units: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    definition: Optional[CellSelectionDefinition] = None
    text: str = ''                               # describe(definition)
    cellCount: int = 0                           # cells of the mesh it was evaluated on


@dataclass
class FieldReduction:
    mean: Optional[float]                        # volume-weighted mean over the selected cells
    integral: Optional[float]                    # volume integral over the selected cells
    unit: str = ''                               # unit of the mean (the field's)
    status: str = 'ok'                           # 'ok' | 'empty' | 'unavailable'
    reason: str = ''
    integralUnit: str = ''                       # unit of the integral (field unit times m3)


BASE_UNITS = {'volume': 'm3', 'fraction': '1'}


# -- geometry helpers ---------------------------------------------------------

def cellVolumes(internal) -> np.ndarray:
    """VTK geometric cell volumes [m3], the same computation as
    ``services/results_api/_plot_frames.cell_volumes`` (copied: importing it
    would load the results_api package into this pure module)."""
    from vtkmodules.util.numpy_support import vtk_to_numpy
    from vtkmodules.vtkFiltersVerdict import vtkCellSizeFilter
    if internal.GetNumberOfCells() == 0:
        return np.zeros(0)
    sizes = vtkCellSizeFilter()
    sizes.SetInputData(internal)
    sizes.SetComputeVertexCount(False)
    sizes.SetComputeLength(False)
    sizes.SetComputeArea(False)
    sizes.SetComputeVolume(True)
    sizes.SetComputeSum(False)
    sizes.Update()
    return np.abs(vtk_to_numpy(sizes.GetOutput().GetCellData().GetArray('Volume'))).astype(np.float64)


def meshSignature(internal) -> str:
    """Short hash of the mesh topology and point coordinates."""
    from vtkmodules.util.numpy_support import vtk_to_numpy
    h = hashlib.sha1()
    h.update(f'{internal.GetNumberOfCells()}:{internal.GetNumberOfPoints()}'.encode())
    pts = internal.GetPoints()
    if pts is not None and pts.GetNumberOfPoints():
        h.update(np.ascontiguousarray(vtk_to_numpy(pts.GetData()), dtype=np.float64).tobytes())
    cells = internal.GetCells()
    if cells is not None:
        for getter in ('GetOffsetsArray', 'GetConnectivityArray'):
            arr = getattr(cells, getter)()
            if arr is not None:
                h.update(np.ascontiguousarray(vtk_to_numpy(arr), dtype=np.int64).tobytes())
    types = internal.GetCellTypesArray()
    if types is not None:
        h.update(np.ascontiguousarray(vtk_to_numpy(types), dtype=np.int64).tobytes())
    return h.hexdigest()[:16]


def _childByName(mBlock, name: str, *, ignoreCase=False):
    from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet, vtkMultiBlockDataSet
    if not isinstance(mBlock, vtkMultiBlockDataSet):
        return None
    for i in range(mBlock.GetNumberOfBlocks()):
        if not mBlock.HasMetaData(i):
            continue
        meta = mBlock.GetMetaData(i)
        n = meta.Get(vtkCompositeDataSet.NAME()) if meta.Has(vtkCompositeDataSet.NAME()) else None
        if n is None:
            continue
        if n == name or (ignoreCase and n.lower() == name.lower()):
            return mBlock.GetBlock(i)
    return None


def regionRoot(regionBlock, region: str):
    """The block of ``region``: ``regionBlock`` itself, or its direct child
    named ``region`` when the caller passed a whole multi-region reader output."""
    from vtkmodules.vtkCommonDataModel import vtkMultiBlockDataSet
    if region and _childByName(regionBlock, 'internalMesh') is None:
        child = _childByName(regionBlock, region)
        if isinstance(child, vtkMultiBlockDataSet):
            return child
    return regionBlock


def internalMeshOf(regionBlock):
    """The ``internalMesh`` leaf directly inside ``regionBlock`` (None when absent)."""
    return _childByName(regionBlock, 'internalMesh')


def findZoneLeaf(regionBlock, zone: str):
    """The cell-zone leaf ``zone`` of this region's block only.

    Looks at ``zones/cellZones/<zone>`` (or ``cellZones/<zone>``) directly under
    ``regionBlock``; never searches other regions' blocks, so a same-named
    zone of another region is never taken."""
    zones = _childByName(regionBlock, 'zones', ignoreCase=True)
    groups = [_childByName(zones, 'cellZones', ignoreCase=True) if zones is not None else None,
              _childByName(regionBlock, 'cellZones', ignoreCase=True)]
    for group in groups:
        if group is not None:
            leaf = _childByName(group, zone)
            if leaf is not None:
                return leaf
    return None


# -- cell sets ----------------------------------------------------------------

def cellSetPath(caseRoot, region: str, name: str) -> Path:
    """``constant[/<region>]/polyMesh/sets/<name>`` of a reconstructed case."""
    base = Path(caseRoot) / 'constant'
    if region:
        base = base / region
    return base / 'polyMesh' / 'sets' / name


def readCellSetLabels(path) -> list:
    """Labels of an ASCII OpenFOAM cellSet file (``N ( l0 l1 ... )``).

    Same reading as ``region_scaffold.readCellSetLabels`` (copied: that module
    imports CoreDB)."""
    raw = Path(path).read_bytes()
    if raw[:2] == b'\x1f\x8b':
        raise ValueError(f'{path}: compressed cell sets are not supported')
    text = raw.decode('utf-8', errors='replace')
    if re.search(r'\bformat\s+binary\s*;', text):
        raise ValueError(f'{path}: binary cell sets are not supported')
    text = re.sub(r'//[^\n]*|/\*.*?\*/', ' ', text, flags=re.S)
    text = re.sub(r'FoamFile\s*\{[^}]*\}', ' ', text, flags=re.S)
    m = re.search(r'(?:^|\s)(\d+)\s*\(([^)]*)\)', text)
    if m is None:
        raise ValueError(f'{path}: no label list found')
    labels = [int(t) for t in m.group(2).split()]
    if len(labels) != int(m.group(1)):
        raise ValueError(f'{path}: label count does not match its header')
    return labels


def cellSetNames(caseRoot, region: str = '') -> list:
    """Names of the cell sets of a region that ``readCellSetLabels`` can read:
    ASCII, uncompressed files of class ``cellSet`` in
    ``constant[/<region>]/polyMesh/sets``.  Sorted; [] when there is no folder."""
    folder = cellSetPath(caseRoot, region, '')
    if not folder.is_dir():
        return []
    names = []
    for path in folder.iterdir():
        if not path.is_file() or path.suffix == '.gz':
            continue
        try:
            with open(path, 'rb') as f:
                head = f.read(2048)
        except OSError:
            continue
        if head[:2] == b'\x1f\x8b':
            continue
        text = head.decode('utf-8', errors='replace')
        if not re.search(r'\bclass\s+cellSet\s*;', text) or re.search(r'\bformat\s+binary\s*;', text):
            continue
        names.append(path.name)
    return sorted(names)


def _isDecomposedOnly(caseRoot) -> bool:
    root = Path(caseRoot)
    return any(p.is_dir() for p in root.glob('processor*'))


# -- field values -------------------------------------------------------------

def _arrayValues(internal, name: str, pointData: str):
    """(numpy array per cell, reason).  Point-only data is refused unless averaged."""
    from vtkmodules.util.numpy_support import vtk_to_numpy
    arr = internal.GetCellData().GetArray(name)
    if arr is None:
        if internal.GetPointData().GetArray(name) is None:
            return None, f'field "{name}" is not in the mesh at this time'
        if pointData != 'average':
            return None, (f'field "{name}" exists only as point values; choose '
                          '"average point values to cells" to use it')
        from vtkmodules.vtkFiltersCore import vtkPointDataToCellData
        p2c = vtkPointDataToCellData()
        p2c.SetInputData(internal)
        p2c.ProcessAllArraysOff()
        p2c.AddPointDataArray(name)
        p2c.PassPointDataOff()
        p2c.Update()
        arr = p2c.GetOutput().GetCellData().GetArray(name)
        if arr is None:
            return None, f'field "{name}" could not be averaged to cells'
    return vtk_to_numpy(arr), ''


def componentValues(values: np.ndarray, component: str, label: str):
    """(1-D values at the array's stored precision, reason)."""
    values = np.asarray(values)
    if values.dtype.kind not in 'f':
        values = values.astype(np.float64)
    if values.ndim == 1 or (values.ndim == 2 and values.shape[1] == 1):
        if component not in ('',):
            return None, f'{label} is a scalar: it has no {component}'
        return values.reshape(-1), ''
    ncomp = values.shape[1]
    if component == 'magnitude':
        return np.sqrt(np.sum(values * values, axis=1, dtype=values.dtype)).astype(values.dtype), ''
    if component in ('x', 'y', 'z'):
        if ncomp != 3:
            return None, f'{label} has {ncomp} components: use its magnitude'
        return values[:, 'xyz'.index(component)], ''
    return None, f'{label} has {ncomp} components: choose its magnitude or a component'


def _quantityValues(q: Quantity, internal, volumes, pointData, fieldResolver):
    if q.kind == 'cellVolume':
        return volumes, ''
    if q.kind == 'field':
        name = q.field
    else:
        if fieldResolver is None:
            return None, f'expression "{q.expressionId}" cannot be resolved here (no expression resolver)'
        name, why = fieldResolver(q.expressionId)
        if not name:
            return None, why or f'expression "{q.expressionId}" has no output at this time'
    values, why = _arrayValues(internal, name, pointData)
    if values is None:
        if q.kind == 'expression':
            why = f'expression "{q.expressionId}": {why}'
        return None, why
    if len(values) != internal.GetNumberOfCells():
        return None, f'"{name}" has {len(values)} values for {internal.GetNumberOfCells()} cells'
    return componentValues(values, q.component, quantityLabel(q))


def conditionMask(values: np.ndarray, c: Condition) -> np.ndarray:
    """Cells within the condition's bounds, compared at the stored precision."""
    dt = np.dtype(np.float32) if values.dtype == np.float32 else np.dtype(np.float64)
    v = values.astype(dt, copy=False)
    mask = np.ones(len(v), dtype=bool)
    if c.lower is not None:
        lo = dt.type(c.lower.value)
        mask &= (v >= lo) if c.lower.inclusive else (v > lo)
    if c.upper is not None:
        hi = dt.type(c.upper.value)
        mask &= (v <= hi) if c.upper.inclusive else (v < hi)
    return mask & ~np.isnan(v)


# -- evaluate -----------------------------------------------------------------

def _unavailable(reason, defn, signature='', notes=None, n=0) -> SelectionEvaluation:
    return SelectionEvaluation(status='unavailable', reason=reason, meshSignature=signature,
                               units=dict(BASE_UNITS), notes=list(notes or ()), definition=defn,
                               text=describe(defn) if defn is not None else '', cellCount=n)


def _scopeMask(defn, root, internal, n, volumes, caseRoot):
    """(boolean mask over the internal cells, reason)."""
    s = defn.scope
    if s.kind == 'region':
        return np.ones(n, dtype=bool), ''
    if s.kind == 'box':
        from foamflow.base.selection.zone_map import cellCentres
        centres = cellCentres(internal)
        lo = np.asarray(s.boxMin, dtype=np.float64)
        hi = np.asarray(s.boxMax, dtype=np.float64)
        return np.all((centres >= lo) & (centres <= hi), axis=1), ''
    if s.kind == 'cellZone':
        from foamflow.base.selection.zone_map import mapZoneCells
        where = f'region "{defn.region}"' if defn.region else 'the region'
        leaf = findZoneLeaf(root, s.zone)
        if leaf is None:
            return None, (f'cell zone "{s.zone}" is not in {where} as read '
                          '(enable cell zones when reading the case)')
        zmap = mapZoneCells(leaf, internal, volumes)
        if not zmap.ok:
            return None, zmap.problem(s.zone)
        mask = np.zeros(n, dtype=bool)
        mask[zmap.ids] = True
        return mask, ''
    if s.kind == 'cellSet':
        if caseRoot is None:
            return None, f'cell set "{s.cellSet}" needs the case folder'
        path = cellSetPath(caseRoot, defn.region, s.cellSet)
        if not path.is_file():
            if _isDecomposedOnly(caseRoot):
                return None, (f'cell set "{s.cellSet}" is not in {path.parent} and the case is decomposed: '
                              'cell-set scopes need a reconstructed case in this version')
            return None, f'cell set "{s.cellSet}" not found ({path})'
        try:
            labels = np.asarray(readCellSetLabels(path), dtype=np.int64)
        except (OSError, ValueError) as e:
            return None, f'cell set "{s.cellSet}": {e}'
        if len(labels) and (labels.min() < 0 or labels.max() >= n):
            return None, (f'cell set "{s.cellSet}" holds labels outside the {n} cells of the mesh '
                          '(was it written for another mesh?)')
        mask = np.zeros(n, dtype=bool)
        mask[labels] = True
        return mask, ''
    return None, f'unknown scope "{s.kind}"'


def evaluate(defn: CellSelectionDefinition, regionBlock, internal, *, caseRoot=None,
             fieldResolver: Optional[ExpressionResolver] = None,
             previousSignature: Optional[str] = None) -> SelectionEvaluation:
    """Evaluate ``defn`` on ``internal`` (the internal mesh of ``defn.region``).

    ``regionBlock``: that region's reader block (holding ``internalMesh`` and
    ``zones``), or the whole reader output of a multi-region case, from which
    the child named ``defn.region`` is taken.  ``fieldResolver`` maps an
    expression id to (array name | None, reason).  ``previousSignature``: the
    mesh signature of the previous evaluation of a series; a change adds a
    note (the cell ids are always resolved again)."""
    problems = validate(defn)
    if problems:
        return _unavailable('; '.join(problems), defn)
    if internal is None:
        return _unavailable(f'region "{defn.region}" has no internal mesh at this time', defn)
    n = internal.GetNumberOfCells()
    signature = meshSignature(internal)
    notes = []
    if previousSignature and previousSignature != signature:
        notes.append(f'the mesh changed since the previous time (signature {previousSignature} -> {signature}); '
                     'cell ids were resolved again')
    root = regionRoot(regionBlock, defn.region) if regionBlock is not None else None
    volumes = cellVolumes(internal)

    if defn.scope.kind == 'cellZone' and root is None:
        return _unavailable('no reader block to find the cell zone in', defn, signature, notes, n)
    scope, why = _scopeMask(defn, root, internal, n, volumes, caseRoot)
    if scope is None:
        return _unavailable(why, defn, signature, notes, n)

    selected = scope.copy()
    if defn.conditions:
        masks = []
        for c in defn.conditions:
            values, why = _quantityValues(c.quantity, internal, volumes, defn.pointData, fieldResolver)
            if values is None:
                return _unavailable(why, defn, signature, notes, n)
            nan = np.isnan(values) & scope if values.dtype.kind == 'f' else np.zeros(n, dtype=bool)
            if nan.any():
                return _unavailable(f'{int(nan.sum())} cells in the scope have no value of '
                                    f'{quantityLabel(c.quantity)} (NaN)', defn, signature, notes, n)
            masks.append(conditionMask(values, c))
        combined = np.logical_and.reduce(masks) if defn.combine == 'all' else np.logical_or.reduce(masks)
        selected &= combined

    cellIds = np.flatnonzero(selected).astype(np.int64)
    selVolumes = volumes[cellIds]
    scopedVolume = float(volumes[scope].sum())
    selectedVolume = float(selVolumes.sum())
    fraction = None if scopedVolume <= 0.0 else selectedVolume / scopedVolume
    return SelectionEvaluation(status='ok' if len(cellIds) else 'empty', cellIds=cellIds, volumes=selVolumes,
                               scopedCount=int(scope.sum()), scopedVolume=scopedVolume,
                               selectedCount=int(len(cellIds)), selectedVolume=selectedVolume,
                               fraction=fraction, meshSignature=signature, units=dict(BASE_UNITS),
                               notes=notes, definition=defn, text=describe(defn), cellCount=n)


# -- reduce -------------------------------------------------------------------

def reduce(evaluation: SelectionEvaluation, internal, field: str, component: str = '', *,
           unit: str = '', pointData: Optional[str] = None) -> FieldReduction:
    """Volume-weighted mean and volume integral of ``field`` over the selected cells.

    ``field`` is a cell array of ``internal`` (for an expression, the array the
    resolver named).  ``pointData`` defaults to the definition's policy."""
    integralUnit = f'{unit}·m3' if unit else 'm3'
    if evaluation.status == 'unavailable':
        return FieldReduction(None, None, unit, 'unavailable', evaluation.reason, integralUnit)
    if internal is None or internal.GetNumberOfCells() != evaluation.cellCount or (
            evaluation.meshSignature and meshSignature(internal) != evaluation.meshSignature):
        return FieldReduction(None, None, unit, 'unavailable',
                              'the mesh is not the one the selection was evaluated on', integralUnit)
    policy = pointData or (evaluation.definition.pointData if evaluation.definition else 'refuse')
    values, why = _arrayValues(internal, field, policy)
    if values is not None:
        label = field if not component else (f'|{field}|' if component == 'magnitude' else f'{field}.{component}')
        values, why = componentValues(values, component, label)
    if values is None:
        return FieldReduction(None, None, unit, 'unavailable', why, integralUnit)
    if evaluation.status == 'empty':
        return FieldReduction(None, 0.0, unit, 'empty', '', integralUnit)
    picked = values[evaluation.cellIds].astype(np.float64)
    nan = np.isnan(picked)
    if nan.any():
        return FieldReduction(None, None, unit, 'unavailable',
                              f'{int(nan.sum())} selected cells have no value of "{field}" (NaN)', integralUnit)
    vols = np.asarray(evaluation.volumes, dtype=np.float64)
    integral = float(np.sum(picked * vols))
    total = float(vols.sum())
    mean = integral / total if total > 0.0 else None
    return FieldReduction(mean, integral, unit, 'ok', '', integralUnit)


# -- geometry output ----------------------------------------------------------

def _extractCells(internal, cellIds):
    from vtkmodules.vtkFiltersCore import vtkExtractCells
    ids = np.ascontiguousarray(cellIds, dtype=np.int64)
    extract = vtkExtractCells()
    extract.SetInputData(internal)
    extract.SetCellIds(ids, len(ids))
    extract.Update()
    return extract.GetOutput()


def _fieldData(dataSet, evaluation):
    from vtkmodules.vtkCommonCore import vtkDoubleArray, vtkIntArray, vtkStringArray
    fd = dataSet.GetFieldData()
    count = vtkIntArray()
    count.SetName('SelectedCells')
    count.InsertNextValue(int(evaluation.selectedCount or 0))
    fd.AddArray(count)
    vol = vtkDoubleArray()
    vol.SetName('SelectedVolume')
    vol.InsertNextValue(float(evaluation.selectedVolume or 0.0))
    fd.AddArray(vol)
    text = vtkStringArray()
    text.SetName('Definition')
    text.InsertNextValue(evaluation.text)
    fd.AddArray(text)


def extract(internal, evaluation: SelectionEvaluation):
    """The selected volume cells as a vtkUnstructuredGrid: every cell and
    point array of ``internal`` plus a ``Volume`` cell array [m3]."""
    from vtkmodules.util.numpy_support import numpy_to_vtk
    from vtkmodules.vtkCommonDataModel import vtkUnstructuredGrid
    out = vtkUnstructuredGrid()
    if evaluation.status == 'ok' and internal is not None and internal.GetNumberOfCells() == evaluation.cellCount:
        grid = _extractCells(internal, evaluation.cellIds)
        out.ShallowCopy(grid)
        from vtkmodules.util.numpy_support import vtk_to_numpy
        original = out.GetCellData().GetArray('vtkOriginalCellIds')
        if original is not None:
            order = vtk_to_numpy(original).astype(np.int64)
            lookup = dict(zip(evaluation.cellIds.tolist(), np.asarray(evaluation.volumes).tolist()))
            vols = np.array([lookup[int(i)] for i in order], dtype=np.float64)
            out.GetCellData().RemoveArray('vtkOriginalCellIds')
        else:
            vols = np.asarray(evaluation.volumes, dtype=np.float64)
        arr = numpy_to_vtk(np.ascontiguousarray(vols), deep=1)
        arr.SetName(VOLUME_ARRAY)
        out.GetCellData().AddArray(arr)
    _fieldData(out, evaluation)
    return out


def exterior(internal, evaluation: SelectionEvaluation):
    """Outer surface of the selected cells (vtkPolyData) with field data
    ``SelectedCells``, ``SelectedVolume`` and ``Definition``."""
    from vtkmodules.vtkCommonDataModel import vtkPolyData
    from vtkmodules.vtkFiltersGeometry import vtkDataSetSurfaceFilter
    out = vtkPolyData()
    if evaluation.status == 'ok' and internal is not None and internal.GetNumberOfCells() == evaluation.cellCount:
        surface = vtkDataSetSurfaceFilter()
        surface.SetInputData(_extractCells(internal, evaluation.cellIds))
        surface.Update()
        out.ShallowCopy(surface.GetOutput())
        if out.GetCellData().GetArray('vtkOriginalCellIds') is not None:
            out.GetCellData().RemoveArray('vtkOriginalCellIds')
    _fieldData(out, evaluation)
    return out
