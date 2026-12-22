#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Compute path of the Results > Reports > Quantities inline forms (WP-F).

The Quantities page edits each report definition in an inline form (mockup
``QSPEC``); this module turns the definition's options into the OpenFOAM 13
function objects the classic report dialogs emit, runs them through the one
compute path (``report_runner.runReports``: the v13 standalone contract,
fresh-file reading, cleanup) and returns a table.  Nothing here is a stand-in:

* force       ``forces`` + ``forceCoeffs`` (``foForcesReport`` /
              ``foForceCoeffsReport``), drag/lift/pitch projections of the
              v13 ``forces.dat`` vectors;
* surface     one ``surfaceFieldValue`` per surface (boundary patch or a
              scaffold's ``sampledSurface``), a Total row where the operation
              adds up (sum / integral / flow rate), min / max of the rows;
* volume      ``volFieldValue`` over all cells or one cell zone;
* point       ``probes`` (or ``patchProbes`` when snapping), one column per
              field; the region is found with VTK (``isPointInDataSet``);
* flux        ``surfaceFieldValue`` mass-flow over each boundary, net per region;
* collateral  ``calculateCollateralField`` (the yPlus / wallShearStress / Q /
              vorticity / Mach / ... function objects of the classic dialog);
* functionObject  ``build_registry_report_function_object`` (the registry),
              saved expressions resolved by ``build_expression_function_objects``;
* dpm         the cloud files read by ``sources.readCloud`` with
              ``lagrangian_core.computeStats``.

Option keys are those of the classic dialogs' ``reportDefinitionOptions`` (so
a definition opens in either), plus the multi-selection keys the inline forms
add (``surfaces``, ``fields``, ``patches``, ``filter`` ...).  Values are stored
as text in the CoreDB (``propsToElement``): every reader here accepts text.
"""
from __future__ import annotations

import logging
import math
import re
import uuid
from dataclasses import dataclass, field as _dc_field
from pathlib import Path
from typing import Callable, Optional

from foamflow.base.field_files import readHead
from foamflow.base.units import field_units
from foamflow.services.results_api._units import is_celsius_field

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Result model
# ---------------------------------------------------------------------------


@dataclass
class QuantityResult:
    """One computed table.

    ``headers`` / ``units`` are per column (a unit is '' where a column mixes
    units; the row label then carries it, e.g. ``F drag [N]``).  ``rows`` hold
    floats or text.  ``series`` is the one-row-per-written-time table, filled
    when the report was computed over every written time.  ``prefixRows`` are
    exported before ``rows`` but not shown in the table (the force
    coefficients, which the page shows as a summary line)."""
    kind: str
    headers: list
    units: list
    rows: list
    time: Optional[float] = None
    summary: str = ''
    lastValue: str = ''
    prefixRows: list = _dc_field(default_factory=list)
    seriesHeaders: list = _dc_field(default_factory=list)
    seriesUnits: list = _dc_field(default_factory=list)
    series: list = _dc_field(default_factory=list)
    notes: list = _dc_field(default_factory=list)
    preview: str = ''

    def exportTable(self, overTime: bool = False):
        """(headers, units, rows) for the export form."""
        if overTime and self.series:
            return list(self.seriesHeaders), list(self.seriesUnits), [list(r) for r in self.series]
        return list(self.headers), list(self.units), [list(r) for r in self.prefixRows + self.rows]


class QuantityRefusal(ValueError):
    """The definition cannot be computed as set up; the text says what to change."""


@dataclass
class Plan:
    """What a Compute runs: the function objects, the names whose output is
    read, and ``extract(outputs, overTime) -> QuantityResult``."""
    functions: dict
    foNames: list
    extract: Callable
    preview: str = ''


# ---------------------------------------------------------------------------
# Option helpers (values come back from the CoreDB as text)
# ---------------------------------------------------------------------------

def flag(value, default: bool = False) -> bool:
    if value is None or value == '':
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('true', '1', 'yes', 'on')


def words(value) -> list:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if str(v)]
    return [w for w in str(value).replace(',', ' ').split() if w]


def number(value, default: float = 0.0) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def vector(options: dict, keys, default=(0.0, 0.0, 0.0)) -> list:
    return [number(options.get(k), d) for k, d in zip(keys, default)]


def _optionalNumber(value):
    if value is None or str(value).strip() == '':
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise QuantityRefusal(f'{value!r} is not a number')
    if not math.isfinite(v):
        raise QuantityRefusal(f'{value!r} is not a finite number')
    return v


def fmt(value, precision: int = 9) -> str:
    if value is None:
        return ''
    if isinstance(value, float) or (hasattr(value, 'dtype') and not isinstance(value, (bool, int, str))):
        try:
            v = float(value)
        except (TypeError, ValueError):
            return str(value)
        return 'nan' if math.isnan(v) else f'{v:.{precision}g}'
    return str(value)


def _seed() -> str:
    return f'delete_me_{uuid.uuid4().hex[:12]}'


# ---------------------------------------------------------------------------
# Case accessors (thin, so tests can replace them)
# ---------------------------------------------------------------------------

def boundaryName(bcid) -> str:
    from foamflow.coredb.boundary_db import BoundaryDB
    return BoundaryDB.getBoundaryName(bcid)


def boundaryRegion(bcid) -> str:
    from foamflow.coredb.boundary_db import BoundaryDB
    return BoundaryDB.getBoundaryRegion(bcid) or ''


def boundaryText(bcid) -> str:
    from foamflow.coredb.boundary_db import BoundaryDB
    return BoundaryDB.getBoundaryText(bcid)


def boundaryItems() -> list:
    """[(bcid, label)] of every boundary of every region."""
    from foamflow.coredb.boundary_db import BoundaryDB
    return [(str(item.data), item.label) for item in BoundaryDB.getBoundarySelectorItems()]


def referenceValues() -> dict:
    from foamflow.coredb.coredb_reader import CoreDBReader
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.coredb.reference_values_db import ReferenceValuesDB
    db = CoreDBReader()
    xp = ReferenceValuesDB.REFERENCE_VALUES_XPATH
    return {
        'area': float(db.getValue(xp + '/area')),
        'length': float(db.getValue(xp + '/length')),
        'velocity': float(db.getValue(xp + '/velocity')),
        'density': float(db.getValue(xp + '/density')),
        'pRef': _forcesPRef(float(db.getValue(xp + '/pressure')),  # REP-01
                            float(db.getValue(GeneralDB.OPERATING_CONDITIONS_XPATH + '/pressure'))),
    }


def isCompressible() -> bool:
    try:
        from foamflow.coredb.general_db import GeneralDB
        return GeneralDB.isCompressible()
    except Exception:
        return False


def caseRoot() -> Optional[Path]:
    try:
        from foamflow.services.workflow_api_facade import WorkflowAPIFacade
        root = WorkflowAPIFacade.caseRoot()
        return Path(root) if root else None
    except Exception:
        return None


def latestTime() -> str:
    try:
        from foamflow.services.workflow_api_facade import WorkflowAPIFacade
        return str(WorkflowAPIFacade.instance().get_latest_time())
    except Exception:
        return ''


def availableFields() -> list:
    from foamflow.openfoam.solver_field import getAvailableFields
    return list(getAvailableFields())


# ---------------------------------------------------------------------------
# Units from the field files' `dimensions` (never guessed)
# ---------------------------------------------------------------------------

_DIM_RE = re.compile(r'^\s*dimensions\s*\[([^\]]*)\]', re.MULTILINE)
_NAMED_UNITS = {
    (1, -1, -2, 0, 0, 0, 0): 'Pa', (1, 1, -2, 0, 0, 0, 0): 'N', (1, 2, -2, 0, 0, 0, 0): 'N·m',
    (1, 2, -3, 0, 0, 0, 0): 'W', (1, 0, -3, 0, 0, 0, 0): 'W/m²', (0, 0, 0, 0, 0, 0, 0): '-',
    (1, 0, -3, -1, 0, 0, 0): 'W/(m²·K)',     # GH UA: heat transfer coefficient
}
_BASE = ('kg', 'm', 's', 'K', 'mol', 'A', 'cd')
_SUP = str.maketrans('-0123456789', '⁻⁰¹²³⁴⁵⁶⁷⁸⁹')


def parseDimensions(text: str):
    """The 7 exponents of a ``dimensions [...]`` entry, or None."""
    m = _DIM_RE.search(text or '')
    if not m:
        return None
    try:
        vals = [float(v) for v in m.group(1).split()]
    except ValueError:
        return None
    if len(vals) == 5:
        vals += [0.0, 0.0]
    if len(vals) != 7:
        return None
    return tuple(int(v) if float(v).is_integer() else v for v in vals)


def unitText(dims) -> str:
    """'m/s', 'Pa', 'm²/s²' ... for an exponent tuple; '' for None."""
    if dims is None:
        return ''
    dims = tuple(dims)
    if dims in _NAMED_UNITS:
        return _NAMED_UNITS[dims]
    num, den = [], []
    for name, e in zip(_BASE, dims):
        if e == 0:
            continue
        p = abs(e)
        part = name if p == 1 else name + str(p).translate(_SUP)
        (num if e > 0 else den).append(part)
    top = '·'.join(num) or '1'
    if not den:
        return top
    return f'{top}/{den[0]}' if len(den) == 1 else f'{top}/({"·".join(den)})'


def addDims(a, b):
    if a is None or b is None:
        return None
    return tuple(x + y for x, y in zip(a, b))


AREA = (0, 2, 0, 0, 0, 0, 0)
VOLUME = (0, 3, 0, 0, 0, 0, 0)


def fieldDimensions(fieldName: str, rname: str = '') -> Optional[tuple]:
    """Exponents read from ``<case>/<latest>/[<region>/]<field>``; components and
    ``mag(...)`` take the dimensions of their vector."""
    base = fieldName
    m = re.fullmatch(r'mag\((.+)\)', base)
    if m:
        base = m.group(1)
    root, t = caseRoot(), latestTime()
    if root is None or not t:
        return None
    candidates = [base]
    if base[-1:] in 'xyz' and len(base) > 1:
        candidates.append(base[:-1])
    for name in candidates:
        path = root / t / rname / name if rname else root / t / name
        try:
            head = readHead(path, 4096).decode('utf-8', errors='replace')   # FF-0809: or path.gz
        except (OSError, EOFError):
            continue
        dims = parseDimensions(head)
        if dims is not None:
            return dims
    return None


def fieldUnit(fieldName: str, rname: str = '', extra=None) -> str:
    """Unit text of ``fieldName``'s values (``extra``: AREA / VOLUME for an
    integral). GH UA U-5: TCelsius holds degC under a kelvin header (v13
    `subtract` keeps T's dimensions), so it is '°C', never 'K': a 'K' label
    made the degC display apply the 273.15 offset a second time."""
    dims = fieldDimensions(fieldName, rname)
    if dims is not None and is_celsius_field(fieldName) and tuple(dims) == (0, 0, 0, 1, 0, 0, 0):
        return '°C' if extra is None else '°C·' + unitText(extra)
    return unitText(dims if extra is None else addDims(dims, extra))


def weightDims(kind: str, rname: str = '') -> Optional[tuple]:
    """Dimensions of the weight field of a weighted surface (phi) or volume
    (rho) report; phi falls back on the case kind when no phi file is read."""
    if kind == 'volume':
        return field_units.DENSITY
    dims = fieldDimensions('phi', rname)
    if dims is not None:
        return dims
    try:
        return field_units.VOLUME_FLUX if field_units.caseUnits().kinematic else field_units.MASS_FLUX
    except Exception:   # noqa: BLE001 - no project: the unit stays unknown
        logger.debug('weight dimensions not resolved', exc_info=True)
        return None


def valueDisplay(fieldName: str, rname: str = '', operation: str = '',
                 weight: str = '') -> field_units.Display:
    """How a report value of ``fieldName`` is shown (GH U-2): the unit, and the
    factor every value is multiplied by (the reference density for kinematic
    pressure on an incompressible case, unless the project shows kinematic
    pressure).  ``weight`` is 'surface' or 'volume' for a weighted report."""
    dims = fieldDimensions(fieldName, rname)
    w = weightDims(weight, rname) if weight else None
    try:
        return field_units.operationDisplay(fieldName, dims, operation, w)
    except Exception:   # noqa: BLE001 - a unit problem never stops a report
        logger.warning('report unit of %s not resolved', fieldName, exc_info=True)
        return field_units.Display(unit=fieldUnit(fieldName, rname))


def unitNote(display: field_units.Display) -> str:
    """The note a converted value carries ('' when shown as stored)."""
    return display.tooltip if display.converted else ''


# ---------------------------------------------------------------------------
# Field choice (one combo entry per scalar, and per vector component)
# ---------------------------------------------------------------------------

COMPONENT_TEXT = (('MAGNITUDE', 'magnitude'), ('X', 'X'), ('Y', 'Y'), ('Z', 'Z'))


def fieldToken(fieldObj, component: str = '') -> str:
    return f'{fieldObj.category.value}:{fieldObj.codeName}:{component}'


def fieldChoices(fields=None) -> list:
    """[(token, text)] for the Field combos: a scalar once, a vector as its
    magnitude and its X / Y / Z components."""
    from foamflow.base.constants import FieldType
    out = []
    for f in (availableFields() if fields is None else fields):
        if f.type == FieldType.VECTOR:
            for comp, text in COMPONENT_TEXT:
                out.append((fieldToken(f, comp), f'{f.text} {text}'))
        else:
            out.append((fieldToken(f, ''), f.text))
    return out


def splitToken(token: str):
    parts = (token or '').split(':')
    while len(parts) < 3:
        parts.append('')
    return parts[0], parts[1], parts[2]


def findField(category: str, codeName: str, fields=None):
    for f in (availableFields() if fields is None else fields):
        if getattr(f.category, 'value', '') == category and f.codeName == codeName:
            return f
    return None


def tokenFromOptions(options: dict) -> str:
    """The single-field token of a definition saved by a classic dialog."""
    cat, code = options.get('fieldCategory', ''), options.get('fieldCodeName', '')
    if not cat or not code:
        return ''
    comp = options.get('fieldComponent', '') or ''
    try:
        from foamflow.base.constants import FieldType
        f = findField(cat, code)
        if f is not None and f.type != FieldType.VECTOR:
            comp = ''
    except Exception:
        logger.debug('tokenFromOptions: ignored', exc_info=True)
    return f'{cat}:{code}:{comp}'


def tokenOptions(token: str) -> dict:
    """The classic dialogs' keys for a token (fieldCategory / fieldCodeName / fieldComponent)."""
    cat, code, comp = splitToken(token)
    return {'fieldCategory': cat, 'fieldCodeName': code, 'fieldComponent': comp or 'MAGNITUDE'}


def fieldFunctions(token: str, rname: str):
    """(functions that must run first, report field name, field object, text).

    The same rules as the classic dialogs: a collateral field is generated by its
    own function object, a specie / user scalar must live in the region, a
    vector component comes from ``mag`` / ``components``."""
    from foamflow.base.constants import FieldType, VectorComponent
    from foamflow.base.field import CollateralField, SpecieField, UserScalarField
    from foamflow.openfoam.solver_field import getSolverComponentName, getSolverFieldName
    cat, code, comp = splitToken(token)
    f = findField(cat, code)
    if f is None:
        raise QuantityRefusal(f'The field {code or token!r} is not available in this case.')
    functions = {}
    solverName = getSolverFieldName(f)
    if isinstance(f, CollateralField):
        from foamflow.core_utils.collateral_fields import collateralFieldDict
        functions.update(collateralFieldDict([f], [rname]))
    elif isinstance(f, SpecieField):
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.coredb.region_db import RegionDB
        if f.codeName not in MaterialDB.getSpecies(RegionDB.getMaterial(rname)):
            raise QuantityRefusal('The region where the material is configured does not contain the selection.')
    elif isinstance(f, UserScalarField):
        from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
        if rname != UserDefinedScalarsDB.getRegion(f.codeName):
            raise QuantityRefusal('The region where the scalar field is configured does not contain the selection.')
    if f.type != FieldType.VECTOR:
        return functions, solverName, f, f.text
    component = VectorComponent[comp] if comp in VectorComponent.__members__ else VectorComponent.MAGNITUDE
    tag = re.sub(r'\W', '_', f'{rname or "default"}_{solverName}')
    if component == VectorComponent.MAGNITUDE:
        from foamflow.openfoam.function_objects.mag import foMagReport
        functions[f'mag_{tag}'] = foMagReport(solverName, rname)
    else:
        from foamflow.openfoam.function_objects.components import foComponentsReport
        functions[f'components_{tag}'] = foComponentsReport(solverName, rname)
    text = dict(COMPONENT_TEXT)[component.name]
    return functions, getSolverComponentName(f, component), f, f'{f.text} {text}'


# ---------------------------------------------------------------------------
# Force
# ---------------------------------------------------------------------------

def _unit(v):
    n = math.sqrt(sum(float(c) ** 2 for c in v))
    if n < 1e-12:
        raise QuantityRefusal('a direction must not be zero')
    return [float(c) / n for c in v]


def _dot(a, b) -> float:
    return sum(float(x) * float(y) for x, y in zip(a, b))


def _regionOf(bcids) -> str:
    regions = {boundaryRegion(b) for b in bcids}
    if len(regions) > 1:
        raise QuantityRefusal('The boundaries are in different regions ({}); pick boundaries of one region.'
                              .format(', '.join(sorted(r or 'default' for r in regions))))
    return regions.pop() if regions else ''


def forceDirections(options: dict):
    """(drag, lift, pitch axis or None) as emitted (rotated in AOA/AOS mode)."""
    drag0 = vector(options, ('dragX', 'dragY', 'dragZ'), (1, 0, 0))
    lift0 = vector(options, ('liftX', 'liftY', 'liftZ'), (0, 1, 0))
    drag, lift = drag0, lift0
    if options.get('specificationMethod') == 'AoA_AoS':
        from foamflow_core.math import calculateDirectionsByRotation
        d, l_ = calculateDirectionsByRotation(drag0, lift0, number(options.get('AoA')), number(options.get('AoS')))
        drag, lift = [float(c) for c in d], [float(c) for c in l_]
    texts = [str(options.get(k, '') or '').strip() for k in ('pitchX', 'pitchY', 'pitchZ')]
    pitch = None
    if any(texts):
        from foamflow.services.results_api._geometry import PitchAxisError, pitch_axis_for
        try:
            axis = [float(t) for t in texts]
        except ValueError:
            raise QuantityRefusal('Pitch axis needs three numbers, or none for drag x lift')
        try:
            pitch = pitch_axis_for(axis, drag0, lift0, drag, lift)
        except PitchAxisError as e:
            raise QuantityRefusal(str(e))
    return drag, lift, pitch


def forceRegion(options: dict) -> str:
    """The region of the picked boundaries (W4 REP key fix).

    The Classic force dialog also stores ``region``; it is derived from the
    boundaries and goes stale when the inline form changes them, so the
    planner never lets a stored ``region`` override the boundaries."""
    return _regionOf(words(options.get('boundaries')))


def planForce(options: dict) -> Plan:
    from foamflow.openfoam.function_objects.force_coeffs import defaultPitchAxis, foForceCoeffsReport
    from foamflow.openfoam.function_objects.forces import foForcesReport
    bcids = words(options.get('boundaries'))
    if not bcids:
        raise QuantityRefusal('Choose the boundaries.')
    rname = forceRegion(options)
    names = [boundaryName(b) for b in bcids]
    cofr = vector(options, ('centerX', 'centerY', 'centerZ'))
    ref = referenceValues()
    drag, lift, pitch = forceDirections(options)
    seed = _seed()
    forceFo, coeffsFo = f'{seed}_force', f'{seed}_coeffs'
    functions = {
        forceFo: foForcesReport(names, cofr, ref['pRef'], rname),
        coeffsFo: foForceCoeffsReport(names, ref['area'], ref['length'], ref['velocity'], ref['density'],
                                      drag, lift, cofr, ref['pRef'], rname, pitchAxis=pitch),
    }
    axis = pitch or defaultPitchAxis(drag, lift)
    return Plan(functions, [forceFo, coeffsFo],
                lambda outputs, overTime=False: extractForce(outputs, forceFo, coeffsFo, drag, lift, axis))


def _col(row, name, where):
    from foamflow.services.results.report_runner import ReportError
    if name not in row.index:
        raise ReportError(f'{where}: column {name!r} missing (has {", ".join(map(str, row.index))})')
    return float(row[name])


def _forceVectors(row):
    """{'forces': {'pressure': [x,y,z], 'viscous': ..., 'total': ...}, 'moments': ...}."""
    out = {}
    for quantity in ('forces', 'moments'):
        parts = {}
        for part in ('pressure', 'viscous'):
            parts[part] = [_col(row, f'{quantity}_{part}_{a}', 'forces.dat') for a in 'xyz']
        porous = [float(row[f'{quantity}_porous_{a}']) if f'{quantity}_porous_{a}' in row.index else 0.0
                  for a in 'xyz']
        parts['total'] = [p + v + q for p, v, q in zip(parts['pressure'], parts['viscous'], porous)]
        out[quantity] = parts
    return out


def extractForce(outputs, forceFo, coeffsFo, drag, lift, pitch) -> QuantityResult:
    coeffsOut, forcesOut = outputs[coeffsFo], outputs[forceFo]
    crow = coeffsOut.lastRow('forceCoeffs.dat')
    frow = forcesOut.lastRow('forces.dat')
    cd, cl, cm = (_col(crow, k, 'forceCoeffs.dat') for k in ('Cd', 'Cl', 'Cm'))
    v = _forceVectors(frow)
    d, l_, p = _unit(drag), _unit(lift), _unit(pitch)
    parts = ('total', 'pressure', 'viscous')
    rows = [['F drag [N]'] + [_dot(v['forces'][k], d) for k in parts],
            ['F lift [N]'] + [_dot(v['forces'][k], l_) for k in parts],
            ['M pitch [N·m]'] + [_dot(v['moments'][k], p) for k in parts]]
    for i, a in enumerate('xyz'):
        rows.append([f'F{a} [N]'] + [v['forces'][k][i] for k in parts])
    for i, a in enumerate('xyz'):
        rows.append([f'M{a} [N·m]'] + [v['moments'][k][i] for k in parts])
    res = QuantityResult('force', ['', 'Total', 'Pressure', 'Viscous'], ['', '', '', ''], rows,
                         time=_rowTime(frow),
                         summary=f'Cd {fmt(cd, 4)} · Cl {fmt(cl, 4)} · Cm {fmt(cm, 4)}',
                         lastValue=f'Cd {fmt(cd, 4)} · Cl {fmt(cl, 4)} · Cm {fmt(cm, 4)}',
                         prefixRows=[['Cd', cd, '', ''], ['Cl', cl, '', ''], ['Cm', cm, '', '']])
    cdf, fdf = coeffsOut.frame('forceCoeffs.dat'), forcesOut.frame('forces.dat')
    if len(cdf) > 1 or len(fdf) > 1:
        res.seriesHeaders = ['Time', 'Cd', 'Cl', 'Cm', 'F drag', 'F lift', 'M pitch']
        res.seriesUnits = ['s', '-', '-', '-', 'N', 'N', 'N·m']
        for t in fdf.index:
            if t not in cdf.index:
                continue
            fr, cr = fdf.loc[t], cdf.loc[t]
            vv = _forceVectors(fr)
            res.series.append([float(t), float(cr['Cd']), float(cr['Cl']), float(cr['Cm']),
                               _dot(vv['forces']['total'], d), _dot(vv['forces']['total'], l_),
                               _dot(vv['moments']['total'], p)])
    return res


def _rowTime(row):
    try:
        return float(row.name)
    except (TypeError, ValueError, AttributeError):
        return None


# ---------------------------------------------------------------------------
# Surface
# ---------------------------------------------------------------------------

_SURFACE_ADDITIVE = {'sum', 'sumMag', 'orientedSum', 'Integral', 'weightedSum', 'weightedAreaIntegrate',
                     'massFlowRate', 'volumeFlowRate'}


def surfaceItems() -> list:
    """[(token, label)]: every boundary ('boundary:<bcid>') and every reportable scaffold."""
    out = [(f'boundary:{bcid}', label) for bcid, label in boundaryItems()]
    try:
        from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
        from foamflow.openfoam.function_objects.scaffold_sampled_surface import isScaffoldReportable
        for scaffold in ScaffoldsDB().getScaffolds().values():
            if isScaffoldReportable(scaffold):
                out.append((f'scaffold:{scaffold.uuid}', scaffold.name))
    except Exception:
        logger.debug('quantities: scaffolds unavailable', exc_info=True)
    return out


def surfaceTokens(options: dict) -> list:
    tokens = words(options.get('surfaces'))
    if not tokens and options.get('surfaceKind') and options.get('surfaceId'):
        tokens = [f"{options['surfaceKind']}:{options['surfaceId']}"]
    return tokens


def _scaffold(ident):
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    try:
        ident = uuid.UUID(str(ident))
    except ValueError:
        pass
    return ScaffoldsDB().findScaffold(ident)


def surfaceLabel(token: str) -> str:
    kind, _, ident = token.partition(':')
    try:
        if kind == 'boundary':
            return boundaryText(ident)
        s = _scaffold(ident)
        return s.name if s is not None else '(deleted scaffold)'
    except Exception:
        return ident


def uniqueLabels(labels) -> list:
    """The labels in order, a repeated one numbered ``name (2)``, ``name (3)``
    (T3-14: two distinct surfaces with one name must stay two rows)."""
    seen, out = {}, []
    for label in labels:
        label = str(label)
        seen[label] = seen.get(label, 0) + 1
        out.append(label if seen[label] == 1 else f'{label} ({seen[label]})')
    taken = set()
    for i, label in enumerate(out):      # a numbered label must not hit a real one
        while label in taken:
            label = label + "'"
        taken.add(label)
        out[i] = label
    return out


MASS_FLUX_DIMS = (1, 0, -1, 0, 0, 0, 0)
VOLUME_FLUX_DIMS = (0, 3, -1, 0, 0, 0, 0)
#: v13 modules whose `phi` is a volume flux (m3/s); the others carry a mass flux
VOLUMETRIC_PHI_MODULES = ('incompressibleFluid', 'incompressibleDenseParticleFluid', 'incompressibleVoF',
                          'compressibleVoF', 'incompressibleDriftFlux', 'compressibleMultiphaseVoF',
                          'incompressibleMultiphaseVoF')


@dataclass
class MassFlowBasis:
    """How a mass flow rate is computed on this case: the face flux summed,
    the factor applied to the sum, the unit, the value's name and why."""
    field: str
    scale: float
    unit: str
    text: str
    note: str = ''


def massFlowBasis(rname: str = '') -> MassFlowBasis:
    """GH UA U-3: a mass flow rate in kg/s on every case it can be.

    ``phi`` is a mass flux on compressible / thermo modules (summed as it is).
    On kinematic modules it is a volume flux: x the reference density, the
    density the forces use. On VoF modules it is a volume flux too: ``rhoPhi``
    when the case wrote it, otherwise the value is a volume flow, said so."""
    from foamflow.openfoam.function_objects import case_density
    dims = fieldDimensions('phi', rname)
    module = case_density.caseSolverModule()
    if dims is None:
        if module in VOLUMETRIC_PHI_MODULES:
            dims = VOLUME_FLUX_DIMS
        elif module is not None or isCompressible():
            dims = MASS_FLUX_DIMS
    if dims is None or tuple(dims) == MASS_FLUX_DIMS:
        return (MassFlowBasis('phi', 1.0, 'kg/s', 'Mass flow rate (phi)') if dims is not None else  # AH MON P1-09
                MassFlowBasis('phi', 1.0, 'm³/s', 'Sum of phi', 'fallback: no written phi and no solver module '
                              'say whether phi is a mass or a volume flux; the unit assumes a volume flux.'))
    if case_density.isKinematicPressureModule(module):
        try:
            rho = float(case_density.caseReferenceDensity())
        except Exception:
            logger.warning('mass flow: reference density unreadable; showing the volume flow', exc_info=True)
        else:
            return MassFlowBasis('phi', rho, 'kg/s', 'Mass flow rate (phi x reference density)',
                                 f'phi is a volume flux on this case: mass flow = sum(phi) x reference '
                                 f'density {fmt(rho)} kg/m³ (Reference Values).')
    if fieldDimensions('rhoPhi', rname) == MASS_FLUX_DIMS:
        return MassFlowBasis('rhoPhi', 1.0, 'kg/s', 'Mass flow rate (rhoPhi)')
    return MassFlowBasis('phi', 1.0, unitText(dims) or 'm³/s', 'Volume flow (phi)',
                         'fallback: phi is a volume flux on this case and the mass flux rhoPhi is not written, '
                         'so the value is the volume flow.')


def fluxColumnTitle(fieldName: str, rname: str = '') -> str:
    """The classic Flux report's value column: what the sum of ``fieldName`` is."""
    dims = fieldDimensions(fieldName, rname)
    if dims is not None and tuple(dims) == MASS_FLUX_DIMS:
        return 'Mass flux [kg/s]'
    if dims is not None and tuple(dims) == VOLUME_FLUX_DIMS:
        return 'Volume flux [m³/s]'
    unit = unitText(dims)
    return f'Sum of {fieldName} [{unit}]' if unit else f'Sum of {fieldName}'


def surfaceUnit(reportType, fieldName: str, rname: str) -> str:
    return surfaceDisplay(reportType, fieldName, rname).unit


def surfaceDisplay(reportType, fieldName: str, rname: str) -> field_units.Display:
    """Unit and factor of a surface report value (GH U-2: kinematic pressure
    family in Pa; weighted sums and integrals carry phi's unit)."""
    v = reportType.value
    if v in ('cov', 'uniformity'):
        return field_units.Display(unit='-')
    if v == 'volumeFlowRate':
        return field_units.Display(unit='m³/s')
    if v == 'massFlowRate':
        return field_units.Display(unit=massFlowBasis(rname).unit)
    weighted = v.startswith('weighted') or v in ('massWeightedAverage', 'absMassWeightedAverage')
    return valueDisplay(fieldName, rname, v, 'surface' if weighted else '')


def planSurface(options: dict) -> Plan:
    from foamflow.openfoam.function_objects.surface_field_value import (
        SurfaceReportType, foSurfaceFieldValueReport, foSurfaceFieldValueSampledReport, sampledSurfaceRefusal)
    from foamflow.openfoam.function_objects.scaffold_sampled_surface import scaffoldSampledSurface
    tokens = surfaceTokens(options)
    if not tokens:
        raise QuantityRefusal('Choose at least one surface.')
    try:
        reportType = SurfaceReportType(options.get('reportType') or 'areaWeightedAverage')
    except ValueError:
        raise QuantityRefusal(f'Unknown surface report type {options.get("reportType")!r}')
    token = options.get('field') or tokenFromOptions(options)
    seed = _seed()
    functions, names = {}, {}
    reportFieldName, fieldText = '', ''
    basis = None
    bases, scales = {}, {}      # T3-15: a mass flow basis per region, a scale per surface
    for i, sToken in enumerate(tokens):
        kind, _, ident = sToken.partition(':')
        if kind == 'boundary':
            rname = boundaryRegion(ident)
        else:
            s = _scaffold(ident)
            if s is None:
                raise QuantityRefusal('The selected scaffold no longer exists. Select another surface.')
            refusal = sampledSurfaceRefusal(reportType, '')
            if refusal:
                raise QuantityRefusal('This report type cannot run on a scaffold surface: ' + refusal)
            if scaffoldSampledSurface(s) is None:
                # R6 SURF-01: v13 has no sampledSurface for this scaffold; writing None
                # made surfaceFieldValue abort (exit 134)
                raise QuantityRefusal(f'{s.name}: a {type(s).__name__} has no OpenFOAM sampled surface, '
                                      'so it cannot be reported on. Use a plane, iso-surface, sphere or boundary.')
            from foamflow.coredb.coredb_reader import CoreDBReader
            regions = CoreDBReader().getRegions()
            rname = _scaffoldRegion(options, regions)
        foName = f'{seed}_surface{i}'
        if reportType == SurfaceReportType.MASS_FLOW_RATE:
            if rname not in bases:
                bases[rname] = massFlowBasis(rname)
            basis = bases[rname]
            reportFieldName = basis.field
            scales[foName] = basis.scale
        elif reportType == SurfaceReportType.VOLUME_FLOW_RATE:
            reportFieldName, fieldText = 'U', 'U'
        else:
            if not token:
                raise QuantityRefusal('Choose a field.')
            pre, reportFieldName, _f, fieldText = fieldFunctions(token, rname)
            functions.update(pre)
        if kind == 'boundary':
            functions[foName] = foSurfaceFieldValueReport(boundaryName(ident), reportFieldName, reportType, rname,
                                                          **absWeightCompanion(functions, reportType, seed, rname))
        else:
            s = _scaffold(ident)
            functions[foName] = foSurfaceFieldValueSampledReport(s.name, scaffoldSampledSurface(s),
                                                                 reportFieldName, reportType, rname)
        names[foName] = (sToken, rname)
    per = flag(options.get('perSurface'), True)
    if basis is not None:
        units = sorted({b.unit for b in bases.values()})
        if len(units) > 1:
            raise QuantityRefusal('The selected surfaces are in regions whose flow is in different units '
                                  f'({", ".join(units)}), so they cannot be added. '
                                  'Select surfaces of one kind of region.')
        texts = {b.text for b in bases.values()}
        fieldText = texts.pop() if len(texts) == 1 else 'Mass flow rate'
        unit, scale = units[0], scales
        note = ' '.join(dict.fromkeys(b.note for b in bases.values() if b.note))
    else:
        display = surfaceDisplay(reportType, reportFieldName, next(iter(names.values()))[1])
        unit, scale, note = display.unit, display.factor, unitNote(display)
    note = ' '.join(filter(None, [note, _isoValuesNote(tokens)]))
    return Plan(functions, list(names),
                lambda outputs, overTime=False: extractSurface(outputs, names, reportType.value, per, unit, fieldText,
                                                               scale=scale, note=note))


def _total(values, op: str):
    if any(v is None for v in values) or not values:
        return None
    if op in ('minimum', 'min'):
        return min(values)
    if op in ('maximum', 'max'):
        return max(values)
    if op in _SURFACE_ADDITIVE or op in _VOLUME_ADDITIVE:
        return sum(values)
    return None


def extractSurface(outputs, names, op, perSurface, unit, fieldText, scale=1.0, note='') -> QuantityResult:
    """``scale`` multiplies every value (U-3: sum(phi) x reference density);
    a dict gives one factor per function-object name (T3-15: one per region)."""
    from foamflow.services.results.report_runner import firstValue
    rows, values, times, notes = [], [], None, [note] if note else []
    frames = {}
    labels = uniqueLabels(surfaceLabel(token) for token, _r in names.values())
    for (foName, (token, _r)), label in zip(names.items(), labels):
        try:
            row = outputs[foName].lastRow('surfaceFieldValue.dat')
            value = firstValue(row)
            times = _rowTime(row)
            frames[label] = outputs[foName].frame('surfaceFieldValue.dat')
            factor = scale.get(foName, 1.0) if isinstance(scale, dict) else scale
            if factor != 1.0:
                value, frames[label] = value * factor, frames[label] * factor
        except Exception as e:     # this surface only; the others stand
            value = None
            notes.append(f'{label}: {e}')
        values.append(value)
        if perSurface:
            rows.append([label, value if value is not None else 'failed'])
    total = _total(values, op)
    if len(values) > 1 or not perSurface:
        if total is None and len(values) > 1 and all(v is not None for v in values):
            if not perSurface:      # RG-142: with a row per surface there is nothing more to say
                rows.append(['Total', 'no total'])
                notes.append('This report type has no total over several surfaces. Tick Per surface to see each value.')
        else:
            rows.append(['Total', total if total is not None else (values[0] if len(values) == 1 else 'incomplete')])
    elif perSurface:
        rows.append(['Total', values[0] if values[0] is not None else 'failed'])
    res = QuantityResult('surface', ['Surface', f'Value: {fieldText}' if op == 'massFlowRate' and fieldText else 'Value'], ['', unit], rows, time=times, notes=notes)  # noqa: E501 AH MON P1-09
    shown = rows[-1][1]
    if rows[-1][0] == 'Total' or len(rows) == 1:
        res.lastValue = f'{fieldText} = {fmt(shown) if isinstance(shown, float) else shown}' + (f' {unit}' if unit and isinstance(shown, float) else '')
    else:
        res.lastValue = f'{fieldText}: ' + ', '.join(f'{r[0]} {fmt(r[1])}' for r in rows) + (f' {unit}' if unit else '')
    _seriesFromFrames(res, frames, unit)
    return res


def _seriesFromFrames(res, frames: dict, unit: str):
    if not frames or all(len(df) <= 1 for df in frames.values()):
        return
    labels = list(frames)
    res.seriesHeaders = ['Time'] + labels
    res.seriesUnits = ['s'] + [unit] * len(labels)
    index = sorted(set().union(*[set(df.index) for df in frames.values()]))
    for t in index:
        row = [float(t)]
        for label in labels:
            df = frames[label]
            row.append(float(df.loc[t].iloc[0]) if t in df.index and len(df.columns) else None)
        res.series.append(row)


# ---------------------------------------------------------------------------
# Volume
# ---------------------------------------------------------------------------

_VOLUME_ADDITIVE = {'sum', 'sumMag', 'volumeIntegral', 'weightedSum', 'weightedVolumeIntegral'}


def cellZoneItems() -> list:
    """[(czid, label, isWholeRegion)]."""
    from foamflow.coredb.cell_zone_db import CellZoneDB
    out = []
    for item in CellZoneDB.getCellZoneSelectorItems():
        out.append((str(item.data), item.label, CellZoneDB.isRegion(item.text)))
    return out


def volumeUnit(reportType, fieldName, rname) -> str:
    return volumeDisplay(reportType, fieldName, rname).unit


def volumeDisplay(reportType, fieldName, rname) -> field_units.Display:
    """Unit and factor of a volume report value (GH U-2)."""
    v = reportType.value
    if v == 'cov':
        return field_units.Display(unit='-')
    return valueDisplay(fieldName, rname, v, 'volume' if v.startswith('weighted') else '')


def volumeSelection(options: dict) -> str:
    """The cell-zone id to report over, honouring the inline form's ``over``.

    ``over`` is 'all' (all cells of a region) or 'zone' (a cell zone); the
    Classic dialog writes only ``volumeId`` (no ``over``).  An empty
    ``volumeId`` with ``over='all'`` means the one region's all-cells entry;
    a ``volumeId`` that contradicts ``over`` is refused, never silently run
    over the other set of cells."""
    czid = str(options.get('volumeId') or '').strip()
    over = str(options.get('over') or '').strip()
    if over not in ('', 'all', 'zone'):
        raise QuantityRefusal(f'Unknown volume selection {over!r} (use all cells or a cell zone).')
    items = cellZoneItems()
    whole = {c: w for c, _t, w in items}
    if not czid:
        if over == 'zone':
            raise QuantityRefusal('Choose a cell zone.')
        if over == 'all':
            regions = [c for c, _t, w in items if w]
            if len(regions) == 1:
                return regions[0]
            if len(regions) > 1:
                raise QuantityRefusal('Select the region whose cells to report.')
        raise QuantityRefusal('Choose a volume.')
    if czid not in whole:
        raise QuantityRefusal('The selected volume no longer exists; select another.')
    if over == 'zone' and whole[czid]:
        raise QuantityRefusal('Over is "A cell zone" but the selection is all cells of a region; '
                              'select a cell zone.')
    if over == 'all' and not whole[czid]:
        raise QuantityRefusal('Over is "All cells" but the selection is a cell zone; '
                              'select the region or choose "A cell zone".')
    return czid


def planVolume(options: dict) -> Plan:
    from foamflow.coredb.cell_zone_db import CellZoneDB
    from foamflow.openfoam.function_objects.vol_field_value import (VolumeReportType, VolumeType,
                                                                    foVolFieldValueReport, volumeWeightingRefusal)
    czid = volumeSelection(options)
    try:
        reportType = VolumeReportType(options.get('reportType') or 'volumeAverage')
    except ValueError:
        raise QuantityRefusal(f'Unknown volume report type {options.get("reportType")!r}')
    refusal = volumeWeightingRefusal(reportType)
    if refusal:
        raise QuantityRefusal('This report type cannot run on this case: ' + refusal)
    token = options.get('field') or tokenFromOptions(options)
    if not token:
        raise QuantityRefusal('Choose a field.')
    rname = CellZoneDB.getCellZoneRegion(czid)
    functions, reportFieldName, _f, fieldText = fieldFunctions(token, rname)
    name = CellZoneDB.getCellZoneName(czid)
    if CellZoneDB.isRegion(name):
        volumeType, volumeName, over = VolumeType.All, None, ('all cells' if not rname else f'{rname}: all cells')
    else:
        volumeType, volumeName, over = VolumeType.CELLZONE, name, CellZoneDB.getCellZoneText(czid)
    foName = f'{_seed()}_volume'
    functions[foName] = foVolFieldValueReport(volumeType, volumeName, reportFieldName, reportType, rname)
    display = volumeDisplay(reportType, reportFieldName, rname)
    unit, scale, note = display.unit, display.factor, unitNote(display)
    return Plan(functions, [foName],
                lambda outputs, overTime=False: extractVolume(outputs[foName], over, unit, fieldText, reportType.value,
                                                              scale=scale, note=note))


def extractVolume(output, over, unit, fieldText, op, scale=1.0, note='') -> QuantityResult:
    """``scale`` multiplies the value (GH U-2: kinematic pressure x reference density)."""
    from foamflow.services.results.report_runner import firstValue
    row = output.lastRow('volFieldValue.dat')
    value = firstValue(row)
    frame = output.frame('volFieldValue.dat')
    if scale != 1.0:
        value = value * scale if isinstance(value, (int, float)) else value
        if frame is not None and len(frame.columns):
            frame = frame.copy()
            frame[frame.columns[0]] = frame[frame.columns[0]] * scale   # the value; locations stay
    headers, units, data = ['Over', 'Value'], ['', unit], [over, value]
    if 'location_x' in row.index:
        headers += ['Location x', 'Location y', 'Location z']
        units += ['m', 'm', 'm']
        data += [float(row[f'location_{c}']) for c in 'xyz']
        if 'cell' in row.index:
            headers.append('Cell')
            units.append('')
            data.append(int(float(row['cell'])))
    res = QuantityResult('volume', headers, units, [data], time=_rowTime(row), notes=[note] if note else [])
    res.lastValue = f'{fieldText} = {fmt(value)}' + (f' {unit}' if unit else '')
    _seriesFromFrames(res, {over: frame}, unit)
    return res


# ---------------------------------------------------------------------------
# Point
# ---------------------------------------------------------------------------

def pointRegion(coordinate) -> Optional[str]:
    """The region whose VTK internal-mesh dataset contains the point (classic dialog's test)."""
    from foamflow.services.results_api._geometry import region_for_point
    return _refusingWhileHeld(region_for_point, coordinate)        # FF-1116n


def meshLoaded() -> bool:
    from foamflow.services.results_api._geometry import mesh_loaded
    return mesh_loaded()


def pointTokens(options: dict) -> list:
    tokens = words(options.get('fields'))
    if not tokens:
        t = tokenFromOptions(options)
        tokens = [t] if t else []
    return tokens


def planPoint(options: dict) -> Plan:
    from foamflow.openfoam.function_objects.patch_probes import foPatchProbesReport
    from foamflow.openfoam.function_objects.probes import foProbesReport
    try:
        coordinate = [float(options.get(k)) for k in ('x', 'y', 'z')]
    except (TypeError, ValueError):
        raise QuantityRefusal('Enter a finite number for each of X, Y and Z.')
    if not all(math.isfinite(c) for c in coordinate):
        raise QuantityRefusal('Enter a finite number for each of X, Y and Z.')
    tokens = pointTokens(options)
    if not tokens:
        raise QuantityRefusal('Choose at least one field.')
    rname = options['_pointRegion'] if '_pointRegion' in options else pointRegion(coordinate)   # FF-1116n
    if rname is None:
        raise QuantityRefusal('The point is not in the mesh.' if meshLoaded()
                              else 'No mesh loaded. Open or load a mesh first.')
    functions, reportNames = {}, []
    for token in tokens:
        pre, reportName, _f, text = fieldFunctions(token, rname)
        functions.update(pre)
        reportNames.append((reportName, text))
    snap = flag(options.get('snap'))
    boundary = options.get('snapBoundary') or ''
    foName = f'{_seed()}_point'
    fieldNames = [n for n, _ in reportNames]
    if snap or (boundary and options.get('snap') is None):
        if not boundary:
            raise QuantityRefusal('Pick the boundary to snap onto.')
        if str(boundary) not in {str(b) for b, _label in boundaryItems()}:
            raise QuantityRefusal('The boundary to snap onto no longer exists; pick another.')
        fo = foPatchProbesReport(boundaryName(boundary), fieldNames[0], coordinate, rname)
    else:
        fo = foProbesReport(fieldNames[0], coordinate, rname)
    fo['fields'] = fieldNames
    functions[foName] = fo
    displays = {n: valueDisplay(n, rname) for n in fieldNames}
    units = {n: d.unit for n, d in displays.items()}
    factors = {n: d.factor for n, d in displays.items()}
    unitNotes = list(dict.fromkeys(unitNote(d) for d in displays.values() if unitNote(d)))
    return Plan(functions, [foName],
                lambda outputs, overTime=False: extractPoint(outputs[foName], reportNames, units,
                                                             factors=factors, unitNotes=unitNotes))


def probeValue(output, fieldName) -> float:
    """Probe 0's value at the latest time (W2-B column `0`; a vector is `0_x..`).

    S-COPY of ``PointReportDialog._probeValue`` (parity: tests/test_w4_rep_geometry_parity.py).
    A location in no cell is skipped by OpenFOAM with a warning and leaves a
    sentinel or no column; that is an error to show, never the answer."""
    from foamflow.services.results.report_runner import ReportError
    row = output.lastRow(fieldName)
    if '0' not in row.index:
        raise ReportError(f'{fieldName}: the probe wrote no value for the point '
                          f'(columns {list(row.index)}); check the point is inside the mesh.')
    value = float(row['0'])
    if not math.isfinite(value) or abs(value) >= 1e300:
        raise ReportError(f'{fieldName}: OpenFOAM found no cell or face for the point '
                          f'(value {value!r}); move the point inside the mesh or boundary.')
    return value


def extractPoint(output, reportNames, units, factors=None, unitNotes=()) -> QuantityResult:
    """``factors``: per field, the factor its values are shown with (GH U-2)."""
    rows, notes, t = [], list(unitNotes or ()), None
    frames = {}
    for name, text in reportNames:
        label = f'{text} [{units[name]}]' if units.get(name) else text
        factor = (factors or {}).get(name, 1.0)
        try:
            value = probeValue(output, name) * factor
            row = output.lastRow(name)
            t = _rowTime(row)
            df = output.frame(name)
            if '0' in df.columns:
                frames[label] = df[['0']] * factor if factor != 1.0 else df[['0']]
        except Exception as e:
            value = 'failed'
            notes.append(f'{text}: {e}')
        rows.append([label, value])
    res = QuantityResult('point', ['Field', 'Value'], ['', ''], rows, time=t, notes=notes)
    res.lastValue = ' · '.join(_pointLastValue(r) for r in rows[:2])   # FA-RR1-3: with the unit
    if frames and any(len(df) > 1 for df in frames.values()):
        _seriesFromFrames(res, frames, '')
    return res


# ---------------------------------------------------------------------------
# Flux
# ---------------------------------------------------------------------------

def fluxBoundaries(options: dict) -> list:
    """[(bcid, region, name)] after the Patches pick and the name filter."""
    picked = set(words(options.get('patches')))
    filt = str(options.get('filter') or '').strip().lower()
    regionFilter = str(options.get('region') or '').strip()
    out = []
    for bcid, _label in boundaryItems():
        if picked and bcid not in picked:
            continue
        rname, name = boundaryRegion(bcid), boundaryName(bcid)
        if regionFilter and rname != regionFilter:
            continue
        if filt and filt not in name.lower():
            continue
        out.append((bcid, rname, name))
    return out


def planFlux(options: dict) -> Plan:
    from foamflow.openfoam.function_objects.surface_field_value import SurfaceReportType, foSurfaceFieldValueReport
    fieldName = str(options.get('field') or 'phi').strip() or 'phi'
    boundaries = fluxBoundaries(options)
    if not boundaries:
        raise QuantityRefusal('No boundaries found.')
    seed = _seed()
    functions, names = {}, {}
    for i, (_bcid, rname, name) in enumerate(boundaries):
        foName = f'{seed}_flux{i}'
        functions[foName] = foSurfaceFieldValueReport(name, fieldName, SurfaceReportType.MASS_FLOW_RATE, rname)
        names[foName] = (rname, name)
    net = flag(options.get('includeNet'), True)
    unit = unitText(fieldDimensions(fieldName, boundaries[0][1])) or ('kg/s' if isCompressible() else 'm³/s')
    return Plan(functions, list(names),
                lambda outputs, overTime=False: extractFlux(outputs, names, net, fieldName, unit))


def extractFlux(outputs, names, net, fieldName, unit) -> QuantityResult:
    from foamflow.services.results.report_runner import firstValue
    entries, notes, t = [], [], None
    for foName, (rname, name) in names.items():
        try:
            row = outputs[foName].lastRow('surfaceFieldValue.dat')
            value = firstValue(row)
            t = _rowTime(row)
        except Exception as e:
            value = None
            notes.append(f'{rname or "default"}/{name}: {e}')
        entries.append((rname or '', name, value))
    regions = sorted({r for r, _, _ in entries})
    multi = len(regions) > 1
    rows = [[f'{r}:{n}' if multi else n, v if v is not None else 'failed'] for r, n, v in entries]
    nets = []
    if net:
        for r in regions:
            vals = [v for rr, _, v in entries if rr == r]
            total = None if any(v is None for v in vals) else sum(vals)
            nets.append(total)
            rows.append([f'Net ({r})' if multi else 'Net', total if total is not None else 'incomplete'])
    res = QuantityResult('flux', ['Patch', f'{fieldName} [{unit}]' if unit else fieldName], ['', unit], rows,
                         time=t, notes=notes)
    if nets and nets[0] is not None:
        res.lastValue = f'net imbalance {fmt(nets[0], 3)}' + (f' {unit}' if unit else '')
    else:
        res.lastValue = f'{len(entries)} patches'
    return res


# ---------------------------------------------------------------------------
# Collateral fields
# ---------------------------------------------------------------------------

COLLATERAL_KEYS = (
    ('age', 'Age'), ('heatTransferCoefficient', 'Heat transfer coefficient'), ('machNumber', 'Mach number'),
    ('Q', 'Q'), ('totalPressure', 'Total pressure'), ('vorticity', 'Vorticity'),
    ('wallHeatFlux', 'Wall heat flux'), ('wallShearStress', 'Wall shear stress'), ('wallYPlus', 'y+'),
)


def collateralFields(keys) -> list:
    from foamflow.base.field import (AGE, HEAT_TRANSFER_COEFF, MACH_NUMBER, Q, TOTAL_PRESSURE, VORTICITY,
                                     WALL_HEAT_FLUX, WALL_SHEAR_STRESS, WALL_Y_PLUS)
    table = {'age': AGE, 'heatTransferCoefficient': HEAT_TRANSFER_COEFF, 'machNumber': MACH_NUMBER, 'Q': Q,
             'totalPressure': TOTAL_PRESSURE, 'vorticity': VORTICITY, 'wallHeatFlux': WALL_HEAT_FLUX,
             'wallShearStress': WALL_SHEAR_STRESS, 'wallYPlus': WALL_Y_PLUS}
    return [table[k] for k in keys if k in table]


def collateralAvailability() -> dict:
    """{key: why it is unavailable} -- the classic dialog's enable rules."""
    out = {}
    try:
        from foamflow.coredb.general_db import GeneralDB
        from foamflow.coredb.models_db import ModelsDB
        energy = ModelsDB.isEnergyModelOn()
        if GeneralDB.isTimeTransient():
            out['age'] = 'steady cases only'
        if not energy:
            for k in ('heatTransferCoefficient', 'wallHeatFlux', 'machNumber'):
                out[k] = 'needs the energy model'
    except Exception:
        logger.debug('collateralAvailability: ignored', exc_info=True)
    return {**_mixtureCollateralRefusals(), **out}  # REP-13


async def computeCollateral(options: dict) -> QuantityResult:
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.core_utils.collateral_fields import calculateCollateralField
    keys = [k for k in words(options.get('fields')) if k not in collateralAvailability()]
    fields = collateralFields(keys)
    if not fields:
        raise QuantityRefusal('Choose at least one field.')
    transient = GeneralDB.isTimeTransient()
    times = None if transient else [latestTime()]
    rc = await calculateCollateralField(fields, times) if times else await calculateCollateralField(fields)
    labels = dict(COLLATERAL_KEYS)
    where = 'every written time' if transient else f't = {times[0]}'
    if rc != 0:
        from foamflow.services.results.report_runner import ReportError
        raise ReportError(f'foamPostProcess exit code {rc} while writing the collateral fields.')
    rows = [[labels[k], f'written ({where})'] for k in keys]
    res = QuantityResult('collateral', ['Field', 'Result'], ['', ''], rows,
                         time=None if transient else number(times[0], None))
    res.lastValue = f'{len(rows)} fields written'
    return res


# ---------------------------------------------------------------------------
# Function object (registry)
# ---------------------------------------------------------------------------

def functionSpecs() -> list:
    """[(key, display name)] of the report-capable registry entries."""
    from foamflow.openfoam.function_objects.registry import get_function_object_registry
    reg = get_function_object_registry()
    refused = energyRefusedKeys()      # FA-RR1-5: nothing that needs energy on a case without it
    return [(s.key, s.display_name) for s in reg.by_workflow('report')
            if _reportable(s) and s.key not in refused]  # REP-21


def foDirection(cfg: dict) -> list:
    """The FO direction from the stored ``dirX``/``dirY``/``dirZ`` (form and
    ``FunctionObjectReportConfiguration.direction``).  ``direction`` (a
    3-list or 'x y z' text) is accepted as an alias only; when both are given
    and differ the plan is refused instead of silently using one of them."""
    keys = ('dirX', 'dirY', 'dirZ')
    split = None
    if any(cfg.get(k) not in (None, '') for k in keys):
        split = []
        for k, d in zip(keys, (1, 0, 0)):
            v = cfg.get(k)
            if v in (None, ''):
                split.append(float(d))
                continue
            try:
                f = float(v)
            except (TypeError, ValueError):
                raise QuantityRefusal(f'Direction {k[-1]} must be a number, not {v!r}.')
            if not math.isfinite(f):
                raise QuantityRefusal(f'Direction {k[-1]} must be a finite number.')
            split.append(f)
    alias = cfg.get('direction')
    if alias not in (None, '', [], ()):
        values = words(alias)
        if len(values) != 3:
            raise QuantityRefusal('Direction must contain 3 values.')
        try:
            alias = [float(v) for v in values]
        except ValueError:
            raise QuantityRefusal('Direction must contain 3 numbers.')
        if split is not None and any(abs(a - b) > 1e-12 for a, b in zip(alias, split)):
            raise QuantityRefusal('Direction is given twice (direction and dirX/dirY/dirZ) with '
                                  'different values.')
        return alias
    return split if split is not None else [1.0, 0.0, 0.0]


def planFunctionObject(cfg: dict) -> Plan:
    """``cfg``: key, region, patches (bcids), fields, expressionRefs, direction, layerCount."""
    from foamflow.openfoam.function_objects.expression_resolver import build_expression_function_objects
    from foamflow.openfoam.function_objects.registry import get_function_object_registry
    from foamflow.openfoam.function_objects.registry_report import build_registry_report_function_object
    key = cfg.get('key')
    if not key:
        raise QuantityRefusal('Choose a function object.')
    spec = get_function_object_registry().get(key)
    region = cfg.get('region') or ''
    bcids = words(cfg.get('patches'))
    fields = words(cfg.get('fields'))
    needsFields = 'fields' in spec.required_inputs or 'field' in spec.required_inputs
    needsPatches = 'patches' in spec.required_inputs or 'patch' in spec.required_inputs
    exprFunctions, exprFields = build_expression_function_objects(words(cfg.get('expressionRefs')), region,
                                                                  report=True)
    fields = fields + [f for f in exprFields if f not in fields]
    if needsFields and not fields:
        raise QuantityRefusal('Choose at least one field.')
    if needsPatches and not bcids:
        raise QuantityRefusal('Choose the patches.')
    foreign = [boundaryName(b) for b in bcids if boundaryRegion(b) != region]
    if foreign:
        raise QuantityRefusal('The selected patches are not in region "{}": {}.'.format(
            region or 'default', ', '.join(foreign)))
    direction = foDirection(cfg)
    try:
        layers = int(str(cfg.get('layerCount', 3)).strip())
    except ValueError:
        raise QuantityRefusal('Layers must be a whole number, e.g. 3.')
    if layers < 1:
        raise QuantityRefusal('Layers must be at least 1.')
    fo = build_registry_report_function_object(key, region=region, patches=[boundaryName(b) for b in bcids],
                                               fields=fields, direction=[float(d) for d in direction],
                                               layer_count=layers)
    if fo is None:
        raise QuantityRefusal(_unsupportedReason(key))  # REP-21
    name = f'report_{uuid.uuid4().hex[:12]}'
    functions = dict(exprFunctions)
    functions[name] = fo
    return Plan(functions, [name], lambda outputs, overTime=False: extractFunctionObject(outputs[name]),
                preview=previewText(functions))


def previewText(functions: dict) -> str:
    """The dictionary foamPostProcess will read (standalone contract), as text."""
    try:
        from PyFoam.Basics.FoamFileGenerator import FoamFileGenerator
        from foamflow.openfoam.post_processing.standalone import standaloneFunctionsDict
        return str(FoamFileGenerator(standaloneFunctionsDict(functions)))
    except Exception as e:     # a refusal or no case: say so instead of an empty box
        return f'// the dictionary cannot be generated: {e}'


def outputRows(output) -> list:
    """(file, quantity, value) rows: the last data row of every file the FO wrote.

    S-COPY of ``function_object_report_dialog._outputRows`` (parity:
    tests/test_w4_rep_geometry_parity.py).  Time-series files give one row per
    column (float values, D-27); per-patch tables give one row per patch and column."""
    rows = []
    for rel, df in sorted(output.frames.items()):
        if df.empty:
            rows.append((rel, 'no data rows', None))
            continue
        last = df.iloc[-1]
        rows.append((rel, 'Time', float(df.index[-1])))
        rows.extend((rel, str(column), float(value)) for column, value in last.items())
    for rel, (columns, tableRows) in sorted(output.tables.items()):
        for tableRow in tableRows:
            label = str(tableRow[0])
            rows.extend((rel, f'{label} {column}', value) for column, value in zip(columns[1:], tableRow[1:]))
    for rel, reason in sorted(output.unread.items()):
        rows.append((rel, 'not read', reason))
    if output.writtenFields:
        rows.append(('fields written', ', '.join(output.writtenFields), None))
    return rows


def extractFunctionObject(output) -> QuantityResult:
    raw = outputRows(output)
    files = {r[0] for r in raw if r[1] != 'Time'}
    rows, t = [], None
    for rel, quantity, value in raw:
        if quantity == 'Time':
            t = value
            continue
        label = quantity if len(files) <= 1 else f'{rel}: {quantity}'
        rows.append([label, value])
    res = QuantityResult('functionObject', ['Quantity', 'Last value'], ['', ''], rows, time=t)
    numeric = [r for r in rows if isinstance(r[1], float)]
    res.lastValue = ' · '.join(f'{r[0]} {fmt(r[1], 4)}' for r in numeric[:3]) or f'{len(rows)} values'
    frames = {f'{Path(rel).name}: {c}': df[[c]] for rel, df in output.frames.items() for c in df.columns}
    if frames and any(len(df) > 1 for df in frames.values()):
        _seriesFromFrames(res, frames, '')
    return res


# ---------------------------------------------------------------------------
# DPM summary (cloud files)
# ---------------------------------------------------------------------------

DPM_FILTERS = (('d', 'Diameter d [µm]'), ('Umag', 'Speed'), ('age', 'Age'))


def clouds() -> list:
    root = caseRoot()
    if root is None:
        return []
    try:
        from foamflow.base.render.lagrangian_core import discoverAllClouds
        return list(discoverAllClouds(root))
    except OSError:
        return []


def _filterValues(data, ff: str):
    if ff == 'd':
        d = data.scalarFields.get('d')
        return None if d is None else [x * 1e6 for x in d]
    if ff == 'age':
        return data.scalarFields.get('age')
    if ff == 'Umag':
        u = data.vectorFields.get('U')
        return None if u is None else [math.sqrt(a * a + b * b + c * c) for a, b, c in u]
    return None


def cloudStats(data, ff: str = '', fmin=None, fmax=None):
    """(CloudStats, age mean, count before filtering) of one cloud read."""
    from foamflow.base.render.lagrangian_core import computeStats
    n = len(data.positions)
    keep = list(range(n))
    if ff and (fmin is not None or fmax is not None):
        vals = _filterValues(data, ff)
        if vals is None:
            raise QuantityRefusal(f'The cloud has no {dict(DPM_FILTERS).get(ff, ff)} field to filter on.')
        lo = -math.inf if fmin is None else fmin
        hi = math.inf if fmax is None else fmax
        keep = [i for i in keep if lo <= vals[i] <= hi]

    def pick(name):
        values = data.scalarFields.get(name)
        return None if values is None else [values[i] for i in keep]
    ages = pick('age')
    stats = computeStats(pick('d'), rho=pick('rho'), ages=ages, nParticles=pick('nParticle'), count=len(keep))
    ageMean = (sum(ages) / len(ages)) if ages else None
    return stats, ageMean, n


async def computeDpm(options: dict) -> QuantityResult:
    from foamflow.base.render.lagrangian_core import lagrangianTimeDirs
    from foamflow.base.render.sources import readCloud
    root = caseRoot()
    if root is None:
        raise QuantityRefusal('No case is open.')
    wanted = str(options.get('cloudFilter') or '').strip()
    names = [c for c in clouds() if not wanted or c == wanted or wanted in c]
    if not names:
        raise QuantityRefusal('No particle cloud was written in this case.')
    current = flag(options.get('latestOnly'), True)
    ff = options.get('filterField') or ''
    fmin, fmax = _optionalNumber(options.get('fmin')), _optionalNumber(options.get('fmax'))
    perTime, notes = [], []
    for cloud in names:
        dirs = lagrangianTimeDirs(root, cloud)
        for tv, tdir in ([dirs[-1]] if current and dirs else dirs):
            try:
                data = readCloud(tdir, cloud, wantedFields=('d', 'rho', 'age', 'nParticle', 'U'))
            except (ValueError, OSError) as e:
                notes.append(f'{cloud} at t = {tv:g}: {e}')
                continue
            stats, ageMean, _n = cloudStats(data, ff, fmin, fmax)
            perTime.append((cloud, tv, stats, ageMean))
    if not perTime:
        raise QuantityRefusal('No cloud could be read: ' + '; '.join(notes) if notes else 'No cloud data.')

    def um(v):
        return None if v is None else v * 1e6
    if current:
        rows = []
        for cloud, tv, s, ageMean in perTime:
            pre = f'{cloud}: ' if len(perTime) > 1 else ''
            rows += [[pre + 'Particles', s.count],
                     [pre + 'd min [µm]', um(s.dMin)], [pre + 'd mean [µm]', um(s.dMean)],
                     [pre + 'd max [µm]', um(s.dMax)],
                     [pre + 'Total mass [kg]', s.totalMass],
                     [pre + 'Age mean [s]', ageMean], [pre + 'Age max [s]', s.ageMax]]
        res = QuantityResult('dpm', ['Quantity', 'Value'], ['', ''], rows, time=perTime[0][1], notes=notes)
        res.lastValue = f'{perTime[0][2].count} particles'
        return res
    headers = ['Cloud', 'Time', 'Particles', 'd min', 'd mean', 'd max', 'Total mass', 'Age mean', 'Age max']
    units = ['', 's', '', 'µm', 'µm', 'µm', 'kg', 's', 's']
    rows = [[c, tv, s.count, um(s.dMin), um(s.dMean), um(s.dMax), s.totalMass, a, s.ageMax]
            for c, tv, s, a in perTime]
    res = QuantityResult('dpm', headers, units, rows, time=perTime[-1][1], notes=notes)
    res.seriesHeaders, res.seriesUnits, res.series = headers, units, rows
    res.lastValue = f'{len(rows)} times'
    return res


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

PLANNERS = {'force': planForce, 'surface': planSurface, 'volume': planVolume, 'point': planPoint,
            'flux': planFlux, 'functionObject': planFunctionObject}


def plan(kind: str, options: dict) -> Plan:
    if kind not in PLANNERS:
        raise QuantityRefusal(f'{kind} is not computed by function objects')
    return PLANNERS[kind](options)


async def compute(kind: str, options: dict, *, overTime: bool = False) -> QuantityResult:
    """Compute one definition; raises QuantityRefusal / ReportError with the reason."""
    if kind == 'collateral':
        _refuseWhileSolverRuns(kind)
        return await computeCollateral(options)
    if kind == 'dpm':
        return await computeDpm(options)
    _refuseWhileSolverRuns(kind)
    p = plan(kind, await _withPointRegion(kind, options))   # FF-1116n: locate.point awaited
    from foamflow.services.results import report_runner
    outputs = await report_runner.runReports(p.functions, p.foNames, time=None if overTime else 'latest')
    result = p.extract(outputs, overTime)
    result.preview = p.preview
    return result


# ---------------------------------------------------------------------------
# Export (Export this table)
# ---------------------------------------------------------------------------

def formatCell(value, precision: int) -> str:
    if value is None:
        return ''
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(value)
    try:
        import numbers
        if isinstance(value, numbers.Real):
            return f'{float(value):.{precision}g}'
    except Exception:
        logger.debug('formatCell: ignored', exc_info=True)
    return str(value)


def exportText(headers, units, rows, *, fmt_: str = 'csv', precision: int = 6, header: bool = True,
               unitsRow: bool = True) -> str:
    """The table as CSV, Markdown or TXT (tab separated)."""
    import csv
    import io
    body = [[formatCell(c, precision) for c in r] for r in rows]
    lines = []
    if header:
        lines.append([str(h) for h in headers])
    if unitsRow:
        lines.append([str(u) for u in units])
    lines += body
    if fmt_ == 'csv':
        buf = io.StringIO()
        csv.writer(buf, lineterminator='\n').writerows(lines)
        return buf.getvalue()
    if fmt_ == 'md':
        width = len(headers)
        head = lines[0] if header else [''] * width
        rest = lines[1:] if header else lines
        out = ['| ' + ' | '.join(head) + ' |', '| ' + ' | '.join('---' for _ in range(width)) + ' |']
        out += ['| ' + ' | '.join(r) + ' |' for r in rest]
        return '\n'.join(out) + '\n'
    return '\n'.join('\t'.join(r) for r in lines) + '\n'


EXPORT_EXT = {'csv': 'csv', 'md': 'md', 'txt': 'txt'}


# ---------------------------------------------------------------------------
# On column and the case-report hook
# ---------------------------------------------------------------------------

def onText(kind: str, options: dict) -> str:
    """What the definition applies to (the definitions table's On column)."""
    try:
        if kind == 'force':
            ids = words(options.get('boundaries'))
            return ', '.join(boundaryName(b) for b in ids) or '—'
        if kind == 'surface':
            return ', '.join(surfaceLabel(t) for t in surfaceTokens(options)) or '—'
        if kind == 'volume':
            czid = options.get('volumeId')
            if not czid:
                return '—'
            from foamflow.coredb.cell_zone_db import CellZoneDB
            name = CellZoneDB.getCellZoneName(czid)
            return 'all cells' if CellZoneDB.isRegion(name) else CellZoneDB.getCellZoneText(czid)
        if kind == 'point':
            if all(options.get(k) not in (None, '') for k in 'xyz'):
                return '({}, {}, {})'.format(*(options.get(k) for k in 'xyz'))
            return '—'
        if kind == 'flux':
            ids = words(options.get('patches'))
            text = ', '.join(boundaryName(b) for b in ids) if ids else 'all patches'
            if options.get('filter'):
                text += f' ~ "{options.get("filter")}"'
            return text
        if kind == 'collateral':
            n = len(words(options.get('fields')))
            return f'{n} fields' if n else '—'
        if kind == 'functionObject':
            ids = words(options.get('patches'))
            return ', '.join(boundaryName(b) for b in ids) or (options.get('region') or 'region0')
        if kind == 'dpm':
            return options.get('cloudFilter') or 'all clouds'
    except Exception:
        logger.debug('quantities: On text failed', exc_info=True)
    return '—'


def _pointLastValue(row) -> str:
    """FA-RR1-3: 'p = 101325 Pa' from a Point row ('p [Pa]', 101325): the
    unit goes with the number, so the display unit converts it (convertResult)
    and the case report's Last value says what it is."""
    name, _sep, rest = str(row[0]).partition(' [')
    unit = rest[:-1] if rest.endswith(']') else ''
    text = f'{name} = {fmt(row[1])}'
    return f'{text} {unit}' if unit and not isinstance(row[1], str) else text


def caseReportRows() -> tuple:
    """(headers, rows) for the case report's Results summary: every saved
    definition ticked "Include in the case report", with its last computed
    value.  Read-only (WP-E's builder calls it)."""
    try:
        from foamflow.base.report.report import ReportManager
        defs = ReportManager.getReportDefinitions()
    except Exception:
        return ['Report', 'Type', 'On', 'Last value'], []
    rows = []
    for d in defs:
        o = d.options or {}
        if flag(o.get('includeInCaseReport'), False):
            rows.append([d.name, d.kind, onText(d.kind, o), o.get('lastValue', '') or 'not computed yet'])
    return ['Report', 'Type', 'On', 'Last value'], rows


def _refuseWhileSolverRuns(kind: str) -> None:
    """W4 D-1: a foamPostProcess-based compute refuses while the solver runs on
    the case (the API's rule, shared through reports.solver_running_refusal)."""
    from foamflow.services.results_api.reports import solver_running_refusal
    message = solver_running_refusal(f'{kind} report')
    if message:
        raise QuantityRefusal(message)


# ---------------------------------------------------------------------------
# W4 REP (S-OVR): an empty patch carries no flux.  v13 surfaceFieldValue on an
# empty patch writes nothing, so every flux report on a 2-D case listed
# frontAndBack as 'failed' and the Net as 'incomplete' (A4, CAR-W4-CAVITY-MT).
def carriesNoFlux(bcid) -> bool:
    """True for a boundary whose geometrical or physical type is ``empty``."""
    from foamflow.coredb import coredb
    from foamflow.coredb.boundary_db import BoundaryDB
    xp = BoundaryDB.getXPath(bcid)
    for leaf in ('geometricalType', 'physicalType'):
        try:
            if coredb.CoreDB().getValue(f'{xp}/{leaf}') == 'empty':
                return True
        except Exception:      # an older project without the leaf: not empty by this test
            logger.debug('carriesNoFlux: %s/%s unreadable', bcid, leaf, exc_info=True)
    return False


_fluxBoundariesWithEmpty = fluxBoundaries


def fluxBoundaries(options: dict) -> list:
    """[(bcid, region, name)] after the Patches pick and the name filter; empty patches dropped."""
    return [b for b in _fluxBoundariesWithEmpty(options) if not carriesNoFlux(b[0])]

# W4 REP D-1: the report token list offers static pressure p next to p_rgh.
def availableFields() -> list:  # noqa: F811
    from foamflow.openfoam.solver_field import reportFields
    return list(reportFields())

# W4 REP D-2: v13 has no fieldMinMax; the FO writer emits a coded function object
# (control_dict_writers.adjust_function_object, MON-EXPR) that looks each name up
# in the mesh registry and writes 0 / 0 when it is not a volScalarField /
# volVectorField there -- a missing or misspelt field, a surface field (phi), a
# collateral field nobody generated.  The report planner refuses those names
# before the run, naming the field; only the solver's own fields (and expression
# fields the same run creates) are registered under foamPostProcess -solver.
class FieldUnavailableRefusal(QuantityRefusal):
    """A named field the run cannot read; ``.fields`` are the names refused."""

    def __init__(self, message: str, fields):
        super().__init__(message)
        self.fields = tuple(fields)


_MIN_MAX_REGISTERED = ('basic', 'geometry', 'phase', 'specie')


def minMaxReadableFields() -> list:
    """Solver file names a fieldMinMax run finds in the mesh registry."""
    from foamflow.openfoam.solver_field import getSolverFieldName
    out = []
    for f in availableFields():
        if getattr(f.category, 'value', '') not in _MIN_MAX_REGISTERED:
            continue
        try:
            name = str(getSolverFieldName(f))
        except Exception:   # no solver file: nothing to read
            logger.debug('fieldMinMax: no solver name for %s', f, exc_info=True)
            continue
        if name not in out:
            out.append(name)
    return out


_planFunctionObjectUnchecked = planFunctionObject


def planFunctionObject(cfg: dict) -> Plan:  # noqa: F811
    planned = _planFunctionObjectUnchecked(cfg)
    fo = planned.functions.get(planned.foNames[0]) if planned.foNames else None
    if isinstance(fo, dict) and str(fo.get('type', '')) == 'fieldMinMax':
        from foamflow.openfoam.function_objects.expression_resolver import build_expression_function_objects
        made = build_expression_function_objects(words(cfg.get('expressionRefs')), cfg.get('region') or '',
                                                 report=True)[1]   # created by this same run
        checkMinMaxFields(words(cfg.get('fields')), made)
    return planned


import contextvars as _w4cv  # noqa: E402

# The last field refusal raised in this context: ReportsAPI.validate turns its
# generic 'refused' entry for it into a typed 'field_unavailable' one.
lastFieldRefusal = _w4cv.ContextVar('lastFieldRefusal', default=None)


def _noted(exc):
    lastFieldRefusal.set(exc)
    return exc


def checkMinMaxFields(fields, expressionFields=()) -> None:
    """Raise FieldUnavailableRefusal naming every field a fieldMinMax run cannot read."""
    offered = minMaxReadableFields()
    readable = set(offered) | set(expressionFields)
    missing = [f for f in fields if f not in readable]
    if missing:
        raise _noted(FieldUnavailableRefusal(
            'fieldMinMax cannot read {}: not a field of this case\'s solver (it would report 0). '
            'Fields: {}.'.format(', '.join(repr(m) for m in missing), ', '.join(offered) or 'none'), missing))


PLANNERS['functionObject'] = planFunctionObject


# ---------------------------------------------------------------------------
# W4 REP Phase F (S-OVR): a function-object report's expressionRefs.
#
# 1. A ref that names no expression (deleted, or not an expression id) was
#    dropped silently by expression_resolver.expressions_by_uuid, so the report
#    ran without the field it was built for.  It is now refused, by id.
# 2. The expression function objects come from MON-EXPR's EXP-13
#    ``results().expressions.plan`` once that sub-API is registered: the
#    referenced expressions plus their transitive producers, in topological
#    order (API_CONTRACTS REP-05 / REP-14 "via the EXP closure").  Until then
#    expression_resolver's closure is used: it emits the producers too (E3).
class ExpressionRefRefusal(QuantityRefusal):
    """expressionRefs that name no expression."""

    def __init__(self, refs):
        self.refs = tuple(refs)
        super().__init__('No expression with id {} (deleted, or not an expression id); '
                         'remove it from the report.'.format(', '.join(self.refs)))


def missingExpressionRefs(refs) -> list:
    """The refs in ``refs`` that are not the uuid of a stored expression."""
    refs = words(refs)
    if not refs:
        return []
    from foamflow.base.expression.expression import ExpressionManager
    known = {str(e.uuid) for e in ExpressionManager.getExpressions()}
    out = []
    for ref in refs:
        try:
            key = str(uuid.UUID(str(ref)))
        except ValueError:
            out.append(ref)
            continue
        if key not in known:
            out.append(ref)
    return out


def expressionPlanner():
    """EXP-13 ``plan`` of the registered expressions sub-API, or None while
    MON-EXPR has not registered it."""
    from foamflow.services.results_api import _ops
    from foamflow.services.results_api._base import registry
    cls = registry().lookup(_ops.RESULTS, 'expressions')
    if cls is None or not callable(getattr(cls, 'plan', None)):
        return None
    from foamflow.services.results_api import results
    return results().expressions.plan


def _closureParts(out):
    """(functions, fields) of an EXP-13 result: a ``(functions, fields)`` pair or
    an object with ``functions`` and ``fields`` (or ``field_names``)."""
    if isinstance(out, tuple) and len(out) == 2:
        return dict(out[0]), list(out[1])
    fields = getattr(out, 'fields', None)
    if fields is None:
        fields = getattr(out, 'field_names', ())
    return dict(getattr(out, 'functions')), list(fields)


def expressionFunctions(refs, region: str = '', interval=None, report: bool = False):
    """(functions, fields) of the expressions ``refs`` names: the EXP closure when
    registered, else expression_resolver's own closure (producers too, E3).  ``fields`` are the referenced
    expressions' own output fields (not their producers')."""
    from foamflow.openfoam.function_objects.expression_resolver import build_expression_function_objects
    refs = words(refs)
    explicit, fields = build_expression_function_objects(refs, region, interval, report)
    if not refs:
        return explicit, fields
    plan = expressionPlanner()
    if plan is None:
        return explicit, fields
    functions, _closureFields = _closureParts(plan(list(refs), region=region, interval=interval, report=report))
    return functions, fields


_planFunctionObjectExplicitExpressions = planFunctionObject


def planFunctionObject(cfg: dict) -> Plan:  # noqa: F811
    refs = words(cfg.get('expressionRefs'))
    missing = missingExpressionRefs(refs)
    if missing:
        raise ExpressionRefRefusal(missing)
    planned = _planFunctionObjectExplicitExpressions(cfg)
    if not refs or expressionPlanner() is None:
        return planned
    from foamflow.openfoam.function_objects.expression_resolver import build_expression_function_objects
    region = cfg.get('region') or ''
    explicit = build_expression_function_objects(refs, region, report=True)[0]
    functions = dict(expressionFunctions(refs, region, report=True)[0])
    for name, fo in planned.functions.items():
        if name not in explicit and name not in functions:
            functions[name] = fo
    planned.functions = functions
    planned.preview = previewText(functions)
    return planned


PLANNERS['functionObject'] = planFunctionObject


def _forcesPRef(referencePressure, operatingPressure):
    """REP-01: forces pRef for the loaded case (case_density.forcesPRef)."""
    from foamflow.openfoam.function_objects.case_density import forcesPRef
    return forcesPRef(referencePressure, operatingPressure)


def _reportable(spec) -> bool:
    """REP-21: a report spec with a writer that foamPostProcess can run.

    FA-RR1-1: and one the report builder builds (REPORT_BUILDER_KEYS).  forces,
    forceCoeffs, probes, patchProbes, surfaceFieldValue, volFieldValue and age
    had no branch, so Compute refused them; they are computed by the Force,
    Point, Surface, Volume and Collateral (Age) quantities instead."""
    from foamflow.openfoam.function_objects.registry_report import (POST_PROCESS_UNSUPPORTED,
                                                                     REPORT_BUILDER_KEYS)
    return (bool(spec.writer_functions.get('report')) and spec.key not in POST_PROCESS_UNSUPPORTED
            and spec.key in REPORT_BUILDER_KEYS)


def _unsupportedReason(key) -> str:
    from foamflow.openfoam.function_objects.registry_report import POST_PROCESS_UNSUPPORTED
    return POST_PROCESS_UNSUPPORTED.get(key, 'Unsupported report function.')


def _mixtureCollateralRefusals() -> dict:
    """REP-13: collateral fields a module without mixture U/rho cannot write."""
    try:
        from foamflow.openfoam.function_objects.case_density import mixtureCollateralRefusals
        return mixtureCollateralRefusals()
    except Exception:
        logger.debug('mixtureCollateralRefusals: ignored', exc_info=True)
        return {}


# ---------------------------------------------------------------------------
# P3 REP-22: a function-object report runs the monitor path's field check.
# Turbulence Fields with p (or a field the turbulence model already holds)
# ran foamPostProcess, which aborted ("p not found in table").  The registry's
# own rule (registry.fields_refusal, as the monitor dialog and API use it)
# now refuses the plan first.
_planFunctionObjectFieldsUnchecked = planFunctionObject


def planFunctionObject(cfg: dict) -> Plan:  # noqa: F811
    key = cfg.get('key')
    if key:
        from foamflow.openfoam.function_objects.registry import fields_refusal
        message = fields_refusal(str(key), words(cfg.get('fields')))
        if message:
            raise QuantityRefusal(message)
    return _planFunctionObjectFieldsUnchecked(cfg)


PLANNERS['functionObject'] = planFunctionObject


# ---------------------------------------------------------------------------
# P3 REP-14: a boundary with no faces (an `internal` placeholder patch, a
# collapsed axis) has nothing to report on.  surfaceFieldValue logs "number of
# faces = 0" and writes no file, and the user saw an unrelated log tail.  Such
# boundaries are left out of the Surface and Flux pickers (and the flux "all
# patches" run); a Surface definition that still names one is refused, naming it.
import functools  # noqa: E402

_BOUNDARY_ENTRY = re.compile(r'([^\s{}();]+)\s*\{([^{}]*)\}')


def _boundaryFaceCounts(path: Path) -> dict:
    """{patch name: nFaces} of a polyMesh/boundary file ({} when unreadable)."""
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    return dict(_boundaryFaceCountsAt(str(path), mtime))


@functools.lru_cache(maxsize=16)
def _boundaryFaceCountsAt(path: str, mtime: float) -> tuple:
    try:
        text = Path(path).read_text(encoding='utf-8', errors='replace')
    except OSError:
        return ()
    body = text.split('(', 1)[1] if '(' in text else text
    counts = []
    for name, entry in _BOUNDARY_ENTRY.findall(body):
        m = re.search(r'(?<![\w])nFaces\s+(\d+)\s*;', entry)
        if m is not None:
            counts.append((name, int(m.group(1))))
    return tuple(counts)


def patchFaceCount(bcid) -> Optional[int]:
    """nFaces of the boundary in the serial mesh; None when that is not known
    (no case, a decomposed-only mesh, a name the file does not list)."""
    root = caseRoot()
    if root is None:
        return None
    try:
        name, rname = boundaryName(bcid), boundaryRegion(bcid)
    except Exception:
        return None
    path = root / 'constant' / rname / 'polyMesh' / 'boundary' if rname else root / 'constant' / 'polyMesh' / 'boundary'
    return _boundaryFaceCounts(path).get(name)


def hasFaces(bcid) -> bool:
    n = patchFaceCount(bcid)
    return n is None or n > 0


def reportBoundaryItems() -> list:
    """boundaryItems() without the boundaries that have no faces."""
    return [(b, label) for b, label in boundaryItems() if hasFaces(b)]


_surfaceItemsAllBoundaries = surfaceItems


def surfaceItems() -> list:  # noqa: F811
    """[(token, label)]: every boundary with faces and every reportable scaffold."""
    out = []
    for token, label in _surfaceItemsAllBoundaries():
        kind, _, ident = token.partition(':')
        if kind == 'boundary' and not hasFaces(ident):
            continue
        out.append((token, label))
    return out


_fluxBoundariesWithFacelessPatches = fluxBoundaries


def fluxBoundaries(options: dict) -> list:  # noqa: F811
    """[(bcid, region, name)] after the Patches pick and the name filter; empty and faceless patches dropped."""
    return [b for b in _fluxBoundariesWithFacelessPatches(options) if hasFaces(b[0])]


def facelessRefusal(tokens) -> None:
    for token in tokens:
        kind, _, ident = token.partition(':')
        if kind == 'boundary' and patchFaceCount(ident) == 0:
            raise QuantityRefusal(f'The patch "{boundaryName(ident)}" has no faces (nFaces 0 in the mesh), so '
                                  f'there is nothing to report on it. Select another surface.')


# ---------------------------------------------------------------------------
# P3 REP-02 / REP-03: undefined surface and volume results are not numbers.
#
# REP-02: v13 surfaceFieldValue weights by the signed flux (weights *= phi) and
# divides by stabilise(gSum(weights), vSmall): a mass/flux-weighted average on
# a patch with no net flux (a wall, a lid) is 0/0 and showed 0.0 or noise
# (2.36e+13).  The plan now also evaluates sum(phi), sumMag(phi) and the
# field's min/max on each such boundary; the value is shown as undefined when
# no flux crosses the patch, when the net flux cancels, or when the "average"
# lies outside the field's own range (only possible when the weights cancel).
# REP-03: CoV / UI of a zero-mean field return v13's protectedDivide sentinel
# (+-1.8e307); any |value| >= 1e300 is shown as undefined.  An undefined value
# is text in the table and in exports, never a number.
WEIGHTED_AVERAGE_TYPES = ('massWeightedAverage', 'weightedAverage', 'weightedAreaAverage', 'absMassWeightedAverage')
UNDEFINED_ZERO_FLUX = 'undefined (zero net flux)'
UNDEFINED_ZERO_MEAN = 'undefined (mean is zero)'
UNDEFINED_SENTINEL = 'undefined (no finite value)'
_NET_FLUX_TOL = 1e-6


def isSentinel(value) -> bool:
    from foamflow.services.results.report_runner import isSentinel as _isSentinel
    return _isSentinel(value)


class UndefinedOutput:
    """Stands in for a ReportOutput whose value is undefined: reading it raises
    ReportError(reason), so the extractors list the surface as not computed."""

    def __init__(self, foName: str, reason: str, text: str):
        self.foName, self.reason, self.text = foName, reason, text

    def _raise(self, *_args):
        from foamflow.services.results.report_runner import ReportError
        raise ReportError(self.reason)

    lastRow = frame = _raise


def _lastFirst(output, fileName='surfaceFieldValue.dat'):
    from foamflow.services.results.report_runner import firstValue
    return firstValue(output.lastRow(fileName))


def zeroFluxReason(outputs, checks: dict) -> Optional[str]:
    """Why the flux-weighted average is undefined, or None (also None when undecidable)."""
    try:
        net, mag = _lastFirst(outputs[checks['net']]), _lastFirst(outputs[checks['mag']])
        value = _lastFirst(outputs[checks['value']])
    except Exception:
        return None
    if mag == 0 or not math.isfinite(mag):
        return 'no flux crosses this patch (phi is zero on every face), so the flux-weighted average is 0/0'
    if not checks.get('absolute') and abs(net) <= _NET_FLUX_TOL * abs(mag):  # AK FU1: |phi| weights never cancel
        return (f'the net flux through this patch is zero (sum phi = {fmt(net, 3)}, sum |phi| = {fmt(mag, 3)}), '
                f'so the flux-weighted average is 0/0')
    try:
        lo, hi = _lastFirst(outputs[checks['min']]), _lastFirst(outputs[checks['max']])
    except Exception:
        return None
    tol = 1e-6 * max(abs(lo), abs(hi), 1e-300)
    if not (lo - tol <= value <= hi + tol):
        return (f'inflow and outflow cancel on this patch (sum phi = {fmt(net, 3)} of sum |phi| = {fmt(mag, 3)}); '
                f'the weighted "average" {fmt(value, 4)} lies outside the field range [{fmt(lo, 4)}, {fmt(hi, 4)}]')
    return None


def _checkFunctions(fo: dict, foName: str) -> dict:
    """{role: (name, function object)} of the zero-flux checks of one boundary report."""
    base = {k: v for k, v in fo.items() if k not in ('weightField', 'weightFields')}
    return {
        'net': (f'{foName}_phiNet', dict(base, fields=['phi'], operation='sum')),
        'mag': (f'{foName}_phiMag', dict(base, fields=['phi'], operation='sumMag')),
        'min': (f'{foName}_min', dict(base, operation='min')),
        'max': (f'{foName}_max', dict(base, operation='max')),
    }


def _undefinedText(op: str, reason: str) -> str:
    if reason.startswith(('no flux', 'the net flux', 'inflow and outflow')):
        return UNDEFINED_ZERO_FLUX
    return UNDEFINED_ZERO_MEAN if op in ('cov', 'uniformity') else UNDEFINED_SENTINEL


def _sentinelReason(output, fileName: str, op: str) -> Optional[str]:
    try:
        value = _lastFirst(output, fileName)
    except Exception:
        return None
    if not isSentinel(value):
        return None
    if op in ('cov', 'uniformity'):
        return (f'the mean of the field is zero here, so the {"coefficient of variation" if op == "cov" else "uniformity index"} '
                f'is undefined (OpenFOAM returned {value:.4g})')
    return f'OpenFOAM returned no finite value ({value:.4g})'


_planSurfaceUnguarded = planSurface


def planSurface(options: dict) -> Plan:  # noqa: F811
    tokens = surfaceTokens(options)
    facelessRefusal(tokens)
    planned = _planSurfaceUnguarded(options)
    op = str(options.get('reportType') or 'areaWeightedAverage')
    surfaceNames = list(planned.foNames)
    shown = uniqueLabels(surfaceLabel(t) for t in tokens)
    labels = {}
    for i, foName in enumerate(surfaceNames):
        labels[foName] = shown[i] if i < len(tokens) else foName
    checks = {}
    if op in WEIGHTED_AVERAGE_TYPES:
        for foName in surfaceNames:
            fo = planned.functions.get(foName)
            if not isinstance(fo, dict) or 'patch' not in fo:
                continue          # a sampled scaffold surface: no face flux to check
            roles = {'value': foName, 'absolute': op == 'absMassWeightedAverage'}
            for role, (name, body) in _checkFunctions(fo, foName).items():
                planned.functions[name] = body
                planned.foNames.append(name)
                roles[role] = name
            checks[foName] = roles
    extract = planned.extract

    def guardedExtract(outputs, overTime=False):
        guarded = dict(outputs)
        undefined = {}
        for foName in surfaceNames:
            if foName not in outputs:
                continue
            reason = zeroFluxReason(outputs, checks[foName]) if foName in checks else None
            if reason is None:
                reason = _sentinelReason(outputs[foName], 'surfaceFieldValue.dat', op)
            if reason is not None:
                text = _undefinedText(op, reason)
                guarded[foName] = UndefinedOutput(foName, reason, text)
                undefined[labels[foName]] = text
        res = extract(guarded, overTime)
        if undefined:
            _markUndefined(res, undefined, single=len(surfaceNames) == 1)
        return res
    planned.extract = guardedExtract
    return planned


def _markUndefined(res: QuantityResult, undefined: dict, single: bool) -> None:
    texts = set(undefined.values())
    for row in res.rows:
        if row and row[0] in undefined and row[1] == 'failed':
            row[1] = undefined[row[0]]
        elif single and row and row[0] == 'Total' and row[1] in ('failed', 'incomplete', None):
            row[1] = next(iter(texts))
    shown = res.rows[-1][1] if res.rows else ''
    if isinstance(shown, str) and shown.startswith('undefined') and ' = ' in res.lastValue:
        res.lastValue = res.lastValue.split(' = ', 1)[0] + ' = ' + shown


_planVolumeUnguarded = planVolume


def planVolume(options: dict) -> Plan:  # noqa: F811
    planned = _planVolumeUnguarded(options)
    op = str(options.get('reportType') or 'volumeAverage')
    extract = planned.extract

    def guardedExtract(outputs, overTime=False):
        res = extract(outputs, overTime)
        if res.rows and len(res.rows[0]) > 1 and isSentinel(res.rows[0][1]):
            text = UNDEFINED_ZERO_MEAN if op == 'cov' else UNDEFINED_SENTINEL
            res.notes.append(f'{res.rows[0][0]}: ' + (_sentinelReason(outputs[planned.foNames[0]],
                                                                       'volFieldValue.dat', op) or text))
            res.rows[0][1] = text
            if ' = ' in res.lastValue:
                res.lastValue = res.lastValue.split(' = ', 1)[0] + ' = ' + text
        return res
    planned.extract = guardedExtract
    return planned


PLANNERS.update(surface=planSurface, volume=planVolume)
_fmtNumeric = fmt


def fmt(value, precision: int = 9) -> str:  # noqa: F811
    if isinstance(value, float) and isSentinel(value):
        return 'undefined'
    return _fmtNumeric(value, precision)


# ---------------------------------------------------------------------------
# P3 REP-07 / REP-03: a computed result says whether it was computed over every
# written time (``computedOverTime``, read by the Quantities export warning),
# and a sentinel in its over-time series is an empty cell, not 1.8e307.
_computeUnmarked = compute


async def compute(kind: str, options: dict, *, overTime: bool = False) -> QuantityResult:  # noqa: F811
    """Compute one definition; raises QuantityRefusal / ReportError with the reason."""
    result = await _computeUnmarked(kind, options, overTime=overTime)
    result.computedOverTime = bool(overTime)
    for row in result.series:
        for i, cell in enumerate(row):
            if isinstance(cell, float) and isSentinel(cell):
                row[i] = None
    return result


# ---------------------------------------------------------------------------
# P3 REP-17: a collateral-field refusal says why.  It showed only "exit code
# 1/134"; the cause is in the foamPostProcess log, which the collateral writer
# now keeps (core_utils.collateral_fields.lastRunLog).  The summary is the
# message; the log is the ReportError's ``details``.
_computeCollateralExitCodeOnly = computeCollateral


async def computeCollateral(options: dict) -> QuantityResult:  # noqa: F811
    from foamflow.core_utils import collateral_fields as _cf
    from foamflow.services.results.report_runner import ReportError, boundedText, summariseFailure
    token = _cf.lastRunLog.set('')
    try:
        return await _computeCollateralExitCodeOnly(options)
    except ReportError as e:
        log = _cf.lastRunLog.get() or ''
        if not log or getattr(e, 'details', ''):
            raise
        raw = f'{e}\n{log}'
        summary = summariseFailure(raw)
        lead = str(e).rstrip('.')
        cause = summary.split(').', 1)[1].strip() if ').' in summary else summary
        new = ReportError(boundedText(f'{lead}: {cause}' if cause else lead, 600))
        new.details = boundedText(log, 8000)
        raise new from e
    finally:
        try:
            _cf.lastRunLog.reset(token)
        except ValueError:
            pass


# ---------------------------------------------------------------------------
# P4 REP-04 / REP-07 / REP-10 / REP-15 / REP-19 / REP-23: standard deviation,
# heat-transfer rate, drop between two surfaces, time selection, display unit,
# torque and power -- installed into the planners and compute by the module.
from foamflow.services.results_api import _quantity_p4  # noqa: E402,F401


# ---------------------------------------------------------------------------
# CS C: a Volume report over a saved cell selection (over = 'selection',
# selection = 'scaffold:<uuid>') is computed in Python from the selected cells.
from foamflow.services.results_api import _quantity_cells as _cs_cells  # noqa: E402

_cs_cells.install()


# AK FU1 (AH MON P1-08): a standalone Mass-Weighted Average report needs the field
# mag(<mass flux>) during the run, so the planner writes the report-cadence `mag`
# function object before the surface function object that weights by it.
def absWeightCompanion(functions: dict, reportType, seed: str, rname: str) -> dict:
    """Add the `mag` companion of an absolute mass weighting to `functions` (once per region
    and flux); the keyword arguments that let the surface report weight by it."""
    from foamflow.openfoam.function_objects.surface_field_value import SurfaceReportType
    if reportType != SurfaceReportType.ABS_MASS_WEIGHTED_AVERAGE:
        return {}
    from foamflow.openfoam.function_objects.flux_basis import surfaceWeight
    from foamflow.openfoam.function_objects.mag import foMagReport
    flux = surfaceWeight(reportType, rname).flux
    functions.setdefault(f'{seed}_magFlux_{flux}' + (f'_{rname}' if rname else ''), foMagReport(flux, rname))
    return {'magCompanion': True}


def _isoValuesNote(tokens) -> str:
    """FA-RL3-2: an iso scaffold reports its first value only; say so when it has several."""
    out = []
    for token in tokens:
        kind, _, ident = token.partition(':')
        if kind == 'boundary':
            continue
        s = _scaffold(ident)
        values = str(getattr(s, 'isoValues', '') or '').split()
        if len(values) > 1:
            out.append(f'{s.name}: the report uses the first iso value ({values[0]}) only; '
                       f'{" ".join(values[1:])} {"is" if len(values) == 2 else "are"} not reported.')
    return ' '.join(out)


def _scaffoldRegion(options: dict, regions) -> str:
    """FA-RL6-4: the region a scaffold surface is reported in: the chosen one, else the first."""
    chosen = str((options or {}).get('region') or '')
    if chosen and chosen not in (regions or []):
        raise QuantityRefusal(f'Region {chosen!r} is not in this case.')
    return chosen or (regions[0] if regions else '')


#: FA-RR1-5: report keys that need the energy equation.  wallHeatFlux looks up
#: the thermophysical transport model, which a case without energy does not
#: build (OpenFOAM 13 wallHeatFlux.C:220-225, FatalError); the Celsius
#: temperature and the heat-transfer rate read T and the wall heat flux.
ENERGY_KEYS = frozenset({'wallHeatFlux', 'exprField_celsius', 'heatTransferRate'})


def energyRefusedKeys() -> frozenset:
    """ENERGY_KEYS when the open case solves no energy (the collateral rule:
    ``collateralAvailability()['wallHeatFlux']``), else nothing."""
    try:
        return ENERGY_KEYS if collateralAvailability().get('wallHeatFlux') else frozenset()
    except Exception:   # noqa: BLE001 - no project: nothing refused
        logger.debug('energyRefusedKeys: ignored', exc_info=True)
        return frozenset()


# ---------------------------------------------------------------------------
# DF-23 extension (owner 2026-12-09): the force report states the pitch axis it
# used. Blank pitch-axis boxes mean drag x lift (OpenFOAM 13 itself has no
# default, forceCoeffs.C:167, so the report writes that axis explicitly); the
# form shows the axis as it shows the reference values (an info row), and the
# computed summary names it after Cd / Cl / Cm. Appended so no register-cited
# line above moves (FF-H712).
def _axisText(axis) -> str:
    def one(c):
        text = f'{float(c):.4g}'
        return '0' if text in ('-0', '0') else text
    return '(' + ' '.join(one(c) for c in axis) + ')'


def pitchAxisUsed(options: dict):
    """(axis, how): the emitted pitch axis Cm and M pitch are taken about for the force report ``options``,
    and how it follows from the inputs. QuantityRefusal when the inputs give none (forceDirections' reasons,
    or drag and lift parallel with the pitch axis boxes blank)."""
    from foamflow.openfoam.function_objects.force_coeffs import defaultPitchAxis
    drag, lift, pitch = forceDirections(options)
    angles = options.get('specificationMethod') == 'AoA_AoS'
    if pitch is not None:
        return pitch, ('the entered axis turned with the angle of attack / sideslip' if angles else 'as entered')
    try:
        axis = defaultPitchAxis(drag, lift)
    except ValueError:
        raise QuantityRefusal('Drag and lift are parallel, so no pitch axis follows from them: enter the pitch '
                              'axis.')
    return axis, ('drag x lift of the rotated directions' if angles else 'drag x lift') + \
        ' (the pitch axis boxes are blank)'


def pitchAxisStatement(options: dict) -> str:
    """One line for the report: the pitch axis used and why, or why there is none."""
    try:
        axis, how = pitchAxisUsed(options)
    except QuantityRefusal as e:
        return f'Pitch axis: {e}'
    return f'Cm and M pitch are taken about {_axisText(axis)}: {how}.'


_planForceWithoutPitchStatement = planForce


def planForce(options: dict) -> Plan:  # noqa: F811
    """planForce, and the computed summary names the pitch axis Cm is taken about (DF-23 extension)."""
    planned = _planForceWithoutPitchStatement(options)
    axis, how = pitchAxisUsed(options)
    note = f'pitch axis {_axisText(axis)}' + (' = drag x lift' if how.startswith('drag x lift') else
                                               ' (entered, turned with AoA / AoS)' if 'turned' in how else
                                               ' (as entered)')
    extract = planned.extract

    def extractStatingTheAxis(outputs, overTime=False):
        res = extract(outputs, overTime)
        res.summary = (res.summary + ' · ' if res.summary else '') + note
        return res
    planned.extract = extractStatingTheAxis
    return planned


planForce.__wrapped__ = _planForceWithoutPitchStatement
PLANNERS['force'] = planForce


# ---------------------------------------------------------------------------
# R11.14 lane E (FF-1114h): a Results report (foamPostProcess on a written time)
# offers sigmaEq and the components / magnitude of sigma of a solidDisplacement
# region (solver_field.postProcessReportFields): foamPostProcess reads sigma and
# sigmaEq from their files.  A sigma component runs v13's components (or mag)
# object first, which makes sigmaxx .. mag(sigma).  Read on a region that does
# not run solidDisplacement, it is refused with the reason.  fieldMinMax (run
# with -solver, the solver's registry only) keeps them out, as before for sigmaEq.
# Appended so no register-cited line moves.
# ---------------------------------------------------------------------------
_availableFieldsNoPostSolve = availableFields


def availableFields() -> list:  # noqa: F811
    from foamflow.openfoam.solver_field import postProcessReportFields
    return list(postProcessReportFields())


_minMaxReadableFieldsWithPostSolve = minMaxReadableFields


def minMaxReadableFields() -> list:  # noqa: F811
    from foamflow.openfoam.solver_field import isPostSolveOnly
    return [n for n in _minMaxReadableFieldsWithPostSolve() if not isPostSolveOnly(n)]


_checkMinMaxFieldsNoReason = checkMinMaxFields


def checkMinMaxFields(fields, expressionFields=()) -> None:  # noqa: F811
    from foamflow.openfoam.solver_field import POST_SOLVE_ONLY_REASON, isPostSolveOnly
    postSolve = [f for f in fields if isPostSolveOnly(f) and f not in set(expressionFields)]
    if postSolve:
        raise _noted(FieldUnavailableRefusal(
            'fieldMinMax cannot read {}: {}'.format(', '.join(repr(m) for m in postSolve), POST_SOLVE_ONLY_REASON),
            postSolve))
    _checkMinMaxFieldsNoReason(fields, expressionFields)


_fieldFunctionsNoSymmTensor = fieldFunctions


def fieldFunctions(token: str, rname: str):  # noqa: F811
    functions, reportName, f, text = _fieldFunctionsNoSymmTensor(token, rname)
    from foamflow.openfoam.solver_field import structuralRegionRefusal, symmTensorReportFunctions
    refusal = structuralRegionRefusal(f, rname)
    if refusal:
        raise QuantityRefusal(refusal)
    functions.update(symmTensorReportFunctions(f, rname))
    return functions, reportName, f, text


# R11.14 A2 switch (FF-1116n): the point's region is the ``locate.point`` request,
# awaited before the (synchronous) plan, so no locator runs on the window loop.
async def _withPointRegion(kind: str, options: dict) -> dict:
    if kind != 'point':
        return options
    try:
        coordinate = [float(options.get(k)) for k in ('x', 'y', 'z')]
    except (TypeError, ValueError):
        return options                       # planPoint refuses with its own reason
    if not all(math.isfinite(c) for c in coordinate):
        return options
    from foamflow.services.results_api._geometry import CellsStillLoading, region_for_point_async
    try:
        rname = await region_for_point_async(coordinate)
    except CellsStillLoading as exc:
        raise QuantityRefusal(str(exc)) from exc
    return dict(options, _pointRegion=rname)


def _refusingWhileHeld(test, coordinate):
    """``test(coordinate)``; the cells held in the data server (no awaited test
    possible here) come back as a QuantityRefusal with the reason (FF-1116n)."""
    from foamflow.services.results_api._geometry import CellsStillLoading
    try:
        return test(coordinate)
    except CellsStillLoading as exc:
        raise QuantityRefusal(str(exc)) from exc


# D-FMPH (r1119-b): on a multiphaseEuler region both force function objects name their phase, p and rho.<phase>
# (v13 forcesBase.C:658-680). At the end: no cited line above moves.
_planForceWithoutPhase = planForce


def planForce(options: dict) -> Plan:  # noqa: F811
    from foamflow.openfoam.function_objects.forces import applyMultiphaseForces
    planned = _planForceWithoutPhase(options)
    rname = forceRegion(options)
    for fo in planned.functions.values():
        applyMultiphaseForces(fo, rname, str(options.get('phase') or ''))
    return planned


planForce.__wrapped__ = _planForceWithoutPhase
PLANNERS['force'] = planForce
