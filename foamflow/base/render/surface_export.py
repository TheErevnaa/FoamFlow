#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Export a surface's data set to a file (P4 SURF-19).

Formats (key -> (label, file filter, extension)):

* ``csv``     one row per point: x, y, z, then every point field (vector
               components as ``U_0 U_1 U_2``); cell fields are averaged to the
               points; a ``time`` column when the time is known.
* ``vtk``     VTK XML (.vtp polydata / .vtu grid / .vti voxel grid), every
               field, the time in field data ``TimeValue``.
* ``legacy``  legacy VTK (.vtk), every field, the time in ``TimeValue``.
* ``stl``     binary STL of the triangulated surface (geometry only: STL holds
               no fields).
* ``ensight`` EnSight Gold (.case + .geo + one file per field), the time in
               the case file.

``exportSeries`` writes one file (set) per time with the time in its name.
Pure VTK + stdlib; no Qt.
"""
from __future__ import annotations

import csv
import math
import re
from pathlib import Path

from foamflow.core_utils.atomic_io import atomic_path, atomic_write_text
from typing import Optional

FORMATS = {
    'csv': ('CSV (points and fields)', 'CSV files (*.csv)', '.csv'),
    'vtk': ('VTK XML (all fields)', 'VTK XML files (*.vtp *.vtu *.vti)', '.vtp'),
    'legacy': ('Legacy VTK (all fields)', 'VTK files (*.vtk)', '.vtk'),
    'stl': ('STL (geometry only)', 'STL files (*.stl)', '.stl'),
    'ensight': ('EnSight Gold', 'EnSight case (*.case)', '.case'),
}


class ExportError(ValueError):
    """The data set cannot be written in that format; the text is shown."""


def _xmlExtension(data) -> str:
    if data.IsA('vtkPolyData'):
        return '.vtp'
    if data.IsA('vtkImageData'):
        return '.vti'
    if data.IsA('vtkUnstructuredGrid'):
        return '.vtu'
    if data.IsA('vtkStructuredGrid'):
        return '.vts'
    return '.vtk'


def defaultExtension(fmt: str, data=None) -> str:
    if fmt == 'vtk' and data is not None:
        return _xmlExtension(data)
    return FORMATS[fmt][2]


def timeTag(time) -> str:
    """A file-name-safe form of a time value ('0.5' -> 't0.5')."""
    text = str(time).strip()
    return 't' + re.sub(r'[^0-9A-Za-z.+-]', '_', text)


def _stampTime(data, time):
    if time is None:
        return data
    from vtkmodules.vtkCommonCore import vtkDoubleArray
    try:
        value = float(time)
    except (TypeError, ValueError):
        return data
    copy = data.NewInstance()
    copy.ShallowCopy(data)
    array = vtkDoubleArray()
    array.SetName('TimeValue')
    array.SetNumberOfTuples(1)
    array.SetValue(0, value)
    copy.GetFieldData().AddArray(array)
    return copy


def _surface(data):
    from foamflow.base.render.surface_ops import asPolyData
    if data.IsA('vtkImageData'):
        from foamflow.base.render.surface_ops import gridSurface
        return gridSurface(data)
    return asPolyData(data)


def _writeCsv(data, path: Path, time) -> None:
    # R11.14 A2.4 P2: the cell-to-point pass on the written surface lives in
    # volume_ops.surface_build (cellToPointOnSurface): a surface, not the
    # volume, so it stays in the window; it returns ``data`` itself when the
    # surface has no cell fields (FA-RR4-1 below).  The converted point
    # fields are written after the surface's own point fields, and a name
    # the surface already has as a point field is not written twice.
    from foamflow.volume_ops.surface_build import cellToPointOnSurface
    pointNames = {data.GetPointData().GetArrayName(i)
                  for i in range(data.GetPointData().GetNumberOfArrays())}
    work = cellToPointOnSurface(data)
    columns = []
    seen = set()
    # FA-RR4-1: with no cell arrays `work` is `data` and both point-data objects
    # are one wrapper, so an identity test dropped every point field.
    sources = [(data.GetPointData(), False)]
    if work is not data:
        sources.append((work.GetPointData(), True))
    for source, converted in sources:
        for i in range(source.GetNumberOfArrays()):
            array = source.GetArray(i)
            name = source.GetArrayName(i)
            if array is None or not name or name in seen or name == 'vtkValidPointMask':
                continue
            if converted and name in pointNames:
                continue
            seen.add(name)
            columns.append((name, array, array.GetNumberOfComponents()))
    header = ['x', 'y', 'z']
    for name, _array, n in columns:
        header.extend([name] if n == 1 else [f'{name}_{c}' for c in range(n)])
    if time is not None:
        header.append('time')
    with atomic_path(path) as _tmp, open(_tmp, 'w', newline='', encoding='utf-8') as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        for i in range(data.GetNumberOfPoints()):
            row = list(data.GetPoint(i))
            for _name, array, n in columns:
                row.extend(array.GetTuple(i)[:n])
            if time is not None:
                row.append(time)
            writer.writerow(row)


def _writeEnSight(data, path: Path, time) -> list[Path]:
    from vtkmodules.vtkCommonCore import vtkIntArray
    from vtkmodules.vtkIOParallel import vtkEnSightWriter
    # R11.14 A2.4 P2: the surface as an unstructured grid for the EnSight
    # writer (volume_ops.surface_build.asUnstructuredSurface); a voxel
    # resample is written as its grid surface.
    from foamflow.volume_ops.surface_build import asUnstructuredSurface
    grid = asUnstructuredSurface(_surface(data) if data.IsA('vtkImageData') else data)
    if grid.GetNumberOfCells() == 0:
        raise ExportError('The surface is empty: there is nothing to write.')
    blocks = vtkIntArray()
    blocks.SetName('BlockId')
    blocks.SetNumberOfTuples(grid.GetNumberOfCells())
    blocks.Fill(1)
    grid.GetCellData().AddArray(blocks)
    base = path.stem if path.suffix.lower() == '.case' else path.name
    before = ({p: p.stat().st_mtime_ns for p in path.parent.iterdir() if p.is_file()}
              if path.parent.is_dir() else {})   # FA-A78-12: a rewrite counts too
    writer = vtkEnSightWriter()
    writer.SetPath(str(path.parent))
    writer.SetBaseName(base)
    writer.SetInputData(grid)
    writer.SetTimeStep(0)
    writer.Write()
    writer.WriteCaseFile(1)
    case = _requestedCaseName(path.parent / f'{base}.0.case', base)   # FF-0763: <base>.case
    written = sorted(p for p in path.parent.iterdir() if p.is_file() and before.get(p) != p.stat().st_mtime_ns)
    # FF-0763: taken after the rename, so the list names <base>.case
    if time is not None and case.is_file():
        text = case.read_text(encoding='utf-8')
        if 'TIME' not in text:
            text = text.rstrip() + (f'\n\nTIME\ntime set: 1\nnumber of steps: 1\n'
                                    f'filename start number: 0\nfilename increment: 1\n'
                                    f'time values: {float(time):.12g}\n')
            atomic_write_text(case, text)
    return written or [case]


# FF-0763: vtkEnSightWriter names the case file <base>.<timestep>.case; the
# export writes the name the user chose, <base>.case (the geometry and
# variable files it lists keep their names).
def _requestedCaseName(written: Path, base: str) -> Path:
    import os
    wanted = written.parent / f'{base}.case'
    if written.is_file():
        os.replace(written, wanted)
    return wanted


def writeDataSet(data, path, fmt: str, time=None) -> list[Path]:
    """Write ``data`` to ``path`` in ``fmt``; returns the files written."""
    if fmt not in FORMATS:
        raise ExportError(f'Unknown export format {fmt!r}.')
    if data is None or data.GetNumberOfPoints() == 0:
        raise ExportError('The surface is empty: there is nothing to write.')
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if fmt == 'csv':
        _writeCsv(data, path, time)
        return [path]
    if fmt == 'stl':
        from vtkmodules.vtkFiltersCore import vtkTriangleFilter
        from vtkmodules.vtkIOGeometry import vtkSTLWriter
        tri = vtkTriangleFilter()
        tri.SetInputData(_surface(data))
        tri.PassLinesOff()
        tri.PassVertsOff()
        tri.Update()
        if tri.GetOutput().GetNumberOfPolys() == 0:
            raise ExportError('STL holds triangles only, and this surface has no faces '
                              '(lines or points): choose CSV or VTK.')
        writer = vtkSTLWriter()
        writer.SetFileName(str(path))
        writer.SetInputData(tri.GetOutput())
        writer.SetFileTypeToBinary()
        if not writer.Write():
            raise ExportError(f'Could not write {path}.')
        return [path]
    if fmt == 'ensight':
        return _writeEnSight(data, path, time)
    stamped = _stampTime(data, time)
    if fmt == 'legacy':
        from vtkmodules.vtkIOLegacy import vtkDataSetWriter
        writer = vtkDataSetWriter()
        writer.SetFileTypeToBinary()
    else:
        from vtkmodules.vtkIOXML import vtkXMLDataSetWriter
        writer = vtkXMLDataSetWriter()
        wanted = _xmlExtension(data)
        if path.suffix.lower() != wanted:
            path = path.with_suffix(wanted)
    writer.SetFileName(str(path))
    writer.SetInputData(stamped)
    if not writer.Write():
        raise ExportError(f'Could not write {path}.')
    return [path]


def seriesPath(path, time) -> Path:
    """``path`` with the time tag before the extension: surf.csv -> surf_t0.5.csv."""
    path = Path(path)
    return path.with_name(f'{path.stem}_{timeTag(time)}{path.suffix}')


async def exportSeries(scaffold, path, fmt: str, times, meshAt) -> list[Path]:
    """Write ``scaffold`` at every time in ``times``; ``meshAt(time)`` is an async
    callable returning the reader multiblock for that time.  One file (set) per
    time, named with ``seriesPath``."""
    written = []
    build = getattr(scaffold, 'getExportDataSet', None) or scaffold.getDataSet
    from foamflow.volume_ops import client
    for time in times:
        mesh = await meshAt(time)
        try:
            data = await build(mesh)
        finally:
            # R11.14 A2.4 P2: a volume ``meshAt`` had held for this time is let go
            ref = client.refOf(mesh)
            if ref is not None and client.isHeld(ref):
                client.release(ref)
        written.extend(writeDataSet(data, seriesPath(path, time), fmt, time))
    return written


def finiteTime(time) -> Optional[float]:
    try:
        value = float(time)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None
