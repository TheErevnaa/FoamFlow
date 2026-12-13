# -*- coding: utf-8 -*-
"""Plot frame builders for ``results().plots`` (W4 PLOT, seam S-COPY).

Copied from ``foamflow/view/results/plots/plots_page.py`` so the API needs no
view import (G-API-1a).  The view keeps its own copy until an integrator
re-points it; ``tests/test_w4_plot_frames_parity.py`` pins each copy to its
original over the input partitions:

=====================  =================================  ===============
here                   plots_page.py (W4 base 9a954c6e)    difference
=====================  =================================  ===============
``rewrite_base``       ``_rewriteBase``                    none
``quantity_label``     ``_quantityLabel``                  none
``history_data``       ``_historyData`` :722               W4-PLOT gaps G1/G2 (below)
``cell_volumes``       ``_cellVolumes``                    none
``histogram_frame``    ``_histogramFrame`` :773            none
``probe_frame``        ``_probeFrame`` :844                none
``wall_frame``         ``wallFrame`` :1141                 none
``parse_range``        ``_parseRange``                     none
``build_figure``       ``_buildFigure`` :1312              none
``write_frame``        ``_exportPlotData`` :163 csv/txt    no dialog
``ExportSpec``         ``view.shell.interfaces.ExportSpec`` field copy
``region_*_mesh``     ``_readInternalMesh`` / wall probe  G9 (one region; patch's region)
=====================  =================================  ===============

``history_data`` differs from ``_historyData`` in two places, both product
gaps found by W4 PLOT (scratch_w4plot/register_proposals.md):

* G1: OpenFOAM writes ``-VGREAT`` (-1.79769313486e+307) for a probe outside
  the mesh (probes.C).  The view plots it as data; here such a value is NaN
  and the column is reported in ``meta['sentinel_columns']``.
* G2: a ``volFieldValue`` file with two ``*Loc`` operations repeats the
  header words ``location`` / ``cell``; the view keeps the first column of
  each name and silently drops the rest.  Here a repeated column is renamed
  ``<name> (<k>)`` (k = 2, 3, ...) so no data is dropped.

Phase B re-pointed the view to these functions, so the GUI and the API share
one implementation; ``parse_range`` now refuses a malformed bound (G7) in
both, and the ``region_*`` readers (G9) serve both.
"""
from __future__ import annotations

import dataclasses
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from foamflow.base.plot import chart_palette, plot_paths

logger = logging.getLogger(__name__)

# plot_sections.SERIES_COLOURS (view); parity-tested.  LOOK-18: the shared
# colour-blind-safe cycle (figures are drawn on white: the light variant);
# after it the colours repeat dashed (R5-PLOT-03).
SERIES_COLOURS = chart_palette.seriesColours('light')
# |v| at or above this is OpenFOAM's VGREAT "no value" (probes outside the mesh)
VGREAT_SENTINEL = 1.0e300


# ---------------------------------------------------------------- history (time plots)
def rewrite_base(path: Path):
    """``<stem>`` of a same-start-time rewrite ``<stem>_<t><suffix>``, else None."""
    from foamflow.services.results import result_files
    stem, suffix = (path.stem, path.suffix) if path.suffix else (path.name, '')
    head, sep, tail = stem.rpartition('_')
    if not sep or not head:
        return None
    try:
        float(tail)
    except ValueError:
        return None
    candidate = head + suffix
    return candidate if result_files.has_restart_sibling(path, candidate) else None


def quantity_label(root: Path, path: Path) -> str:
    """``<functionDir rel>/<file>`` for a file in a numeric start-time directory."""
    try:
        float(path.parent.name)
    except ValueError:
        return path.relative_to(root).as_posix()
    name = rewrite_base(path) or path.name
    return f'{path.parent.parent.relative_to(root).as_posix()}/{name}'


def _unique_columns(df: pd.DataFrame) -> pd.DataFrame:
    """G2: ``location, cell, ..., location, cell`` -> ``location, ..., location (2)``."""
    seen: dict = {}
    names = []
    for c in df.columns:
        k = seen.get(c, 0) + 1
        seen[c] = k
        names.append(c if k == 1 else f'{c} ({k})')
    out = df.copy()
    out.columns = names
    return out


def _mask_sentinels(df: pd.DataFrame):
    """G1: -VGREAT/+VGREAT -> NaN; returns (frame, [masked column names])."""
    values = df.to_numpy(dtype=float, copy=True)
    hit = np.abs(values) >= VGREAT_SENTINEL
    if not hit.any():
        return df, []
    values[hit] = np.nan
    cols = [str(c) for c, h in zip(df.columns, hit.any(axis=0)) if h]
    return pd.DataFrame(values, index=df.index, columns=df.columns), cols


def history_data(root: Path, paths, reader=None):
    """``(frame or None, failed, meta)`` for a time plot (``_historyData`` + G1/G2).

    ``reader``: the series reader (default ``readOutputSeries``)."""
    if reader is None:
        from foamflow.openfoam.post_processing.post_file_reader import readOutputSeries as reader
    frames, failed, masked = [], [], []
    for p in paths:
        label = quantity_label(root, Path(p))
        try:
            df = reader(p)
        except Exception as exc:
            logger.warning('failed reading %s: %s', p, exc)
            failed.append((str(p), str(exc)))
            continue
        if df.empty:
            continue
        df = _unique_columns(df)
        df, cols = _mask_sentinels(df)
        prefix = label.rsplit('/', 1)[0] if '/' in label else Path(label).stem
        masked += [f'{prefix}/{c}' for c in cols]
        frames.append(df.add_prefix(f'{prefix}/'))
    if not frames:
        return None, failed, {'sentinel_columns': masked}
    data = pd.concat(frames, axis=1, sort=True)
    data = data.loc[:, ~data.columns.duplicated()]     # the same file picked twice
    return data, failed, {'sentinel_columns': masked}


# ---------------------------------------------------------------- mesh frames
def cell_volumes(internal):
    from vtkmodules.util.numpy_support import vtk_to_numpy
    from vtkmodules.vtkFiltersVerdict import vtkCellSizeFilter
    sizes = vtkCellSizeFilter()
    sizes.SetInputData(internal)
    sizes.SetComputeVertexCount(False)
    sizes.SetComputeLength(False)
    sizes.SetComputeArea(False)
    sizes.SetComputeVolume(True)
    sizes.SetComputeSum(False)
    sizes.Update()
    return np.abs(vtk_to_numpy(sizes.GetOutput().GetCellData().GetArray('Volume')))


def histogram_frame(internal, name, bins):
    """``_histogramFrame``: volume-fraction histogram of ``name`` (None when absent)."""
    from vtkmodules.util.numpy_support import vtk_to_numpy
    arr = internal.GetCellData().GetArray(name)
    weighted = arr is not None
    if arr is None:
        arr = internal.GetPointData().GetArray(name)
    if arr is None:
        return None
    values = vtk_to_numpy(arr)
    if values.ndim > 1:
        values = np.linalg.norm(values, axis=1)
    values, volumes, dropped = finite_values(name, values, cell_volumes(internal) if weighted else None)
    total = volumes.sum() if weighted else 0.0
    if weighted and np.isfinite(total) and total > 0:
        counts, edges = np.histogram(values, bins=bins, weights=volumes)
        counts = counts / total
        column = f'volume fraction({name})'
    else:
        counts, edges = np.histogram(values, bins=bins)
        column = f"{'cell' if weighted else 'point'} count({name}, unweighted)"
    centers = 0.5 * (edges[:-1] + edges[1:])
    return note_dropped(pd.DataFrame({column: counts}, index=pd.Index(centers, name=name)), name, dropped)


# The component order of VTK arrays from vtkOpenFOAMReader: a symmTensor is reordered to VTK's XX YY ZZ XY YZ XZ;
# a tensor keeps OpenFOAM's row order.
_VTK_COMPONENTS = {3: ('x', 'y', 'z'), 6: ('xx', 'yy', 'zz', 'xy', 'yz', 'xz'),
                   9: ('xx', 'xy', 'xz', 'yx', 'yy', 'yz', 'zx', 'zy', 'zz')}


def _tensor_mag(arr):
    """mag() as OpenFOAM takes it: the vector length, or the tensor's Frobenius norm (a symmTensor's off-diagonal
    components count twice, magSqr(symmTensor) in SymmTensorI.H)."""
    if arr.shape[1] == 6:
        return np.sqrt((arr[:, :3] ** 2).sum(axis=1) + 2.0 * (arr[:, 3:] ** 2).sum(axis=1))
    return np.linalg.norm(arr, axis=1)


def probe_frame(internal, pts, x, xLabel, wanted=()):
    """``_probeFrame``: probe ``internal`` at ``pts``, one column per array."""
    from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy
    from vtkmodules.vtkCommonCore import vtkPoints
    from vtkmodules.vtkCommonDataModel import vtkPolyData
    from vtkmodules.vtkFiltersCore import vtkProbeFilter

    vp = vtkPoints()
    # PLT-07: the points in one copy, not a Python loop
    vp.SetData(numpy_to_vtk(np.ascontiguousarray(np.asarray(pts, dtype=float)), deep=True))
    poly = vtkPolyData()
    poly.SetPoints(vp)
    probe = vtkProbeFilter()
    probe.SetInputData(poly)
    probe.SetSourceData(internal)
    probe.Update()
    pd_ = probe.GetOutput().GetPointData()
    mask = pd_.GetArray('vtkValidPointMask')
    valid = vtk_to_numpy(mask).astype(bool) if mask is not None else np.ones(len(pts), bool)
    columns = {}
    for i in range(pd_.GetNumberOfArrays()):
        name = pd_.GetArrayName(i)
        if name == 'vtkValidPointMask' or (wanted and name not in wanted):
            continue
        arr = vtk_to_numpy(pd_.GetArray(i))
        if arr.ndim > 1:
            # FF-0820: a symmTensor (6) or tensor (9) gets its own component names, not 'xyz'[:n] (which cut it
            # to three columns named _x/_y/_z), and the magnitude of the whole tensor
            columns[f'mag({name})'] = _tensor_mag(arr)
            for c, suffix in enumerate(_VTK_COMPONENTS.get(arr.shape[1], ())):
                if wanted:
                    columns[f'{name}_{suffix}'] = arr[:, c]
        else:
            columns[name] = arr
    return note_outside(pd.DataFrame(columns, index=pd.Index(x, name=xLabel))[valid], len(pts), pts, valid)


def wall_frame(poly, patch, normalAxis, origin, start, direction, xAxis, wanted=()):
    """``wallFrame``: the patch cut by the plane through ``origin`` normal to
    ``normalAxis``, ordered by ``plot_paths.wallPath``, indexed by ``xAxis``."""
    from vtkmodules.util.numpy_support import vtk_to_numpy
    from vtkmodules.vtkCommonDataModel import vtkPlane
    from vtkmodules.vtkFiltersCore import vtkCutter, vtkStripper
    from vtkmodules.vtkFiltersCore import vtkCellDataToPointData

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
    out = strip.GetOutput()
    if out.GetNumberOfPoints() == 0 or out.GetNumberOfLines() == 0:
        return None
    best = None
    lines = out.GetLines()
    lines.InitTraversal()
    from vtkmodules.vtkCommonCore import vtkIdList
    ids = vtkIdList()
    while lines.GetNextCell(ids):
        if best is None or ids.GetNumberOfIds() > len(best):
            best = [ids.GetId(i) for i in range(ids.GetNumberOfIds())]
    pts = vtk_to_numpy(out.GetPoints().GetData())[best]
    ordered, cols = plot_paths.wallPath(pts, normalAxis, start, direction)
    src = vtk_to_numpy(out.GetPoints().GetData())[best]
    nearest = [int(np.argmin(np.linalg.norm(src - p, axis=1))) for p in ordered]
    pd_ = out.GetPointData()
    columns = {}
    for i in range(pd_.GetNumberOfArrays()):
        name = pd_.GetArrayName(i)
        if wanted and name not in wanted:
            continue
        arr = vtk_to_numpy(pd_.GetArray(i))[best][nearest]
        if arr.ndim > 1:
            # FF-0820: a symmTensor (6) or tensor (9) gets its own component names, not 'xyz'[:n] (which cut it
            # to three columns named _x/_y/_z), and the magnitude of the whole tensor
            columns[f'mag({name})'] = _tensor_mag(arr)
            for c, suffix in enumerate(_VTK_COMPONENTS.get(arr.shape[1], ())):
                if wanted:
                    columns[f'{name}_{suffix}'] = arr[:, c]
        else:
            columns[name] = arr
    frame = pd.DataFrame(columns, index=pd.Index(cols[xAxis], name=xAxis))
    frame.attrs['points'] = np.asarray(ordered, dtype=float)
    return frame


# ---------------------------------------------------------------- regions (W4 PLOT G9)
def _named_children(mBlock):
    """``{name: block}`` of ``mBlock``'s direct children that are multiblocks."""
    from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet, vtkMultiBlockDataSet
    out = {}
    for i in range(mBlock.GetNumberOfBlocks()):
        block = mBlock.GetBlock(i)
        if mBlock.HasMetaData(i) and isinstance(block, vtkMultiBlockDataSet):
            out[mBlock.GetMetaData(i).Get(vtkCompositeDataSet.NAME())] = block
    return out


def mesh_regions(mBlock) -> list:
    """Region names of a reader output: the top-level blocks that hold an
    ``internalMesh`` or a ``boundary``; ``['']`` when there are none (a
    single-region case).  A multi-region case that keeps its undivided
    ``constant/polyMesh`` (splitMeshRegions leaves it) also gives the block
    ``defaultRegion``: it is not one of the case's regions and is never read
    (merging it counted every cell twice and padded the regions' fields with
    NaN, G9)."""
    named = [name for name, block in _named_children(mBlock).items()
             if name != 'defaultRegion' and ('boundary' in _named_children(block) or _has_internal(block))]
    return named or ['']


def _has_internal(mBlock) -> bool:
    from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet
    return any(mBlock.HasMetaData(i) and
               mBlock.GetMetaData(i).Get(vtkCompositeDataSet.NAME()) == 'internalMesh'
               for i in range(mBlock.GetNumberOfBlocks()))


def region_block(mBlock, region: str = ''):
    """The block of ``region`` ('' = every region of the case).  A region the
    reader did not return raises LookupError naming the regions it did return."""
    regions = mesh_regions(mBlock)
    if regions == ['']:
        return mBlock                    # a single-region case: its one region is the case
    if not region:                       # every named region, not the default one
        from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet, vtkMultiBlockDataSet
        children = _named_children(mBlock)
        out = vtkMultiBlockDataSet()
        for i, name in enumerate(regions):
            out.SetBlock(i, children[name])
            out.GetMetaData(i).Set(vtkCompositeDataSet.NAME(), name)
        return out
    block = _named_children(mBlock).get(region)
    if block is None:
        raise LookupError(f'region {region!r} is not in the case read '
                          f'(regions: {", ".join(regions)})')
    return block


async def region_internal_mesh(mBlock, region: str = ''):
    """Internal mesh of ``region`` only; '' merges every region of the case
    (as the view did before G9, minus the undivided default mesh)."""
    from foamflow_core.openfoam.polymesh import collectInternalMesh
    return await collectInternalMesh(region_block(mBlock, region))


def patch_regions(mBlock, patch: str) -> list:
    """The regions whose ``boundary`` block holds ``patch`` ('' = single region)."""
    out = []
    for region in mesh_regions(mBlock):
        block = mBlock if region == '' else _named_children(mBlock)[region]
        boundary = _named_children(block).get('boundary')
        if boundary is not None and patch in _leaf_names(boundary):
            out.append(region)
    return out


def _leaf_names(mBlock) -> set:
    from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet
    return {mBlock.GetMetaData(i).Get(vtkCompositeDataSet.NAME())
            for i in range(mBlock.GetNumberOfBlocks()) if mBlock.HasMetaData(i)}


async def region_boundary_mesh(mBlock, patch: str, region: str = ''):
    """``patch``'s boundary mesh.  With no ``region`` the patch is looked up in
    every region (G9: a multi-region case has no top-level ``boundary``); a
    patch found in none, or in more than one region, raises LookupError."""
    from foamflow_core.openfoam.polymesh import collectBoundaryMesh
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
    return await collectBoundaryMesh(mBlock, [(region, patch)])


# ---------------------------------------------------------------- figure + files
@dataclass
class ExportSpec:
    """Field copy of ``foamflow.view.shell.interfaces.ExportSpec`` (WP-27b), so
    ``base.render.image_export.export`` gets the same request without a view import."""
    path: str = ''
    fmt: str = 'png'
    vector: bool = False
    widthPx: int = 1920
    heightPx: int = 1080
    sizeByPrint: bool = False
    printWidthMm: float = 0.0
    printHeightMm: float = 0.0
    dpi: int = 300
    colouring: str = 'colour'
    crop: str = 'none'
    cropRegion: Optional[tuple] = None
    background: Optional[str] = None
    transparent: bool = False
    removeWhite: bool = False
    title: str = ''
    ruler: bool = False
    legend: bool = True
    annotations: bool = True
    asSeen: bool = False
    multiPagePdf: bool = False
    zip: bool = False
    afterExport: str = 'none'
    jpegQuality: int = 95
    extra: dict = field(default_factory=dict)


def parse_range(lo, hi):
    """``_parseRange``: (min, max) from two optional texts; None when both open.

    W4 PLOT G7: a text that is neither empty, 'auto' nor a finite number raises
    ValueError (it used to read as 'auto' and silently drop the user's limit).
    ``plots_page._parseRange`` delegates here, so the editor and the API agree."""
    def one(text):
        raw = (text or '').strip()
        if raw.lower() in ('', 'auto'):
            return None
        try:
            value = float(raw)
        except ValueError:
            raise ValueError(f'Axis range: {raw!r} is not a number (use a number or auto)') from None
        if not np.isfinite(value):
            raise ValueError(f'Axis range: {raw!r} is not a finite number')
        return value
    a, b = one(lo), one(hi)
    return None if a is None and b is None else (a, b)


def build_figure(data: pd.DataFrame, spec):
    """``_buildFigure``: matplotlib Figure for ``data`` (sizes in pixels at 100 dpi)."""
    from matplotlib.figure import Figure
    from foamflow.base.plot import plot_charts as _pc
    extra = spec.extra
    dpi = 100
    fig = Figure(figsize=(spec.widthPx / dpi, spec.heightPx / dpi), dpi=dpi)
    ax = fig.subplots()
    lw = extra.get('lineWidth', chart_palette.MPL_LINE_WIDTH)
    marker = extra.get('marker') or None
    styles = list(extra.get('styles') or [])
    nStyles = len(styles)
    for i, column in enumerate(data.columns):
        style = styles[i % nStyles] if nStyles else ('markers' if extra.get('scatter') else 'line')
        ys = data[column]
        ys = ys[ys.notna()]
        ax.plot(ys.index.to_numpy(dtype=float), ys.to_numpy(dtype=float),
                linestyle='none' if style == 'markers' else _pc.lineStyle(i, len(SERIES_COLOURS)),
                marker=(marker or 'o') if style in ('markers', 'both') else marker,
                markersize=3 if style == 'markers' else 5, linewidth=lw,
                color=SERIES_COLOURS[i % len(SERIES_COLOURS)], label=str(column))
    for label, frame in extra.get('overlays') or []:
        for column in frame.columns:
            ys = frame[column]
            ys = ys[ys.notna()]
            ax.plot(ys.index.to_numpy(dtype=float), ys.to_numpy(dtype=float),
                    linestyle='--' if len(ys) > 40 else 'none', marker='s', markersize=4,
                    markerfacecolor='none', linewidth=lw * 0.8, color='0.35',
                    label=f'{label}: {column}')
    ax.set_xlabel(str(extra.get('xLabel') or data.index.name or ''))
    if extra.get('yLabel'):
        ax.set_ylabel(str(extra['yLabel']))
    elif len(data.columns) >= 1:
        ax.set_ylabel(_pc.autoYLabel(data, extra))   # R5-PLOT-03: never an untitled Y axis
    if extra.get('logY'):
        ax.set_yscale('log')
    ax.grid(bool(extra.get('grid', True)))
    where = _pc.legendWhere(extra.get('legendLoc', 'inside'), len(data.columns))
    if spec.legend and where != 'off' and (len(data.columns) or extra.get('overlays')):
        if where == 'outside':
            ax.legend(loc='upper left', bbox_to_anchor=(1.02, 1.0), borderaxespad=0.0)
        else:
            ax.legend(loc='best')
    xr, yr = extra.get('xRange'), extra.get('yRange')
    if xr:
        ax.set_xlim(left=xr[0], right=xr[1])
    if yr:
        ax.set_ylim(bottom=yr[0], top=yr[1])
    size = extra.get('fontSize', 11)
    ax.tick_params(labelsize=size)
    ax.xaxis.label.set_size(size)
    ax.yaxis.label.set_size(size)
    if ax.get_legend() is not None:
        for text in ax.get_legend().get_texts():
            text.set_fontsize(size)
    if spec.title:
        ax.set_title(spec.title, fontsize=size)
    if extra.get('reverseX'):
        ax.invert_xaxis()
    chart_palette.styleMplAxes(ax)   # LOOK-18: axis, grid and legend colours from the chart tokens
    fig.tight_layout()
    return fig


def write_frame(data: pd.DataFrame, path, fmt: str = 'csv') -> Path:
    """``_exportPlotData`` csv/txt branch without the dialog.  pandas writes the
    shortest round-trip repr of every value, x included: read back with a
    round-trip float parser (``pd.read_csv(..., float_precision='round_trip')``)
    each value is bit-identical at its own dtype."""
    path = Path(path)
    if fmt == 'csv':
        data.to_csv(path)
    elif fmt == 'txt':
        data.to_csv(path, sep='\t')
    else:
        raise ValueError(f'unknown data format {fmt!r}')
    return path


def replace_spec(spec: ExportSpec, **changes) -> ExportSpec:
    return dataclasses.replace(spec, **changes)


# ---------------------------------------------------------------- particle clouds by region (G10)
def _particle_io():
    from foamflow.base.render import particle_io
    return particle_io


def cloud_mesh_regions(root) -> list:
    """Regions of a case with their own ``constant/<region>/polyMesh``,
    sorted; ``['']`` for a single-region case."""
    const = Path(root) / 'constant'
    try:
        names = sorted(d.name for d in const.iterdir()
                       if d.is_dir() and d.name != 'polyMesh' and (d / 'polyMesh').is_dir())
    except OSError:
        names = []
    return names or ['']


def time_clouds(root, dir_name: str) -> dict:
    """``{cloud: [region, ...]}`` of the clouds written at one time: the
    case-level ``<t>/lagrangian`` (region ``''``) and, on a multi-region case,
    each region's ``<t>/<region>/lagrangian`` (OpenFOAM writes a region's
    cloud there).  W4 PLOT G10: the case-level directory alone missed every
    cloud of a multi-region case."""
    io = _particle_io()
    tdir = Path(root) / str(dir_name)
    out: dict = {}
    for name in io.cloudsIn(tdir):
        out.setdefault(name, []).append('')
    for region in cloud_mesh_regions(root):
        if region:
            for name in io.cloudsIn(tdir / region):
                out.setdefault(name, []).append(region)
    return out


def cloud_region(root, dir_name: str, cloud: str, region: str = '') -> Optional[str]:
    """The region whose ``lagrangian`` holds ``cloud`` at ``dir_name``: the
    given ``region`` (``''`` = case level) when it holds it, else ``None``.
    With no region, the one region holding it; ``LookupError`` when two do."""
    holders = time_clouds(root, dir_name).get(cloud, [])
    if region:
        return region if region in holders else None
    if len(holders) > 1:
        raise LookupError(f'cloud {cloud!r} is written in regions {", ".join(r or "(case)" for r in holders)}: '
                          'choose a region')
    return holders[0] if holders else None


def read_cloud(root, dir_name: str, cloud: str, wanted=None, region: str = ''):
    """One cloud at one written time, read where OpenFOAM writes it (G10):
    ``<t>/lagrangian`` on the case mesh, or ``<t>/<region>/lagrangian`` on
    ``constant/<region>/polyMesh``.  An absent cloud gives an empty cloud
    (``particle_io.readCloudDir``'s contract).  A region's moving mesh
    (``<t>/<region>/polyMesh``) is not read: positions use the constant
    region mesh, the per-particle fields (what a histogram reads) do not
    depend on it."""
    io = _particle_io()
    root = Path(root)
    holder = cloud_region(root, dir_name, cloud, region)
    if not holder:
        if region and holder is None:
            return io.ParticleCloud(name=cloud, family='')
        return io.readCloudDir(root / str(dir_name), cloud, wanted=wanted, baseDir=root)
    # loadMesh(base, timeName=<region>) looks in <base>/<region>/polyMesh first
    return io.readCloudDir(root / str(dir_name) / holder, cloud, wanted=wanted, baseDir=root / 'constant')


def case_clouds(root) -> dict:
    """``{cloud: [region, ...]}`` over every written time of the case root
    (``''`` = the case-level ``lagrangian``), G10."""
    out: dict = {}
    for _t, d in sorted(_particle_io()._timeDirs(Path(root))):
        for name, regions in time_clouds(root, d.name).items():
            held = out.setdefault(name, [])
            held.extend(r for r in regions if r not in held)
    return out


# ---------------------------------------------------------------- P3 plot notes
def finite_values(name, values, volumes=None):
    """PLT-06: ``(values, volumes, (dropped, total))`` with the NaN / Inf values
    left out (a multi-region merge pads a field a region lacks with NaN).
    ``values`` None stays None; no finite value left raises ValueError."""
    from foamflow.base.plot.plot_builder import finiteValues
    return finiteValues(name, values, volumes)


def note_dropped(frame, name, dropped):
    from foamflow.base.plot.plot_builder import noteDropped
    return noteDropped(frame, name, dropped)


def note_outside(frame, total: int, pts=None, valid=None, limit: int = 5):
    """PLT-09: say how many sample points fell outside the mesh (they are
    dropped), and which: the first ``limit`` as ``#n (x, y, z)`` (R6)."""
    dropped = int(total) - len(frame)
    if dropped > 0:
        text = (f'{dropped} of {int(total)} sample points are outside the mesh '
                f'and were left out')
        if pts is not None and valid is not None and len(pts) == len(valid):
            bad = np.flatnonzero(~np.asarray(valid, bool))
            named = ', '.join(f'#{i + 1} (' + ', '.join(f'{v:.6g}' for v in pts[i]) + ')' for i in bad[:limit])
            text += f': {named}' + (f' and {len(bad) - limit} more' if len(bad) > limit else '')
        frame.attrs['note'] = text + '.'
    return frame


def patch_names(mBlock, region: str = '') -> list:
    """PLT-11: the patch names of ``region`` ('' = every region of the case, in
    order, without repeats) -- a multi-region case has no top-level ``boundary``."""
    regions = mesh_regions(mBlock)
    if region and regions != ['']:
        regions = [region] if region in regions else []
    out = []
    for name in regions:
        block = mBlock if name == '' else _named_children(mBlock)[name]
        boundary = _named_children(block).get('boundary')
        if boundary is None:
            continue
        from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet
        for i in range(boundary.GetNumberOfBlocks()):
            n = boundary.GetMetaData(i).Get(vtkCompositeDataSet.NAME()) if boundary.HasMetaData(i) else ''
            if n and n not in out:
                out.append(n)
    return out


# --- P4 PLOT (append): bar / pie / box / polar charts and the axis controls -------------
# ``build_figure`` keeps its X-Y body above; the chart kind and the axis options
# (``plot_chart_options.chartExtra``) are applied by ``plot_charts.build``.
_build_xy_figure = build_figure


def build_figure(data: pd.DataFrame, spec):  # noqa: F811
    """``_buildFigure``: the figure for ``spec.extra['chart']`` (X-Y by default)."""
    from foamflow.base.plot import plot_charts
    return plot_charts.build(data, spec, _build_xy_figure)

