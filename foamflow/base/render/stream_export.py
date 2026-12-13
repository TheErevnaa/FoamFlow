#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Streamline / pathline CSV export that can rebuild the lines (GH RS, S-D10).

The generic point CSV (exporters.savePolyDataCsv) writes points only: the line
a point belongs to (cell data SeedIds, the polyline connectivity) is lost.
Here every row carries

    line_id      the polyline (cell) the point is on, 0..n-1
    seed_id      the seed the line started from; with "Forward and backward"
                 the two halves of one streamline share it
    point_index  the position along that polyline, from the seed
    arc_length   the distance along that polyline from the seed

then x, y, z and the point arrays.  Vectorised (numpy), no per-point Python loop.
"""
from __future__ import annotations

from pathlib import Path

from foamflow.core_utils.atomic_io import atomic_path

import numpy as np
from vtkmodules.util.numpy_support import vtk_to_numpy


def _lines(polyData):
    lines = polyData.GetLines() if polyData is not None else None
    if lines is None or lines.GetNumberOfCells() == 0:
        return np.zeros(1, dtype=np.int64), np.zeros(0, dtype=np.int64)
    return (vtk_to_numpy(lines.GetOffsetsArray()).astype(np.int64),
            vtk_to_numpy(lines.GetConnectivityArray()).astype(np.int64))


def streamlineTable(polyData) -> tuple[list[str], np.ndarray]:
    """(header, rows) of the CSV: one row per point of each polyline."""
    offsets, connectivity = _lines(polyData)
    counts = np.diff(offsets)
    nLines = len(counts)
    lineId = np.repeat(np.arange(nLines, dtype=np.int64), counts)
    starts = np.repeat(offsets[:-1], counts)
    pointIndex = np.arange(len(connectivity), dtype=np.int64) - starts

    if len(connectivity):
        xyz = vtk_to_numpy(polyData.GetPoints().GetData()).astype(float)[connectivity]
        step = np.zeros(len(connectivity))
        step[1:] = np.linalg.norm(np.diff(xyz, axis=0), axis=1)
        step[pointIndex == 0] = 0.0
        arc = np.cumsum(step)
        arc -= np.repeat(arc[offsets[:-1]], counts)
    else:
        xyz = np.zeros((0, 3))
        arc = np.zeros(0)

    seeds = polyData.GetCellData().GetArray('SeedIds') if polyData is not None else None
    if seeds is not None and seeds.GetNumberOfTuples() == nLines:
        seedId = np.repeat(vtk_to_numpy(seeds).astype(np.int64), counts)
    else:
        seedId = lineId.copy()

    header = ['line_id', 'seed_id', 'point_index', 'arc_length', 'x', 'y', 'z']
    columns = [lineId, seedId, pointIndex, arc, xyz[:, 0], xyz[:, 1], xyz[:, 2]]
    pd = polyData.GetPointData() if polyData is not None else None
    for i in range(pd.GetNumberOfArrays() if pd is not None else 0):
        arr = pd.GetArray(i)
        if arr is None or not arr.GetName():
            continue
        values = vtk_to_numpy(arr).reshape(polyData.GetNumberOfPoints(), -1)[connectivity]
        comps = values.shape[1]
        if comps == 1:
            header.append(arr.GetName())
        else:
            header.extend(f'{arr.GetName()}_{c}' for c in range(comps))
        columns.extend(values[:, c].astype(float) for c in range(comps))
    rows = np.column_stack(columns) if len(connectivity) else np.zeros((0, len(header)))
    return header, rows


def saveStreamlinesCsv(polyData, path) -> Path:
    path = Path(path)
    header, rows = streamlineTable(polyData)
    fmt = ['%d'] * 3 + ['%.10g'] * (len(header) - 3)   # line_id, seed_id, point_index
    with atomic_path(path) as _tmp, open(_tmp, 'w', newline='') as f:
        f.write(','.join(header) + '\n')
        if len(rows):
            np.savetxt(f, rows, delimiter=',', fmt=fmt)
    return path
