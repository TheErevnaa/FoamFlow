#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Exports of a cell selection: the selected cells (VTU) and the quantities (CSV).

The writers live here, in the pure selection package, so that the Results API
(``services/results_api``) never writes a file itself.

VTU (``writeCellsVtu``): the selected volume cells of one time with every cell
and point array, the ``Volume`` cell array [m3], and field data
``TimeValue``, ``Region``, ``SelectionDefinition`` (the one-line text),
``SelectionId``, ``Units`` (``name=unit`` pairs separated by ``;``), plus
``SelectionJSON`` (the stored definition: each bound in the field file's units
and as typed), ``Status``, ``Reason``, ``SelectedCells`` and
``SelectedVolume``.  An empty or unavailable selection writes a file with no
cell and its status, so a series keeps one file per time.

CSV (``writeQuantitiesCsv``): a header row, a units row, then one row per
time with the columns time, status, reason, region, selection, definition,
cells selected, cells scoped, selected volume, scoped volume, fraction of scope
[%], and the mean and the integral of every field.  A value that is not known
(unavailable) is an empty cell; a zero is written as ``0``.

Whole-cell semantics: a selected cell counts with its full volume.
"""
from __future__ import annotations

import csv
import hashlib
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from foamflow.base.render.surface_export import seriesPath, timeTag  # noqa: F401  (re-exported helpers)

CSV_COLUMNS = ('time', 'status', 'reason', 'region', 'selection', 'definition', 'cells selected',
               'cells scoped', 'selected volume', 'scoped volume', 'fraction of scope')
CSV_UNITS = ('', '', '', '', '', '', '', '', 'm3', 'm3', '%')


@dataclass(frozen=True)
class WrittenFile:
    """One file a writer produced."""
    path: Path
    sha256: str
    rows: int = 0               # CSV data rows / VTU cells
    columns: tuple = ()         # CSV header / VTU cell arrays


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- VTU
def _stringArray(name: str, value: str):
    from vtkmodules.vtkCommonCore import vtkStringArray
    a = vtkStringArray()
    a.SetName(name)
    a.InsertNextValue(str(value))
    return a


def _doubleArray(name: str, value: float):
    from vtkmodules.vtkCommonCore import vtkDoubleArray
    a = vtkDoubleArray()
    a.SetName(name)
    a.SetNumberOfTuples(1)
    a.SetValue(0, float(value))
    return a


def unitsText(units: dict) -> str:
    """``Volume=m3;T=K`` from ``{'Volume': 'm3', 'T': 'K'}`` (insertion order)."""
    return ';'.join(f'{k}={v}' for k, v in units.items())


def cellsDataSet(internal, evaluation, *, time=None, selectionId: str = '', units: Optional[dict] = None):
    """The VTU content: ``extract(internal, evaluation)`` with the export field data."""
    from foamflow.base.selection.cell_selection import encode
    from foamflow.base.selection.cell_selection_eval import extract
    grid = extract(internal, evaluation)
    fd = grid.GetFieldData()
    try:
        t = float(time)
    except (TypeError, ValueError):
        t = None
    if t is not None and math.isfinite(t):
        fd.AddArray(_doubleArray('TimeValue', t))
    defn = evaluation.definition
    fd.AddArray(_stringArray('Region', defn.region if defn is not None else ''))
    fd.AddArray(_stringArray('SelectionDefinition', evaluation.text))
    fd.AddArray(_stringArray('SelectionId', selectionId))
    allUnits = {'Volume': evaluation.units.get('volume', 'm3') if evaluation.units else 'm3'}
    allUnits.update(units or {})
    fd.AddArray(_stringArray('Units', unitsText(allUnits)))
    fd.AddArray(_stringArray('SelectionJSON', encode(defn) if defn is not None else ''))
    fd.AddArray(_stringArray('Status', evaluation.status))
    fd.AddArray(_stringArray('Reason', evaluation.reason))
    return grid


def writeCellsVtu(internal, evaluation, path, *, time=None, selectionId: str = '',
                  units: Optional[dict] = None) -> WrittenFile:
    """Write the selected volume cells of one time to ``path`` (.vtu)."""
    from vtkmodules.vtkIOXML import vtkXMLUnstructuredGridWriter
    grid = cellsDataSet(internal, evaluation, time=time, selectionId=selectionId, units=units)
    path = Path(path)
    if path.suffix.lower() != '.vtu':
        path = path.with_suffix('.vtu')
    path.parent.mkdir(parents=True, exist_ok=True)
    writer = vtkXMLUnstructuredGridWriter()
    writer.SetFileName(str(path))
    writer.SetInputData(grid)
    if not writer.Write():
        raise OSError(f'Could not write {path}.')
    cd = grid.GetCellData()
    names = tuple(cd.GetArrayName(i) for i in range(cd.GetNumberOfArrays()))
    return WrittenFile(path, _sha256(path), grid.GetNumberOfCells(), names)


# ---------------------------------------------------------------- CSV
def formatNumber(value, precision: int = 6) -> str:
    """'' for an unknown value, ``0`` for zero, else ``precision`` significant digits."""
    if value is None:
        return ''
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, int):
        return str(value)
    try:
        v = float(value)
    except (TypeError, ValueError):
        return ''
    if not math.isfinite(v):
        return ''
    if v == 0.0:
        return '0'
    return f'{v:.{int(precision)}g}'


def _timeText(row) -> str:
    name = getattr(row, 'time', '')
    return str(name) if name not in (None, '') else formatNumber(getattr(row, 'time_value', None))


def quantityTable(report, precision: int = 6) -> tuple:
    """(header, units, rows) of the CSV for a report.

    ``report`` (duck-typed: the Results API ``CellSelectionReport``) has
    ``region``, ``name``, ``text``, ``fields`` (each with ``label``, ``unit``,
    ``integral_unit``) and ``rows`` (each with ``time``, ``status``,
    ``reason``, ``selected_count``, ``scoped_count``, ``selected_volume``,
    ``scoped_volume``, ``fraction`` (0..1) and ``values``: one item per field
    with ``mean`` and ``integral``)."""
    header = list(CSV_COLUMNS)
    units = list(CSV_UNITS)
    for f in report.fields:
        header += [f'mean {f.label}', f'integral {f.label}']
        units += [f.unit or '', f.integral_unit or '']
    out = []
    for row in report.rows:
        fraction = None if row.fraction is None else 100.0 * float(row.fraction)
        line = [_timeText(row), row.status, row.reason, report.region, report.name, report.text,
                formatNumber(row.selected_count, precision), formatNumber(row.scoped_count, precision),
                formatNumber(row.selected_volume, precision), formatNumber(row.scoped_volume, precision),
                formatNumber(fraction, precision)]
        for value in row.values:
            line += [formatNumber(value.mean, precision), formatNumber(value.integral, precision)]
        out.append(line)
    return header, units, out


def writeQuantitiesCsv(report, path, *, precision: int = 6) -> WrittenFile:
    """Write the quantity table of ``report`` to ``path`` (UTF-8 CSV)."""
    header, units, rows = quantityTable(report, precision)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', newline='', encoding='utf-8') as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerow(units)
        writer.writerows(rows)
    return WrittenFile(path, _sha256(path), len(rows), tuple(header))
