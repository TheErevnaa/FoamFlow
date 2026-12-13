# -*- coding: utf-8 -*-
"""GG-789, GG-795 (t187 pipeBend): the initial size distribution of a
population-balance phase.

v13 pipeBend ships
  system/populationBalanceSetPhaseSizeDistribution
    type populationBalanceSetSizeDistribution;
    libs ("libmultiphaseEulerFunctionObjects.so");
    phase particles;
    distribution { type multiFixedValue; Q 3;
                   file "constant/initialDistribution.particles"; }
  constant/initialDistribution.particles   a bare list of (d value) points
and its Allrun runs, before the solver,
  foamPostProcess -solver multiphaseEuler -func populationBalanceSetPhaseSizeDistribution

The function object sets the size-group fractions only from write() under
foamPostProcess (populationBalanceSetSizeDistribution.C:96-100 warns and does
nothing otherwise), reads `phase` or `populationBalance` (exactly one,
:60-75) and builds the distribution with distribution::New, which requires Q
(distribution.C:85). Without it every size-group fraction starts at the
default value, so the distribution is never initialised.

Authored in Multiphase > Pop. Balance as
  populationBalance/initialDistribution/{phase, Q, points}
`points` one "d value" pair per line. Nothing is written when it is absent.
"""
from pathlib import Path

from foamflow.coredb.coredb import CoreDB
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.file_system import FileSystem
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

FUNC_NAME = 'populationBalanceSetPhaseSizeDistribution'


def _xpath(rname: str) -> str:
    return (RegionDB.getXPath(rname)
            + '/phaseInteractions/interactionModels/eulerEuler/populationBalance/initialDistribution')


def _text(db, xp: str) -> str:
    return (db.getValue(xp) or '').strip() if db.exists(xp) else ''


def parsePoints(text: str) -> list:
    """`d value` pairs, one per line; parentheses and commas are tolerated."""
    out = []
    for line in (text or '').splitlines():
        parts = line.replace('(', ' ').replace(')', ' ').replace(',', ' ').split()
        if len(parts) >= 2:
            out.append((parts[0], parts[1]))
    return out


def initialDistribution(rname: str, db=None):
    """(phase, Q, points) when authored, else None."""
    from foamflow.coredb.region_db import RegionDB
    db = db or CoreDB()
    # Only for an Euler case with the population balance on (the rule
    # phase_properties_euler.py and fv_solution.py apply).
    try:
        if (not RegionDB.isPopulationBalanceOn(rname, db)
                or not RegionDB.isEulerEulerRegion(rname, db)):
            return None
        base = _xpath(rname)
        phase = _text(db, base + '/phase')
        points = parsePoints(_text(db, base + '/points'))
    except (LookupError, ValueError, TypeError, AttributeError):
        return None
    if not isinstance(phase, str) or not phase or not points:
        return None
    return phase, _text(db, base + '/Q') or '3', points


def postProcessArgs(rname: str) -> list:
    """The pre-solver command, or [] when no distribution is authored."""
    if initialDistribution(rname) is None:
        return []
    args = ['foamPostProcess', '-solver', 'multiphaseEuler', '-func', FUNC_NAME]
    if rname:
        args += ['-region', rname]
    return args


class PopulationBalanceSetSizeDistribution(DictionaryFile):
    def __init__(self, rname: str):
        super().__init__(FileSystem.caseRoot(), self.systemLocation(rname), FUNC_NAME)
        self._rname = rname
        self._points = None
        self._phase = None

    def _distributionLocation(self) -> Path:
        return self.constantLocation(self._rname) / f'initialDistribution.{self._phase}'

    def build(self):
        if self._data is not None:
            return self
        found = initialDistribution(self._rname)
        if found is None:
            return self
        self._phase, q, self._points = found
        self._data = {
            'type': 'populationBalanceSetSizeDistribution',
            'libs': ['"libmultiphaseEulerFunctionObjects.so"'],
            'phase': self._phase,
            'distribution': {
                'type': 'multiFixedValue',
                'Q': q,
                'file': f'"{self._distributionLocation().as_posix()}"',
            },
            'writeControl': 'writeTime',
        }
        return self

    def distributionText(self) -> str:
        """constant/initialDistribution.<phase>: a bare list, as pipeBend's."""
        return '(\n' + ''.join(f'    ({d} {v})\n' for d, v in self._points or []) + ')\n'

    def write(self):
        super().write()
        if self._data and self._points:
            path = self._casePath / self._distributionLocation()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(self.distributionText(), encoding='utf-8')
