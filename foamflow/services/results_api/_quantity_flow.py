#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Net, forward, reverse and absolute flow rows of a surface report (CS E, P3-03).

The Python side of ``foamflow.openfoam.function_objects.flow_operations``:
it turns the results of the two ``surfaceFieldValue`` function objects (the
``sum`` / ``orientedSum`` and the ``sumMag`` of the flux field) into the four
report rows ``net``, ``forward``, ``reverse`` and ``absolute``, with the unit
taken from the flux field's dimensions (m³/s for a volume flux, kg/s for a
mass flux). Reverse flow is a positive magnitude.

Three entry points, one result type (``FlowReport``):

* ``flowReport(net, absolute, ...)``          two numbers;
* ``flowReportFromText(netText, absText)``    the text of two
                                              ``surfaceFieldValue.dat`` files;
* ``flowReportFromOutputs(netOut, absOut)``   two objects with
                                              ``frame('surfaceFieldValue.dat')``
                                              (``report_runner.ReportOutput``).

``quantityResult(report)`` turns a FlowReport into the ``QuantityResult``
table of the Quantities page. Nothing here writes a file.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Sequence

from foamflow.openfoam.function_objects.flow_operations import combine

DAT_FILE = 'surfaceFieldValue.dat'

FLOW_ROW_NAMES = ('net', 'forward', 'reverse', 'absolute')
FLOW_ROW_LABELS = {
    'net': 'Net flow',
    'forward': 'Forward flow',
    'reverse': 'Reverse flow (magnitude)',
    'absolute': 'Absolute flow',
}

VOLUME_FLUX_DIMS = (0, 3, -1, 0, 0, 0, 0)
MASS_FLUX_DIMS = (1, 0, -1, 0, 0, 0, 0)


@dataclass(frozen=True)
class FlowRow:
    name: str                     # net | forward | reverse | absolute
    label: str
    value: Optional[float]
    unit: str
    reason: str = ''              # why value is None


@dataclass(frozen=True)
class FlowReport:
    """The four rows at the last time, and the series over every time read.

    ``series`` rows are ``(time, net, forward, reverse, absolute)``; a value is
    None at a time where it is unknown."""
    rows: tuple
    unit: str
    time: Optional[float] = None
    notes: tuple = ()
    series: tuple = ()

    def value(self, name: str) -> Optional[float]:
        return next(r.value for r in self.rows if r.name == name)


def flowUnit(dimensions) -> tuple:
    """(unit, note) of the flux field's dimensions: m³/s, kg/s, or '' with a note."""
    if dimensions is None:
        return '', 'the flux field dimensions are unknown, so the flow unit is unknown'
    dims = (tuple(int(round(float(d))) for d in dimensions) + (0,) * 7)[:7]
    if dims == VOLUME_FLUX_DIMS:
        return 'm³/s', ''
    if dims == MASS_FLUX_DIMS:
        return 'kg/s', ''
    return '', f'the flux field has dimensions {list(dims)}, neither a volume nor a mass flux'


def _rows(net, absolute, unit: str, scale: float) -> tuple:
    split = combine(None if net is None else net * scale, None if absolute is None else absolute * scale)
    values = {'net': split.net, 'forward': split.forward, 'reverse': split.reverse, 'absolute': split.absolute}
    rows = []
    for name in FLOW_ROW_NAMES:
        v = values[name]
        rows.append(FlowRow(name, FLOW_ROW_LABELS[name], v, unit, '' if v is not None else split.note))
    return tuple(rows), split.note


def flowReport(net: Optional[float], absolute: Optional[float], *, dimensions=None, unit: Optional[str] = None,
               scale: float = 1.0, scaleNote: str = '', time: Optional[float] = None) -> FlowReport:
    """The four rows from the two numbers. ``unit`` overrides the unit from
    ``dimensions``; ``scale`` multiplies both inputs (e.g. a reference density
    turning a volume flux into a mass flow, explained by ``scaleNote``)."""
    notes = []
    if unit is None:
        unit, unitNote = flowUnit(dimensions)
        if unitNote:
            notes.append(unitNote)
    if scaleNote:
        notes.append(scaleNote)
    rows, splitNote = _rows(net, absolute, unit, scale)
    if splitNote:
        notes.append(splitNote)
    return FlowReport(rows, unit, time, tuple(notes))


def parseSurfaceFieldValueText(text: str) -> tuple:
    """(column titles, rows) of a v13 ``surfaceFieldValue.dat``: the last ``#``
    line is the title line (``# Time <tab> sum(phi)``); each data row is
    ``[time, value, ...]`` as floats (a value that is not a number is None)."""
    titles, rows = [], []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith('#'):
            body = s[1:].strip()
            if body.startswith('Time'):
                titles = body.split()
            continue
        parts = s.split()
        row = []
        for p in parts:
            try:
                row.append(float(p))
            except ValueError:
                row.append(None)
        if row and row[0] is not None:
            rows.append(row)
    return titles, rows


def _seriesOf(text: str, what: str) -> dict:
    titles, rows = parseSurfaceFieldValueText(text)
    if not rows:
        raise ValueError(f'the {what} result has no data row')
    if len(rows[0]) < 2:
        raise ValueError(f'the {what} result has no value column')
    return {row[0]: row[1] for row in rows if len(row) > 1}


def _report(netSeries: dict, absSeries: dict, *, dimensions, unit, scale, scaleNote) -> FlowReport:
    times = sorted(set(netSeries) | set(absSeries))
    last = times[-1]
    head = flowReport(netSeries.get(last), absSeries.get(last), dimensions=dimensions, unit=unit,
                      scale=scale, scaleNote=scaleNote, time=last)
    notes = list(head.notes)
    if last not in netSeries or last not in absSeries:
        notes.append(f'the net and absolute results do not both have time {last:g}')
    series = []
    for t in times:
        split = combine(None if netSeries.get(t) is None else netSeries[t] * scale,
                        None if absSeries.get(t) is None else absSeries[t] * scale)
        series.append((t, split.net, split.forward, split.reverse, split.absolute))
    return FlowReport(head.rows, head.unit, last, tuple(notes), tuple(series) if len(series) > 1 else ())


def _failed(reason: str, unit: str) -> FlowReport:
    rows = tuple(FlowRow(n, FLOW_ROW_LABELS[n], None, unit, reason) for n in FLOW_ROW_NAMES)
    return FlowReport(rows, unit, None, (reason,))


def flowReportFromText(netText: str, absoluteText: str, *, dimensions=None, unit: Optional[str] = None,
                       scale: float = 1.0, scaleNote: str = '') -> FlowReport:
    """The four rows from the text of the two ``surfaceFieldValue.dat`` files."""
    shownUnit = unit if unit is not None else flowUnit(dimensions)[0]
    try:
        netSeries = _seriesOf(netText, 'net')
        absSeries = _seriesOf(absoluteText, 'absolute')
    except ValueError as e:
        return _failed(str(e), shownUnit)
    return _report(netSeries, absSeries, dimensions=dimensions, unit=unit, scale=scale, scaleNote=scaleNote)


def flowReportFromFiles(netPath, absolutePath, *, dimensions=None, unit: Optional[str] = None,
                        scale: float = 1.0, scaleNote: str = '') -> FlowReport:
    """The four rows from the two ``surfaceFieldValue.dat`` files (read only)."""
    shownUnit = unit if unit is not None else flowUnit(dimensions)[0]
    texts = []
    for what, p in (('net', netPath), ('absolute', absolutePath)):
        try:
            texts.append(Path(p).read_text(encoding='utf-8', errors='replace'))
        except OSError as e:
            return _failed(f'the {what} result {Path(p).as_posix()} cannot be read: {e}', shownUnit)
    return flowReportFromText(texts[0], texts[1], dimensions=dimensions, unit=unit, scale=scale,
                              scaleNote=scaleNote)


def _frameSeries(output, what: str) -> dict:
    df = output.frame(DAT_FILE)
    if df is None or len(df) == 0 or not len(df.columns):
        raise ValueError(f'the {what} result has no data row')
    out = {}
    for t, value in zip(df.index, df.iloc[:, 0]):
        try:
            v = float(value)
        except (TypeError, ValueError):
            v = None
        out[float(t)] = v if v is None or math.isfinite(v) else None
    return out


def flowReportFromOutputs(netOutput, absoluteOutput, *, dimensions=None, unit: Optional[str] = None,
                          scale: float = 1.0, scaleNote: str = '') -> FlowReport:
    """The four rows from two report outputs (``report_runner.ReportOutput`` or
    anything with ``frame('surfaceFieldValue.dat')`` returning a time-indexed frame)."""
    shownUnit = unit if unit is not None else flowUnit(dimensions)[0]
    try:
        netSeries = _frameSeries(netOutput, 'net')
        absSeries = _frameSeries(absoluteOutput, 'absolute')
    except Exception as e:          # ReportError and friends: the reason is the message
        return _failed(str(e), shownUnit)
    return _report(netSeries, absSeries, dimensions=dimensions, unit=unit, scale=scale, scaleNote=scaleNote)


def quantityResult(report: FlowReport, surfaceLabel: str = ''):
    """The Quantities-page table of a FlowReport: one row per flow, 'unknown' where
    the value is None, the series over time when there is one."""
    from foamflow.services.results_api._quantity import QuantityResult, fmt
    rows = [[r.label, r.value if r.value is not None else 'unknown'] for r in report.rows]
    title = f'Flow through {surfaceLabel}' if surfaceLabel else 'Flow'
    res = QuantityResult('flow', [title, 'Value'], ['', report.unit], rows, time=report.time,
                         notes=list(report.notes))
    net = report.value('net')
    res.lastValue = (f'Net flow = {fmt(net)}' + (f' {report.unit}' if report.unit else '')
                     if net is not None else 'Net flow = unknown')
    if report.series:
        res.seriesHeaders = ['Time'] + [FLOW_ROW_LABELS[n] for n in FLOW_ROW_NAMES]
        res.seriesUnits = ['s'] + [report.unit] * len(FLOW_ROW_NAMES)
        res.series = [list(row) for row in report.series]
    return res


__all__ = ['DAT_FILE', 'FLOW_ROW_NAMES', 'FLOW_ROW_LABELS', 'FlowRow', 'FlowReport', 'flowUnit', 'flowReport',
           'parseSurfaceFieldValueText', 'flowReportFromText', 'flowReportFromFiles', 'flowReportFromOutputs',
           'quantityResult']


# ---------------------------------------------------------------------------
# AK P303: the Quantities surface report "Flow Split (net / forward / reverse / absolute)"
# (reportType 'flowSplit'). One Compute runs the two function objects of each selected
# boundary and gives all four flows. The flux field, the unit and the scale come from the
# flux-basis resolver (_quantity.massFlowBasis): the field a Mass Flow report sums, in kg/s
# for a mass flux (x the reference density on kinematic cases) or m³/s for a volume flux.
# A scaffold (an OpenFOAM sampled surface) carries no face flux: the type is not offered
# there (the report form filters it out through sampledSurfaceRefusal).
# ---------------------------------------------------------------------------
FLOW_SPLIT = 'flowSplit'
FLOW_SPLIT_TEXT = 'Flow Split (net / forward / reverse / absolute)'


def planFlowSplit(options: dict):
    """The Plan of a flow-split surface report: per boundary the ``sum`` and ``sumMag`` of the
    basis flux (flow_operations.flowFunctionObjects), read back as four flows."""
    from foamflow.openfoam.function_objects.flow_operations import flowFunctionObjects, flowRefusal
    from foamflow.services.results_api import _quantity as qc
    tokens = qc.surfaceTokens(options)
    if not tokens:
        raise qc.QuantityRefusal('Choose at least one surface.')
    if any(not t.startswith('boundary:') for t in tokens):
        raise qc.QuantityRefusal(flowRefusal('sampledSurface'))
    qc.facelessRefusal(tokens)
    seed = qc._seed()
    functions, names, bases = {}, {}, {}
    for i, token in enumerate(tokens):
        bcid = token.partition(':')[2]
        rname = qc.boundaryRegion(bcid)
        if rname not in bases:
            bases[rname] = qc.massFlowBasis(rname)
        fos = flowFunctionObjects('patch', qc.boundaryName(bcid), field=bases[rname].field, region=rname,
                                  prefix=f'{seed}_flow{i}')
        functions.update(fos.functions())
        names[token] = (fos.netName, fos.absoluteName, rname)
    units = sorted({b.unit for b in bases.values()})
    if len(units) > 1:
        raise qc.QuantityRefusal('The selected surfaces are in regions whose flow is in different units '
                                 f'({", ".join(units)}), so they cannot be added. '
                                 'Select surfaces of one kind of region.')
    per = qc.flag(options.get('perSurface'), True)
    labels = qc.uniqueLabels(qc.surfaceLabel(t) for t in tokens)
    foNames = [n for netName, absName, _r in names.values() for n in (netName, absName)]
    return qc.Plan(functions, foNames,
                   lambda outputs, overTime=False: extractFlowSplit(outputs, names, labels, bases, units[0], per))


def _surfaceReport(outputs, netName, absName, basis, unit) -> FlowReport:
    missing = [n for n in (netName, absName) if n not in outputs]
    if missing:
        return _failed(f'OpenFOAM wrote no result for {", ".join(missing)}', unit)
    return flowReportFromOutputs(outputs[netName], outputs[absName], unit=unit, scale=basis.scale,
                                 scaleNote=basis.note)


def _totalReport(reports, unit: str) -> FlowReport:
    """The flows of several surfaces added: net and absolute are sums, so forward and reverse
    of the total are the sums of the surfaces' forward and reverse flows."""
    nets = [r.value('net') for r in reports]
    abss = [r.value('absolute') for r in reports]
    net = None if any(v is None for v in nets) else sum(nets)
    absolute = None if any(v is None for v in abss) else sum(abss)
    total = flowReport(net, absolute, unit=unit, time=reports[0].time)
    series = []
    if all(r.series for r in reports):
        common = set.intersection(*[{row[0] for row in r.series} for r in reports])
        for t in sorted(common):
            rows = [next(row for row in r.series if row[0] == t) for r in reports]
            n = None if any(row[1] is None for row in rows) else sum(row[1] for row in rows)
            a = None if any(row[4] is None for row in rows) else sum(row[4] for row in rows)
            split = combine(n, a)
            series.append((t, split.net, split.forward, split.reverse, split.absolute))
    return FlowReport(total.rows, unit, total.time, total.notes, tuple(series))


def _cell(value):
    return value if value is not None else 'unknown'


def extractFlowSplit(outputs, names, labels, bases, unit: str, perSurface: bool = True):
    """The QuantityResult of a flow-split report: one row per flow (Net, Forward, Reverse,
    Absolute), one value column (one surface) or one column per surface and a Total."""
    from foamflow.services.results_api._quantity import QuantityResult, fmt
    reports = []
    for (netName, absName, rname), label in zip(names.values(), labels):
        reports.append((label, _surfaceReport(outputs, netName, absName, bases[rname], unit)))
    if len(reports) == 1:
        label, shown = reports[0]
        res = quantityResult(shown, label)
    else:
        shown = _totalReport([r for _l, r in reports], unit)
        columns = reports if perSurface else []
        headers = ['Flow'] + [label for label, _r in columns] + ['Total']
        rows = [[FLOW_ROW_LABELS[n]] + [_cell(r.value(n)) for _l, r in columns] + [_cell(shown.value(n))]
                for n in FLOW_ROW_NAMES]
        notes = [f'{label}: {note}' for label, r in reports for note in r.notes]
        notes += [f'Total: {note}' for note in shown.notes if note not in ' '.join(notes)]
        res = QuantityResult('surface', headers, ['', *([unit] * (len(headers) - 1))], rows, time=shown.time,
                             notes=list(dict.fromkeys(notes)))
        if shown.series:
            res.seriesHeaders = ['Time'] + [f'Total {FLOW_ROW_LABELS[n].lower()}' for n in FLOW_ROW_NAMES]
            res.seriesUnits = ['s'] + [unit] * len(FLOW_ROW_NAMES)
            res.series = [list(row) for row in shown.series]
    res.kind = 'surface'
    u = f' {unit}' if unit else ''
    parts = [f'{n.capitalize()} {fmt(shown.value(n))}{u}' if shown.value(n) is not None else f'{n.capitalize()} unknown'
             for n in FLOW_ROW_NAMES]
    res.summary = f'{FLOW_SPLIT_TEXT}: ' + ' · '.join(parts)
    res.lastValue = ' · '.join(parts)
    return res
