#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Per-region numerics overrides for multi-region cases (GG-208, GG-209).

v13 reads `ddtSchemes` and `relaxationFactors` from each region's own
system/<region>/fvSchemes and fvSolution, and the CHT tutorials differ by
region: multiRegion/CHT/reverseBurner writes `ddtSchemes { default Euler; }`
for `gas` but `default steadyState` for `solid`, and relaxes the solid's
energy with `relaxationFactors { equations { e 0.7; } }`. The GUI kept one
case-wide time scheme and one energy factor (a solid was always written 1).

A region may carry an optional `<numerics>` element (foamflow.cfg.xsd, region
sequence, after `baffleWorkflow`):

  * `ddtScheme`        -- '' | steadyState | Euler | backward
  * `energyRelaxation` -- '' or a factor in [0, 1]
  * `snGradScheme`     -- '' | corrected | orthogonal | uncorrected (GG-249,
                          every region since GW.7 PF-39)

Absent or empty means "the case-wide setting", so a project that never sets
one writes exactly what it wrote before. Local Euler is not offered per region:
it is a case-wide pseudo-transient march whose rDeltaT controls fvSolution
writes for the whole case, and solid/film regions already decline it
(fv_schemes._solidDdtSchemes, FF-0165).
"""
import logging

from foamflow.coredb.region_db import RegionDB

logger = logging.getLogger(__name__)

DDT_SCHEMES = ('steadyState', 'Euler', 'backward')

# GG-249: the film region's non-orthogonal correction, written as
# `laplacianSchemes { default Gauss linear <c>; }` and `snGradSchemes
# { default <c>; }`. v13 film tutorials use `orthogonal` on flat panels
# (isothermalFilm/rivuletPanel, multiRegion/film/{rivuletPanel,rivuletBox,
# VoFToFilm}) and `uncorrected` on curved films (multiRegion/film/{cylinder,
# cylinderDripping,cylinderVoF,hotBoxes,splashPanel}). '' keeps `corrected`,
# what the film writer wrote before.
SNGRAD_SCHEMES = ('corrected', 'orthogonal', 'uncorrected')

# The energy equation keys relaxationFactors.equations carries (fv_solution.py
# `relaxationFactors` literal). The Final entries are left alone: v13
# fvMatrix::relax() consults `<name>Final` on the final PIMPLE corrector
# (fvMatrix.C:583), and reverseBurner's solid relaxes only `e`, so its final
# sweep is unrelaxed -- the `eFinal 1` the writer already emits.
_ENERGY_KEYS = ('h', 'e', r'"h(|\..*)"', r'"e(|\..*)"')


def _value(rname, leaf, db=None) -> str:
    if db is None:  # the writers pass their CoreDBReader; this is the same tree
        from foamflow.coredb.coredb_reader import CoreDBReader
        db = CoreDBReader()
    try:
        return (db.getValue(f'{RegionDB.getXPath(rname)}/numerics/{leaf}') or '').strip()
    except (LookupError, ValueError, TypeError, AttributeError):
        return ''


def ddtScheme(rname, db=None) -> str:
    """The region's own ddt default, or '' to follow the case."""
    value = _value(rname or '', 'ddtScheme', db)
    return value if value in DDT_SCHEMES else ''


def energyRelaxation(rname, db=None) -> str:
    """The region's own energy relaxation factor, or '' to follow the case."""
    value = _value(rname or '', 'energyRelaxation', db)
    return value if validFactor(value) else ''


def snGradScheme(rname, db=None) -> str:
    """The region's own non-orthogonal correction, or ''."""
    value = _value(rname or '', 'snGradScheme', db)
    return value if value in SNGRAD_SCHEMES else ''


def validFactor(text) -> bool:
    try:
        return 0.0 < float(text) <= 1.0
    except (TypeError, ValueError):
        return False


def applyDdtScheme(schemes):
    """fvSchemes hook: a region's own ddt default wins over the case-wide one."""
    scheme = ddtScheme(schemes._rname, getattr(schemes, '_db', None))
    if not scheme:
        return
    ddt = schemes._data.get('ddtSchemes')
    if isinstance(ddt, dict):  # FA-RL7-2: every generator builds a dict
        ddt['default'] = scheme


def applyEnergyRelaxation(solution, relaxationFactors):
    """fvSolution hook: a region's own energy factor (non-Final keys only)."""
    factor = energyRelaxation(solution._rname, getattr(solution, '_db', None))
    if not factor:
        return
    equations = relaxationFactors.setdefault('equations', {})
    for key in _ENERGY_KEYS:
        equations[key] = factor


def regionsWithNumerics(db):
    """[(rname, ddtScheme, energyRelaxation, snGradScheme)] for every region."""
    return [(r, ddtScheme(r, db), energyRelaxation(r, db), snGradScheme(r, db))
            for r in db.getRegions()]


_validFactorAboveZero = validFactor


def validFactor(text) -> bool:
    """FF-0370: a factor in [0, 1]. OpenFOAM 13 runs 0: an equation factor of 0 is no
    relaxation (fvMatrix.C:601-606, relax(alpha) returns for alpha <= 0); the region's
    energy factor is an equation factor (applyEnergyRelaxation)."""
    try:
        return 0.0 <= float(text) <= 1.0
    except (TypeError, ValueError):
        return False


validFactor.__wrapped__ = _validFactorAboveZero


# ---- GW.7 PF-39: the non-orthogonal correction of a solid or fluid region ----------------------------------------
# The correction is the snGrad scheme at the end of `Gauss <interpolation> <snGrad>` (laplacianScheme.H:111-127) and
# the snGradSchemes entry itself. The names are the v13 ones (finiteVolume/finiteVolume/snGradSchemes).
_SNGRAD_NAMES = ('corrected', 'uncorrected', 'orthogonal', 'limited', 'faceCorrected', 'linearFit', 'quadraticFit',
                 'CentredFit', 'phaseStabilised')


def _withCorrection(scheme, correction: str):
    """``scheme`` (`Gauss linear limited corrected 0.33`) with ``correction`` as its snGrad part."""
    words = str(scheme).split()
    at = next((i for i, word in enumerate(words) if i and word in _SNGRAD_NAMES), None)
    return scheme if at is None else ' '.join(words[:at] + [correction])


def applySnGradScheme(schemes, authored):
    """fvSchemes hook: the region's own correction in its laplacian and snGrad entries. ``authored`` holds the
    (section, key) of the Advanced Schemes rows: a row for one field keeps its own correction; the case-wide
    default rows give way, as the ddt row does (applyDdtScheme). The film writer sets its own (GG-249)."""
    correction = snGradScheme(schemes._rname, getattr(schemes, '_db', None))
    if not correction:
        return
    laplacian, snGrad = (schemes._data.get(section) for section in ('laplacianSchemes', 'snGradSchemes'))
    for key in (laplacian if isinstance(laplacian, dict) else ()):
        if key == 'default' or ('laplacianSchemes', key) not in authored:
            laplacian[key] = _withCorrection(laplacian[key], correction)
    for key in (snGrad if isinstance(snGrad, dict) else ()):
        if key == 'default' or ('snGradSchemes', key) not in authored:
            snGrad[key] = correction
