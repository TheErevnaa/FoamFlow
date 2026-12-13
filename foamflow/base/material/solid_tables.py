# -*- coding: utf-8 -*-
"""Temperature tables of a solid material (plan 06, section 6.3 / 6.4).

v13 builds a type-based solid (heSolidThermo) over rhoConst only, with the
thermo in {eConst, ePolynomial, ePower, eIcoTabulated} and the transport in
{constIsoSolid, constAnisoSolid, exponentialSolid, polynomialSolid,
tabulatedSolid} (src/thermophysicalModels/solidThermo/solidSpecie/include/
forSolids.H:40-73). The on-demand template has the same slots
(etc/codeTemplates/dynamicCode/solidThermo:36-56), so nothing else can be
compiled either: in particular there is no solid janaf.

A FoamFlow TABLE specification on a solid is therefore written as

    specific heat  -> thermo eIcoTabulated;   thermodynamics { hf; sf; Cv { values ((T Cv) ...); } }
    conductivity   -> transport tabulatedSolid; transport { kappa { values ((T kappa) ...); } }

(eIcoTabulatedThermo.C:36-60, tabulatedSolidTransport.C:36-46). Both tables
are Function1s::NonUniformTable (NonUniformTable1.C): at least two rows
(:58-64), increasing temperature (the jump table at :66-84 assumes it), and a
temperature outside [first, last] is fatal at run time (NonUniformTable1I.H,
index()). The Cv table is an integratedNonUniformTable, whose constructor
evaluates the integral at Tstd = 298.15 K (integratedNonUniformTable1.C:43-72),
so the Cv table must span 298.15 K or the solver stops at thermo construction.

Storage (foamflow.cfg.xsd, type temperatureTableType):
    <material>/specificHeat/table/row/{t,v}
    <material>/transport/thermalConductivityTable/row/{t,v}

Pure: json/xml free, no Qt; the writer is
foamflow/openfoam/constant/material_extras.py (applySolidTables), the editor
foamflow/view/setup/materials/solid_tables_widget.py.
"""

from __future__ import annotations

import math
import re

#: specie/thermo/thermo/thermo.H Tstd (constants: standard temperature).
TSTD = 298.15

CV_TABLE = '/specificHeat/table'
KAPPA_TABLE = '/transport/thermalConductivityTable'

NS = 'https://foamflow.org'


class SolidTableError(ValueError):
    """A table v13 would refuse, or one it would misread."""


def _g(x: float) -> str:
    return f'{x:g}'


def parseRows(text: str) -> list[tuple[float, float]]:
    """``"T v"`` per line (space, tab, comma or ``;`` separated; ``#`` comments;
    the OpenFOAM ``(T v)`` spelling is accepted too) -> [(T, v), ...].

    Raises SolidTableError on a line that is not two numbers.
    """
    rows = []
    body = text.replace('(', '\n').replace(')', '\n')
    for n, raw in enumerate(body.splitlines(), 1):
        line = raw.split('#', 1)[0].strip()
        if not line:
            continue
        parts = [p for p in re.split(r'[\s,;]+', line) if p]
        if len(parts) != 2:
            raise SolidTableError(
                f"'{raw.strip()}' is not a 'temperature value' pair.")
        try:
            rows.append((float(parts[0]), float(parts[1])))
        except ValueError:
            raise SolidTableError(
                f"'{raw.strip()}' is not a 'temperature value' pair of numbers.") from None
    return rows


def formatRows(rows) -> str:
    """The editor text of ``rows`` (one ``T v`` pair per line)."""
    return '\n'.join(f'{t} {v}' for t, v in rows)


def problems(rows, label: str, spanTstd: bool = False) -> list[str]:
    """Every reason v13 would refuse this table, as sentences ([] = writable).

    ``spanTstd`` is the eIcoTabulated Cv rule: the table must contain 298.15 K.
    """
    out = []
    try:
        pairs = [(float(t), float(v)) for t, v in rows]
    except (TypeError, ValueError):
        return [f'The {label} table holds a value that is not a number.']
    if len(pairs) < 2:
        return [f'The {label} table needs at least two rows (OpenFOAM refuses a '
                f'table with fewer than 2 entries).']
    if not all(math.isfinite(t) and math.isfinite(v) for t, v in pairs):
        out.append(f'The {label} table holds a value that is not finite.')
    if any(t <= 0 for t, _ in pairs):
        out.append(f'The {label} table has a temperature at or below 0 K.')
    if any(b[0] <= a[0] for a, b in zip(pairs, pairs[1:])):
        out.append(f'The temperatures of the {label} table must strictly increase '
                   f'from row to row.')
    if any(v <= 0 for _, v in pairs):
        out.append(f'Every {label} value must be greater than zero.')
    if spanTstd and not out and not (pairs[0][0] <= TSTD <= pairs[-1][0]):
        out.append(f'The {label} table runs from {_g(pairs[0][0])} K to '
                   f'{_g(pairs[-1][0])} K; OpenFOAM integrates it from the '
                   f'standard temperature {TSTD} K, so the table must include '
                   f'{TSTD} K.')
    return out


def check(rows, label: str, spanTstd: bool = False) -> None:
    """Raise SolidTableError with every problem of ``rows`` (see problems())."""
    found = problems(rows, label, spanTstd)
    if found:
        raise SolidTableError(' '.join(found))


def foamValues(rows) -> str:
    """The NonUniformTable ``values`` entry: ``((T v) (T v) ...)``."""
    return '(' + ' '.join(f'({t} {v})' for t, v in rows) + ')'


# ------------------------------------------------------------------ CoreDB

def readRows(db, xpath: str) -> list[tuple[str, str]]:
    """The rows stored under ``xpath`` (a temperatureTableType element), as
    the stored text; [] when the element is absent."""
    import foamflow.coredb.libdb as xml
    try:
        if not db.exists(xpath):
            return []
        return [(xml.getText(r, 't'), xml.getText(r, 'v')) for r in db.getElements(xpath + '/row')]
    except (LookupError, TypeError, ValueError):
        return []


def writeRows(db, materialXPath: str, sub: str, rows) -> None:
    """Replace the table ``materialXPath + sub`` (CV_TABLE or KAPPA_TABLE)
    with ``rows``. ``db`` must be inside a ``with coredb.CoreDB()``
    transaction; the parent (specificHeat / transport) always exists."""
    xpath = materialXPath + sub
    parent, name = xpath.rsplit('/', 1)
    if db.exists(xpath):
        db.removeElement(xpath)
    body = ''.join(f'<row><t>{float(t)!r}</t><v>{float(v)!r}</v></row>' for t, v in rows)
    db.addElementFromString(parent, f'<{name} xmlns="{NS}">{body}</{name}>')
