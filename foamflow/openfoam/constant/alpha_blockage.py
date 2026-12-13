# -*- coding: utf-8 -*-
"""constant/alpha.<volumePhase> for the v13 volumeBlockage fvModel.

GG-235 / GG-262 (incompressibleFluid/blockedChannel, fluid/blockedChannel).
v13 volumeBlockage.C:68-86 constructs ``alpha.<volumePhase>`` from
``mesh().time().constant()`` with IOobject::MUST_READ, so a case whose
fvModels lists a blockage and has no such file aborts at construction
("cannot find file constant/alpha.volume"). The tutorials make the file with a
coded function object (system/generateAlphas). The GUI authors it per cell
zone instead: each Cell Zone Condition with a blockage of phase P stores the
blocked fraction of its cells' volume, and this writer composes one
volScalarField per phase -- the region-wide zone ("All") as the uniform base,
named cell zones on top of it, cell labels read from
constant/<region>/polyMesh/cellZones.
"""
import logging
import re

from foamflow.coredb.cell_zone_db import CellZoneDB
from foamflow.openfoam.boundary_conditions.generic_field import GenericScalarField
from foamflow.openfoam.file_system import FileSystem

logger = logging.getLogger(__name__)


def blockagePhaseFractions(db, rname) -> dict:
    """{phase: [(zone name, fraction), ...]} for every enabled blockage."""
    out = {}
    for czid, czname in db.getCellZones(rname):
        for b in CellZoneDB.getConstantFvModels(czid, db)['volumeBlockages']:
            try:
                fraction = float(b.get('volumeFraction') or 0)
            except (TypeError, ValueError):
                fraction = 0.0
            out.setdefault(b['volumePhase'], []).append((czname, fraction))
    return out


def _polyMeshDir(rname):
    sub = 'polyMesh' if not rname else f'{rname}/polyMesh'
    return FileSystem.caseRoot() / 'constant' / sub


def _text(path):
    data = path.read_bytes()
    if b'format' in data[:2000] and re.search(rb'format\s+binary\s*;', data[:2000]):
        raise ValueError(f'{path} is binary; the blocked volume fraction of a named cell '
                         'zone needs an ASCII mesh (foamFormatConvert).')
    return data.decode('utf-8', 'replace')


def _nCells(rname) -> int:
    m = re.search(r'nCells:\s*(\d+)', _text(_polyMeshDir(rname) / 'owner')[:4000])
    if not m:
        raise ValueError(f'constant/{rname or ""}/polyMesh/owner carries no nCells note.')
    return int(m.group(1))


def zoneCells(rname, zone) -> list:
    """Cell labels of `zone` from an ASCII polyMesh/cellZones."""
    text = _text(_polyMeshDir(rname) / 'cellZones')
    m = re.search(r'(?m)^\s*' + re.escape(zone) + r'\s*\{', text)
    if not m:
        raise ValueError(f'cell zone {zone!r} is not in polyMesh/cellZones.')
    block = text[m.end():]
    lm = re.search(r'cellLabels\s+List<label>\s*(\d+)\s*(\(|\{)', block)
    if not lm:
        raise ValueError(f'cell zone {zone!r} has no cellLabels list.')
    n = int(lm.group(1))
    if lm.group(2) == '{':   # uniform list: n copies of one label
        value = int(re.match(r'\s*(-?\d+)', block[lm.end():]).group(1))
        return [value] * n
    body = block[lm.end():block.index(')', lm.end())]
    cells = [int(x) for x in body.split()]
    if len(cells) != n:
        raise ValueError(f'cell zone {zone!r}: {len(cells)} labels read, {n} declared.')
    return cells


class AlphaBlockage(GenericScalarField):
    """constant/<region>/alpha.<phase>: every non-constraint patch calculated,
    as the tutorials' generateAlphas writes it."""

    def __init__(self, region, phase: str, zones):
        super().__init__(region, '0', None, f'alpha.{phase}', '[0 0 0 0 0 0 0]',
                         all_calculated=True)
        self._header['location'] = self.constantLocation(region.rname).as_posix()  # FF-0892
        self._zones = zones

    def internalField(self):
        base = 0.0
        named = []
        for zone, fraction in self._zones:
            if CellZoneDB.isRegion(zone):
                base = fraction
            else:
                named.append((zone, fraction))
        named = [(z, f) for z, f in named if f != base]
        if not named:
            return ('uniform', base)
        from PyFoam.Basics.DataStructures import Unparsed
        values = [base] * _nCells(self._region.rname)
        for zone, fraction in named:
            for c in zoneCells(self._region.rname, zone):
                values[c] = fraction
        return Unparsed('nonuniform List<scalar> %d\n(\n%s\n)'
                        % (len(values), '\n'.join(repr(v) for v in values)))

    def build0(self):
        super().build0()
        self._data['internalField'] = self.internalField()
        return self


def alphaBlockageFiles(db, region) -> list:
    return [AlphaBlockage(region, phase, zones)
            for phase, zones in sorted(blockagePhaseFractions(db, region.rname).items())]
