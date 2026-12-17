#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P4's request kinds: sections, picking, point location, zone shells (R11.14 A2.4 P4).

Sub-plan: the lane A2.4 sub-plan, package P4.

| kind | params | result |
|---|---|---|
| ``section.prepare`` | ``handle``, ``boundsMin``/``boundsMax`` (or None), ``reduced`` (bool) | numbers: ``nCells``, ``reducedReady``, ``ms`` |
| ``section.cut`` | ``handle``, ``origin``, ``normal``, ``mode`` (``exact`` / ``preview`` / ``reduced``), ``budgetMs``, ``boundsMin``/``boundsMax`` | polydata; info ``exact``, ``ms`` |
| ``section.drag`` | ``handle``, ``state`` (``begin`` / ``end``) | numbers: ``overBudget`` |
| ``section.release`` | ``handle`` (None: every prepared cut of the volume) | numbers: ``released`` |
| ``select.prepare`` | - | numbers: ``nCells`` (the cell centres are computed and kept) |
| ``select.frustum`` | ``handle``, ``matrix`` (16), ``viewport`` (x0, y0, w, h), ``polygon`` [[x, y], ...] | polydata: the selected cells' surface; info ``nCells``, ``nPoints``, ``bounds``, ``statistics``, ``ids`` |
| ``select.byid`` | ``kind`` (``cell`` / ``point``), ``ident``, ``meshIds`` | polydata: the cell's surface (empty for a node); info ``found``, ``index``, ``where``, ``count``, ``rows`` |
| ``select.export`` | ``handle``, ``path`` | file: the .vtu of the selected cells with every field (empty ``reason`` when nothing is selected or the write failed) |
| ``select.release`` | ``handle`` | numbers: ``released`` |
| ``locate.point`` | ``point`` | numbers: ``inside``, ``cellId`` |
| ``locate.nearest`` | ``point`` | numbers: ``centre``, ``cellId`` (``cellId`` -1 when the volume is empty) |
| ``zone.surface`` | ``name``, ``region`` | polydata: the outer surface of the cell zone (FF-1115p rule); a face zone as read |
| ``section.cap`` | ``origin``, ``normal`` | polydata: the cap a plane clip of the held block leaves open (``_section.capPolyData`` of ``capSource``); R11.14 win |

State kept where the volume is (prepared section cuts, cell selections, the
locators, cell centres) lives on the view (``_opState``) and goes with it when
the volume is released or replaced.

"Latest wins" for section drags is the window's (``section_cut.SectionHandle``
and ``section_tool``): at most one cut per graphic is in flight, a newer plane
replaces the pending one, so a cut that has not started is never run.  A2.3's
server answers frames in order and cannot read its pipe during an
``Update()``, so the coalescing has to happen before the frame is sent.
"""
from __future__ import annotations

import threading
import time

import numpy as np

from foamflow.volume_ops import _pick
from foamflow.volume_ops import result as R
from foamflow.volume_ops import rules
from foamflow.volume_ops.registry import volume_op

_stateLock = threading.Lock()


class _State:
    def __init__(self):
        self.lock = threading.RLock()
        self.sections = {}          # handle -> LiveSectionCut
        self.selections = {}        # handle -> np.ndarray of internal cell ids
        self.locator = None         # (grid, vtkStaticCellLocator)
        self.centres = None         # (grid, (centres polydata, vtkPointLocator), centres ndarray)


def state(view) -> _State:
    """The P4 state of ``view`` (made on first use)."""
    with _stateLock:
        found = view.__dict__.get('_opState')
        if found is None:
            found = _State()
            view.__dict__['_opState'] = found
        return found


def _bounds(params):
    bmin, bmax = params.get('boundsMin'), params.get('boundsMax')
    if bmin is None or bmax is None:
        return None, None
    return tuple(float(v) for v in bmin), tuple(float(v) for v in bmax)


# --------------------------------------------------------------------------- sections
def _section(view, params, build: bool = True):
    from foamflow.volume_ops import _section as engine
    handle = str(params.get('handle') or '')
    st = state(view)
    with st.lock:
        cut = st.sections.get(handle)
        if cut is None and build:
            grid = view.internal()
            if grid is None or grid.GetNumberOfCells() == 0:
                return None
            data = grid.NewInstance()
            data.ShallowCopy(grid)          # the window may still read the held grid (report phase)
            cut = engine.LiveSectionCut(data)
            cut._clip = (None, None)
            st.sections[handle] = cut
        if cut is not None and 'boundsMin' in params:
            clip = _bounds(params)
            if clip != getattr(cut, '_clip', None):
                cut.set_bounds_clip(*clip)
                cut._clip = clip
        return cut


@volume_op('section.prepare')
def sectionPrepare(view, params):
    """The prepared cut of ``handle``: merged volume, plane cutter, and (``reduced``) the coarse image."""
    t0 = time.perf_counter()
    cut = _section(view, params)
    if cut is None:
        return R.numbers({'nCells': 0, 'reducedReady': False, 'ms': 0.0}, reason='the volume is empty')
    if params.get('reduced', True):
        cut.build_reduced()
    return R.numbers({'nCells': int(cut.merged_mesh.GetNumberOfCells()),
                      'reducedReady': bool(cut.reduced_ready),
                      'ms': (time.perf_counter() - t0) * 1000.0})


@volume_op('section.cut')
def sectionCut(view, params):
    """One plane cut of the prepared volume (prepared here if it is not yet)."""
    cut = _section(view, params)
    if cut is None:
        return R.emptyPolydata('the volume is empty', exact=True, ms=0.0)
    origin, normal = params['origin'], params['normal']
    mode = params.get('mode', 'exact')
    if mode == 'reduced':
        cut.build_reduced()
        pd, exact = cut.preview_reduced(origin, normal), False
    elif mode == 'preview':
        pd, exact = cut.preview(origin, normal, float(params.get('budgetMs', 50.0)))
    else:
        pd, exact = cut.cut(origin, normal), True
    return R.polydata(pd, exact=bool(exact), ms=float(cut.last_ms))


@volume_op('section.drag')
def sectionDrag(view, params):
    cut = _section(view, params, build=False)
    if cut is not None:
        if params.get('state') == 'begin':
            cut.begin_drag()
        else:
            cut.end_drag()
    return R.numbers({'overBudget': bool(cut.over_budget) if cut is not None else False})


@volume_op('section.release')
def sectionRelease(view, params):
    st = state(view)
    handle = params.get('handle')
    with st.lock:
        if handle is None:
            n = len(st.sections)
            st.sections.clear()
        else:
            n = int(st.sections.pop(str(handle), None) is not None)
    return R.numbers({'released': n})


# --------------------------------------------------------------------------- selection
def _centres(view):
    grid = view.internal()
    st = state(view)
    with st.lock:
        if st.centres is None or st.centres[0] is not grid:
            st.centres = (grid, None, _pick.cellCentres(grid))
        return grid, st.centres[2]


def _surfaceOfCells(cells):
    """The surface of extracted cells: the outer surface rule (FF-1115p), so the
    faces between selected cells of two processor pieces are not drawn."""
    return rules.outerSurface([cells])


@volume_op('select.prepare')
def selectPrepare(view, params):
    """Compute the cell centres the area selection projects (while the user draws)."""
    grid, centres = _centres(view)
    return R.numbers({'nCells': int(len(centres))})


@volume_op('select.frustum')
def selectFrustum(view, params):
    """Cells of the volume whose centre projects inside the display polygon,
    through the whole depth (the camera's matrix and viewport come as numbers)."""
    grid, centres = _centres(view)
    if grid is None or grid.GetNumberOfCells() == 0:
        return R.emptyPolydata('the volume is empty', nCells=0, nPoints=0, ids=np.zeros(0, np.int64))
    xs, ys, depth = _pick.projectWithMatrix(centres, params['matrix'], params['viewport'])
    hit = _pick.pointsInPolygon(xs, ys, [tuple(p) for p in params['polygon']])
    hit &= (depth >= 0.0) & (depth <= 1.0)
    ids = np.nonzero(hit)[0].astype(np.int64)
    st = state(view)
    with st.lock:
        st.selections[str(params.get('handle') or '')] = ids
    if ids.size == 0:
        return R.emptyPolydata('no cell centre inside the area', nCells=0, nPoints=0, ids=ids)
    cells = _pick.extractCells(grid, ids)
    surface = _surfaceOfCells(cells)
    return R.polydata(surface, nCells=int(cells.GetNumberOfCells()), nPoints=int(cells.GetNumberOfPoints()),
                      bounds=tuple(float(b) for b in cells.GetBounds()),
                      statistics=_pick.statistics(cells), ids=ids)


@volume_op('select.export')
def selectExport(view, params):
    """Write the cells of selection ``handle`` (every field) to ``path`` (.vtu)."""
    from vtkmodules.vtkIOXML import vtkXMLUnstructuredGridWriter
    st = state(view)
    with st.lock:
        ids = st.selections.get(str(params.get('handle') or ''))
    path = str(params['path'])
    if ids is None or ids.size == 0:
        return R.Result('file', None, 'nothing is selected')
    cells = _pick.extractCells(view.internal(), ids)
    writer = vtkXMLUnstructuredGridWriter()
    writer.SetFileName(path)
    writer.SetInputData(cells)
    started = time.time()
    ok = bool(writer.Write()) and not writer.GetErrorCode()
    try:
        from pathlib import Path
        stat = Path(path).stat()
        ok = ok and stat.st_size > 0 and stat.st_mtime >= started - 2.0
    except OSError:
        ok = False
    if not ok:
        return R.Result('file', None, f'could not write {path}')
    return R.file(path, nCells=int(cells.GetNumberOfCells()))


@volume_op('select.release')
def selectRelease(view, params):
    st = state(view)
    with st.lock:
        gone = st.selections.pop(str(params.get('handle') or ''), None)
    return R.numbers({'released': int(gone is not None)})


@volume_op('select.byid')
def selectById(view, params):
    """One cell or node of the volume by its id (OpenFOAM cell id = internal-mesh cell id)."""
    grid = view.internal()
    kind = 'point' if params.get('kind') == 'point' else 'cell'
    ident = int(params['ident'])
    count = int(grid.GetNumberOfCells() if kind == 'cell' else grid.GetNumberOfPoints()) if grid else 0
    index = ident
    if params.get('meshIds'):
        found = _pick.originalIdLookup(grid, kind, ident) if grid is not None else None
        if found is None:
            return R.emptyPolydata('not in this object', found=False, missing='meshId', count=count)
        index = found
    where = _pick.idLocation(grid, kind, index) if grid is not None else None
    if where is None:
        return R.emptyPolydata('no such id', found=False, missing='index', index=index, count=count)
    rows = _pick.fieldRowsById(grid, kind, index)
    info = dict(found=True, index=index, where=tuple(float(v) for v in where), count=count, rows=rows)
    if kind == 'cell':
        return R.polydata(_surfaceOfCells(_pick.extractCells(grid, [index])), **info)
    return R.emptyPolydata('a node', **info)


# --------------------------------------------------------------------------- location
def _locator(view):
    grid = view.internal()
    st = state(view)
    with st.lock:
        if st.locator is None or st.locator[0] is not grid:
            st.locator = (grid, _pick.buildCellLocator(grid))
        return grid, st.locator[1]


@volume_op('locate.point')
def locatePoint(view, params):
    """Is ``point`` inside the volume, and in which cell (the locator is built once per volume)."""
    point = [float(v) for v in params['point']]
    grid = view.internal()
    if grid is None or grid.GetNumberOfCells() == 0 or _pick.outsideBounds(point, grid.GetBounds()):
        return R.numbers({'inside': False, 'cellId': -1})
    _grid, locator = _locator(view)
    cellId = _pick.findCell(locator, point)
    return R.numbers({'inside': cellId > -1, 'cellId': cellId})


@volume_op('locate.nearest')
def locateNearest(view, params):
    """The cell centre of the volume nearest to ``point``."""
    grid = view.internal()
    if grid is None or grid.GetNumberOfCells() == 0:
        return R.numbers({'centre': None, 'cellId': -1}, reason='the volume is empty')
    st = state(view)
    with st.lock:
        if st.centres is None or st.centres[0] is not grid or st.centres[1] is None:
            out, locator = _pick.buildCentreLocator(grid)
            centres = st.centres[2] if st.centres is not None and st.centres[0] is grid else None
            st.centres = (grid, (out, locator), centres)
        out, locator = st.centres[1]
    index = int(locator.FindClosestPoint([float(v) for v in params['point']]))
    if index < 0:
        return R.numbers({'centre': None, 'cellId': -1}, reason='no cell found near that point')
    return R.numbers({'centre': tuple(float(v) for v in out.GetPoint(index)), 'cellId': index})


# --------------------------------------------------------------------------- zones
def zoneLeaves(block, name: str, region=None) -> list:
    """Every leaf named ``name`` under a zones group of ``block`` (within ``region``'s part)."""
    from foamflow.volume_ops._zones import zoneLeaves as leaves
    return leaves(block, name, region)


@volume_op('zone.surface')
def zoneSurface(view, params):
    """The shell of a cell zone: the outer surface of its pieces (FF-1115p: the
    faces two processor pieces share are not part of it).  A face zone comes
    back as read."""
    name = str(params['name'])
    pieces = zoneLeaves(getattr(view, 'block', None), name, params.get('region'))
    if not pieces:
        return R.emptyPolydata(f'zone "{name}" not found in the reader output', found=False)
    if all(p.IsA('vtkPolyData') for p in pieces):
        if len(pieces) == 1:
            out = pieces[0].NewInstance()
            out.ShallowCopy(pieces[0])
            return R.polydata(out, found=True, zoneKind='face')
        from vtkmodules.vtkFiltersCore import vtkAppendPolyData
        append = vtkAppendPolyData()
        for p in pieces:
            append.AddInputData(p)
        append.Update()
        return R.polydata(append.GetOutput(), found=True, zoneKind='face')
    return R.polydata(rules.outerSurface(pieces), found=True, zoneKind='cell')


@volume_op('section.cap')
def sectionCap(view, params):
    """The cap of a display clip on a block that holds volume cells (R11.14 win):
    made where the volume is, so the window's worker never surfaces the volume."""
    from foamflow.volume_ops._section import capPolyData, capSource
    source = getattr(view, 'block', None)
    if source is None:
        source = view.internal()
    if source is None:
        return R.emptyPolydata('the volume is empty')
    return R.polydata(capPolyData(capSource(source), params['origin'], params['normal']))
