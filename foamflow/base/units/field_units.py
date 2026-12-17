#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Units of result fields: one reader, one formatter, one display rule (GH U-1, U-2).

Reader
    ``fieldDimensions(caseRoot, time, name, region)`` reads the ``dimensions``
    entry of a field file.  It finds the file in the time directory (or the
    region's sub-directory), as ``name`` or ``name.gz``, then in ``processor0``
    and collated ``processors*`` directories, then in ``0``.  Only the head of
    the file is read; results are cached by path and modification time.

Formatter
    ``unitText(dims)`` writes SI symbols: ``Pa``, ``N``, ``W/(m²·K)``, ``m²/s²``.
    ``label(text, unit)`` writes ``"Pressure [Pa]"``.

Display rule
    On a case whose pressure is kinematic (p/rho, m²/s²), pressure, total
    pressure, wall shear stress, pressure drops and their integrals are shown in
    Pa: value x the reference density, the same density the forces use
    (``case_density.caseReferenceDensity``).  The project switch "Show kinematic
    pressure (m²/s²)" keeps the stored numbers and labels them as kinematic.
    Nothing here changes stored data, case files or the solver setup: callers
    multiply what they show by ``Display.factor``.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# SI base units in OpenFOAM's dimension order: kg m s K mol A cd
_BASE = ('kg', 'm', 's', 'K', 'mol', 'A', 'cd')
_SUP = str.maketrans('-0123456789', '⁻⁰¹²³⁴⁵⁶⁷⁸⁹')

DIMENSIONLESS = (0, 0, 0, 0, 0, 0, 0)
KINEMATIC_PRESSURE = (0, 2, -2, 0, 0, 0, 0)
PRESSURE = (1, -1, -2, 0, 0, 0, 0)
DENSITY = (1, -3, 0, 0, 0, 0, 0)

_NAMED = {
    PRESSURE: 'Pa',
    (1, 1, -2, 0, 0, 0, 0): 'N',
    (1, 2, -2, 0, 0, 0, 0): 'N·m',
    (1, 2, -3, 0, 0, 0, 0): 'W',
    (1, 0, -3, 0, 0, 0, 0): 'W/m²',
    (1, 0, -3, -1, 0, 0, 0): 'W/(m²·K)',
    (1, 1, -3, -1, 0, 0, 0): 'W/(m·K)',
    (0, 2, -2, -1, 0, 0, 0): 'J/(kg·K)',
    DIMENSIONLESS: '-',
}

_DIMS_RE = re.compile(rb'dimensions\s*\[([^\]]*)\]')
HEADER_READ_BYTES = 8192


# --------------------------------------------------------------------------- #
# formatter
# --------------------------------------------------------------------------- #
def normalise(dims) -> Optional[tuple]:
    """7 exponents (5-entry dimensions padded), integers where whole; None stays None."""
    if dims is None:
        return None
    try:
        values = [float(v) for v in dims]
    except (TypeError, ValueError):
        return None
    if len(values) not in (5, 7):
        return None
    values = (values + [0.0, 0.0])[:7]
    return tuple(int(v) if v.is_integer() else v for v in values)


def unitText(dims) -> str:
    """'Pa', 'm/s', 'm²/s²', 'W/(m²·K)' ... for an exponent tuple; '' for None,
    '-' for dimensionless."""
    dims = normalise(dims)
    if dims is None:
        return ''
    if dims in _NAMED:
        return _NAMED[dims]
    num, den = [], []
    for name, power in zip(_BASE, dims):
        if power == 0:
            continue
        p = abs(power)
        part = name if p == 1 else name + str(p).translate(_SUP)
        (num if power > 0 else den).append(part)
    top = '·'.join(num) or '1'
    if not den:
        return top
    return f'{top}/{den[0]}' if len(den) == 1 else f'{top}/({"·".join(den)})'


def label(text: str, unit: str) -> str:
    """'Pressure [Pa]'; the text alone when there is no unit."""
    unit = str(unit or '').strip()
    return f'{text} [{unit}]' if unit else str(text)


def addDims(a, b) -> Optional[tuple]:
    a, b = normalise(a), normalise(b)
    if a is None or b is None:
        return None
    return normalise(tuple(x + y for x, y in zip(a, b)))


# --------------------------------------------------------------------------- #
# reader
# --------------------------------------------------------------------------- #
def parseDimensions(head) -> Optional[tuple]:
    """The exponents of a ``dimensions [...]`` entry in ``head`` (bytes or str)."""
    if isinstance(head, str):
        head = head.encode('utf-8', 'replace')
    match = _DIMS_RE.search(head or b'')
    if not match:
        return None
    return normalise(match.group(1).split())


def readDimensions(path) -> Optional[tuple]:
    """The dimensions of a field file (plain or .gz); None when unreadable."""
    from foamflow.base.field_files import readHead   # FF-0809: the shared reader
    try:
        head = readHead(path, HEADER_READ_BYTES)
    except (OSError, EOFError):
        return None
    return parseDimensions(head)


def _bases(root: Path):
    yield root
    yield root / 'processor0'
    try:
        yield from sorted(p for p in root.glob('processors*') if p.is_dir())
    except OSError:
        return


def findFieldFile(caseRoot, time, name: str, region: str = '') -> Optional[Path]:
    """The file of field ``name`` at ``time`` (then ``0``): case root, then
    processor0 and collated processors* directories; ``.gz`` accepted."""
    from foamflow.base.field_files import fieldPath
    if caseRoot is None or not name:
        return None
    root = Path(caseRoot)
    times = [str(time)] if str(time) == '0' else [str(time), '0']
    for base in _bases(root):
        for t in times:
            directory = base / t / region if region else base / t
            candidate = fieldPath(directory, name)   # FF-0809: name or name.gz
            if candidate is not None:
                return candidate
    if not region:
        # multi-region case, no region named: the first region that writes it
        for base in _bases(root):
            for t in times:
                try:
                    subdirs = sorted(d for d in (base / t).iterdir() if d.is_dir())
                except OSError:
                    continue
                for directory in subdirs:
                    candidate = fieldPath(directory, name)
                    if candidate is not None:
                        return candidate
    return None


_cache: dict = {}


def fieldDimensions(caseRoot, time, name: str, region: str = '') -> Optional[tuple]:
    """Dimensions of field ``name`` (see ``findFieldFile``); None when not found."""
    path = findFieldFile(caseRoot, time, name, region)
    if path is None:
        return None
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return None
    key = (str(path), stamp)
    if key not in _cache:
        _cache[key] = readDimensions(path)
    return _cache[key]


def fieldUnit(caseRoot, time, name: str, region: str = '') -> str:
    """Unit text of field ``name`` as stored ('°C' for a Celsius field, see
    ``celsiusUnit``)."""
    dims = fieldDimensions(caseRoot, time, name, region)
    return celsiusUnit(name, dims) or unitText(dims)


# --------------------------------------------------------------------------- #
# Celsius fields
# --------------------------------------------------------------------------- #
#: fields whose values are degrees Celsius although their header says kelvin:
#: v13 ``subtract`` keeps T's dimensions (T - 273.15 K), so the header cannot tell
CELSIUS_FIELDS = ('TCelsius',)
TEMPERATURE = (0, 0, 0, 1, 0, 0, 0)


def isCelsiusField(name: str) -> bool:
    """True for ``TCelsius`` and its per-phase ``TCelsius.<phase>`` (also inside
    an operation, 'areaAverage(TCelsius)')."""
    base, _ops = splitName(name)
    return str(base or '').split('.', 1)[0] in CELSIUS_FIELDS


def celsiusUnit(name: str, dims) -> str:
    """'°C' (or '°C·m²' for an integral) when ``name`` is a Celsius field whose
    ``dims`` are kelvin (times what an operation added); '' otherwise."""
    dims = normalise(dims)
    if dims is None or not isCelsiusField(name) or dims[3] != 1:
        return ''
    rest = tuple(d - t for d, t in zip(dims, TEMPERATURE))
    return '°C' if rest == DIMENSIONLESS else '°C·' + unitText(rest)


# --------------------------------------------------------------------------- #
# display rule
# --------------------------------------------------------------------------- #
#: fields whose kinematic value (p/rho) is shown in Pa on an incompressible case
PRESSURE_FAMILY = frozenset({
    'p', 'p_rgh', 'totalPressure', 'staticPressure', 'wallShearStress',
    'pressureDrop', 'pressureDifference', 'deltaP', 'dp',
})

#: results of FoamFlow's `pressure` function object: written in Pa on every
#: module (v13 pressure.C:66-78 scales a kinematic p by rhoInf, which the writer
#: sets on kinematic modules: case_density.pressureRhoEntries)
FO_PRESSURE_RESULTS = frozenset({'totalPressure'})

#: OpenFOAM v13 function objects that wrap the field name: total(p), static(p)
_WRAPPERS_KEEP = ('total', 'static')

#: extra dimensions an operation adds to its field (surface/volume integrals)
_OPERATION_DIMS = {
    'areaintegrate': (0, 2, 0, 0, 0, 0, 0),
    'integrate': (0, 2, 0, 0, 0, 0, 0),
    'integral': (0, 2, 0, 0, 0, 0, 0),
    'weightedareaintegrate': (0, 2, 0, 0, 0, 0, 0),
    'volintegrate': (0, 3, 0, 0, 0, 0, 0),
    'volumeintegral': (0, 3, 0, 0, 0, 0, 0),
    'weightedvolintegrate': (0, 3, 0, 0, 0, 0, 0),
    'weightedvolumeintegral': (0, 3, 0, 0, 0, 0, 0),
}
#: operations that keep the field's dimensions
_SAME_DIMS = frozenset({
    'areaaverage', 'average', 'weightedaverage', 'weightedareaaverage', 'volaverage',
    'weightedvolaverage', 'min', 'max', 'minmag', 'maxmag', 'sum', 'sumdirection',
    'none', 'mag', 'x', 'y', 'z', 'cellmin', 'cellmax', 'areanormalaverage',
    'difference', 'mean', 'areaweightedaverage', 'massweightedaverage', 'summag',
    'orientedsum', 'minimum', 'maximum', 'minimummagnitude', 'maximummagnitude',
    'volumeaverage', 'weightedvolumeaverage',
    'minimumlocation', 'maximumlocation', 'absmassweightedaverage',   # FA-RR1-2
})
#: operations without the field's unit
_NO_UNIT = frozenset({'cov', 'uniformity', 'uniformityindex'})

_CALL_RE = re.compile(r'^\s*([A-Za-z_][\w]*)\s*\((.*)\)\s*$')
_COMPONENT_RE = re.compile(r'(_|\.|:)(x|y|z|X|Y|Z|mag|Mag|magnitude|Magnitude)$')


def splitName(name: str) -> tuple[str, list[str]]:
    """'areaIntegrate(p)' -> ('p', ['areaIntegrate']); 'total(p)' -> ('totalPressure', []);
    'wallShearStress_x' -> ('wallShearStress', [])."""
    text = str(name or '').strip()
    ops: list[str] = []
    while True:
        match = _CALL_RE.match(text)
        if not match:
            break
        head, inner = match.group(1), match.group(2).split(',')[0]
        if head in _WRAPPERS_KEEP and inner.strip() in ('p', 'p_rgh'):
            text = 'totalPressure' if head == 'total' else 'staticPressure'
            break
        ops.append(head)
        text = inner.strip()
    text = _COMPONENT_RE.sub('', text)
    return text, ops


def isPressureFamily(name: str) -> bool:
    base, _ops = splitName(name)
    return base in PRESSURE_FAMILY


@dataclass(frozen=True)
class CaseUnits:
    """What the display rule needs from the open project."""
    kinematic: bool = False          # the case's pressure is p/rho
    rho: Optional[float] = None      # reference density, kg/m³ (as the forces use)
    showKinematic: bool = False      # project switch "Show kinematic pressure (m²/s²)"


@dataclass(frozen=True)
class Display:
    """How a value is shown: ``shown = stored x factor``."""
    unit: str = ''
    factor: float = 1.0
    dims: Optional[tuple] = None
    converted: bool = False          # kinematic value shown in Pa
    kinematic: bool = False          # kinematic value shown as stored (the switch is on)
    tooltip: str = ''

    def value(self, stored):
        return stored * self.factor if self.factor != 1.0 else stored

    def stored(self, shown):
        return shown / self.factor if self.factor not in (0.0, 1.0) else shown

    def label(self, text: str) -> str:
        if self.kinematic:
            text = kinematicText(text)
        return label(text, self.unit)


def kinematicText(text: str) -> str:
    """'Pressure' -> 'Kinematic pressure p/rho'; other names get 'Kinematic ' in front."""
    text = str(text or '')
    if text.lower() in ('pressure', 'p', 'p_rgh', 'static pressure'):
        return 'Kinematic pressure p/rho'
    if text.lower().startswith('kinematic'):
        return text
    return f'Kinematic {text[:1].lower()}{text[1:]}' if text else 'Kinematic pressure p/rho'


def _resultDims(fieldDims, ops) -> Optional[tuple]:
    dims = normalise(fieldDims)
    for op in reversed(ops):
        key = op.lower()
        if key in _NO_UNIT:
            return DIMENSIONLESS
        if key in _OPERATION_DIMS:
            dims = addDims(dims, _OPERATION_DIMS[key])
        elif key not in _SAME_DIMS:
            return None
    return dims


def displayFor(name: str, dims=None, case: Optional[CaseUnits] = None) -> Display:
    """The display of a value named ``name`` with stored dimensions ``dims``.

    ``name`` may be a field ('p'), an operation on one ('areaIntegrate(p)') or a
    component ('wallShearStress_x').  ``dims`` are the dimensions of the stored
    VALUE (an integral's, not its field's) when known; when None they are
    derived from the field and the operation.  ``case`` defaults to the open
    project (``caseUnits()``)."""
    dims = normalise(dims)
    base, ops = splitName(name)
    if base not in PRESSURE_FAMILY:
        celsius = celsiusUnit(name, dims)
        if celsius:
            return Display(unit=celsius, dims=dims,
                           tooltip='Degrees Celsius (the field header says K: v13 keeps the dimensions of T)')
        return Display(unit=unitText(dims), dims=dims)
    if dims is None and base in FO_PRESSURE_RESULTS:
        dims = _resultDims(PRESSURE, ops)  # FA-A55-11: v13 pressure FO writes dimPressure
    if dims is not None:
        kinematic = dims[0] == 0          # no mass: p/rho
    else:
        case = case if case is not None else caseUnits()
        kinematic = case.kinematic
        if kinematic:
            dims = _resultDims(KINEMATIC_PRESSURE, ops)
    if dims == DIMENSIONLESS:            # cov, uniformity: no unit, nothing to convert
        return Display(unit=unitText(dims), dims=dims)
    if not kinematic:
        return Display(unit=unitText(dims), dims=dims)
    case = case if case is not None else caseUnits()
    if case.showKinematic:
        return Display(unit=unitText(dims), dims=dims, kinematic=True,
                       tooltip='Kinematic value p/rho, as the solver stores it')
    rho = case.rho
    if rho is None or not rho > 0:
        return Display(unit=unitText(dims), dims=dims, kinematic=True,
                       tooltip='Kinematic value p/rho: the reference density could not be read')
    shown = addDims(dims, DENSITY)
    return Display(unit=unitText(shown), factor=float(rho), dims=shown, converted=True,
                   tooltip=f'Kinematic value × reference density {rho:g} kg/m³')


#: weighted report operations that keep the weight in the result (sums and
#: integrals: weight x value [x area or volume]); weighted averages divide it out
_WEIGHT_KEPT = {
    'weightedsum': DIMENSIONLESS,
    'weightedareaintegrate': (0, 2, 0, 0, 0, 0, 0),
    'weightedvolintegrate': (0, 3, 0, 0, 0, 0, 0),
    'weightedvolumeintegral': (0, 3, 0, 0, 0, 0, 0),
}

#: the face flux phi: volumetric on a kinematic case, mass flux otherwise
VOLUME_FLUX = (0, 3, -1, 0, 0, 0, 0)
MASS_FLUX = (1, 0, -1, 0, 0, 0, 0)


def operationDisplay(name: str, fieldDims, operation: str = '', weightDims=None,
                     case: Optional[CaseUnits] = None) -> Display:
    """Display of a report value: ``operation`` (a surface or volume report type
    value, 'Integral', 'volumeIntegral', 'weightedSum' ...) applied to field
    ``name`` whose stored dimensions are ``fieldDims``.

    ``weightDims`` are the dimensions of the weight field of a weighted sum or
    integral (phi on a surface, rho in a volume); a weighted value whose weight
    is unknown keeps the conversion factor but has no unit.  Kinematic pressure
    family values are shown in Pa, Celsius fields in °C; everything else as
    stored."""
    op = str(operation or '').strip()
    key = op.lower()
    if key in _NO_UNIT:
        return Display(unit=unitText(DIMENSIONLESS), dims=DIMENSIONLESS)
    full = f'{op}({name})' if op else str(name or '')
    if key in _WEIGHT_KEPT:
        fieldDims, weightDims = normalise(fieldDims), normalise(weightDims)
        if fieldDims is None or weightDims is None:
            shown = displayFor(name, None, case)
            return Display(factor=shown.factor, converted=shown.converted,
                           kinematic=shown.kinematic, tooltip=shown.tooltip)
        return displayFor(name, addDims(addDims(fieldDims, weightDims), _WEIGHT_KEPT[key]), case)
    dims = _resultDims(fieldDims, [op]) if op else normalise(fieldDims)
    return displayFor(full, dims, case)


def displayForField(field, time, caseRoot=None, region: str = '', case: Optional[CaseUnits] = None) -> Display:
    """``displayFor`` for a FoamFlow Field at ``time``; '' unit for expressions."""
    try:
        from foamflow.base.field import isExpressionField
        if isExpressionField(field):
            return Display()
        from foamflow.openfoam.solver_field import getSolverFieldName
        name = getSolverFieldName(field)
    except Exception:   # noqa: BLE001 - no case loaded
        logger.debug('field name not resolved', exc_info=True)
        return Display()
    if caseRoot is None:
        caseRoot = openCaseRoot()
    dims = fieldDimensions(caseRoot, time, name, region) if caseRoot is not None else None
    return displayFor(name, dims, case)


def reportDisplay(fieldName: str, operation: str = '', region: str = '',
                  case: Optional[CaseUnits] = None, caseRoot=None) -> Display:
    """Display of a report/monitor value: ``operation`` (a surface or volume
    report type value such as 'areaWeightedAverage', 'Integral') applied to
    ``fieldName``.  The field's dimensions come from the case files (the 0
    directory when no time has it); the operation adds its own."""
    name = f'{operation}({fieldName})' if operation else str(fieldName or '')
    base, ops = splitName(name)
    root = caseRoot if caseRoot is not None else openCaseRoot()
    dims = None
    if root is not None and fieldName:
        dims = fieldDimensions(root, '0', fieldName, region)
        stripped = _COMPONENT_RE.sub('', str(fieldName))
        if dims is None and stripped != fieldName:
            dims = fieldDimensions(root, '0', stripped, region)
    if dims is None and base in PRESSURE_FAMILY:
        return displayFor(name, None, case)
    return displayFor(name, _resultDims(dims, ops), case)


def openCaseRoot():
    try:
        from foamflow.services.results import result_files
        return result_files.case_root() if result_files.has_case() else None
    except Exception:   # noqa: BLE001 - no case: no units
        logger.debug('no open case', exc_info=True)
        return None


# --------------------------------------------------------------------------- #
# project state: kinematic case, reference density, the switch
# --------------------------------------------------------------------------- #
SHOW_KINEMATIC_XPATH = '/referenceValues/showKinematicPressure'


def showKinematicPressure() -> bool:
    """The project switch; False when unset or no project is open."""
    try:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
        return bool(db.exists(SHOW_KINEMATIC_XPATH)) and db.getValue(SHOW_KINEMATIC_XPATH) == 'true'
    except Exception:   # noqa: BLE001
        logger.debug('kinematic pressure switch not read', exc_info=True)
        return False


def setShowKinematicPressure(on: bool) -> None:
    """Store the switch in the project (CoreDB, inside a transaction)."""
    from foamflow.coredb import coredb
    value = 'true' if on else 'false'
    with coredb.CoreDB() as db:
        if db.exists(SHOW_KINEMATIC_XPATH):
            db.setValue(SHOW_KINEMATIC_XPATH, value)
        else:
            db.addElementFromString(
                '/referenceValues',
                f'<showKinematicPressure xmlns="https://foamflow.org">{value}</showKinematicPressure>')


_caseCache: dict = {}


def _configStamp():
    """(CoreDB object, its change count): cached answers are dropped on any edit."""
    try:
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
        return id(db), getattr(db, '_configCount', None)
    except Exception:   # noqa: BLE001
        return None


def caseUnits() -> CaseUnits:
    """The open project's ``CaseUnits``; the default (nothing converted) when
    no project is open.  Cached until the project configuration changes."""
    stamp = _configStamp()
    if stamp is not None and stamp[1] is not None and stamp in _caseCache:
        case = _caseCache[stamp]
    else:
        case = _readCaseUnits()
        if stamp is not None and stamp[1] is not None:
            _caseCache.clear()
            _caseCache[stamp] = case
    if case.kinematic and not case.showKinematic:
        warnDensityMismatchOnce(case)
    return case


def _readCaseUnits() -> CaseUnits:
    try:
        from foamflow.openfoam.function_objects.case_density import (
            isKinematicPressureModule, kinematicPressureDensity)
        kinematic = bool(isKinematicPressureModule())
    except Exception:   # noqa: BLE001
        logger.debug('solver module not read', exc_info=True)
        return CaseUnits()
    rho = None
    try:
        rho = float(kinematicPressureDensity())  # FA-A58-13: rho.<phase> on dense particle
    except Exception:   # noqa: BLE001
        logger.debug('reference density not read', exc_info=True)
    return CaseUnits(kinematic=kinematic, rho=rho, showKinematic=showKinematicPressure())


def unitsNote(case: Optional[CaseUnits] = None) -> str:
    """One sentence saying how pressure-type values are shown on this case
    ('' on a case whose pressure is not kinematic)."""
    case = case if case is not None else caseUnits()
    if not case.kinematic:
        return ''
    family = 'Pressure, total pressure, wall shear stress and pressure drops'
    if case.showKinematic:
        return f'{family} are shown as kinematic values p/rho (m²/s²), as the solver stores them.'
    if case.rho is None or not case.rho > 0:
        return (f'{family} are shown as kinematic values p/rho (m²/s²): '
                'the reference density could not be read.')
    return (f'{family} are shown in Pa: the kinematic value p/rho the solver stores '
            f'× the reference density {case.rho:g} kg/m³ (the density the forces use).')


def materialDensity(rname: str = '') -> Optional[float]:
    """Constant density of the (first) fluid region's material; None otherwise."""
    try:
        from foamflow.coredb import coredb
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.coredb.region_db import RegionDB
        db = coredb.CoreDB()
        regions = [rname] if rname else list(db.getRegions())
        for region in regions:
            mid = RegionDB.getMaterial(region)
            path = MaterialDB.getXPath(mid) + '/density/constant'
            if db.exists(path):
                return float(db.getValue(path))
    except Exception:   # noqa: BLE001
        logger.debug('material density not read', exc_info=True)
    return None


def densityMismatch(rho, material, tolerance: float = 1e-6) -> bool:
    if rho is None or material is None:
        return False
    scale = max(abs(rho), abs(material), 1e-30)
    return abs(rho - material) / scale > tolerance


def densityMismatchText(rho: float, material: float) -> str:
    return (f'Pressure is shown in Pa using the reference density {rho:g} kg/m³, '
            f'but the fluid material density is {material:g} kg/m³. '
            f'Set the reference density to the material density to show the true pressure.')


_warnedProjects: set = set()


def _projectKey():
    try:
        from foamflow.coredb.project import Project
        project = Project.instance()
        return (str(getattr(project, 'uuid', '') or ''), str(getattr(project, 'path', '') or ''),
                id(getattr(project, '_projectSettings', None)))
    except Exception:   # noqa: BLE001
        return None


def warnDensityMismatchOnce(case: CaseUnits, notify=None) -> Optional[str]:
    """A non-blocking warning, once per project open, when the reference density
    differs from the material density.  Returns the text when it warned."""
    key = _projectKey()
    if key is None or key in _warnedProjects:
        return None
    _warnedProjects.add(key)
    material = materialDensity()
    if not densityMismatch(case.rho, material):
        return None
    text = densityMismatchText(case.rho, material)
    logger.warning(text)
    (notify or _toast)(text)
    return text


def _toast(text: str) -> None:
    """Status-bar toast and Notifications entry; never a modal box."""
    try:
        from foamflow.view.widgets import notice
        widgets = notice._statusWidgets()
        if widgets is None:
            return
        widgets.showToast(text, notice.TOAST_MSEC)
        notify = getattr(widgets, 'notify', None)
        if callable(notify):
            notify(f'Units: {text}')
    except Exception:   # noqa: BLE001
        logger.debug('density warning not shown', exc_info=True)


# --------------------------------------------------------------------------- #
# particle (lagrangian) fields
# --------------------------------------------------------------------------- #
#: units of the per-particle fields an OpenFOAM v13 cloud writes ('' = a label
#: or an id, no unit)
PARTICLE_UNITS = {
    'd': 'm', 'dTarget': 'm', 'U': 'm/s', 'UTurb': 'm/s', 'd0': 'm', 'mass0': 'kg',
    'T': 'K', 'Cp': 'J/(kg·K)', 'rho': 'kg/m³', 'nParticle': '',
    'age': 's', 'tTurb': 's', 'residenceTime': 's', 'time': 's',
    'origId': '', 'origProcId': '', 'typeId': '', 'active': '', 'facei': '', 'celli': '',
}


def particleUnit(name: str) -> str:
    """Unit of a particle field or its component / magnitude ('mag(U)', 'U_x');
    '' when unknown or unit-less."""
    text = str(name or '').strip()
    match = re.fullmatch(r'mag\((.+)\)', text)
    if match:
        text = match.group(1)
    text = _COMPONENT_RE.sub('', text)
    return PARTICLE_UNITS.get(text, '')


#: particle fields shown in another unit than stored: (unit, factor). Diameters
#: are shown in µm everywhere (panel, legend, Quantities, DPM summary).
PARTICLE_SHOWN = {'d': ('µm', 1e6), 'dTarget': ('µm', 1e6)}


def particleDisplay(name: str) -> Display:
    """How a particle field is shown: d in µm (factor 1e6), the rest as stored."""
    text = str(name or '').strip()
    match = re.fullmatch(r'mag\((.+)\)', text)
    if match:
        text = match.group(1)
    text = _COMPONENT_RE.sub('', text)
    if text in PARTICLE_SHOWN:
        unit, factor = PARTICLE_SHOWN[text]
        return Display(unit=unit, factor=factor, converted=True)
    return Display(unit=PARTICLE_UNITS.get(text, ''))


def particleLabel(name: str) -> str:
    """'d [µm]', 'mag(U) [m/s]', 'origId' (the shown unit, see particleDisplay)."""
    return label(str(name or ''), particleDisplay(name).unit)


# --------------------------------------------------------------------------- #
# saved manual colour ranges
# --------------------------------------------------------------------------- #
#: renderOptions key: the unit the saved customRangeMin/Max are written in
RANGE_UNIT_KEY = 'units.rangeUnit'
RANGE_KINEMATIC = 'kinematic'
RANGE_PA = 'Pa'


def _graphicFieldName(graphic) -> str:
    try:
        from foamflow.openfoam.solver_field import getSolverFieldName
        return getSolverFieldName(graphic.field)
    except Exception:   # noqa: BLE001
        return str(getattr(getattr(graphic, 'field', None), 'codeName', '') or '')


def convertSavedRange(graphic, case: Optional[CaseUnits] = None, fieldName: Optional[str] = None) -> bool:
    """Bring a graphic's saved manual colour range into the unit it is shown in.

    A range saved before Pa display (no flag) is kinematic.  It is multiplied by
    the reference density once and flagged ``units.rangeUnit = Pa`` so it is
    never converted twice; with the switch on it is divided back.  Compressible
    cases and other fields are left alone.  Returns True when it changed."""
    name = fieldName if fieldName is not None else _graphicFieldName(graphic)
    if not isPressureFamily(name):
        return False
    case = case if case is not None else caseUnits()
    if not case.kinematic or case.rho is None or not case.rho > 0:
        return False
    options = graphic.renderOptions if isinstance(getattr(graphic, 'renderOptions', None), dict) else None
    if options is None:
        return False
    current = options.get(RANGE_UNIT_KEY) or RANGE_KINEMATIC
    target = RANGE_KINEMATIC if case.showKinematic else RANGE_PA
    if current == target:
        return False
    factor = case.rho if target == RANGE_PA else 1.0 / case.rho
    try:
        low = float(graphic.customRangeMin) * factor
        high = float(graphic.customRangeMax) * factor
    except (TypeError, ValueError):
        logger.warning('saved colour range of %s is not a number; not converted',
                       getattr(graphic, 'name', ''), exc_info=True)
        return False
    graphic.customRangeMin = f'{low:.10g}'
    graphic.customRangeMax = f'{high:.10g}'
    options[RANGE_UNIT_KEY] = target
    return True


def shownRangeUnit(case: Optional[CaseUnits] = None) -> str:
    """The unit flag of a colour range typed now: ``kinematic`` while kinematic
    pressure is shown as stored (the switch is on, or no reference density),
    ``Pa`` otherwise (Pa display, or a compressible case)."""
    case = case if case is not None else caseUnits()
    if case.kinematic and (case.showKinematic or case.rho is None or not case.rho > 0):
        return RANGE_KINEMATIC
    return RANGE_PA


def stampRangeUnit(graphic, case: Optional[CaseUnits] = None) -> None:
    """Record on ``graphic`` that its customRangeMin/Max are in the unit shown now.

    Every writer of a custom colour range calls this after it wrote the values
    (they are typed in the shown unit), so ``convertSavedRange`` never takes a
    new range for a kinematic one from before Pa display (A4-01)."""
    options = getattr(graphic, 'renderOptions', None)
    if not isinstance(options, dict):
        return
    options[RANGE_UNIT_KEY] = shownRangeUnit(case)


def graphicDisplay(graphic, case: Optional[CaseUnits] = None) -> Display:
    """Display of a graphic's colour field (factor applies to its colour range)."""
    region = ''
    try:
        region = str((graphic.renderOptions or {}).get('region', '') or '')
    except Exception:   # noqa: BLE001
        region = ''
    return displayForField(graphic.field, getattr(graphic, 'time', '0'), region=region, case=case)


# --------------------------------------------------------------------------- #
# AB1.C2-FIX2 F3 (owner decision 8, 2026-12-06): a field's unit before its file
# exists.  The label rule is unchanged: the unit is the dimensions of the field
# as v13 writes it, through displayFor (pressure family in Pa on a kinematic
# case, Celsius fields in °C).  Before calculation the file is missing and the
# list showed no unit.  For the fields below v13 writes ONE dimension set on
# every module, so the label from these dimensions is the label the file will
# give: it never changes after calculation.  A field whose dimensions depend on
# the solver or the set-up stays without a unit until its file exists:
# p, p_rgh, totalPressure, wallShearStress (kinematic or not: the pressure
# family rule above, from the case), alphat (compressible only), the heat
# transfer coefficient (kappaEff.C:107-110: m/s or m²/s times rho Cp by Lchar),
# expressions, species and user scalars.  A file that exists always wins.
# --------------------------------------------------------------------------- #
FIXED_DIMENSIONS = {
    'U': (0, 1, -1, 0, 0, 0, 0),          # every v13 module reads U as velocity
    'T': TEMPERATURE,                     # basicThermo T, every module
    'k': (0, 2, -2, 0, 0, 0, 0),          # momentumTransport: kinematic k on every module
    'epsilon': (0, 2, -3, 0, 0, 0, 0),
    'omega': (0, 0, -1, 0, 0, 0, 0),
    'nut': (0, 2, -1, 0, 0, 0, 0),        # v13 nut is kinematic, compressible too
    'nuTilda': (0, 2, -1, 0, 0, 0, 0),
    'vorticity': (0, 0, -1, 0, 0, 0, 0),  # vorticity.C:57 fvc::curl(U)
    'Q': (0, 0, -2, 0, 0, 0, 0),          # Q.C: 0.5*(sqr(tr(gradU)) - tr(gradU & gradU))
    'yPlus': DIMENSIONLESS,               # yPlus.C:77
    'Ma': DIMENSIONLESS,                  # MachNo.C:66 mag(U)/sqrt(gamma p/rho)
    'age': (0, 0, 1, 0, 0, 0, 0),         # age.C:153 dimTime
    'wallHeatFlux': (1, 0, -3, 0, 0, 0, 0),   # wallHeatFlux.C:73 dimMass/pow3(dimTime)
    'TCelsius': TEMPERATURE,              # subtract keeps T's dimensions (shown °C)
    'D': (0, 1, 0, 0, 0, 0, 0),           # solidDisplacement.C:81-91
    'sigmaEq': PRESSURE,                  # solidDisplacement.C:269-276, E in dimPressure
    'sigma': PRESSURE,                    # (solidDisplacementThermo.C:47)
}


def fixedDimensions(name: str) -> Optional[tuple]:
    """The one dimension set v13 writes for ``name`` (a per-phase name
    '<field>.<phase>' too); None when it depends on the solver or set-up."""
    base, ops = splitName(name)
    if ops:
        return None
    base = str(base or '')
    if base in FIXED_DIMENSIONS:
        return FIXED_DIMENSIONS[base]
    head = base.split('.', 1)[0]
    if head != base and head in FIXED_DIMENSIONS:
        return FIXED_DIMENSIONS[head]
    return None


_displayForFieldFileOnly = displayForField


def displayForField(field, time, caseRoot=None, region: str = '', case: Optional[CaseUnits] = None) -> Display:  # noqa: F811
    """``displayFor`` of the field's file; before the file exists, of the
    dimensions v13 always writes for it (``fixedDimensions``), else no unit."""
    shown = _displayForFieldFileOnly(field, time, caseRoot, region, case)
    if shown.dims is not None or shown.unit:
        return shown
    try:
        from foamflow.base.field import isExpressionField
        from foamflow.base.constants import FieldCategory
        if isExpressionField(field) or getattr(field, 'category', None) not in (
                FieldCategory.BASIC, FieldCategory.COLLATERAL):
            return shown     # a species or user scalar may carry any name
        from foamflow.openfoam.solver_field import getSolverFieldName
        name = getSolverFieldName(field)
    except Exception:   # noqa: BLE001 - no case loaded
        return shown
    dims = fixedDimensions(name)
    if dims is None:
        return shown
    return displayFor(name, dims, case)


# R11.14 lane E (FF-1114h): a symmTensor component (sigmaxx) or magnitude
# (mag(sigma)) has no file of its own: its dimensions are the tensor's (a
# component and mag keep them), read from the tensor's file, else the ones v13
# always writes for the tensor (FIXED_DIMENSIONS, sigma: dimPressure).
# Appended so no register-cited line moves.
_fieldDimensionsNoTensorComponents = fieldDimensions


def fieldDimensions(caseRoot, time, name: str, region: str = '') -> Optional[tuple]:  # noqa: F811
    dims = _fieldDimensionsNoTensorComponents(caseRoot, time, name, region)
    if dims is not None:
        return dims
    from foamflow.base.tensor_components import tensorOf
    owner = tensorOf(name)
    if owner is None:
        return None
    return _fieldDimensionsNoTensorComponents(caseRoot, time, owner[0], region) or fixedDimensions(owner[0])


_fixedDimensionsNoTensorComponents = fixedDimensions


def fixedDimensions(name: str) -> Optional[tuple]:  # noqa: F811
    from foamflow.base.tensor_components import tensorOf
    owner = tensorOf(name)
    return _fixedDimensionsNoTensorComponents(owner[0] if owner else name)
