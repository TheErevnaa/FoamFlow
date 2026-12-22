#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""What the case report says about the case, in plain words (R11.26, RG-126, RG-127).

The report listed every stored setting by its internal key: models that are off, the
values of the density laws that are not used, each written time as a folder.  The
functions here answer rows for what the case USES, under a readable name with its unit.
They READ only: the project through a reader (``getElements`` / ``getValue``), the case
folder through plain file reads.  ``case_report_data.build`` puts the rows in tables.
"""
from __future__ import annotations

import io
import logging
import math
import os
import re
from pathlib import Path

logger = logging.getLogger(__name__)

OFF = {'', 'off', 'none', 'false', 'no', 'disabled'}
_SELECTORS = ('specification', 'model', 'type', 'method')
# the alternatives a selector chooses from: one that is not chosen is not used
_LAWS = {'constant', 'polynomial', 'sutherland', 'janaf', 'boussinesq', 'nonnewtonian', 'tabulated', 'table',
         'greymean', 'fvdom', 'p1', 'uniform', 'user', 'expression'}
_WORDS = {'mid': 'material', 'mrf': 'MRF', 'dpm': 'DPM', 'rho0': 'reference density', 'T0': 'reference temperature',
          'beta': 'thermal expansion', 'scaleOfVelocity': 'velocity scale'}
# last part of the path -> unit, for materials and reference values
_UNITS = {
    'density/constant': 'kg/m³', 'boussinesq/rho0': 'kg/m³', 'boussinesq/T0': 'K', 'boussinesq/beta': '1/K',
    'specificHeat/constant': 'J/(kg·K)', 'transport/viscosity': 'Pa·s', 'transport/thermalConductivity': 'W/(m·K)',
    'sutherland/coefficient': 'kg/(m·s·√K)', 'sutherland/temperature': 'K', 'molecularWeight': 'kg/kmol',
}


def _local(tag) -> str:
    return str(tag).split('}')[-1]


def _kids(element) -> list:
    return [c for c in element if isinstance(c.tag, str)]


def _text(element) -> str:
    return (element.text or '').strip()


def _child(element, name):
    return next((c for c in _kids(element) if _local(c.tag) == name), None)


def _leaf(element, name) -> str:
    child = _child(element, name)
    return _text(child) if child is not None else ''


def words(name: str) -> str:
    """``specificHeat`` -> ``specific heat`` (a known symbol stays as it is)."""
    if name in _WORDS:
        return _WORDS[name]
    parts = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', re.sub(r'[-_]+', ' ', name)).split()
    return ' '.join(p if p.isupper() or len(p) == 1 else p.lower() for p in parts)


def title(name: str) -> str:
    text = words(name)
    return text[:1].upper() + text[1:]


def _same(a: str, b: str) -> bool:
    return re.sub(r'\W', '', a).lower() == re.sub(r'\W', '', b).lower()


def yesNo(value: str) -> str:
    return {'true': 'yes', 'false': 'no'}.get(value, value)


def usedLeaves(element, path=()) -> list:
    """``[(path parts, value)]`` of the settings in use below ``element``: a group that is
    off is left out, and of the laws a selector offers only the chosen one is kept."""
    out = []
    kids = _kids(element)
    names = {_local(c.tag): c for c in kids}
    if 'enabled' in names and _text(names['enabled']).lower() in OFF:
        return []
    chosen = None
    for key in _SELECTORS:
        if key in names and not _kids(names[key]):
            chosen = _text(names[key])
            break
    if chosen is not None and chosen.lower() in OFF:
        return []
    for child in kids:
        name = _local(child.tag)
        if chosen and not _same(name, chosen):
            if name.lower() in _LAWS or (_kids(child) and any(_same(chosen, n) for n in names)):
                continue
        if _kids(child):
            if [_local(c.tag) for c in _kids(child)] == ['x', 'y', 'z']:
                out.append((path + (name,), f'({" ".join(_text(c) for c in _kids(child))})'))
            else:
                out.extend(usedLeaves(child, path + (name,)))
        elif _text(child).lower() not in OFF:
            out.append((path + (name,), _text(child)))
    return out


def _unit(path) -> str:
    return _UNITS.get('/'.join(path[-2:]), _UNITS.get(path[-1], ''))


def _withUnit(value: str, unit: str) -> str:
    return f'{value} {unit}' if unit else value


def _label(path) -> str:
    keep = [p for p in path if p.lower() not in ('constant', 'specification')] or list(path[-1:])
    text = ' '.join(words(p) for p in keep)
    return text[:1].upper() + text[1:]


class Reader:
    """The project's reader with a default for what it does not hold."""

    def __init__(self, reader):
        self._reader = reader

    def all(self, xpath) -> list:
        try:
            return list(self._reader.getElements(xpath))
        except Exception:   # noqa: BLE001 - a project without this part
            logger.debug('case report: %s not read', xpath, exc_info=True)
            return []

    def value(self, xpath, default='') -> str:
        try:
            return str(self._reader.getValue(xpath)).strip()
        except Exception:   # noqa: BLE001 - as above
            return default

    def regions(self) -> list:
        try:
            return [str(r) for r in self._reader.getRegions()]
        except Exception:   # noqa: BLE001 - as above
            return []


# ------------------------------------------------------------------ case
def version() -> str:
    from foamflow import build_info
    return str(build_info.version)


def _isTime(name: str) -> bool:
    try:
        return math.isfinite(float(name))
    except ValueError:
        return False


def folderRows(rows) -> list:
    """The folder table with the written times (and the processor folders) as one row each."""
    out, times, procs = [], [], []
    for row in rows:
        name = row[0].rstrip('/')
        (times if _isTime(name) else procs if re.fullmatch(r'processors?\d+', name) else out).append(row)
    for group, label in ((times, _timesLabel), (procs, _processorsLabel)):
        if len(group) == 1:
            out.append(group[0])
        elif group:
            out.append([label(group), str(sum(int(r[1]) for r in group)),
                        f'{sum(float(r[2].split()[0]) for r in group):.1f} KiB'])
    return sorted(out, key=lambda r: r[0].lower())


def _timesLabel(rows) -> str:
    names = sorted((r[0].rstrip('/') for r in rows), key=float)
    return f'Written times {names[0]} to {names[-1]} ({len(names)})'


def _processorsLabel(rows) -> str:
    return f'Processor folders ({len(rows)})'


# ------------------------------------------------------------------ models
def modelRows(case, reader, readDict) -> list:
    """The models the case runs with, one row each: ``[label, value]``."""
    r, rows = Reader(reader), []

    def add(label, value):
        if value:
            rows.append([label, value])

    def written(rel):
        return (readDict(rel) or {}) if case else {}

    control = written('system/controlDict')
    add('Solver', control.get('solver') or control.get('application', ''))
    schemes = written('system/fvSchemes').get('ddtSchemes')
    ddt = str(schemes.get('default', '')) if isinstance(schemes, dict) else ''
    if ddt:
        add('Time', 'steady state' if ddt.split()[0] == 'steadyState' else f'transient ({ddt})')
    else:
        add('Time', {'true': 'transient', 'false': 'steady state'}.get(r.value('/general/timeTransient'), ''))
    add('Flow', words(r.value('/general/flowType')))
    regions = [x for x in r.regions() if x] or ['']
    several = len(regions) > 1
    for region in regions:
        for label, value in _turbulence(r, written, region if several else ''):
            add(label + (f' ({region})' if several else ''), value)
    add('Energy', 'on' if r.value('/models/energyModels').lower() not in OFF else 'off')
    gravity = written('constant/g').get('value')
    if gravity:
        add('Gravity', _withUnit(str(gravity), 'm/s²'))
    for region in regions:
        add('Multiphase' + (f' ({region})' if several else ''),
            _on(r.value(f'/regions/region[name="{region}"]/multiphase/model')))
    add('Species and combustion', _on(r.value('/models/speciesCombustionWorkflow/workflowType'))
        or _on(r.value('/models/speciesModels')))
    add('Combustion', _on(r.value('/models/combustionModels/model')))
    if r.value('/models/DPMModels/enabled') == 'true':
        add('Particles', str(written('constant/cloudProperties').get('type') or 'on'))
    add('Film', _on(r.value('/models/filmModels/model')))
    if r.value('/models/structuralModels/analysisType') == 'structural':
        add('Structural', 'stress analysis')
    for element in r.all('/models/radiationModels'):
        for path, value in usedLeaves(element):
            label = 'Radiation' if path == ('model',) else 'Radiation: ' + _label(path).lower()
            add(label, words(value) if path[-1] == 'model' else yesNo(value))
    scalars = [_text(n) for e in r.all('/models/userDefinedScalars')
               for s in _kids(e) for n in _kids(s) if _local(n.tag) in ('fieldName', 'name') and _text(n)]
    add('Additional scalars', ', '.join(scalars))
    return rows


def _on(value: str) -> str:
    return '' if value.lower() in OFF else words(value)


def _turbulence(r, written, region) -> list:
    data = written(f'constant/{region}/momentumTransport' if region else 'constant/momentumTransport')
    kind = str(data.get('simulationType', '')) or r.value('/models/turbulenceModels/simulationType')
    if not kind or kind == 'laminar':
        return [['Turbulence', 'laminar']]
    part = data.get(kind) if isinstance(data.get(kind), dict) else {}
    model = str(part.get('model', '')) or r.value('/models/turbulenceModels/modelKey')
    if part and str(part.get('turbulence', 'on')).lower() in OFF:
        return [['Turbulence', f'{kind}, {turbulenceLabel(model)}, switched off']]
    out = [['Turbulence', f'{kind}, {turbulenceLabel(model)}']]
    coeffs = part.get(f'{model}Coeffs')
    if isinstance(coeffs, dict):
        out.append(['Turbulence coefficients',
                    ', '.join(f'{k} {v}' for k, v in coeffs.items() if not isinstance(v, dict))])
    if part.get('delta'):
        out.append(['LES filter width', str(part['delta'])])
    return out


def turbulenceLabel(key: str) -> str:
    try:
        from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
        entry = TurbulenceRegistry.instance().get_model(key)
        return entry.label if entry is not None else key
    except Exception:   # noqa: BLE001 - the key itself is told
        logger.debug('case report: no label for %s', key, exc_info=True)
        return key


# ------------------------------------------------------------------ materials, references
_ALWAYS = ('type', 'phase', 'chemicalFormula', 'molecularWeight', 'density', 'specificHeat', 'transport')


def materialRows(reader) -> list:
    """``[material, property, value]`` of the materials the regions use."""
    r = Reader(reader)
    used = set()
    for region in r.all('/regions/region'):
        for name in ('material', 'secondaryMaterials'):
            used.update(_leaf(region, name).split())
    materials = r.all('/materials/material')
    held = [m for m in materials if m.get('mid') in used] or materials
    rows = []
    for material in held:
        name = _leaf(material, 'name')
        for child in _kids(material):
            key, value = _local(child.tag), _text(child)
            if key not in _ALWAYS:
                continue
            if not _kids(child):
                if value.lower() not in OFF:
                    rows.append([name, title(key), words(value) if key in ('type', 'phase')
                                 else _withUnit(value, _unit((key,)))])
                continue
            leaves = usedLeaves(child, (key,))
            law = next((v for p, v in leaves if p[-1] == 'specification'), '')
            if law and law != 'constant':
                rows.append([name, title(key), words(law)])
            for path, text in leaves:
                if path[-1] != 'specification':
                    rows.append([name, _label(path[1:] if key == 'transport' else path), _withUnit(text, _unit(path))])
    return rows


_REFERENCE_UNITS = {'area': 'm²', 'density': 'kg/m³', 'length': 'm', 'velocity': 'm/s', 'pressure': 'Pa',
                    'temperature': 'K', 'referencePressureLocation': 'm'}


def referenceRows(reader) -> list:
    rows = []
    for element in Reader(reader).all('/referenceValues'):
        for child in _kids(element):
            name, parts = _local(child.tag), _kids(child)
            value = f'({" ".join(_text(c) for c in parts)})' if parts else _text(child)
            if value:
                rows.append([title(name), _withUnit(value, _REFERENCE_UNITS.get(name, ''))])
    return rows


# ------------------------------------------------------------------ zones, initial values
_ZONE_KINDS = ('mrf', 'porous', 'slidingMesh', 'actuatorDisk')


def zoneRows(reader) -> list:
    """``[zone, setting, value]`` of the cell zones that are set up."""
    rows = []
    for region in Reader(reader).all('/regions/region'):
        zones = _child(region, 'cellZones')
        for zone in _kids(zones) if zones is not None else []:
            leaves = [(p, v) for p, v in usedLeaves(zone) if p[-1] not in ('name', 'uuid', 'czid')]
            kind = next((v for p, v in leaves if p == ('zoneType',)), '')
            for path, value in leaves:
                if path[0] in _ZONE_KINDS and not _same(path[0], kind):
                    continue
                rows.append([_leaf(zone, 'name') or 'zone', _label(path),
                             words(value) if path == ('zoneType',) else yesNo(value)])
    return rows


def initialRows(reader) -> list:
    rows = []
    regions = Reader(reader).all('/regions/region')
    for region in regions:
        name, start = _leaf(region, 'name'), _child(region, 'initialization')
        for path, value in usedLeaves(start) if start is not None else []:
            if path[-1] in ('uuid', 'index'):
                continue
            label = _label(path[1:] if len(path) > 1 and path[0] == 'initialValues' else path)
            rows.append([f'{name}: {label}' if len(regions) > 1 and name else label, yesNo(value)])
    return rows


# ------------------------------------------------------------------ monitors
_KINDS = {'forceMonitor': 'Forces', 'pointMonitor': 'Point', 'surfaceMonitor': 'Surface',
          'volumeMonitor': 'Volume', 'functionObjectMonitor': ''}


def _monitors(reader) -> list:
    return [m for group in Reader(reader).all('/monitors') for kind in _kids(group)
            for m in _kids(kind) if _local(m.tag) in _KINDS]


def _placeNames(reader) -> dict:
    """Number -> name of the boundaries and cell zones (a monitor stores the number)."""
    out, r = {}, Reader(reader)
    for xpath, attribute in (('/regions/region/boundaryConditions/boundaryCondition', 'bcid'),
                             ('/regions/region/cellZones/cellZone', 'czid')):
        for element in r.all(xpath):
            out[(attribute, element.get(attribute))] = _leaf(element, 'name')
    return out


def monitorRows(reader) -> list:
    """``[monitor, type, quantity, on, written]``."""
    places, rows = _placeNames(reader), []
    for m in _monitors(reader):
        tag = _local(m.tag)
        field = _leaf(m, 'fields') if tag == 'functionObjectMonitor' else _fieldText(m)
        if tag == 'volumeMonitor':
            on = places.get(('czid', _leaf(m, 'volume')), '')
        elif tag == 'pointMonitor':
            point = _child(m, 'coordinate')
            on = f'({" ".join(_text(c) for c in _kids(point))})' if point is not None else ''
        else:
            ids = (_leaf(m, 'boundaries') or _leaf(m, 'patches') or _leaf(m, 'surface')).split()
            on = ', '.join(n for n in (places.get(('bcid', i), '' if i.isdigit() else i) for i in ids) if n)
        every = _leaf(m, 'writeInterval')
        when = ('with the results' if _leaf(m, 'writeControl') == 'writeTime'
                else 'every step' if every in ('', '1') else f'every {every} steps')
        rows.append([_leaf(m, 'name'), _KINDS[tag] or title(_leaf(m, 'functionObjectKey')),
                     ' '.join(x for x in (words(_leaf(m, 'reportType')), field) if x), on, when])
    return rows


def _fieldText(element) -> str:
    if _child(element, 'fieldCodeName') is None:
        return ''
    try:
        from foamflow.base.monitor.monitor import getMonitorField
        return getMonitorField(element).displayText()
    except Exception:   # noqa: BLE001 - the stored name
        logger.debug('case report: monitor field not read', exc_info=True)
        return _leaf(element, 'fieldCodeName')


def monitorResultRows(case, reader) -> list:
    """``[monitor, quantity, last value, at time]`` from postProcessing, under the names the
    project gives its monitors."""
    if not case:
        return []
    names = {_leaf(m, 'functionName'): _leaf(m, 'name') for m in _monitors(reader)}
    folders = []
    try:
        for entry in sorted(os.scandir(Path(case) / 'postProcessing'), key=lambda e: e.name):
            if entry.is_dir():
                subs = sorted(s.name for s in os.scandir(entry.path) if s.is_dir())
                if any(_isTime(s) for s in subs):
                    folders.append((entry.name, Path(entry.path)))
                else:           # a region folder
                    folders += [(s, Path(entry.path) / s) for s in subs]
    except OSError:
        return []
    rows = []
    for function, folder in folders:
        if not re.match(r'(residuals|solverInfo)', function):
            rows += _lastValues(folder, names.get(function) or function)
    return rows


_MAX_QUANTITIES = 12


def _lastValues(folder: Path, name: str) -> list:
    from foamflow.openfoam.post_processing.post_file_reader import readOutputSeries
    try:
        times = sorted((d for d in folder.iterdir() if d.is_dir() and _isTime(d.name)), key=lambda d: float(d.name))
        files = [f for f in sorted(times[-1].iterdir()) if f.is_file() and f.suffix in ('.dat', '')] if times else []
    except OSError:
        return []
    out = []
    for path in files[:4]:
        try:
            frame = readOutputSeries(path)
            if frame is None or frame.empty:
                continue
            last = frame.iloc[-1]
            for column in list(frame.columns)[:_MAX_QUANTITIES]:
                out.append([name, str(column), f'{float(last[column]):.6g}', f'{float(frame.index[-1]):g}'])
        except Exception:   # noqa: BLE001 - not a table of numbers (a surface, a profile)
            logger.debug('case report: %s is no monitor table', path, exc_info=True)
    return out


# ------------------------------------------------------------------ convergence
def residuals(case) -> dict:
    """``monitoring.residuals.get`` of the case: the solver log when there is one, else the
    residual files. {} when it wrote neither."""
    if not case:
        return {}
    from foamflow.commands.monitoring import residuals as R
    for source in ('auto', 'files'):
        try:
            data = R.residuals_get(path=str(case), source=source, max_rows=100000)
        except Exception:   # noqa: BLE001 - no log, an unreadable one
            logger.debug('case report: residuals (%s) not read', source, exc_info=True)
            continue
        if data.get('series'):
            return data
    return {}


def _name(key: str) -> str:
    return key.replace(':', ' ')


def residualRows(data: dict) -> list:
    """``[equation, first, last (initial), last (final), iterations in the last step]``."""
    def text(value):
        return '' if value is None else f'{value:.3g}'

    rows = []
    for key, s in data.get('series', {}).items():
        initial = [v for v in s['initial'] if v is not None]
        if initial:
            final = next((v for v in reversed(s['final'] or []) if v is not None), None)
            its = next((v for v in reversed(s['iterations'] or []) if v is not None), None)
            rows.append([_name(key), text(initial[0]), text(initial[-1]), text(final), '' if its is None else str(its)])
    return rows


def residualChart(data: dict) -> bytes:
    """The residuals against time or iteration as PNG bytes (log axis); b'' when there are none."""
    import numpy as np
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    fig = Figure(figsize=(7.5, 4.2), dpi=150, facecolor='white')
    FigureCanvasAgg(fig)
    ax = fig.add_subplot(111)
    drawn = 0
    for key, s in data.get('series', {}).items():
        y = np.array([np.nan if v is None or v <= 0 else v for v in s['initial']], dtype=float)
        if np.isfinite(y).any():
            ax.plot(s['time'], y, lw=1.2, label=_name(key), marker='o' if len(y) < 3 else None)
            drawn += 1
    if not drawn:
        return b''
    ax.set_yscale('log')
    ax.set_xlabel({'steady': 'Iteration', 'transient': 'Time [s]'}.get(data.get('mode'), 'Time or iteration'))
    ax.set_ylabel('Residual')
    ax.grid(True, which='major', color='#dddddd', lw=0.6)
    ax.legend(fontsize=8, ncol=max(1, math.ceil(drawn / 8)), frameon=False)
    fig.tight_layout()
    out = io.BytesIO()
    fig.savefig(out, format='png')
    return out.getvalue()


def runTimeText(case) -> str:
    """'Last time 2000 · 312 s of clock time' from the end of the solver log, '' without one."""
    for name in ('stdout.log', 'log.foamRun', 'log.solver') if case else ():
        try:
            with open(Path(case) / name, 'rb') as fh:
                size = fh.seek(0, os.SEEK_END)
                fh.seek(max(0, size - 200_000))
                tail = fh.read().decode('utf-8', 'replace')
        except OSError:
            continue
        time = re.findall(r'^Time = (\S+?)s?\s*$', tail, flags=re.M)
        clock = re.findall(r'ClockTime = (\S+) s', tail)
        courant = re.findall(r'^Courant Number mean: \S+ max: (\S+)', tail, flags=re.M)
        bits = ([f'Last time {time[-1]}'] if time else []) + ([f'{clock[-1]} s of clock time'] if clock else []) \
            + ([f'maximum Courant number {courant[-1]}'] if courant else [])
        if bits:
            return ' · '.join(bits)
    return ''


_RUN = (('timeSteppingMethod', 'Time step', ''), ('timeStepSize', 'Time step size', 's'),
        ('maxCourantNumber', 'Maximum Courant number', ''), ('endTime', 'End time', 's'),
        ('numberOfIterations', 'Iterations', ''))


def runRows(reader) -> list:
    """The run settings that apply: iterations when steady, the time step when transient."""
    r = Reader(reader)
    transient = r.value('/general/timeTransient') == 'true'
    adaptive = r.value('/runCalculation/runConditions/timeSteppingMethod') == 'adaptive'
    rows = []
    for key, label, unit in _RUN:
        if (key == 'numberOfIterations') == transient or (key == 'maxCourantNumber' and not adaptive):
            continue
        value = r.value(f'/runCalculation/runConditions/{key}')
        if value:
            rows.append([label, _withUnit(value, unit)])
    return rows
