#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P5's request kinds: numbers from the volume (R11.14 A2.4 P5).

The Results API (point probe, plot frames, cell selections and their
quantities), the Plots page line probe and the cell-selection graphic ask for
numbers through ``volume_ops.request``; the filters run here, where the volume
is held (local mode: the VTK worker of the window; server mode: A2.3's data
server).  FF-1115z.

| kind | what it gives |
|---|---|
| ``probe.points`` | cell id and cell value of a field at points (GFX-19) |
| ``probe.line`` | probed columns along points (line and curve plots, Plots page XY) |
| ``plot.frame`` | a plot frame: ``hist``, ``scatter`` (cells of a region), ``wall`` (a patch cut line) |
| ``plot.patches`` | the patch names of a region (the Plots page wall-patch scan, PLT-11) |
| ``selection.eval`` | a cell selection evaluated, fields reduced (CSL-11/12) |
| ``selection.series`` | a cell selection over several times, one request with progress (server mode) |
| ``selection.quantity`` | one Volume-report measurement of a cell selection |
| ``selection.surface`` | the outer surface of the selected cells (the graphic) |
| ``selection.cells`` | the selected volume cells (surface export of the derived scaffold) |
| ``selection.export`` | the selected cells written to a ``.vtu`` (CSL-13) |
| ``zone.map`` | the internal cell ids of a cell zone |

Region selection (``params['mode']``): ``held`` the ref's own volume
(``view.internal()``: a graphic's merged grid); ``named`` the child block
named ``region`` else the whole read (the API probe, FF-0758); ``case`` the
plot rule G9 (``_plot_frames.region_block``: '' merges every region of the
case, a region not read raises LookupError).

The VTK helpers below (``cellSizes``, ``probeColumns``, ``cellProbe``,
``wallCut``, ``pointToCellArray``, ``extractCells``, ``cellsSurface``) are the
one implementation; the window modules that used to build these filters
(``cell_selection_eval``, ``_plot_frames``, ``results_api.graphics``) call
them only from inside an operation, or on small surfaces.

No PySide6, no foamflow.main: every import of a FoamFlow module is inside a
function (the data server imports this package).
"""
from __future__ import annotations

import weakref

import numpy as np

from foamflow.volume_ops import result as R
from foamflow.volume_ops.registry import volume_op

HELD, NAMED, CASE = 'held', 'named', 'case'
MODES = (HELD, NAMED, CASE)

#: view -> {(mode, region): merged grid}; goes with the view (volume.release, eviction)
_selections: 'weakref.WeakKeyDictionary' = weakref.WeakKeyDictionary()


# =========================================================================== VTK helpers
def cellSizes(grid) -> np.ndarray:
    """|cell volume| per cell (vtkCellSizeFilter), as the plots and selections took it."""
    from vtkmodules.util.numpy_support import vtk_to_numpy
    from vtkmodules.vtkFiltersVerdict import vtkCellSizeFilter
    sizes = vtkCellSizeFilter()
    sizes.SetInputData(grid)
    sizes.SetComputeVertexCount(False)
    sizes.SetComputeLength(False)
    sizes.SetComputeArea(False)
    sizes.SetComputeVolume(True)
    sizes.SetComputeSum(False)
    sizes.Update()
    return np.abs(vtk_to_numpy(sizes.GetOutput().GetCellData().GetArray('Volume')))


def probeArrays(grid, pts):
    """``(valid mask, [(name, values)])`` of ``grid`` probed at ``pts`` (vtkProbeFilter)."""
    from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy
    from vtkmodules.vtkCommonCore import vtkPoints
    from vtkmodules.vtkCommonDataModel import vtkPolyData
    from vtkmodules.vtkFiltersCore import vtkProbeFilter

    pts = np.ascontiguousarray(np.asarray(pts, dtype=float))
    vp = vtkPoints()
    vp.SetData(numpy_to_vtk(pts, deep=True))       # PLT-07: the points in one copy
    poly = vtkPolyData()
    poly.SetPoints(vp)
    probe = vtkProbeFilter()
    probe.SetInputData(poly)
    probe.SetSourceData(grid)
    probe.Update()
    pd_ = probe.GetOutput().GetPointData()
    mask = pd_.GetArray('vtkValidPointMask')
    valid = vtk_to_numpy(mask).astype(bool) if mask is not None else np.ones(len(pts), bool)
    arrays = []
    for i in range(pd_.GetNumberOfArrays()):
        name = pd_.GetArrayName(i)
        if name == 'vtkValidPointMask':
            continue
        arrays.append((name, vtk_to_numpy(pd_.GetArray(i))))
    return valid, arrays


def expandColumns(arrays, wanted=()) -> dict:
    """One column per scalar array; a vector or tensor gives ``mag(name)`` and,
    when fields are named, its components (FF-0820 names)."""
    from foamflow.services.results_api._plot_frames import _VTK_COMPONENTS, _tensor_mag
    columns = {}
    for name, arr in arrays:
        if wanted and name not in wanted:
            continue
        if arr.ndim > 1:
            columns[f'mag({name})'] = _tensor_mag(arr)
            for c, suffix in enumerate(_VTK_COMPONENTS.get(arr.shape[1], ())):
                if wanted:
                    columns[f'{name}_{suffix}'] = arr[:, c]
        else:
            columns[name] = arr
    return columns


def probeColumns(grid, pts, wanted=()):
    """``(valid mask, {column: values})``: ``probeArrays`` then ``expandColumns``."""
    valid, arrays = probeArrays(grid, pts)
    return valid, expandColumns(arrays, wanted)


def _pointValue(grid, xyz, name: str):
    """FF-0758: a point-data field interpolated at ``xyz``; None when absent."""
    if grid.GetPointData().GetArray(name) is None:
        return None
    from vtkmodules.vtkCommonCore import vtkPoints
    from vtkmodules.vtkCommonDataModel import vtkPolyData
    from vtkmodules.vtkFiltersCore import vtkProbeFilter
    points = vtkPoints()
    points.InsertNextPoint(*xyz)
    at = vtkPolyData()
    at.SetPoints(points)
    probe = vtkProbeFilter()
    probe.SetInputData(at)
    probe.SetSourceData(grid)
    probe.Update()
    array = probe.GetOutput().GetPointData().GetArray(name)
    return None if array is None else tuple(float(v) for v in array.GetTuple(0))


def cellProbe(grid, xyz, name: str):
    """``(cell id, value tuple or None)`` of ``name`` at ``xyz``; cell -1 outside the mesh."""
    from vtkmodules.vtkCommonDataModel import vtkCellLocator
    locator = vtkCellLocator()
    locator.SetDataSet(grid)
    locator.BuildLocator()
    cell = int(locator.FindCell(list(xyz)))
    if cell < 0:
        return cell, None
    array = grid.GetCellData().GetArray(name)
    if array is None:
        return cell, _pointValue(grid, xyz, name)   # FF-0758: a PointData field
    return cell, tuple(float(v) for v in array.GetTuple(cell))


def wallCut(poly, normalAxis: int, origin):
    """The patch surface ``poly`` (point values) cut by the plane through
    ``origin`` normal to axis ``normalAxis``, joined into polylines."""
    from vtkmodules.vtkCommonDataModel import vtkPlane
    from vtkmodules.vtkFiltersCore import vtkCellDataToPointData, vtkCutter, vtkStripper
    c2p = vtkCellDataToPointData()
    c2p.SetInputData(poly)
    c2p.PassCellDataOff()
    c2p.Update()
    plane = vtkPlane()
    plane.SetOrigin(*origin)
    normal = [0.0, 0.0, 0.0]
    normal[int(normalAxis)] = 1.0
    plane.SetNormal(*normal)
    cutter = vtkCutter()
    cutter.SetInputData(c2p.GetOutput())
    cutter.SetCutFunction(plane)
    cutter.Update()
    strip = vtkStripper()
    strip.SetInputData(cutter.GetOutput())
    strip.Update()
    return strip.GetOutput()


def pointToCellArray(grid, name: str):
    """The point array ``name`` averaged to the cells (vtkPointDataToCellData), or None."""
    from vtkmodules.vtkFiltersCore import vtkPointDataToCellData
    p2c = vtkPointDataToCellData()
    p2c.SetInputData(grid)
    p2c.ProcessAllArraysOff()
    p2c.AddPointDataArray(name)
    p2c.PassPointDataOff()
    p2c.Update()
    return p2c.GetOutput().GetCellData().GetArray(name)


def extractCells(grid, cellIds):
    from vtkmodules.vtkFiltersCore import vtkExtractCells
    ids = np.ascontiguousarray(cellIds, dtype=np.int64)
    extract = vtkExtractCells()
    extract.SetInputData(grid)
    extract.SetCellIds(ids, len(ids))
    extract.Update()
    return extract.GetOutput()


def cellsSurface(cells, decomposed: bool = False):
    """The outer surface of the cell set ``cells``.

    One folder: vtkDataSetSurfaceFilter (as before).  Processor folders: the
    pieces were appended without merging points, so the faces two processors
    share are surface faces of the grid too; the outer-surface rule drops them
    (FF-1116a, ``rules.outerSurface``)."""
    from vtkmodules.vtkCommonDataModel import vtkPolyData
    out = vtkPolyData()
    if decomposed:
        from foamflow.volume_ops import rules
        out.ShallowCopy(rules.outerSurface([cells]))
        return out
    from vtkmodules.vtkFiltersGeometry import vtkDataSetSurfaceFilter
    surface = vtkDataSetSurfaceFilter()
    surface.SetInputData(cells)
    surface.Update()
    out.ShallowCopy(surface.GetOutput())
    return out


def patchMesh(mBlock, region: str, patch: str):
    """``patch``'s boundary polydata in ``region`` ('' = single region): what
    ``collectBoundaryMesh(mBlock, [(region, patch)])`` gives, without the event
    loop (one patch: no padding to do; a faceless patch gives an empty polydata)."""
    from vtkmodules.vtkCommonDataModel import vtkPolyData
    from vtkmodules.vtkFiltersCore import vtkAppendPolyData
    from foamflow_core.openfoam.polymesh import (VTK_MULTIBLOCK_DATA_SET, VTK_POLY_DATA, _boundaryBlockIsEmpty,
                                                 findBlock)
    if _boundaryBlockIsEmpty(mBlock, region, patch):
        return vtkPolyData()
    block = mBlock
    if region != '':
        block = findBlock(mBlock, region, VTK_MULTIBLOCK_DATA_SET)
        if block is None:
            raise AssertionError('Corrupted Case: Region not exists')
    block = findBlock(block, 'boundary', VTK_MULTIBLOCK_DATA_SET)
    if block is None:
        raise AssertionError('Corrupted Case: boundary group not exists')
    dataSet = findBlock(block, patch, VTK_POLY_DATA)
    if dataSet is None:
        raise AssertionError('Corrupted Case: boundary not exists')
    copy = vtkPolyData()        # never touch the reader's blocks (GFX-FU-013)
    copy.ShallowCopy(dataSet)
    append = vtkAppendPolyData()
    append.AddInputData(copy)
    append.Update()
    return append.GetOutput()


# =========================================================================== regions
def blockOf(view):
    """The reader block the view holds (the selection and wall rules need the
    region, zone and boundary blocks, not only the merged mesh)."""
    block = getattr(view, 'block', None)
    if block is None:
        raise LookupError(f'{view.ref!r} holds no reader block (released, or held as one grid)')
    return block


def _namedChild(block, region: str):
    from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet, vtkMultiBlockDataSet
    for i in range(block.GetNumberOfBlocks()):
        meta = block.GetMetaData(i) if block.HasMetaData(i) else None
        child = block.GetBlock(i)
        if meta is not None and meta.Get(vtkCompositeDataSet.NAME()) == region \
                and isinstance(child, vtkMultiBlockDataSet):
            return child
    return None


def selectRegion(block, region: str, mode: str):
    """The block of ``region`` by the rule ``mode`` (see the module notes)."""
    if mode == NAMED:
        return (_namedChild(block, region) if region else None) or block
    if mode == CASE:
        from foamflow.services.results_api._plot_frames import region_block
        return region_block(block, region or '')
    raise ValueError(f'region mode must be one of {MODES}, got {mode!r}')


def regionGrid(view, region: str = '', mode: str = HELD):
    """The merged internal mesh of ``region`` by the rule ``mode`` (cached with the view)."""
    if mode not in MODES:
        raise ValueError(f'region mode must be one of {MODES}, got {mode!r}')
    if mode == HELD or getattr(view, 'block', None) is None:
        return view.internal()
    cache = _selections.setdefault(view, {})
    key = (mode, region or '')
    grid = cache.get(key)
    if grid is None:
        from foamflow.volume_ops import rules
        from foamflow.volume_ops.view import internalLeaves
        grid = rules.mergePieces(internalLeaves(selectRegion(view.block, region or '', mode)))
        cache[key] = grid
    return grid


def _gridOf(view, params):
    return regionGrid(view, str(params.get('region') or ''), str(params.get('mode') or HELD))


# =========================================================================== frames as numbers
def frameNumbers(frame) -> dict:
    """A pandas frame as plain data (``frameOf`` rebuilds it); ``{'frame': None}`` for None."""
    if frame is None:
        return {'frame': None}
    attrs = {k: (np.asarray(v) if isinstance(v, np.ndarray) else v) for k, v in frame.attrs.items()}
    return {'frame': {'index': frame.index.to_numpy(), 'indexName': frame.index.name,
                      'columns': list(frame.columns), 'values': [frame[c].to_numpy() for c in frame.columns],
                      'attrs': attrs}}


def frameOf(numbers: dict):
    """The pandas frame ``frameNumbers`` gave, or None."""
    import pandas as pd
    data = numbers.get('frame')
    if data is None:
        return None
    frame = pd.DataFrame(dict(enumerate(data['values'])), index=pd.Index(data['index'], name=data['indexName']))
    frame.columns = list(data['columns'])
    frame.attrs.update(data.get('attrs') or {})
    return frame


# =========================================================================== probes
@volume_op('probe.points')
def probePoints(view, params):
    """``{'cells': [id], 'values': [tuple | None]}`` of ``params['field']`` at
    ``params['points']`` (cell values; a point-data field is interpolated)."""
    grid = _gridOf(view, params)
    name = str(params['field'])
    cells, values = [], []
    for xyz in params['points']:
        cell, value = cellProbe(grid, tuple(float(v) for v in xyz), name)
        cells.append(int(cell))
        values.append(value)
    return R.numbers({'cells': cells, 'values': values})


@volume_op('probe.line')
def probeLine(view, params):
    """``{'valid', 'names', 'columns'}`` of the volume probed at ``params['points']``
    (``wanted``: the fields to keep; none = every field)."""
    grid = _gridOf(view, params)
    valid, columns = probeColumns(grid, np.asarray(params['points'], dtype=float),
                                  tuple(params.get('wanted') or ()))
    return R.numbers({'valid': valid, 'names': list(columns), 'columns': list(columns.values())})


@volume_op('plot.frame')
def plotFrame(view, params):
    """A plot frame (``frameNumbers``): ``params['frame']`` is

    - ``hist``: ``quantity``, ``bins``, ``weight`` ('vol' | 'count') over the cells of the region;
    - ``scatter``: ``x``, ``y`` quantities, one row per cell;
    - ``wall``: the patch ``patch`` cut by the plane (``normal``, ``origin``), ordered by
      ``start`` / ``direction``, indexed by ``xAxis`` (``wanted``: the fields)."""
    from foamflow.base.plot import plot_builder
    kind = params['frame']
    if kind == 'hist':
        grid = _gridOf(view, params)
        weight = params.get('weight', 'vol')
        volumes = cellSizes(grid) if weight == 'vol' else None
        if volumes is not None and len(volumes) != grid.GetNumberOfCells():
            volumes = None
        return R.numbers(frameNumbers(plot_builder.histogramFrame(grid, params['quantity'], int(params['bins']),
                                                                  weight, volumes)))
    if kind == 'scatter':
        grid = _gridOf(view, params)
        return R.numbers(frameNumbers(plot_builder.scatterFrame(grid, params['x'], params['y'])))
    if kind == 'wall':
        from foamflow.services.results_api import _plot_frames
        patch = params['patch']
        poly = _wallPatch(blockOf(view), patch, str(params.get('region') or ''))
        start = params['start']
        start = tuple(start) if isinstance(start, (list, tuple, np.ndarray)) else start
        frame = _plot_frames.wall_frame(poly, patch, int(params['normal']), tuple(params['origin']), start,
                                        params['direction'], params['xAxis'], tuple(params.get('wanted') or ()))
        return R.numbers(frameNumbers(frame))
    raise ValueError(f'plot.frame: unknown frame {kind!r}')


@volume_op('plot.patches')
def plotPatches(view, params):
    """``{'names'}``: the patch names of ``params['region']`` ('' = every region of
    the case, in order, without repeats; PLT-11) in the held block (FF-1116l: the
    Plots page's wall-patch scan no longer reads the case in the window)."""
    from foamflow.services.results_api._plot_frames import patch_names
    block = getattr(view, 'block', None)
    if block is None:
        return R.numbers({'names': []}, reason='the volume is held as one grid (no boundary blocks)')
    return R.numbers({'names': patch_names(block, str(params.get('region') or ''))})


def _wallPatch(mBlock, patch: str, region: str):
    """``_plot_frames.region_boundary_mesh`` without the event loop (W4 PLOT G9 rules)."""
    from foamflow.services.results_api._plot_frames import mesh_regions, patch_regions
    holders = patch_regions(mBlock, patch)
    if region:
        if mesh_regions(mBlock) == ['']:
            region = ''
        if region not in holders:
            raise LookupError(f'region {region!r} has no patch {patch!r}')
    elif len(holders) != 1:
        raise LookupError(f'no patch {patch!r} in the case read' if not holders else
                          f'patch {patch!r} is in several regions ({", ".join(holders)}): name one')
    else:
        region = holders[0]
    return patchMesh(mBlock, region, patch)


# =========================================================================== cell selections
def _definition(params):
    from foamflow.base.selection.cell_selection import decode
    return decode(params['definition'])


def _resolver(params):
    """The expression answers the window looked up (CoreDB stays in the window)."""
    answers = params.get('expressions')
    if answers is None:
        return None
    answers = {str(k): (v[0], v[1]) for k, v in answers.items()}

    def resolve(expressionId):
        key = str(expressionId)
        if key in answers:
            return answers[key]
        return None, f'expression "{key}" was not resolved for this selection'
    return resolve


def resolverAnswers(resolver, ids) -> dict:
    """``{id: [array name | None, reason]}`` of ``resolver`` for ``ids`` (window side)."""
    if resolver is None:
        return None
    out = {}
    for i in ids:
        if i:
            name, why = resolver(str(i))
            out[str(i)] = [name, why]
    return out


def selectionAnswers(defn, resolver, extraIds=()) -> dict:
    """``resolverAnswers`` for the expression conditions of ``defn`` (and ``extraIds``)."""
    ids = {c.quantity.expressionId for c in defn.conditions if c.quantity.kind == 'expression'}
    ids |= {str(i) for i in extraIds if i}
    return resolverAnswers(resolver, sorted(str(i) for i in ids if i))


def selectionParams(defn, *, resolver=None, caseRoot=None, previousSignature=None, extraIds=(), **more) -> dict:
    """The params every ``selection.*`` request takes (window side)."""
    from foamflow.base.selection.cell_selection import encode
    return dict(more, definition=encode(defn), expressions=selectionAnswers(defn, resolver, extraIds),
                caseRoot=None if caseRoot is None else str(caseRoot), previousSignature=previousSignature)


def evaluationNumbers(ev, includeIds: bool = False) -> dict:
    out = {'status': ev.status, 'reason': ev.reason, 'scopedCount': ev.scopedCount,
           'scopedVolume': ev.scopedVolume, 'selectedCount': ev.selectedCount,
           'selectedVolume': ev.selectedVolume, 'fraction': ev.fraction, 'meshSignature': ev.meshSignature,
           'units': dict(ev.units), 'notes': list(ev.notes), 'text': ev.text, 'cellCount': int(ev.cellCount)}
    if includeIds:
        out['cellIds'] = np.asarray(ev.cellIds, dtype=np.int64)
        if ev.volumes is not None:
            out['volumes'] = np.asarray(ev.volumes, dtype=np.float64)
    return out


def reductionNumbers(red) -> dict:
    return {'mean': red.mean, 'integral': red.integral, 'unit': red.unit, 'status': red.status,
            'reason': red.reason, 'integralUnit': red.integralUnit}


def _cellArrayNames(grid) -> list:
    if grid is None:
        return []
    cd = grid.GetCellData()
    return [cd.GetArrayName(k) for k in range(cd.GetNumberOfArrays())]


@volume_op('selection.eval')
def selectionEval(view, params):
    """One time of a cell selection: ``{'evaluation', 'reductions', 'cellArrays'}``.

    params: ``definition`` (``cell_selection.encode``), ``expressions``
    (``resolverAnswers``), ``caseRoot``, ``previousSignature``, ``fields``
    (``[field, component, unit, expressionId, label]`` each), ``includeIds``."""
    from foamflow.services.results_api._cell_selection_series import SeriesField, evaluateBlock
    defn = _definition(params)
    fields = tuple(SeriesField(*[str(x) for x in f]) for f in params.get('fields') or ())
    point = evaluateBlock(defn, blockOf(view), caseRoot=params.get('caseRoot'), fieldResolver=_resolver(params),
                          previousSignature=params.get('previousSignature'), fields=fields)
    return R.numbers({'evaluation': evaluationNumbers(point.evaluation, bool(params.get('includeIds'))),
                      'reductions': [reductionNumbers(r) for r in point.reductions],
                      'cellArrays': _cellArrayNames(point.internal)})


def _sameTime(a, b) -> bool:
    from decimal import Decimal, InvalidOperation
    try:
        return Decimal(str(a).strip()) == Decimal(str(b).strip())
    except (InvalidOperation, ValueError):
        return str(a) == str(b)


def viewAtTime(view, timeValue):
    """The view of ``timeValue`` of ``view``'s case: ``view`` itself at its own
    time, else the data server's one-off read (``serving.viewOnce``: the warm
    reader, nothing kept, no held read pushed out).  Raises LookupError where
    there is no such read (local mode: the window loops over the times)."""
    ref = view.ref
    if _sameTime(timeValue, ref.time):
        return view
    from foamflow.volume_ops import serving
    viewOnce = getattr(serving, 'viewOnce', None)
    if viewOnce is None:
        raise LookupError('selection.series reads other times in the data server only (serving.viewOnce)')
    return viewOnce(ref.case, timeValue, ref.source, generation=ref.generation)


@volume_op('selection.series')
def selectionSeries(view, params):
    """A cell selection over several times in ONE request (FF-1116l, server mode):
    ``{'points': [{'time', 'evaluation', 'reductions'} | {'time', 'error'}]}``.

    params: as ``selection.eval`` plus ``times`` (time values as text).  Each
    time is read where the volume is (``viewAtTime``); progress after each time
    and a soft-cancel checkpoint between times (``job``).  A time that cannot be
    read gives its error, never 0; the series goes on with the next time.  The
    mesh signature carries from time to time as ``evaluate_series`` does."""
    from foamflow.volume_ops import job
    j = job.current()
    times = [str(t) for t in params.get('times') or ()]
    previous = params.get('previousSignature')
    points = []
    for i, t in enumerate(times):
        j.checkpoint()
        try:
            tview = viewAtTime(view, t)
        except Exception as error:      # noqa: BLE001 - one unreadable time is that time's reason
            points.append({'time': t, 'error': f'time {t} could not be read: {error}'})
        else:
            answer = selectionEval(tview, dict(params, previousSignature=previous)).value
            signature = answer['evaluation'].get('meshSignature')
            if signature:
                previous = signature
            points.append({'time': t, 'evaluation': answer['evaluation'], 'reductions': answer['reductions']})
        j.progress((i + 1) / len(times), f't = {t}')
    return R.numbers({'points': points})


@volume_op('selection.quantity')
def selectionQuantity(view, params):
    """One Volume-report measurement (``_quantity_cells.measure``) as plain data.

    params: ``definition``, ``expressions``, ``caseRoot``, ``previousSignature``,
    ``time``, ``op``, ``field`` (``[array, component, text, unitName]`` or None)."""
    import dataclasses
    from foamflow.services.results_api import _quantity_cells as qcells
    field = params.get('field')
    choice = qcells.FieldChoice(*[str(x) for x in field]) if field else None
    m = qcells.measure(_definition(params), blockOf(view), field=choice, op=params.get('op', 'volumeAverage'),
                       caseRoot=params.get('caseRoot'), time=params.get('time'),
                       previousSignature=params.get('previousSignature'), fieldResolver=_resolver(params))
    return R.numbers({'measurement': dataclasses.asdict(m)})


def _selected(view, params):
    """(internal mesh, evaluation) of the selection on the held block (derived_op's rules)."""
    from foamflow.base.selection.cell_selection_eval import evaluate
    from foamflow.base.selection.derived_op import regionMesh
    defn = _definition(params)
    block, internal = regionMesh(blockOf(view), defn.region)
    evaluation = evaluate(defn, block, internal, caseRoot=params.get('caseRoot'),
                          fieldResolver=_resolver(params))
    return internal, evaluation


@volume_op('selection.surface')
def selectionSurface(view, params):
    """The outer surface of the selected cells; an empty answer with the
    reason (``info['status'] == 'unavailable'``) when the selection cannot be decided."""
    from foamflow.base.selection.cell_selection_eval import exterior
    internal, evaluation = _selected(view, params)
    if evaluation.status == 'unavailable':
        return R.emptyPolydata(evaluation.reason, status='unavailable')
    return R.polydata(exterior(internal, evaluation, decomposed=view.layout == 'decomposed'),
                      status=evaluation.status)


@volume_op('selection.cells')
def selectionCells(view, params):
    """``{'cells': vtkUnstructuredGrid}``: the selected volume cells with every
    array plus ``Volume`` (what the surface export writes).  Server mode: the grid
    comes back through core's unstructured-grid return (``blocks``, shared memory)."""
    from foamflow.base.selection.cell_selection_eval import extract
    internal, evaluation = _selected(view, params)
    if evaluation.status == 'unavailable':
        return R.blocks({}, evaluation.reason, status='unavailable')
    return R.blocks({'cells': extract(internal, evaluation)}, status=evaluation.status)


@volume_op('selection.export')
def selectionExport(view, params):
    """The selected cells of one time written to ``params['path']`` (.vtu, CSL-13).

    params: as ``selection.eval``, plus ``path``, ``time`` (the value), ``selectionId``
    and ``units`` (``{array: unit}`` for every array the window found a header for;
    only the arrays of the evaluated mesh are written, in its order)."""
    from foamflow.base.selection.cell_selection_export import writeCellsVtu
    from foamflow.services.results_api._cell_selection_series import evaluateBlock
    defn = _definition(params)
    point = evaluateBlock(defn, blockOf(view), caseRoot=params.get('caseRoot'), fieldResolver=_resolver(params),
                          previousSignature=params.get('previousSignature'))
    given = params.get('units') or {}
    units = {a: given[a] for a in _cellArrayNames(point.internal) if a and a in given}
    written = writeCellsVtu(point.internal, point.evaluation, params['path'], time=params.get('time'),
                            selectionId=str(params.get('selectionId') or ''), units=units)
    return R.file(written.path, sha256=written.sha256, rows=int(written.rows), columns=list(written.columns),
                  evaluation=evaluationNumbers(point.evaluation))


@volume_op('zone.map')
def zoneMap(view, params):
    """``{'ids', 'reason'}``: the internal cell id of each cell of cell zone
    ``params['zone']`` in ``params['region']`` (``zone_map.mapZoneCells``; -1 = no
    usable match); ``ids`` None and the reason when the zone is not in the read."""
    from foamflow.base.selection.cell_selection_eval import findZoneLeaf
    from foamflow.base.selection.derived_op import regionMesh
    from foamflow.base.selection.zone_map import mapZoneCells
    zone = str(params['zone'])
    block, internal = regionMesh(blockOf(view), str(params.get('region') or ''))
    leaf = findZoneLeaf(block, zone)
    if leaf is None:
        return R.numbers({'ids': None, 'reason': f'cell zone "{zone}" is not in the block read'})
    zmap = mapZoneCells(leaf, internal)
    return R.numbers({'ids': np.asarray(zmap.ids, dtype=np.int64), 'reason': zmap.problem(zone)})
