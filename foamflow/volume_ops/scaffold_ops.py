#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Scaffold surfaces cut from the volume (R11.14 A2.4 P2).

Every scaffold's ``getDataSet(mBlock)`` is one request here.  The functions run
where the volume is (local mode: the VTK worker of the window; server mode:
A2.3's data server) and take plain ``params`` only (``Scaffold.requestParams()``).

Request kinds:

| kind | scaffold | params |
|---|---|---|
| ``scaffold.plane`` | plane | ``origin``, ``normal``, ``bounds`` (None or 6 floats) |
| ``scaffold.iso`` | iso-surface | ``field``, ``vector``, ``component``, ``values`` |
| ``scaffold.isoclip`` | iso-clip | ``field``, ``vector``, ``component``, ``lower``, ``upper`` |
| ``scaffold.region`` | region | ``method`` + its inputs (``expression``, ``zone``, ``set``, ``box``, ``caseRoot``) |
| ``scaffold.sample`` | sphere, disk, parallelogram | ``shape`` + its source inputs |
| ``scaffold.probe`` | point, line, curve | ``shape`` + its geometry |
| ``scaffold.derived`` | derived surfaces on the volume | ``operation``, ``params``, ``field``, ``walls``, ``seeds``, ``export`` |
| ``scaffold.snap`` | API snap of a point | ``point``, ``target`` (``cell_centre`` / ``mesh_point``) |

Rules (sub-plan section 4, ``rules.py``):
- Fault 14 (FF-1115q): the iso contour filter is chosen from the cell-type
  census of the held grid (``rules.contourFilterFor``): ``vtkContour3DLinearGrid``
  only when every cell is a linear 3D cell, ``vtkContourFilter`` otherwise (it
  contours polyhedra; ``vtkContour3DLinearGrid`` skips them without a word).
- Fault 15 (FF-1115r): the iso-surface and the iso-clip answer from the field
  range first (``rules.isoAnswer`` / ``rules.isoClipAnswer``): a constant field
  or values outside the range give an empty surface at once, with the reason;
  an iso-clip whose range lies inside the band is the volume's outer surface.
- Outer-surface rule (FF-1115p): the surface of selected cells drops the faces
  processor pieces share; a face between two mesh regions stays (each region's
  cells are surfaced on their own).
- Point-field rule: a function asks ``view.pointField`` for the field it
  contours or thresholds on; it never runs cell-to-point on the volume itself.

No module-level Qt, CoreDB or scaffold import: A2.3's server imports this.
"""
from __future__ import annotations

import logging
import math
import re
from pathlib import Path
from typing import Optional

import numpy as np

from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy
from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet, vtkMultiBlockDataSet, vtkPolyData

from foamflow.volume_ops import client, registry
from foamflow.volume_ops import result as R
from foamflow.volume_ops import rules
from foamflow.volume_ops.ref import VolumeRef
from foamflow.volume_ops.registry import volume_op
from foamflow.volume_ops.view import LocalVolumeView, internalLeaves, regionBlock

logger = logging.getLogger(__name__)

REGION_INDEX_ARRAY = 'foamflow.volume_ops.regionIndex'


# =========================================================================== the window's door
async def run(kind: str, params: dict, mBlock) -> R.Result:
    """Run ``kind`` on the volume ``mBlock`` stands for.

    ``mBlock`` is what ``Scaffold.getDataSet`` gets: a block ``readGraphicMesh``
    (or ``holdTime``) tagged with its ``VolumeRef``, or any reader block (the API,
    the editors, tests).  A tagged, held block goes through ``client.request``;
    any other block is computed on a view made for this request only (on the
    VTK worker, like the old code; nothing is held)."""
    ref = client.refOf(mBlock)
    if ref is not None and client.isHeld(ref):
        try:
            return await client.request(kind, params, ref)
        except client.VolumeReleased:
            logger.debug('%s: %r was released; computed on the block itself', kind, ref)
    if mBlock is None:
        raise client.VolumeReleased(f'{kind}: no volume to work on')
    if ref is not None and not internalLeaves(mBlock):
        # R11.14 A2 switch: a boundary-only block of a volume the data server
        # held: computing on it here would cut the boundary, not the volume
        raise client.VolumeReleased(f'{kind}: {ref!r} is no longer held and this block has no volume')
    fn = registry.lookup(kind)
    params = client.checkParams(dict(params or {}))
    return await client._runOnWorker(_onBlock, fn, mBlock, params, kind)


async def dataSet(kind: str, params: dict, mBlock):
    """``run``'s value (what ``getDataSet`` returns)."""
    return (await run(kind, params, mBlock)).value


def _onBlock(fn, mBlock, params, kind):
    ref = VolumeRef(case='', time='', region='')
    return client._call(fn, LocalVolumeView(ref, mBlock), params, kind)


def blockView(mBlock) -> LocalVolumeView:
    """A view over ``mBlock`` for this call only (tests, scripts, the server)."""
    return LocalVolumeView(VolumeRef(case='', time='', region=''), mBlock)


def _sourceOf(caseRoot, timeValue) -> str:
    try:
        from foamflow.services.results.results_service import ResultsService
        resolved = ResultsService.instance().context(caseRoot).resolve(timeValue).source
        return resolved if isinstance(resolved, str) and resolved else 'SERIAL'
    except Exception:       # noqa: BLE001 - no time directory (mesh only): one folder
        logger.debug('source of t=%s not resolved', timeValue, exc_info=True)
        return 'SERIAL'


async def holdBlock(caseRoot, timeValue, block, region: str = '', source: Optional[str] = None):
    """``(copy, ref)``: a shallow copy of ``block`` held by ``volume_ops`` and
    tagged with its ref (the copy, so a block the time cache shares is never
    tagged).  Release the ref when done (``client.release(ref)``)."""
    copy = block.NewInstance()
    copy.ShallowCopy(block)
    ref = await client.holdAsync(str(caseRoot), str(timeValue), copy, None, region=region or '',
                                 source=source or _sourceOf(caseRoot, timeValue))
    return copy, ref


async def holdTime(caseRoot, timeValue, region: Optional[str] = None, coordinates: Optional[str] = None):
    """``(block, ref)``: the reader block of ``caseRoot`` at ``timeValue``
    (through the time cache), held by ``volume_ops`` and tagged.

    For window code that needs a volume of its own time (the Results API jobs,
    the surface editor's "every time" export, the iso dialog's range).  Release
    the ref when done.  ``coordinates``: add the point coordinates as that
    vector field first, as a graphic prepares its mesh.  Local mode: read and
    held here.  Server mode (R11.14 A2 switch, FF-1116f): the data server reads
    and holds the time (``client.holdTime``, coordinates added there); the
    block is the boundary-only block, tagged with the ref, so ``run`` and
    ``getDataSet(block)`` reach the held volume and the boundary patches are at
    hand in the window."""
    from foamflow.volume_ops import flow_ops
    if flow_ops._serverActive():
        return await client.holdTime(str(caseRoot), timeValue, region='',
                                     source=_sourceOf(caseRoot, timeValue),
                                     generation=_generation(), boundary=True,
                                     **({'coordinates': coordinates} if coordinates else {}))
    from foamflow.base.render.time_cache import readTime
    block = await readTime(caseRoot, timeValue, region or None)
    if coordinates:
        from foamflow_core.openfoam.polymesh import addCoordinateVector
        block = await addCoordinateVector(block, coordinates)
    return await holdBlock(caseRoot, timeValue, block, region or '')


async def holdRegion(caseRoot, timeValue, block, region: str, source: Optional[str] = None):
    """``(block, ref)`` of ``region``'s own volume.  Local mode: ``holdBlock`` of
    ``block`` (the region's sub-block of a held read).  Server mode: the data
    server's region ref of that time (``client.holdTime(region=...)``); the
    block is a shallow copy of ``block`` (the window's boundary-only region
    block) tagged with that ref.  Release the ref."""
    from foamflow.volume_ops import flow_ops
    if flow_ops._serverActive():
        ref = await client.holdTime(str(caseRoot), timeValue, region=region or '',
                                    source=source or _sourceOf(caseRoot, timeValue),
                                    generation=_generation())
        copy = block.NewInstance()
        copy.ShallowCopy(block)
        client.tagBlock(copy, ref)
        return copy, ref
    return await holdBlock(caseRoot, timeValue, block, region, source)


def _generation() -> int:
    from foamflow.base.render.time_cache import GLOBAL_TIME_CACHE
    return int(getattr(GLOBAL_TIME_CACHE, 'generation', 0))


# =========================================================================== helpers
def _vec(values, label='vector') -> list:
    out = [float(v) for v in values]
    if len(out) != 3:
        raise ValueError(f'{label} must be three numbers')
    return out


def _withPointFields(view, names) -> object:
    """The internal mesh with point values of ``names`` (point-field rule):
    the grid itself when the reader made them, else a shallow copy that adds
    ``view.pointField(name)`` for each missing one."""
    grid = view.internal()
    missing = [n for n in names if n and grid.GetPointData().GetArray(n) is None
               and grid.GetCellData().GetArray(n) is not None]
    if not missing:
        return grid
    work = grid.NewInstance()
    work.ShallowCopy(grid)
    for name in missing:
        array = view.pointField(name)
        if array is not None:
            work.GetPointData().AddArray(array)
    return work


def _scalarInput(grid, field: str, vector: bool, component, resultName: str, replaceInvalid: bool):
    """``(dataset, array name)`` the contour / threshold reads: the field itself
    (scalar) or its magnitude / component (vector; vtkArrayCalculator as before)."""
    if not vector:
        return grid, field
    from vtkmodules.vtkFiltersCore import vtkArrayCalculator
    calc = vtkArrayCalculator()
    if replaceInvalid:
        calc.ReplaceInvalidValuesOn()
        calc.SetReplacementValue(0.0)
    calc.SetInputData(grid)
    calc.SetAttributeTypeToPointData()
    if component in (None, 'magnitude'):
        calc.AddVectorArrayName(field)
        calc.SetFunction(f'mag({field})')
    else:
        calc.AddScalarVariable('component', field, int(component))
        calc.SetFunction('component')
    calc.SetResultArrayName(resultName)
    calc.Update()
    return calc.GetOutput(), resultName


def _rangeComponent(vector: bool, component):
    if not vector:
        return None
    return 'magnitude' if component in (None, 'magnitude') else int(component)


def _hasNaN(array) -> bool:
    if array is None or array.GetNumberOfTuples() == 0:
        return False
    with np.errstate(all='ignore'):
        return bool(np.isnan(vtk_to_numpy(array)).any())


def findNamed(block, name: str, exclude=('internalMesh',)):
    """First leaf of ``block`` named ``name`` (or ending in ``/name``)
    (``surface_kinds.findNamedDataSet``, without its CoreDB import)."""
    if block is None or not hasattr(block, 'NewIterator'):
        return None
    iterator = block.NewIterator()
    iterator.SkipEmptyNodesOn()
    iterator.InitTraversal()
    while not iterator.IsDoneWithTraversal():
        if iterator.HasCurrentMetaData():
            blockName = iterator.GetCurrentMetaData().Get(vtkCompositeDataSet.NAME())
            if blockName and blockName not in exclude and (
                    blockName == name or blockName.endswith('/' + name)):
                return iterator.GetCurrentDataObject()
        iterator.GoToNextItem()
    return None


def _leaves(data) -> list:
    """The datasets of ``data`` (itself, or the leaves of a composite)."""
    if data is None:
        return []
    if not isinstance(data, vtkCompositeDataSet):
        return [data]
    out = []
    iterator = data.NewIterator()
    iterator.SkipEmptyNodesOn()
    iterator.InitTraversal()
    while not iterator.IsDoneWithTraversal():
        out.append(iterator.GetCurrentDataObject())
        iterator.GoToNextItem()
    return out


def _named(block) -> dict:
    out = {}
    for i in range(block.GetNumberOfBlocks()):
        meta = block.GetMetaData(i) if block.HasMetaData(i) else None
        name = meta.Get(vtkCompositeDataSet.NAME()) if meta is not None else None
        if name is not None:
            out[name] = block.GetBlock(i)
    return out


def regionBlocks(block) -> list:
    """``[(region, block holding internalMesh/boundary)]`` (field_macros._regionBlocks)."""
    if block is None or not isinstance(block, vtkMultiBlockDataSet):
        return []
    children = _named(block)
    out = []
    if 'internalMesh' in children or 'boundary' in children:
        out.append(('', block))
    for name, child in children.items():
        if not isinstance(child, vtkMultiBlockDataSet) or name in ('boundary', 'zones', 'lagrangian'):
            continue
        sub = _named(child)
        if 'internalMesh' in sub or 'boundary' in sub:
            out.append(('' if name == 'defaultRegion' else name, child))
    return out


def regionCellRanges(block, n: int, log=None) -> list:
    """``[(region, offset, count)]`` of the internal meshes in the order the
    merged mesh appends them; one default-region range without a block (or
    when the counts do not add up to ``n``)."""
    if block is None:
        return [('', 0, n)]
    try:
        regionOf = {}
        for region, sub in regionBlocks(block):
            for i in range(sub.GetNumberOfBlocks()):
                meta = sub.GetMetaData(i) if sub.HasMetaData(i) else None
                if meta is not None and meta.Get(vtkCompositeDataSet.NAME()) == 'internalMesh' \
                        and sub.GetBlock(i) is not None:
                    regionOf[sub.GetBlock(i).GetAddressAsString('vtkObject')] = region
        ranges, offset = [], 0
        for data in internalLeaves(block):
            count = data.GetNumberOfCells()
            ranges.append((regionOf.get(data.GetAddressAsString('vtkObject'), ''), offset, count))
            offset += count
        if offset == n and ranges:
            return ranges
    except Exception:   # noqa: BLE001 - DFX-A2: an unreadable block layout is logged, then reads the default region
        (log or logger).warning('cell set: the region block layout could not be read; '
                                'the set is read from the default region', exc_info=True)
    return [('', 0, n)]


def _regionCounts(view) -> list:
    """Cells per mesh region of ``view.internal()`` in append order; [] for one region."""
    block = getattr(view, 'block', None)
    if block is None:
        return []
    grid = view.internal()
    ranges = regionCellRanges(regionBlock(block, view.ref.region), grid.GetNumberOfCells())
    regions = []
    for region, _offset, count in ranges:
        if regions and regions[-1][0] == region:
            regions[-1][1] += count
        else:
            regions.append([region, count])
    return [count for _, count in regions] if len(regions) > 1 else []


def _withRegionIndex(view, grid):
    """``(grid, True)`` with a cell array naming each cell's mesh region, when
    the volume has more than one region; ``(grid, False)`` otherwise."""
    counts = _regionCounts(view)
    if not counts:
        return grid, False
    work = grid.NewInstance()
    work.ShallowCopy(grid)
    index = numpy_to_vtk(np.repeat(np.arange(len(counts), dtype=np.int32), counts), deep=1)
    index.SetName(REGION_INDEX_ARRAY)
    work.GetCellData().AddArray(index)
    return work, True


def outerSurfaceOf(volume, byRegion: bool) -> vtkPolyData:
    """The outer surface of the cells of ``volume`` (outer-surface rule): faces
    two processor pieces share are dropped; with ``byRegion`` each mesh region's
    cells are surfaced on their own, so a face between two regions stays."""
    if volume is None or volume.GetNumberOfCells() == 0:
        return vtkPolyData()
    if not byRegion:
        return rules.outerSurface([volume])
    surface = rules._surfaceOf(volume)
    index = surface.GetCellData().GetArray(REGION_INDEX_ARRAY)
    if index is None:
        return rules.outerSurface([surface])
    first = surface.GetNumberOfVerts() + surface.GetNumberOfLines()
    values = vtk_to_numpy(index)[first:first + surface.GetNumberOfPolys()]
    parts = []
    for k in np.unique(values):
        parts.append(rules.outerSurface([rules._keepPolys(surface, values == k)]))
    if len(parts) == 1:
        out = parts[0]
    else:
        from vtkmodules.vtkFiltersCore import vtkAppendPolyData
        append = vtkAppendPolyData()
        for part in parts:
            append.AddInputData(part)
        append.Update()
        out = vtkPolyData()
        out.ShallowCopy(append.GetOutput())
    out.GetCellData().RemoveArray(REGION_INDEX_ARRAY)
    return out


# =========================================================================== scaffold.plane
@volume_op('scaffold.plane')
def planeCut(view, params):
    """A plane cut of the internal mesh, optionally kept inside an axis-aligned box."""
    from vtkmodules.vtkCommonDataModel import vtkPlane
    from vtkmodules.vtkFiltersCore import vtkClipPolyData, vtkCutter

    plane = vtkPlane()
    plane.SetOrigin(*_vec(params['origin'], 'origin'))
    plane.SetNormal(*_vec(params['normal'], 'normal'))
    cutter = vtkCutter()
    cutter.SetInputData(view.internal())
    cutter.SetCutFunction(plane)
    bounds = params.get('bounds')
    if not bounds:
        cutter.Update()
        return R.polydata(cutter.GetOutput())
    # W4 SCF (W4-GEO-02): keep the part inside the box by clipping with its six
    # half-spaces, one plane at a time (a vtkBox clip is not linear across a cell).
    bounds = [float(v) for v in bounds]
    last = cutter
    for axis in range(3):
        for value, sign in ((bounds[2 * axis], 1.0), (bounds[2 * axis + 1], -1.0)):
            origin, normal = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
            origin[axis], normal[axis] = value, sign
            half = vtkPlane()
            half.SetOrigin(*origin)
            half.SetNormal(*normal)     # keeps sign * (x - value) >= 0
            clip = vtkClipPolyData()
            clip.SetInputConnection(last.GetOutputPort())
            clip.SetClipFunction(half)
            last = clip
    last.Update()
    return R.polydata(last.GetOutput())


# =========================================================================== scaffold.iso
def contourFilter(census: dict):
    """``(name, filter)``: the iso contour filter for a grid with this census (fault 14)."""
    name = rules.contourFilterFor(census)
    if name == 'vtkContour3DLinearGrid':
        from vtkmodules.vtkFiltersCore import vtkContour3DLinearGrid
        contour = vtkContour3DLinearGrid()
        contour.MergePointsOn()
        contour.InterpolateAttributesOn()
        contour.ComputeNormalsOn()
        contour.ComputeScalarsOn()
    else:
        from vtkmodules.vtkFiltersCore import vtkContourFilter
        contour = vtkContourFilter()
        contour.ComputeNormalsOn()
        contour.GenerateTrianglesOn()
    return name, contour


def isoRange(view, field: str, vector: bool, component):
    """The range the iso contour sees: the point values of ``field`` (or of its
    magnitude / component), NaN-aware; for a vector the calculator turns NaN
    into 0, so 0 joins the range when the field has NaN points."""
    rng = view.range(field, _rangeComponent(vector, component), True)
    return rng


@volume_op('scaffold.iso')
def isoSurface(view, params):
    """Iso-surfaces of a point field (scalar, or a vector's magnitude / component)."""
    from vtkmodules.vtkCommonDataModel import vtkDataObject

    field = params['field']
    vector = bool(params.get('vector'))
    component = params.get('component')
    values = sorted(float(v) for v in params.get('values') or ())
    rng = isoRange(view, field, vector, component)
    answer = rules.isoAnswer(values, rng)
    if not answer.run and vector and values and _hasNaN(view.pointField(field)):
        lo, hi = rng
        answer = rules.isoAnswer(values, (min(lo, 0.0), max(hi, 0.0)))     # NaN -> 0 in the calculator
    if not answer.run:      # fault 15: no contour for nothing
        return R.emptyPolydata(answer.reason, range=tuple(rng))

    grid = _withPointFields(view, [field])
    source, arrayName = _scalarInput(grid, field, vector, component, 'isoScalar', replaceInvalid=True)
    name, contour = contourFilter(view.cellTypes)
    contour.SetInputData(source)
    contour.SetInputArrayToProcess(0, 0, 0, vtkDataObject.FIELD_ASSOCIATION_POINTS, arrayName)
    for i, v in enumerate(values):
        contour.SetValue(i, v)
    contour.Update()
    return R.polydata(contour.GetOutput(), filter=name, range=tuple(rng))


# =========================================================================== scaffold.isoclip
@volume_op('scaffold.isoclip')
def isoClip(view, params):
    """The outer surface of the cells whose point values all lie in [lower, upper]."""
    from vtkmodules.vtkCommonDataModel import vtkDataObject
    from vtkmodules.vtkFiltersCore import vtkThreshold

    field = params['field']
    vector = bool(params.get('vector'))
    component = params.get('component')
    lower, upper = float(params['lower']), float(params['upper'])
    rng = view.range(field, _rangeComponent(vector, component), True)
    answer = rules.isoClipAnswer(lower, upper, rng)
    if answer.action == 'empty':        # fault 15
        return R.emptyPolydata(answer.reason, range=tuple(rng))

    grid = _withPointFields(view, [field])
    # GFX-005: no ReplaceInvalidValues: NaN-padded regions (field absent) stay NaN
    # so vtkThreshold leaves them out.
    source, arrayName = _scalarInput(grid, field, vector, component, 'isoClipScalar',
                                     replaceInvalid=False)
    if answer.action == 'all' and not _hasNaN(source.GetPointData().GetArray(arrayName)):
        whole, byRegion = _withRegionIndex(view, view.internal())
        return R.polydata(outerSurfaceOf(whole, byRegion), answer.reason, range=tuple(rng))
    source, byRegion = _withRegionIndex(view, source)
    threshold = vtkThreshold()
    threshold.SetInputData(source)
    threshold.SetInputArrayToProcess(0, 0, 0, vtkDataObject.FIELD_ASSOCIATION_POINTS, arrayName)
    threshold.SetLowerThreshold(lower)
    threshold.SetUpperThreshold(upper)
    threshold.SetThresholdFunction(vtkThreshold.THRESHOLD_BETWEEN)
    threshold.Update()
    return R.polydata(outerSurfaceOf(threshold.GetOutput(), byRegion), range=tuple(rng))


# =========================================================================== scaffold.region
_EXPR = re.compile(r'^\s*(?:mag\(\s*(?P<mag>[A-Za-z_]\w*)\s*\)|(?P<f>[A-Za-z_]\w*)(?:\[(?P<c>[0-2])\])?)'
                   r'\s*(?P<op><=|>=|==|!=|<|>)\s*(?P<v>[-+0-9.eE]+)\s*$')
_OPS = {'<': np.less, '<=': np.less_equal, '>': np.greater, '>=': np.greater_equal,
        '==': np.equal, '!=': np.not_equal}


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


def facesInstance(caseRoot, region: str):
    """The latest time directory holding ``[<region>/]polyMesh/faces``, else constant
    (FA-A58-7, topoSet.C:128: mesh.facesInstance()/mesh.dbDir()/polyMesh/sets)."""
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


def cellSetFile(caseRoot, region: str, name: str):
    """The cell set file of ``region``: under the faces instance, else constant; None."""
    caseRoot = Path(caseRoot)
    for base in (facesInstance(caseRoot, region), caseRoot / 'constant'):
        path = (base / region if region else base) / 'polyMesh' / 'sets' / name
        if path.is_file():
            return path
    return None


def selectCells(mesh, params: dict, block=None) -> np.ndarray:
    """Boolean numpy array over ``mesh`` cells for a region's ``box``, ``expr`` or ``set``."""
    n = mesh.GetNumberOfCells()
    method = params['method']
    if method == 'box':
        from vtkmodules.vtkFiltersCore import vtkCellCenters
        centers = vtkCellCenters()
        centers.SetInputData(mesh)
        centers.Update()
        pts = vtk_to_numpy(centers.GetOutput().GetPoints().GetData())
        lo = np.array(_vec(params['boxMin'], 'box min'))
        hi = np.array(_vec(params['boxMax'], 'box max'))
        return np.all((pts >= lo) & (pts <= hi), axis=1)

    if method == 'expr':
        field, comp, op, value = parseExpression(params['expression'])
        arr = mesh.GetCellData().GetArray(field)
        if arr is None and mesh.GetPointData().GetArray(field) is not None:
            from vtkmodules.vtkFiltersCore import vtkPointDataToCellData
            p2c = vtkPointDataToCellData()      # the one field, not every array
            p2c.ProcessAllArraysOff()
            p2c.AddPointDataArray(field)
            p2c.SetInputData(mesh)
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

    if method == 'set':
        caseRoot = params.get('caseRoot')
        if not caseRoot:
            raise ValueError('No case is open.')
        # FA-A58-7: topoSet writes facesInstance/<region>/polyMesh/sets (topoSet.C:128);
        # each region's labels are offset to its block of the appended mesh
        mask = np.zeros(n, dtype=bool)
        found = False
        for region, offset, count in regionCellRanges(block, n):
            path = cellSetFile(Path(caseRoot), region, params['set'])
            if path is None:
                continue
            found = True
            for label in readCellSetLabels(path):
                if 0 <= label < count:
                    mask[offset + label] = True
        if not found:
            raise ValueError(f'Cell set "{params["set"]}" is not in the case.')
        return mask

    raise ValueError(f'Method {method} selects no cells here.')


def surfaceOfCells(mesh, mask, byRegion: bool = False) -> vtkPolyData:
    """The outer surface of the cells of ``mesh`` where ``mask`` (outer-surface rule)."""
    from vtkmodules.vtkCommonCore import vtkIdList
    from vtkmodules.vtkFiltersCore import vtkExtractCells
    ids = np.flatnonzero(mask)
    if ids.size == 0:
        return vtkPolyData()
    idList = vtkIdList()
    idList.SetNumberOfIds(int(ids.size))
    for i, cid in enumerate(ids.tolist()):
        idList.SetId(i, int(cid))
    extract = vtkExtractCells()
    extract.SetInputData(mesh)
    extract.SetCellList(idList)
    extract.Update()
    return outerSurfaceOf(extract.GetOutput(), byRegion)


@volume_op('scaffold.region')
def regionSurface(view, params):
    """The surface bounding the cells a region selects (box, expression, cell set, cell zone)."""
    if params['method'] == 'czone':
        name = str(params.get('zone') or '').strip()
        zone = findNamed(getattr(view, 'block', None), name) or view.zone(name)
        if zone is None:
            raise ValueError(f'Cell zone "{name}" is not in the loaded mesh '
                             '(enable cell zones when reading the case).')
        return R.polydata(rules.outerSurface(_leaves(zone)))
    mesh = view.internal()
    mask = selectCells(mesh, params, getattr(view, 'block', None))
    work, byRegion = _withRegionIndex(view, mesh)
    return R.polydata(surfaceOfCells(work, mask, byRegion), cells=int(np.count_nonzero(mask)))


# =========================================================================== scaffold.sample
def sampleSource(params: dict):
    """The vtk source of a sampling scaffold (sphere, disk, parallelogram)."""
    shape = params['shape']
    if shape == 'sphere':
        from vtkmodules.vtkFiltersSources import vtkSphereSource
        source = vtkSphereSource()
        source.SetCenter(*_vec(params['center'], 'centre'))
        source.SetRadius(float(params['radius']))
        source.SetThetaResolution(int(params['longitudeSamples']))
        source.SetPhiResolution(int(params['latitudeSamples']))
        return source
    if shape == 'disk':
        from vtkmodules.vtkFiltersSources import vtkDiskSource
        source = vtkDiskSource()
        source.SetCenter(*_vec(params['center'], 'centre'))
        source.SetNormal(*_vec(params['normal'], 'normal'))
        source.SetOuterRadius(float(params['outerRadius']))
        source.SetInnerRadius(float(params['innerRadius']))
        source.SetRadialResolution(int(params['radialSamples']))
        source.SetCircumferentialResolution(int(params['circumferentialSamples']))
        return source
    if shape == 'parallelogram':
        from vtkmodules.vtkFiltersSources import vtkPlaneSource
        source = vtkPlaneSource()
        source.SetOrigin(*_vec(params['origin'], 'origin'))
        source.SetPoint1(*_vec(params['point1'], 'point 1'))
        source.SetPoint2(*_vec(params['point2'], 'point 2'))
        source.SetXResolution(int(params['point1Samples']))
        source.SetYResolution(int(params['point2Samples']))
        return source
    raise ValueError(f'unknown sampling shape {shape!r}')


@volume_op('scaffold.sample')
def sampleSurface(view, params):
    """The volume's fields resampled onto a sphere, disk or parallelogram."""
    from vtkmodules.vtkCommonDataModel import vtkStaticCellLocator
    from vtkmodules.vtkFiltersCore import vtkPointDataToCellData, vtkResampleWithDataSet

    resample = vtkResampleWithDataSet()
    resample.SetCellLocatorPrototype(vtkStaticCellLocator())
    resample.ComputeToleranceOff()  # the computed tolerance is too small: some values were not interpolated
    resample.SetTolerance(1.0)      # vtkResampleWithDataSet's default "Tolerance"
    resample.PassPartialArraysOn()
    resample.SetSourceData(view.internal())
    source = sampleSource(params)       # kept alive: an output port does not own its producer
    resample.SetInputConnection(source.GetOutputPort())
    p2c = vtkPointDataToCellData()
    p2c.PassPointDataOn()
    p2c.ProcessAllArraysOn()
    p2c.SetInputConnection(resample.GetOutputPort())
    p2c.Update()
    return R.polydata(p2c.GetPolyDataOutput())


# =========================================================================== scaffold.probe
def displaySegments(numberOfSamples) -> int:
    """vtkProbeLineFilter LineResolution (segments) for ``numberOfSamples`` points (D-9)."""
    return max(int(numberOfSamples) - 1, 1)


def arcPoints(p1, p2, p3, samples: int) -> list[tuple[float, float, float]]:
    """Points along the circular arc p1 -> p2 -> p3 (p2 lies on the arc).

    Raises ValueError when the three points are collinear or coincident."""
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


def polyline(points) -> vtkPolyData:
    from vtkmodules.vtkCommonCore import vtkPoints
    from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyLine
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


def featureEdges(patch, featureAngle: float) -> vtkPolyData:
    """Boundary and feature edges of a patch (the curve scaffold's ``edge`` method)."""
    from vtkmodules.vtkFiltersCore import vtkFeatureEdges
    from vtkmodules.vtkFiltersGeometry import vtkDataSetSurfaceFilter
    surface = vtkDataSetSurfaceFilter()
    surface.SetInputData(patch)
    edges = vtkFeatureEdges()
    edges.SetInputConnection(surface.GetOutputPort())
    edges.BoundaryEdgesOn()
    edges.FeatureEdgesOn()
    edges.NonManifoldEdgesOff()
    edges.ManifoldEdgesOff()
    edges.SetFeatureAngle(float(featureAngle))
    edges.Update()
    return edges.GetOutput()


def curveLine(params: dict, patch=None) -> vtkPolyData:
    """The bare curve of a curve scaffold (line cells, no fields)."""
    method = params['method']
    samples = int(params['samples'])
    if method == 'edge':
        if patch is None:
            raise ValueError(f'Patch "{params.get("patch", "")}" is not in the loaded mesh.')
        return featureEdges(patch, params['featureAngle'])
    pts = [tuple(float(c) for c in p) for p in params['points']]
    if method == 'poly':
        return polyline(pts)
    if method == 'arc':
        return polyline(arcPoints(*pts, samples))
    from vtkmodules.vtkFiltersGeneral import vtkSplineFilter
    spline = vtkSplineFilter()
    spline.SetInputData(polyline(pts))
    spline.SetSubdivideToSpecified()
    spline.SetNumberOfSubdivisions(samples)
    spline.Update()
    return spline.GetOutput()


def _probe(source, mesh):
    from vtkmodules.vtkFiltersCore import vtkProbeFilter
    probe = vtkProbeFilter()
    probe.SetInputData(source)
    probe.SetSourceData(mesh)
    probe.PassPointArraysOn()
    probe.PassFieldArraysOn()
    probe.Update()
    return probe.GetOutput()


@volume_op('scaffold.probe')
def probe(view, params):
    """The volume's fields at a point, along a line or along a curve."""
    shape = params['shape']
    mesh = view.internal()
    if shape == 'point':
        from vtkmodules.vtkCommonCore import vtkPoints
        from vtkmodules.vtkCommonDataModel import vtkCellArray
        points = vtkPoints()
        points.InsertNextPoint(*_vec(params['point'], 'point'))
        poly = vtkPolyData()
        poly.SetPoints(points)
        verts = vtkCellArray()
        verts.InsertNextCell(1)
        verts.InsertCellPoint(0)
        poly.SetVerts(verts)
        return R.polydata(_probe(poly, mesh))
    if shape == 'line':
        from vtkmodules.vtkFiltersCore import vtkPointDataToCellData
        from vtkmodules.vtkFiltersParallelDIY2 import vtkProbeLineFilter
        from vtkmodules.vtkFiltersSources import vtkLineSource
        line = vtkLineSource()
        line.SetPoint1(*_vec(params['point1'], 'point 1'))
        line.SetPoint2(*_vec(params['point2'], 'point 2'))
        line.UseRegularRefinementOn()
        line.SetResolution(1)
        probeLine = vtkProbeLineFilter()
        if probeLine.GetController() is None:
            # A5A-P7: vtkProbeLineFilter dereferences its controller; only main.py
            # installs a global one (tests, API, server: none).
            from vtkmodules.vtkParallelCore import vtkDummyController
            probeLine.SetController(vtkDummyController())
        probeLine.SetInputData(mesh)
        probeLine.SetSourceConnection(line.GetOutputPort())
        probeLine.SetSamplingPattern(vtkProbeLineFilter.SAMPLE_LINE_UNIFORMLY)
        # D-9: numberOfSamples is the number of POINTS (OpenFOAM lineUniform nPoints).
        probeLine.SetLineResolution(int(params['segments']) if params.get('segments')
                                    else displaySegments(params['samples']))
        probeLine.PassPointArraysOn()
        probeLine.PassFieldArraysOn()
        probeLine.PassPartialArraysOn()
        probeLine.AggregateAsPolyDataOn()
        p2c = vtkPointDataToCellData()
        p2c.PassPointDataOn()
        p2c.ProcessAllArraysOn()
        p2c.SetInputConnection(probeLine.GetOutputPort())
        p2c.Update()
        return R.polydata(p2c.GetOutput())
    if shape == 'curve':
        patch = None
        if params['method'] == 'edge':
            name = str(params.get('patch') or '').strip()
            patch = findNamed(getattr(view, 'block', None), name) or view.patch(name)
        return R.polydata(_probe(curveLine(params, patch), mesh))
    raise ValueError(f'unknown probe shape {shape!r}')


# =========================================================================== scaffold.derived
#: derived operations that cut or sample the volume (the others work on parent surfaces)
VOLUME_OPERATIONS = ('slices', 'implicit', 'wallOffset', 'wallLayer', 'streamline', 'resample')


def _walls(view, names) -> list:
    block = getattr(view, 'block', None)
    walls = []
    for name in names or ():
        data = findNamed(block, str(name)) if block is not None else view.patch(str(name))
        if data is not None:
            walls.append(data)
    return walls


def _seedPolyData(points) -> vtkPolyData:
    from vtkmodules.vtkCommonCore import vtkPoints
    pts = vtkPoints()
    array = np.ascontiguousarray(np.asarray(points, dtype=np.float64).reshape(-1, 3))
    pts.SetData(numpy_to_vtk(array, deep=1))
    poly = vtkPolyData()
    poly.SetPoints(pts)
    return poly


def _resampleGrid(mesh, p):
    from foamflow.volume_ops import surface_build as ops
    bounds = None
    if p.get('bounded'):
        bmin, bmax = p['bmin'], p['bmax']
        bounds = (bmin[0], bmax[0], bmin[1], bmax[1], bmin[2], bmax[2])
    return ops.resampleToGrid(mesh, p['dims'], bounds)


@volume_op('scaffold.derived')
def derivedSurface(view, params):
    """The derived surface kinds that cut or sample the volume (SURF-03/11/21/22/23/25).

    params: ``operation``; ``params`` (the scaffold's inputs, defaults filled);
    ``field`` (solver name, streamlines); ``walls`` (patch names); ``seeds``
    (an (n, 3) array: the parent surface's points, streamlines); ``export``
    (resample: the voxel grid itself, an image result)."""
    from foamflow.volume_ops import surface_build as ops
    op, p = params['operation'], params.get('params') or {}
    mesh = view.internal()
    if op == 'slices':
        origin, normal = p['origin'], p['normal']
        count = int(p['count'])
        if p.get('mode') == 'auto':
            lo, hi = ops.boundsAlong(mesh.GetBounds(), origin, normal)
            offsets = [lo + (hi - lo) * (i + 0.5) / count for i in range(count)]
        else:
            offsets = ops.parallelOffsets(count, p.get('mode'), float(p['start']),
                                          float(p['end']), float(p['spacing']))
        return R.polydata(ops.cutParallel(mesh, origin, normal, offsets))
    if op == 'implicit':
        function = ops.implicitFunction(p['shape'], p['centre'], p['axis'],
                                        float(p['radius']), float(p['angle']))
        return R.polydata(ops.cutImplicit(mesh, function))
    if op == 'wallOffset':
        return R.polydata(ops.offsetFromWalls(mesh, _walls(view, p.get('patches')), float(p['distance'])))
    if op == 'wallLayer':
        return R.polydata(ops.wallAdjacentCells(mesh, _walls(view, p.get('patches')), int(p['layers'])))
    if op == 'streamline':
        seeds = _seedPolyData(params.get('seeds') if params.get('seeds') is not None else np.zeros((0, 3)))
        return R.polydata(ops.streamlines(mesh, seeds, params.get('field') or 'U', p['direction'],
                                          float(p['maxLength']), int(p['maxSeeds'])))
    if op == 'resample':
        grid = _resampleGrid(mesh, p)
        if params.get('export'):
            return R.image(grid)
        return R.polydata(ops.gridSurface(grid))
    raise ValueError(f'{op!r} is not a derived operation on the volume')


# =========================================================================== scaffold.domain
@volume_op('scaffold.domain')
def domain(view, params):
    """``{'nCells', 'bounds'}`` of the internal mesh (why a sample is empty)."""
    mesh = view.internal()
    n = 0 if mesh is None else int(mesh.GetNumberOfCells())
    return R.numbers({'nCells': n, 'bounds': tuple(float(v) for v in mesh.GetBounds()) if n else None})


# =========================================================================== scaffold.snap
@volume_op('scaffold.snap')
def snapPoint(view, params):
    """The nearest cell centre (``cell_centre``) or mesh point (``mesh_point``) to ``point``.

    numbers: ``point`` (the snapped coordinates), ``index`` (cell or point id),
    ``distance``; ``index`` -1 when the mesh has no cells."""
    from vtkmodules.vtkCommonDataModel import vtkPointLocator
    mesh = view.internal()
    if mesh is None or mesh.GetNumberOfCells() == 0:
        return R.numbers({'index': -1}, 'the mesh that was read has no cells')
    p = _vec(params['point'], 'point')
    source = mesh
    if params.get('target', 'cell_centre') == 'cell_centre':
        from vtkmodules.vtkFiltersCore import vtkCellCenters
        centres = vtkCellCenters()
        centres.SetInputData(mesh)
        centres.Update()
        source = centres.GetOutput()
    locator = vtkPointLocator()
    locator.SetDataSet(source)
    locator.BuildLocator()
    k = locator.FindClosestPoint(p)
    if k < 0:
        return R.numbers({'index': -1}, 'no cell found near that point')
    q = tuple(float(c) for c in source.GetPoint(k))
    return R.numbers({'point': q, 'index': int(k), 'distance': float(math.dist(q, p))})
