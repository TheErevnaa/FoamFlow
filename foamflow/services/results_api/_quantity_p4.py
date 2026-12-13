# -*- coding: utf-8 -*-
"""Phase 4 (rep) report capabilities on the Quantities compute path.

Installed into ``_quantity`` (the planners and ``compute``) when that module
is imported; every addition reads the same definition options the inline
forms write (``quantity_forms``):

REP-04  Standard deviation (surface / volume ``reportType = 'stdDev'``):
        OpenFOAM v13 has no standard-deviation operation, but its ``CoV`` is
        ``sqrt(sum(w*(f - mean)^2)/sum(w)) / (mean + rootVSmall)`` with the
        same weights (area / volume) as ``areaAverage`` / ``volAverage``.
        Both are run; sigma = |CoV * (mean + rootVSmall)|, exact to the
        written precision.  A CoV OpenFOAM could not compute (DBL_MAX) is
        reported as undefined, never as a number.
REP-10  Drop between two surfaces (surface ``combine = 'difference'``): the
        first surface's value minus the second's, for any report type (e.g.
        an area-weighted total pressure at inlet and outlet: the pressure
        drop), also per written time.
REP-07  Heat-transfer rate (surface ``reportType = 'heatTransferRate'``): v13
        ``wallHeatFlux`` integrated per boundary (its ``Q [W]`` column,
        positive into the fluid), a Total row adds them up.
REP-23  Torque and power about a rotation axis (force ``torqueAxisX/Y/Z``,
        ``rotationSpeed`` [rpm], or a rotating MRF zone that fills them): the
        moment about the centre of rotation projected on the axis, and
        power = torque * omega.
REP-15  Time / time-range selector (``timeMode`` latest | time | range with
        ``timeValue`` / ``timeFrom`` / ``timeTo``): the function objects run
        at the chosen written time(s) only.
REP-19  Display unit (``displayUnit``): every value whose SI unit has that
        unit's dimension is converted (``convertResult``); the SI result is
        kept on ``result.si``.
"""
from __future__ import annotations

import logging
import math
import re
from copy import deepcopy
from pathlib import Path
from typing import Optional

from foamflow.services.results_api import _quantity as qc

logger = logging.getLogger(__name__)

ROOT_VSMALL = 1.0e-150          # OpenFOAM doubleScalar rootVSmall (sqrt(1e-300))
STD_DEV = 'stdDev'
HEAT_RATE = 'heatTransferRate'
STD_TYPES = {'surface': 'areaWeightedAverage', 'volume': 'volumeAverage'}
TIME_KINDS = ('force', 'surface', 'volume', 'point', 'flux')

# ---------------------------------------------------------------------------
# REP-19: units
# ---------------------------------------------------------------------------
# SI unit text (as _quantity.unitText writes it) -> [(unit, factor, offset)]
# with  shown = value * factor + offset  (offset only for absolute values).
UNITS = {
    'Pa': [('Pa', 1.0, 0.0), ('kPa', 1e-3, 0.0), ('MPa', 1e-6, 0.0), ('bar', 1e-5, 0.0),
           ('mbar', 1e-2, 0.0), ('atm', 1.0 / 101325.0, 0.0), ('psi', 1.0 / 6894.757293168361, 0.0),
           ('mmHg', 1.0 / 133.322387415, 0.0)],
    'N': [('N', 1.0, 0.0), ('kN', 1e-3, 0.0), ('lbf', 1.0 / 4.4482216152605, 0.0)],
    'N·m': [('N·m', 1.0, 0.0), ('kN·m', 1e-3, 0.0), ('lbf·ft', 1.0 / 1.3558179483314004, 0.0)],
    'W': [('W', 1.0, 0.0), ('kW', 1e-3, 0.0), ('MW', 1e-6, 0.0), ('BTU/h', 1.0 / 0.29307107017, 0.0),
          ('hp', 1.0 / 745.6998715822702, 0.0)],
    'W/m²': [('W/m²', 1.0, 0.0), ('kW/m²', 1e-3, 0.0), ('BTU/(h·ft²)', 1.0 / 3.154590745063, 0.0)],
    'm/s': [('m/s', 1.0, 0.0), ('km/h', 3.6, 0.0), ('ft/s', 1.0 / 0.3048, 0.0), ('mph', 1.0 / 0.44704, 0.0),
            ('kn', 1.0 / 0.514444444, 0.0)],
    'K': [('K', 1.0, 0.0), ('°C', 1.0, -273.15), ('°F', 1.8, -459.67), ('R', 1.8, 0.0)],
    'm³/s': [('m³/s', 1.0, 0.0), ('L/s', 1e3, 0.0), ('L/min', 6e4, 0.0), ('m³/h', 3600.0, 0.0),
             ('CFM', 2118.880003, 0.0), ('gpm', 15850.32314, 0.0)],
    'kg/s': [('kg/s', 1.0, 0.0), ('g/s', 1e3, 0.0), ('kg/h', 3600.0, 0.0), ('lb/s', 2.2046226218, 0.0),
             ('lb/h', 7936.6414386, 0.0)],
    'm': [('m', 1.0, 0.0), ('mm', 1e3, 0.0), ('cm', 1e2, 0.0), ('in', 1.0 / 0.0254, 0.0),
          ('ft', 1.0 / 0.3048, 0.0)],
    'm²': [('m²', 1.0, 0.0), ('cm²', 1e4, 0.0), ('mm²', 1e6, 0.0), ('in²', 1.0 / 0.00064516, 0.0),
           ('ft²', 1.0 / 0.09290304, 0.0)],
    'm³': [('m³', 1.0, 0.0), ('L', 1e3, 0.0), ('cm³', 1e6, 0.0), ('ft³', 1.0 / 0.028316846592, 0.0)],
    'kg/m³': [('kg/m³', 1.0, 0.0), ('g/cm³', 1e-3, 0.0), ('lb/ft³', 0.062427960576, 0.0)],
    'kg': [('kg', 1.0, 0.0), ('g', 1e3, 0.0), ('lb', 2.2046226218, 0.0)],
}
_FAMILY = {u: si for si, rows in UNITS.items() for u, _f, _o in rows}
_BRACKET = re.compile(r'\[([^\]]+)\]\s*$')


def unitFamily(unit: str) -> Optional[str]:
    """The SI unit whose family ``unit`` belongs to (None: not convertible)."""
    return _FAMILY.get(str(unit or '').strip())


def unitChoices(siUnits) -> list:
    """[(unit, label)] of every display unit for the SI units given ('' = SI)."""
    out = [('', 'SI (as computed)')]
    seen = set()
    for si in siUnits:
        si = str(si or '').strip()
        if si not in UNITS or si in seen:
            continue
        seen.add(si)
        out += [(u, f'{u}  ({si})') for u, _f, _o in UNITS[si] if u != si]
    return out


def convertValue(value, si: str, target: str, delta: bool = False):
    """``value`` (in ``si``) shown in ``target``; non-numbers and other
    families come back unchanged.  ``delta``: a difference or a spread (no
    offset, e.g. a temperature drop of 1 K is 1 °C)."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return value
    if unitFamily(target) != si or si not in UNITS:
        return value
    for u, factor, offset in UNITS[si]:
        if u == target:
            v = float(value)
            if not math.isfinite(v):
                return v
            return v * factor + (0.0 if delta else offset)
    return value


def resultUnits(result) -> list:
    """Every SI unit a result carries (column units and '[unit]' row labels)."""
    units = [u for u in list(result.units) + list(result.seriesUnits) if u]
    for row in list(result.prefixRows) + list(result.rows):
        if row and isinstance(row[0], str):
            m = _BRACKET.search(row[0])
            if m:
                units.append(m.group(1).strip())
    return list(dict.fromkeys(units))


def _isDeltaRow(result, i, label) -> bool:
    if getattr(result, 'isDelta', False):
        return True
    return i in getattr(result, 'deltaRows', set()) or str(label).startswith('Drop')


def convertResult(result, target: str):
    """A copy of ``result`` with every value of ``target``'s family shown in
    ``target`` (headers, '[unit]' row labels, the last value).  Time columns
    are never converted.  ``result.si`` keeps the computed result."""
    si = getattr(result, 'si', None) or result
    family = unitFamily(target)
    if not target or family is None:
        out = deepcopy(si)
        out.si = si
        out.displayUnit = ''
        return out
    out = deepcopy(si)
    out.si = si
    out.displayUnit = target

    def convertRows(rows, headers, units, deltaAware):
        for i, row in enumerate(rows):
            label = row[0] if row else ''
            labelUnit = None
            if isinstance(label, str):
                m = _BRACKET.search(label)
                if m and m.group(1).strip() == family:
                    labelUnit = family
                    row[0] = label[:m.start(1)] + target + label[m.end(1):]
            delta = deltaAware and _isDeltaRow(si, i, label)
            for j in range(1, len(row)):
                header = headers[j] if j < len(headers) else ''
                if str(header).strip().lower() == 'time':
                    continue
                unit = units[j] if j < len(units) else ''
                if unit == family or (not unit and labelUnit):
                    row[j] = convertValue(row[j], family, target, delta)
    convertRows(out.rows, out.headers, out.units, True)
    convertRows(out.prefixRows, out.headers, out.units, True)
    seriesDelta = getattr(si, 'isDelta', False)
    for row in out.series:
        for j in range(len(row)):
            header = out.seriesHeaders[j] if j < len(out.seriesHeaders) else ''
            if str(header).strip().lower() == 'time':
                continue
            if j < len(out.seriesUnits) and out.seriesUnits[j] == family:
                row[j] = convertValue(row[j], family, target,
                                      seriesDelta or str(header).startswith('Drop'))
    out.units = [target if u == family else u for u in out.units]
    out.seriesUnits = [target if u == family else u for u in out.seriesUnits]
    out.lastValue = _convertText(si.lastValue, family, target, bool(getattr(si, 'isDelta', False))
                                 or str(si.lastValue).lstrip().startswith(('Δ', 'Drop')))
    return out


_NUM_UNIT = re.compile(r'(-?\d+(?:\.\d*)?(?:[eE][-+]?\d+)?)\s+(\S+)')


def _convertText(text: str, family: str, target: str, delta: bool) -> str:
    """'p = 101325 Pa' -> 'p = 101.325 kPa' (numbers followed by the SI unit)."""
    def sub(m):
        if m.group(2) != family:
            return m.group(0)
        v = convertValue(float(m.group(1)), family, target, delta)
        return f'{qc.fmt(v)} {target}'
    return _NUM_UNIT.sub(sub, str(text or ''))


# ---------------------------------------------------------------------------
# REP-15: written times and the time selection
# ---------------------------------------------------------------------------

def _isTime(name: str) -> bool:
    try:
        return math.isfinite(float(name))
    except ValueError:
        return False


def writtenTimes(root=None) -> list:
    """The written time names of the case (processor0 when only it has them), sorted."""
    root = Path(root) if root is not None else qc.caseRoot()
    if root is None:
        return []
    names = set()
    for base in (root, root / 'processor0'):
        try:
            names |= {p.name for p in base.iterdir() if p.is_dir() and _isTime(p.name)}
        except OSError:
            continue
    return sorted(names, key=float)


def timeItems() -> list:
    return [(t, t) for t in writtenTimes()]


def rangeOrderProblem(lo, hi) -> Optional[str]:
    """FF-0824: the refusal text when the range starts after it ends, else None
    (also shown under the From / to combos while the range is picked)."""
    lo, hi = str(lo or '').strip(), str(hi or '').strip()
    if _isTime(lo) and _isTime(hi) and float(lo) > float(hi):
        return f'The range starts after it ends ({lo} > {hi}).'
    return None


def selectedTimes(kind: str, options: dict, times=None) -> Optional[list]:
    """None for the latest time (the default), else the written time names the
    selection covers; a selection that matches no written time is refused."""
    mode = str(options.get('timeMode') or 'latest').strip()
    if kind not in TIME_KINDS or mode in ('', 'latest'):
        return None
    times = writtenTimes() if times is None else list(times)
    if mode == 'time':
        wanted = str(options.get('timeValue') or '').strip()
        if not wanted:
            raise qc.QuantityRefusal('Select the time to report at.')
        match = [t for t in times if _isTime(wanted) and math.isclose(float(t), float(wanted),
                                                                       rel_tol=1e-9, abs_tol=1e-12)]
        if not match:
            raise qc.QuantityRefusal(f'No results were written at t = {wanted}; pick a written time.')
        return match[:1]
    if mode == 'range':
        lo, hi = (str(options.get(k) or '').strip() for k in ('timeFrom', 'timeTo'))
        if not lo or not hi or not _isTime(lo) or not _isTime(hi):
            raise qc.QuantityRefusal('Select the first and last time of the range.')
        a, b = float(lo), float(hi)
        if a > b:
            raise qc.QuantityRefusal(rangeOrderProblem(lo, hi))
        picked = [t for t in times if a - 1e-12 <= float(t) <= b + 1e-12]
        if not picked:
            raise qc.QuantityRefusal(f'No results were written between t = {lo} and t = {hi}.')
        return picked
    raise qc.QuantityRefusal(f'Unknown time selection {mode!r} (latest, time or range).')


# ---------------------------------------------------------------------------
# REP-04: standard deviation
# ---------------------------------------------------------------------------

def stdValue(cov, mean):
    """sigma from OpenFOAM's CoV and the matching weighted mean, or None."""
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (cov, mean)):
        return None
    if qc.isSentinel(cov) or not math.isfinite(cov) or not math.isfinite(mean):
        return None
    return abs(float(cov) * (float(mean) + ROOT_VSMALL))


def _planStd(kind: str, options: dict, basePlanner) -> qc.Plan:
    meanPlan = basePlanner(dict(options, reportType=STD_TYPES[kind], combine=''))
    covPlan = basePlanner(dict(options, reportType='cov', combine=''))
    functions = dict(meanPlan.functions)
    # the two plans may draw the same seed: the CoV objects get their own names
    rename = {n: (f'{n}_cov' if n in meanPlan.functions else n) for n in covPlan.foNames}
    for n, fo in covPlan.functions.items():
        functions.setdefault(rename.get(n, n), fo)
    names = list(meanPlan.foNames) + [rename[n] for n in covPlan.foNames]

    def extract(outputs, overTime=False):
        mean = meanPlan.extract(outputs, overTime)
        cov = covPlan.extract({n: outputs[new] for n, new in rename.items() if new in outputs}, overTime)
        return combineStd(kind, mean, cov)
    return qc.Plan(functions, names, extract)


def combineStd(kind: str, mean, cov):
    """The standard-deviation result from the mean and CoV results (same rows)."""
    rows, notes = [], list(mean.notes)
    covRows = {str(r[0]): r for r in cov.rows if r}
    for row in mean.rows:
        if not row:
            continue
        label = str(row[0])
        if label == 'Total' and len(mean.rows) > 2:
            continue                       # a spread over several surfaces does not add up
        crow = covRows.get(label)
        sigma = stdValue(crow[1] if crow and len(crow) > 1 else None, row[1] if len(row) > 1 else None)
        if sigma is None:
            text = 'undefined (mean is zero)' if crow and isinstance(crow[1], str) else 'failed'
            rows.append([label, text] + list(row[2:]))
        else:
            rows.append([label, sigma] + list(row[2:]))
    if len(mean.rows) > 2:
        notes.append('The standard deviation is given per surface; it does not add up over surfaces.')
    unit = mean.units[1] if len(mean.units) > 1 else ''
    res = qc.QuantityResult(kind, list(mean.headers), list(mean.units), rows, time=mean.time, notes=notes)
    res.isDelta = True
    shown = rows[-1][1] if rows else None
    field = mean.lastValue.split(' = ', 1)[0] if ' = ' in mean.lastValue else ''
    res.lastValue = f'σ({field}) = ' + (f'{qc.fmt(shown)}' + (f' {unit}' if unit else '')
                                        if isinstance(shown, float) else str(shown))
    res.summary = 'Standard deviation = |CoV × mean| (OpenFOAM CoV and ' + \
        ('area' if kind == 'surface' else 'volume') + '-weighted average)'
    if mean.series and cov.series and mean.seriesHeaders == cov.seriesHeaders:
        covByTime = {r[0]: r for r in cov.series}
        res.seriesHeaders, res.seriesUnits = list(mean.seriesHeaders), list(mean.seriesUnits)
        for r in mean.series:
            c = covByTime.get(r[0])
            res.series.append([r[0]] + [stdValue(c[j] if c else None, r[j]) for j in range(1, len(r))])
    return res


# ---------------------------------------------------------------------------
# REP-07: heat-transfer rate per boundary
# ---------------------------------------------------------------------------

def foWallHeatFluxRate(patches: list, rname: str) -> dict:
    """v13 wallHeatFlux over ``patches``, writing wallHeatFlux.dat (Q [W] per patch)."""
    from foamflow.openfoam.function_objects.collateral_fields import foWallHeatFluxReport
    data = dict(foWallHeatFluxReport(rname))
    data.pop('writeToFile', None)
    data['patches'] = list(patches)
    return data


def planHeatRate(options: dict) -> qc.Plan:
    tokens = qc.surfaceTokens(options)
    if not tokens:
        raise qc.QuantityRefusal('Select Surface.')
    if any(not t.startswith('boundary:') for t in tokens):
        raise qc.QuantityRefusal('The heat-transfer rate is integrated over boundaries; '
                                 'remove the scaffold surfaces.')
    reason = qc.collateralAvailability().get('wallHeatFlux')
    if reason:
        raise qc.QuantityRefusal(f'The heat-transfer rate {reason}.')
    bcids = [t.partition(':')[2] for t in tokens]
    byRegion = {}
    for b in bcids:
        byRegion.setdefault(qc.boundaryRegion(b), []).append(b)
    seed = qc._seed()
    functions, owner = {}, {}
    for i, (rname, ids) in enumerate(byRegion.items()):
        foName = f'{seed}_heat{i}'
        functions[foName] = foWallHeatFluxRate([qc.boundaryName(b) for b in ids], rname)
        for b in ids:
            owner[b] = foName
    labels = dict(zip(bcids, qc.uniqueLabels(qc.boundaryText(b) for b in bcids)))
    names = {b: qc.boundaryName(b) for b in bcids}
    return qc.Plan(functions, list(functions),
                   lambda outputs, overTime=False: extractHeatRate(outputs, bcids, owner, names, labels,
                                                                   overTime=overTime))


def _heatTable(output):
    """{patch: Q [W]} from wallHeatFlux.dat (a per-patch table), and its time."""
    for rel, (columns, rows) in sorted(output.tables.items()):
        if Path(rel).name != 'wallHeatFlux.dat':
            continue
        qcol = next((i for i, c in enumerate(columns) if str(c).split(' ')[0] == 'Q'), None)
        if qcol is None:
            continue
        t = qc.number(Path(rel).parts[0], None) if len(Path(rel).parts) > 1 else None
        return {str(r[0]): r[qcol] for r in rows}, t
    return {}, None


def _heatSeries(outputs, bcids, owner, names, labels):
    """FF-0814: (headers, units, rows) of Q per boundary and the total at every written time, or None."""
    perFo = {}
    for foName in set(owner.values()):
        output = outputs.get(foName)
        for rel, byTime in sorted((getattr(output, 'tableTimes', None) or {}).items()):
            if Path(rel).name != 'wallHeatFlux.dat':
                continue
            columns = output.tables.get(rel, ([],))[0]
            qcol = next((i for i, c in enumerate(columns) if str(c).split(' ')[0] == 'Q'), None)
            if qcol is not None:
                perFo[foName] = {t: {str(r[0]): r[qcol] for r in rows} for t, rows in byTime.items()}
            break
    times = sorted(set().union(*[set(d) for d in perFo.values()])) if perFo else []
    if len(times) < 2:
        return None
    series = []
    for t in times:
        row = [float(t)]
        for b in bcids:
            value = perFo.get(owner[b], {}).get(t, {}).get(names[b])
            row.append(float(value) if isinstance(value, (int, float)) else None)
        values = row[1:]
        row.append(sum(values) if all(v is not None for v in values) else None)
        series.append(row)
    return (['Time'] + [labels[b] for b in bcids] + ['Total'], ['s'] + ['W'] * (len(bcids) + 1), series)


def extractHeatRate(outputs, bcids, owner, names, labels, overTime=False):
    rows, notes, values, time = [], [], [], None
    tables = {}
    for b in bcids:
        foName = owner[b]
        if foName not in tables:
            tables[foName] = _heatTable(outputs[foName]) if foName in outputs else ({}, None)
        table, t = tables[foName]
        time = t if t is not None else time
        value = table.get(names[b])
        if isinstance(value, (int, float)):
            value = float(value)
        else:
            notes.append(f'{labels[b]}: OpenFOAM wrote no heat flux for this boundary (not a wall?).')
            value = None
        values.append(value)
        rows.append([labels[b], value if value is not None else 'failed'])
    total = sum(values) if values and all(v is not None for v in values) else None
    rows.append(['Total', total if total is not None else 'incomplete'])
    res = qc.QuantityResult('surface', ['Surface', 'Value'], ['', 'W'], rows, time=time, notes=notes)
    res.summary = 'Heat-transfer rate (wallHeatFlux Q): positive into the fluid'
    res.lastValue = f'Q = {qc.fmt(total)} W' if total is not None else 'Q = incomplete'
    series = _heatSeries(outputs, bcids, owner, names, labels) if overTime else None
    if series:                                      # FF-0814: the range has its series
        res.seriesHeaders, res.seriesUnits, res.series = series
    return res


# ---------------------------------------------------------------------------
# REP-10: drop between two surfaces
# ---------------------------------------------------------------------------

def addDrop(res, tokens):
    """Replace the Total row by 'Drop (A − B)' = first surface − second surface."""
    labels = qc.uniqueLabels(qc.surfaceLabel(t) for t in tokens)
    byLabel = {str(r[0]): r for r in res.rows if r}
    a, b = (byLabel.get(lab, [None, None])[1] for lab in labels[:2])
    label = f'Drop ({labels[0]} − {labels[1]})'
    ok = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (a, b))
    drop = float(a) - float(b) if ok else 'incomplete'
    res.rows = [r for r in res.rows if r and str(r[0]) != 'Total'] + [[label, drop] + [''] * (len(res.headers) - 2)]
    res.deltaRows = {len(res.rows) - 1}
    unit = res.units[1] if len(res.units) > 1 else ''
    field = res.lastValue.split(' = ', 1)[0] if ' = ' in res.lastValue else ''
    res.lastValue = f'Δ{field} = ' + (f'{qc.fmt(drop)}' + (f' {unit}' if unit else '') if ok else drop)
    if res.series and len(res.seriesHeaders) >= 3:
        h = res.seriesHeaders
        try:
            ia, ib = h.index(labels[0]), h.index(labels[1])
        except ValueError:
            ia, ib = 1, 2
        res.seriesHeaders = h + ['Drop']
        res.seriesUnits = res.seriesUnits + [unit]
        for row in res.series:
            x, y = row[ia], row[ib]
            row.append(float(x) - float(y) if isinstance(x, (int, float)) and isinstance(y, (int, float)) else None)
    return res


# ---------------------------------------------------------------------------
# Planner installation
# ---------------------------------------------------------------------------
_basePlanSurface = qc.PLANNERS['surface']
_basePlanVolume = qc.PLANNERS['volume']
_basePlanForce = qc.PLANNERS['force']


def planSurface(options: dict) -> qc.Plan:
    rt = str(options.get('reportType') or '')
    if rt == 'flowSplit':       # AK P303: four flows per surface; the form offers no Combine for it
        from foamflow.services.results_api._quantity_flow import planFlowSplit
        return planFlowSplit(options)
    combine = str(options.get('combine') or 'total')
    tokens = qc.surfaceTokens(options)
    if combine == 'difference' and len(tokens) != 2:
        raise qc.QuantityRefusal('A drop needs exactly two surfaces (first − second); '
                                 f'{len(tokens)} are selected.')
    if rt == HEAT_RATE:
        planned = planHeatRate(options)
    elif rt == STD_DEV:
        planned = _planStd('surface', dict(options, perSurface='True'), _basePlanSurface)
    else:
        planned = _basePlanSurface(dict(options, perSurface='True') if combine == 'difference' else options)
    if combine == 'difference':
        extract = planned.extract
        planned.extract = lambda outputs, overTime=False: addDrop(extract(outputs, overTime), tokens)
    return planned


def planVolume(options: dict) -> qc.Plan:
    if str(options.get('reportType') or '') == STD_DEV:
        return _planStd('volume', options, _basePlanVolume)
    return _basePlanVolume(options)


# REP-23: torque and power about a rotation axis
def rotationAxis(options: dict):
    """The unit rotation axis, or None when no axis is set."""
    texts = [str(options.get(k, '') or '').strip() for k in ('torqueAxisX', 'torqueAxisY', 'torqueAxisZ')]
    if not any(texts):
        return None
    try:
        axis = [float(t or 0) for t in texts]
    except ValueError:
        raise qc.QuantityRefusal('Rotation axis needs three numbers.')
    n = math.sqrt(sum(a * a for a in axis))
    if n < 1e-12 or not math.isfinite(n):
        raise qc.QuantityRefusal('The rotation axis must not be zero.')
    return [a / n for a in axis]


def rotationOmega(options: dict) -> Optional[float]:
    text = str(options.get('rotationSpeed', '') or '').strip()
    if not text:
        return None
    try:
        rpm = float(text)
    except ValueError:
        raise qc.QuantityRefusal('Speed must be a number (rpm).')
    if not math.isfinite(rpm):
        raise qc.QuantityRefusal('Speed must be a finite number (rpm).')
    return rpm * 2.0 * math.pi / 60.0


def addTorque(res, axis, omega):
    """Torque = M·axis about the centre of rotation; power = torque · omega."""
    moments = {}
    for row in res.rows:
        if row and str(row[0]).startswith(('Mx', 'My', 'Mz')):
            moments[str(row[0])[1]] = row[1:4]
    if len(moments) != 3:
        res.notes.append('Torque: the moment rows are missing from forces.dat.')
        return res
    torque = [sum(axis[i] * float(moments['xyz'[i]][k]) for i in range(3)) for k in range(3)]
    res.rows.append(['Torque about axis [N·m]'] + torque)
    if omega is not None:
        res.rows.append(['Power (torque × ω) [W]'] + [t * omega for t in torque])
    text = f'T {qc.fmt(torque[0], 4)} N·m' + (f' · P {qc.fmt(torque[0] * omega, 4)} W' if omega is not None else '')
    res.summary = (res.summary + ' · ' if res.summary else '') + text
    res.notes.append('Torque is the moment about the centre of rotation projected on the rotation axis; '
                     'a negative power means the rotor does work on the fluid.')
    if res.series and 'M pitch' in res.seriesHeaders:
        pass                                     # the series keeps the force-coefficient columns
    return res


def planForce(options: dict) -> qc.Plan:
    planned = _basePlanForce(options)
    axis = rotationAxis(options)
    if axis is None:
        return planned
    omega = rotationOmega(options)
    extract = planned.extract
    planned.extract = lambda outputs, overTime=False: addTorque(extract(outputs, overTime), axis, omega)
    return planned


def mrfZones() -> list:
    """[(key, label, origin, axis, rpm)] of the MRF zones, read from the
    MRFProperties dictionary the solver is given (Setup > Cell zones)."""
    from foamflow.coredb import coredb
    if not coredb.loaded():
        return []
    from foamflow.coredb.coredb_reader import CoreDBReader
    from foamflow.openfoam.constant.MRF_properties import MRFProperties
    out = []
    for rname in CoreDBReader().getRegions():
        try:
            zones = MRFProperties(rname).build().asDict() or {}
        except Exception:
            logger.debug('rep p4: MRF zones of %r unreadable', rname, exc_info=True)
            continue
        for entry in zones.values():
            try:
                zone = str(entry['cellZone'])
                label = f'{rname}: {zone}' if rname else zone
                out.append((f'{rname}:{zone}', label, [float(v) for v in entry['origin']],
                            [float(v) for v in entry['axis']], float(entry['omega']) * 60.0 / (2.0 * math.pi)))
            except (KeyError, TypeError, ValueError):
                logger.debug('rep p4: MRF entry unreadable', exc_info=True)
    return out


# ---------------------------------------------------------------------------
# compute: the time selection and the display unit
# ---------------------------------------------------------------------------
_computeBase = qc.compute


async def _computeAtTimes(kind: str, options: dict, times: list):
    qc._refuseWhileSolverRuns(kind)
    p = qc.plan(kind, options)
    from foamflow.services.results import report_runner
    many = len(times) > 1
    outputs = await report_runner.runReports(p.functions, p.foNames, time=list(times) if many else times[0])
    result = p.extract(outputs, many)
    result.preview = p.preview
    result.computedOverTime = many
    for row in result.series:
        for i, cell in enumerate(row):
            if isinstance(cell, float) and qc.isSentinel(cell):
                row[i] = None
    result.notes.insert(0, f'Range t = {times[0]} … {times[-1]}: {len(times)} written times.' if many
                        else f'At the selected time t = {times[0]}.')
    return result


async def compute(kind: str, options: dict, *, overTime: bool = False):
    """``_quantity.compute`` plus the time selection (REP-15) and the display unit (REP-19)."""
    times = selectedTimes(kind, options)
    if times is None:
        result = await _computeBase(kind, options, overTime=overTime)
    else:
        result = await _computeAtTimes(kind, options, times)
    unit = str(options.get('displayUnit') or '').strip()
    return convertResult(result, unit) if unit else result


def install():
    qc.PLANNERS.update(surface=planSurface, volume=planVolume, force=planForce)
    qc.planSurface, qc.planVolume, qc.planForce = planSurface, planVolume, planForce
    qc.compute = compute
    for name in ('convertResult', 'unitChoices', 'resultUnits', 'writtenTimes', 'timeItems',
                 'selectedTimes', 'mrfZones', 'STD_DEV', 'HEAT_RATE'):
        setattr(qc, name, globals()[name])


install()
