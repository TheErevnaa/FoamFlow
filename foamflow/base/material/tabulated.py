#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Tabulated (p, T) thermophysical properties of a fluid material.

GG-849..870, 872, 873, 957..979, 981..983, GG-1000 (round 2: the wallBoiling
tutorials t191/t192/t193). v13 models a fluid by 2-D uniform tables of
pressure and temperature with ONE thermo combination:

    transport tabulated; thermo hTabulated; equationOfState rhoTabulated;
    energy sensibleEnthalpy;

(src/thermophysicalModels/specie/include/forTabulated.H:47-65 instantiates
rhoTabulated only with hTabulatedThermo/eTabulatedThermo and
tabulatedTransport; basic/rhoFluidThermo/rhoFluidThermos.C is the only
basic thermo that includes it, so the type is heRhoThermo.)

The tables it reads, each a `Function2s::UniformTable`
(OpenFOAM/primitives/functions/Function2/UniformTable2/UniformTable2.C:39-41,
`low`, `high`, `values`; :45 refuses fewer than 2x2; :55-56 the first index
of `values` is pressure, the second temperature):

    equationOfState { rho   {low (p T); high (p T); values m n (...);} }
    thermodynamics  { hf; sf; hs {...} Cp {...} Cv {...} }   hTabulatedThermo.C:39-70
    transport       { mu {...} kappa {...} }                 tabulatedTransport.C:43-49

This module is pure data: the table shape, CSV / OpenFOAM-dictionary import
with its validation, and the CoreDB storage under the optional
`<material>/tabulated` element (foamflow.cfg.xsd). The writer lives in
foamflow/openfoam/constant/tabulated_thermo.py, the editor in
foamflow/view/setup/materials/tabulated_properties_widget.py.
"""

from __future__ import annotations

import csv
import io
import math
import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class TableProperty:
    key: str            # the v13 keyword (rho, hs, Cp, Cv, mu, kappa)
    block: str          # the mixture sub-dictionary that holds it
    label: str
    unit: str
    positive: bool      # values must be > 0 (a density, heat capacity, mu, kappa)


#: Every table the v13 combination reads, in the order the tutorials write them.
TABLE_PROPERTIES = (
    TableProperty('rho', 'equationOfState', 'Density ρ', 'kg/m³', True),
    TableProperty('hs', 'thermodynamics', 'Sensible enthalpy hs', 'J/kg', False),
    TableProperty('Cp', 'thermodynamics', 'Specific heat Cp', 'J/(kg·K)', True),
    TableProperty('Cv', 'thermodynamics', 'Specific heat Cv', 'J/(kg·K)', True),
    TableProperty('mu', 'transport', 'Dynamic viscosity μ', 'Pa·s', True),
    TableProperty('kappa', 'transport', 'Thermal conductivity κ', 'W/(m·K)', True),
)

TABLE_KEYS = tuple(p.key for p in TABLE_PROPERTIES)

#: thermoType of a tabulated fluid (forTabulated.H, rhoFluidThermos.C).
TABULATED_THERMO_TYPE = {
    'type': 'heRhoThermo',
    'mixture': 'pureMixture',
    'transport': 'tabulated',
    'thermo': 'hTabulated',
    'equationOfState': 'rhoTabulated',
    'specie': 'specie',
    'energy': 'sensibleEnthalpy',
}

#: Relative tolerance on the axis spacing. UniformTable stores only low, high
#: and the counts, so a non-uniform axis would be silently re-spaced.
UNIFORM_TOLERANCE = 1e-6

ELEMENT = 'tabulated'
NS = 'https://foamflow.org'


class TableError(ValueError):
    """A table that v13 would refuse or misread."""


@dataclass
class Table2D:
    """values[i][j] at pressure p_i and temperature T_j, uniform axes."""
    pLow: float
    pHigh: float
    TLow: float
    THigh: float
    values: list[list[str]] = field(default_factory=list)   # tokens, as entered

    @property
    def rows(self) -> int:
        return len(self.values)

    @property
    def columns(self) -> int:
        return len(self.values[0]) if self.values else 0

    def pAxis(self) -> list[float]:
        return _axis(self.pLow, self.pHigh, self.rows)

    def TAxis(self) -> list[float]:
        return _axis(self.TLow, self.THigh, self.columns)

    def floats(self) -> list[list[float]]:
        return [[float(v) for v in row] for row in self.values]

    def summary(self) -> str:
        return (f'{self.rows} x {self.columns}; p {_g(self.pLow)} .. {_g(self.pHigh)} Pa; '
                f'T {_g(self.TLow)} .. {_g(self.THigh)} K')


def _g(x: float) -> str:
    return f'{x:g}'


def _num(x: float) -> str:
    """Exact, shortest text: 3200000 not 3.2e+06, and no precision lost."""
    if float(x).is_integer() and abs(x) < 1e15:
        return str(int(x))
    return repr(float(x))


def _axis(low: float, high: float, n: int) -> list[float]:
    if n < 2:
        return [low]
    step = (high - low) / (n - 1)
    return [low + i * step for i in range(n)]


def _number(token: str, what: str) -> float:
    try:
        value = float(token)
    except (TypeError, ValueError):
        raise TableError(f'{what}: "{token}" is not a number') from None
    if not math.isfinite(value):
        raise TableError(f'{what}: "{token}" is not a finite number')
    return value


def _checkUniform(axis: list[float], name: str):
    if len(axis) < 2:
        raise TableError(f'the {name} axis needs at least 2 points (v13 UniformTable2.C:45)')
    step = (axis[-1] - axis[0]) / (len(axis) - 1)
    if step <= 0:
        raise TableError(f'the {name} axis must increase')
    for i, x in enumerate(axis):
        expected = axis[0] + i * step
        if abs(x - expected) > UNIFORM_TOLERANCE * max(abs(step), abs(expected)):
            raise TableError(
                f'the {name} axis is not uniformly spaced at point {i + 1} '
                f'({_g(x)}, expected {_g(expected)}); v13 UniformTable keeps only '
                f'the end points')


def validate(table: Table2D, prop: TableProperty | None = None) -> Table2D:
    """Raise TableError unless v13 reads the table as it is meant."""
    what = prop.label if prop else 'table'
    if table.rows < 2 or table.columns < 2:
        raise TableError(f'{what}: needs at least 2 x 2 values, got {table.rows} x {table.columns} '
                         f'(v13 UniformTable2.C:45)')
    for i, row in enumerate(table.values):
        if len(row) != table.columns:
            raise TableError(f'{what}: row {i + 1} has {len(row)} values, the first row has {table.columns}')
        for j, token in enumerate(row):
            value = _number(token, f'{what} row {i + 1} column {j + 1}')
            if prop and prop.positive and value <= 0:
                raise TableError(f'{what} row {i + 1} column {j + 1}: {token} must be positive')
    if not table.pHigh > table.pLow:
        raise TableError(f'{what}: the pressure range must increase')
    if not table.THigh > table.TLow:
        raise TableError(f'{what}: the temperature range must increase')
    if table.TLow <= 0:
        raise TableError(f'{what}: temperatures are absolute (K) and must be positive')
    return table


# ------------------------------------------------------------------ import

def parseCsv(text: str, prop: TableProperty | None = None) -> Table2D:
    """Read a grid with the T axis across the first row and p down the first column.

        p \\ T , 325 , 329 , ...
        2.2e6  , v   , v   , ...
        2.24e6 , v   , v   , ...

    The corner cell is ignored. Commas, semicolons, tabs or blanks separate the
    cells; blank lines and lines starting with # are skipped.
    """
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith('#')]
    if not lines:
        raise TableError('the file is empty')
    sample = '\n'.join(lines[:5])
    delimiter = None
    for d in (',', ';', '\t'):
        if d in sample:
            delimiter = d
            break
    rows = []
    if delimiter:
        for cells in csv.reader(io.StringIO('\n'.join(lines)), delimiter=delimiter):
            rows.append([c.strip() for c in cells])
    else:
        rows = [ln.split() for ln in lines]
    # trailing empty cells (a trailing delimiter) are not data
    rows = [r[:len(r) - next((k for k, c in enumerate(reversed(r)) if c), len(r))] for r in rows]
    if len(rows) < 3:
        raise TableError('needs a header row of temperatures and at least 2 pressure rows')
    T = [_number(c, f'temperature header column {j + 2}') for j, c in enumerate(rows[0][1:])]
    p, values = [], []
    for i, r in enumerate(rows[1:]):
        if not r:
            continue
        p.append(_number(r[0], f'pressure in row {i + 2}'))
        values.append(r[1:])
        if len(r) - 1 != len(T):
            raise TableError(f'row {i + 2} has {len(r) - 1} values for {len(T)} temperatures')
    _checkUniform(p, 'pressure')
    _checkUniform(T, 'temperature')
    for i, row in enumerate(values):
        for j, token in enumerate(row):
            _number(token, f'row {i + 2} column {j + 2}')
    return validate(Table2D(p[0], p[-1], T[0], T[-1], values), prop)


def toCsv(table: Table2D) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator='\n')
    writer.writerow(['p \\ T'] + [f'{t:.12g}' for t in table.TAxis()])
    for p, row in zip(table.pAxis(), table.values):
        writer.writerow([f'{p:.12g}'] + list(row))
    return out.getvalue()


_PAIR = re.compile(r'\(\s*([^\s()]+)\s+([^\s()]+)\s*\)')


def parseFoamTables(text: str) -> dict[str, Table2D]:
    """Every table in an OpenFOAM dictionary (e.g. tutorials/resources/thermoData/
    wallBoiling-vapour): `<key> { low (p T); high (p T); values m n ( (..) .. ); }`.
    hf / sf are read by parseFoamScalars."""
    text = re.sub(r'//[^\n]*', '', re.sub(r'/\*.*?\*/', '', text, flags=re.S))
    tables = {}
    for key in TABLE_KEYS:
        m = re.search(r'(?<![\w.])' + re.escape(key) + r'\s*\{', text)
        if not m:
            continue
        body = _braceBody(text, m.end() - 1)
        low = re.search(r'\blow\s*' + _PAIR.pattern, body)
        high = re.search(r'\bhigh\s*' + _PAIR.pattern, body)
        vals = re.search(r'\bvalues\s+(\d+)\s+(\d+)\s*\(', body)
        if not (low and high and vals):
            raise TableError(f'{key}: needs low, high and values')
        m_, n_ = int(vals.group(1)), int(vals.group(2))
        inner = _parenBody(body, vals.end() - 1)
        rows = [r.split() for r in re.findall(r'\(([^()]*)\)', inner)]
        prop = next(p for p in TABLE_PROPERTIES if p.key == key)
        if len(rows) != m_ or any(len(r) != n_ for r in rows):
            raise TableError(f'{prop.label}: values declares {m_} x {n_}, '
                             f'found {len(rows)} rows of {sorted({len(r) for r in rows})}')
        tables[key] = validate(Table2D(
            _number(low.group(1), f'{key} low p'), _number(high.group(1), f'{key} high p'),
            _number(low.group(2), f'{key} low T'), _number(high.group(2), f'{key} high T'),
            rows), prop)
    return tables


def parseFoamScalars(text: str) -> dict[str, str]:
    text = re.sub(r'//[^\n]*', '', re.sub(r'/\*.*?\*/', '', text, flags=re.S))
    out = {}
    for key, alias in (('hf', 'Hf'), ('sf', 'Sf')):
        m = re.search(r'(?<![\w.])(?:' + key + '|' + alias + r')\s+([^\s;]+)\s*;', text)
        if m:
            _number(m.group(1), key)
            out[key] = m.group(1)
    return out


def _braceBody(text: str, start: int) -> str:
    return _balanced(text, start, '{', '}')


def _parenBody(text: str, start: int) -> str:
    return _balanced(text, start, '(', ')')


def _balanced(text: str, start: int, opening: str, closing: str) -> str:
    depth = 0
    for i in range(start, len(text)):
        if text[i] == opening:
            depth += 1
        elif text[i] == closing:
            depth -= 1
            if depth == 0:
                return text[start + 1:i]
    raise TableError(f'unbalanced "{opening}"')


# ---------------------------------------------------------------- v13 text

def foamValues(table: Table2D, indent: str = '        ') -> str:
    """The `values` entry body: `m n ( (..) .. )` (RectangularMatrix ASCII form)."""
    rows = '\n'.join(f'{indent}    ( {" ".join(row)} )' for row in table.values)
    return f'{table.rows} {table.columns}\n{indent}(\n{rows}\n{indent})'


def foamTableDict(table: Table2D) -> dict:
    """The sub-dictionary v13 UniformTable2.C:39-41 reads."""
    return {
        'low': f'( {_num(table.pLow)} {_num(table.TLow)} )',
        'high': f'( {_num(table.pHigh)} {_num(table.THigh)} )',
        'values': foamValues(table),
    }


# ----------------------------------------------------------------- storage

@dataclass
class TabulatedThermo:
    enabled: bool = False
    hf: str = '0'
    sf: str = '0'
    tables: dict[str, Table2D] = field(default_factory=dict)

    def missing(self) -> list[str]:
        return [p.label for p in TABLE_PROPERTIES if p.key not in self.tables]

    def problem(self) -> str | None:
        """Why an enabled set cannot be written, or None."""
        if not self.enabled:
            return None
        if missing := self.missing():
            return 'Tabulated properties need every table; missing: ' + ', '.join(missing)
        for key, label in (('hf', 'hf'), ('sf', 'sf')):
            try:
                _number(getattr(self, key), label)
            except TableError as ex:
                return str(ex)
        for prop in TABLE_PROPERTIES:
            try:
                validate(self.tables[prop.key], prop)
            except TableError as ex:
                return str(ex)
        return None

    def toXml(self) -> str:
        parts = [f'<{ELEMENT} xmlns="{NS}">',
                 f'<enabled>{"true" if self.enabled else "false"}</enabled>',
                 f'<hf>{self.hf}</hf>', f'<sf>{self.sf}</sf>']
        for prop in TABLE_PROPERTIES:
            t = self.tables.get(prop.key)
            if t is None:
                continue
            flat = ' '.join(v for row in t.values for v in row)
            parts.append(f'<{prop.key}><low>{_num(t.pLow)} {_num(t.TLow)}</low>'
                         f'<high>{_num(t.pHigh)} {_num(t.THigh)}</high>'
                         f'<rows>{t.rows}</rows><columns>{t.columns}</columns>'
                         f'<values>{flat}</values></{prop.key}>')
        parts.append(f'</{ELEMENT}>')
        return ''.join(parts)


def load(db, materialXPath: str) -> TabulatedThermo:
    """The stored set; an absent element (every pre-existing project) is disabled."""
    base = f'{materialXPath}/{ELEMENT}'
    data = TabulatedThermo()
    if not db.exists(base):
        return data

    def _value(xp, default=''):
        return (db.getValue(xp) or default).strip() if db.exists(xp) else default

    data.enabled = _value(base + '/enabled', 'false') == 'true'
    data.hf = _value(base + '/hf', '0') or '0'
    data.sf = _value(base + '/sf', '0') or '0'
    for prop in TABLE_PROPERTIES:
        xp = f'{base}/{prop.key}'
        if not db.exists(xp):
            continue
        low = _value(xp + '/low').split()
        high = _value(xp + '/high').split()
        rows = int(_value(xp + '/rows', '0'))
        columns = int(_value(xp + '/columns', '0'))
        flat = _value(xp + '/values').split()
        if len(low) != 2 or len(high) != 2 or rows * columns != len(flat) or rows < 1:
            continue    # a damaged table is treated as missing; problem() names it
        data.tables[prop.key] = Table2D(
            float(low[0]), float(high[0]), float(low[1]), float(high[1]),
            [flat[i * columns:(i + 1) * columns] for i in range(rows)])
    return data


def store(db, materialXPath: str, data: TabulatedThermo):
    """Replace the stored set. A disabled set with no tables removes the element,
    so a material that never used tables keeps its old XML byte for byte."""
    base = f'{materialXPath}/{ELEMENT}'
    if db.exists(base):
        db.removeElement(base)
    if not data.enabled and not data.tables:
        return
    db.addElementFromString(materialXPath, data.toXml())


def isEnabled(db, materialXPath: str) -> bool:
    xp = f'{materialXPath}/{ELEMENT}/enabled'
    return db.exists(xp) and (db.getValue(xp) or '').strip() == 'true'


# ------------------------------------------- the Table specification (v70)
#
# Material library integration, 06_INTEGRATION_PLAN.md section 6 items 1, 2, 7.
# Density, specific heat and transport each carry a `table` specification
# (foamflow.cfg.xsd v70). It selects the same v13 combination as the
# `tabulated/enabled` switch above -- rhoTabulated + hTabulated + tabulated
# transport, the only one forTabulated.H:47-65 instantiates -- so the tables
# are read from the same `<material>/tabulated` element, and the switch is no
# longer needed to reach them. v13 has no instantiation that mixes a table with
# any other model (forTabulated.H composes all three slots together), so the
# three specifications are `table` together or not at all.

TABLE_SPEC = 'table'
SPEC_PATHS = (('density', 'Density'), ('specificHeat', 'Specific heat'), ('transport', 'Transport'))


def tableSpecs(db, materialXPath: str) -> dict[str, bool]:
    """Which of the three specifications are `table`."""
    out = {}
    for sub, _label in SPEC_PATHS:
        xp = f'{materialXPath}/{sub}/specification'
        out[sub] = db.exists(xp) and (db.getValue(xp) or '').strip() == TABLE_SPEC
    return out


def specProblem(specs: dict[str, bool]) -> str | None:
    """Why a mix of `table` and other specifications cannot be written, or None."""
    if not any(specs.values()) or all(specs.values()):
        return None
    on = [label for sub, label in SPEC_PATHS if specs.get(sub)]
    off = [label for sub, label in SPEC_PATHS if not specs.get(sub)]
    return (f'{", ".join(on)} is "Table" but {", ".join(off).lower()} is not. OpenFOAM v13 builds '
            f'tabulated properties only as one set (rhoTabulated, hTabulated and tabulated '
            f'transport, forTabulated.H), so choose Table for density, specific heat and '
            f'transport together, or for none of them.')


def selectsTables(db, materialXPath: str) -> bool:
    """True when the material is written from its tables: the switch is on, or
    every specification is `table`. A partial `table` set raises ValueError."""
    specs = tableSpecs(db, materialXPath)
    if (problem := specProblem(specs)) is not None:
        raise ValueError(problem)
    return all(specs.values()) or isEnabled(db, materialXPath)


# ------------------------------------------------------- the v13 margin rule
#
# UniformTable2.C checkRange: with ndx = (x - low)/dx and ix = label(ndx), v13
# stops with "out of range" when ndx < 0 or ix > m - 2. At x == high, ndx is
# m - 1, so the HIGH end is already fatal: a table is usable on
# low <= x < high, on both axes (pressure first, temperature second).

@dataclass(frozen=True)
class Window:
    pLow: float
    pHigh: float
    TLow: float
    THigh: float

    def admitsP(self, p: float) -> bool:
        return self.pLow <= p < self.pHigh

    def admitsT(self, T: float) -> bool:
        return self.TLow <= T < self.THigh

    def summary(self) -> str:
        return (f'p {_g(self.pLow)} <= p < {_g(self.pHigh)} Pa, '
                f'T {_g(self.TLow)} <= T < {_g(self.THigh)} K')


def window(data: TabulatedThermo) -> Window | None:
    """The (p, T) box every stored table can evaluate (their intersection), or
    None when there is no table or the boxes do not overlap."""
    tables = [t for t in data.tables.values()]
    if not tables:
        return None
    w = Window(max(t.pLow for t in tables), min(t.pHigh for t in tables),
               max(t.TLow for t in tables), min(t.THigh for t in tables))
    if not (w.pHigh > w.pLow and w.THigh > w.TLow):
        return None
    return w


def windowProblem(data: TabulatedThermo, pressures, temperatures, name: str = '') -> str | None:
    """Why v13 would stop on these case pressures [Pa, absolute] and
    temperatures [K], or None. Each value must satisfy low <= x < high."""
    who = f'{name}: ' if name else ''
    w = window(data)
    if w is None:
        if not data.tables:
            return None
        return (f'{who}the tables do not share a common pressure-temperature range, '
                f'so no state can be evaluated by all of them.')
    badP = sorted({float(p) for p in pressures if not w.admitsP(float(p))})
    badT = sorted({float(T) for T in temperatures if not w.admitsT(float(T))})
    if not badP and not badT:
        return None
    parts = []
    if badP:
        parts.append('pressure ' + ', '.join(f'{_g(p)} Pa' for p in badP))
    if badT:
        parts.append('temperature ' + ', '.join(f'{_g(T)} K' for T in badT))
    return (f'{who}the case sets {" and ".join(parts)}, outside the table range '
            f'{w.summary()}. OpenFOAM v13 stops at or beyond the upper bound of a table '
            f'(UniformTable2.C checkRange), so the tables need a margin above every '
            f'value the case reaches.')
