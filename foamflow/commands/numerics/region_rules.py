# -*- coding: utf-8 -*-
"""Rules of the Per-Region Numerics dialog
(``solution/numerical_conditions/region_numerics_dialog.py``, work package
S4-2; GG-208, GG-209, GG-249, GG-313), as plain functions. The dialog and the
operations (``region_ops.py``) call the same functions.

One row per region: its ddt default, its energy relaxation factor (editable
only when the region solves an energy equation), its non-orthogonal
correction (the film region only until GW.7 PF-39, every region
since) and its nNonOrthogonalCorrectors. OK checks the rows in region order
and stops at the first refusal; otherwise every region's ``numerics`` element
is removed and, when the row sets anything, added again (blank = the case
setting).
"""
from __future__ import annotations

import logging
from xml.sax.saxutils import escape

from ..inputs import _steps

# DFX-A5: the phase-lookup warning is logged under the dialog's name.
logger = logging.getLogger('foamflow.view.solution.numerical_conditions.region_numerics_dialog')

DDT_LABELS = {
    '': 'Case setting',
    'steadyState': 'Steady state (steadyState)',
    'Euler': 'First order implicit (Euler)',
    'backward': 'Second order implicit (backward)',
}
# GG-249: the film region's labels (laplacian `Gauss linear <c>` + snGrad `<c>`).
CORRECTION_LABELS = {
    '': 'Default (corrected)',
    'corrected': 'corrected',
    'orthogonal': 'orthogonal (flat film)',
    'uncorrected': 'uncorrected (curved film)',
}
RELAX_REFUSED = 'The energy relaxation factor of region "{0}" must be greater than 0 and at most 1.'
NON_ORTH_REFUSED = ('Non-orthogonal correctors of region "{0}" must be a whole number from 0 to 10, or blank '
                    'to use the case setting.')
LABEL = 'Per-region numerics ({0})'


def solves_energy(rname) -> bool:
    """True when the region has an h/e equation: a solid region, or the energy model on."""
    try:
        from foamflow.coredb.models_db import ModelsDB
        from foamflow.coredb.region_db import RegionDB
        from foamflow.base.material.material import Phase
        try:
            if rname and RegionDB.getPhase(rname) == Phase.SOLID:
                return True
        except Exception:   # DFX-A5: phase unknown: keep the energy relaxation (a solid always solves e)
            logger.warning('region %s: phase lookup failed; energy relaxation stays enabled', rname,
                           exc_info=True)
            return True
        return bool(ModelsDB.isEnergyModelOn())
    except Exception:
        return True


def is_film_region(rname) -> bool:
    try:
        from foamflow.coredb.models_db import ModelsDB
        return bool(ModelsDB.isFilmRegion(rname))
    except Exception:
        return False


def stored_non_orth(rname, db=None) -> str:
    """The stored nNonOrthogonalCorrectors text as the box shows it (stripped, unchecked)."""
    try:
        from foamflow.coredb import coredb
        from foamflow.coredb.region_db import RegionDB
        return ((db or coredb.CoreDB()).getValue(
            f'{RegionDB.getXPath(rname)}/numerics/nNonOrthogonalCorrectors') or '').strip()
    except Exception:
        return ''


def non_orth_count(text):
    """AG SO-1: '' for blank, the integer 0..10 as plain digits, None if unusable.

    fv_solution.py writes a region's nNonOrthogonalCorrectors only when the
    stored text is digits in 0..10; anything else would be saved and ignored.
    """
    text = (text or '').strip()
    if not text:
        return ''
    if not (text.isascii() and text.isdigit()) or int(text) > 10:
        return None
    return str(int(text))


def read(db) -> list:
    """The rows as the dialog opens them, in region order."""
    from foamflow.openfoam.system import region_numerics
    out = []
    for rname, ddt, relax, correction in region_numerics.regionsWithNumerics(db):
        out.append({'region': rname, 'ddt': ddt if ddt in DDT_LABELS else '', 'energy_relaxation': relax or '',
                    'energy_relaxation_enabled': solves_energy(rname),
                    'sn_grad': correction if correction in CORRECTION_LABELS else '',
                    'sn_grad_enabled': True,  # GW.7 PF-39: every region solves a laplacian
                    'non_orthogonal_correctors': stored_non_orth(rname, db)})
    return out


def refusal(row):
    """The first check OK fails for ``row`` ('energy_relaxation' or
    'non_orthogonal_correctors'), or None."""
    from foamflow.openfoam.system import region_numerics
    relax = (row.get('energy_relaxation') or '').strip()
    if relax and not region_numerics.validFactor(relax):
        return 'energy_relaxation'
    if non_orth_count(row.get('non_orthogonal_correctors')) is None:
        return 'non_orthogonal_correctors'
    return None


def stored(row) -> dict:
    """What OK stores for a row that passed ``refusal`` (``sn_grad`` is what the
    caller read off an enabled combo, '' otherwise)."""
    return {'region': row['region'], 'ddt': row.get('ddt') or '',
            'energy_relaxation': (row.get('energy_relaxation') or '').strip(), 'sn_grad': row.get('sn_grad') or '',
            'non_orthogonal_correctors': non_orth_count(row.get('non_orthogonal_correctors'))}


def _own_linear_solvers(rname) -> str:
    """The linear solvers the region states itself (Linear Solvers dialog), kept by this dialog's OK: they are
    stored in the same ``numerics`` element and are no row here."""
    from foamflow.coredb import coredb
    from .region_linear_solver_rules import stored_xml
    return stored_xml(coredb.CoreDB(), rname) if coredb.loaded() else ''


def steps(rows, label=LABEL.format) -> list:
    """OK's writes for the ``stored`` rows: per region, remove ``numerics`` and
    add it again when the row sets anything; ``label(region)`` names the add."""
    from foamflow.coredb.region_db import RegionDB
    out = []
    for r in rows:
        xpath = RegionDB.getXPath(r['region'])
        out.append(_steps.remove(xpath + '/numerics'))
        children = ''
        if r['ddt']:
            children += f'<ddtScheme>{escape(r["ddt"])}</ddtScheme>'
        if r['energy_relaxation']:
            children += f'<energyRelaxation>{escape(r["energy_relaxation"])}</energyRelaxation>'
        if r['sn_grad']:
            children += f'<snGradScheme>{escape(r["sn_grad"])}</snGradScheme>'
        if r['non_orthogonal_correctors']:
            children += f'<nNonOrthogonalCorrectors>{escape(r["non_orthogonal_correctors"])}</nNonOrthogonalCorrectors>'
        children += _own_linear_solvers(r['region'])
        if children:
            out.append(_steps.add(xpath, f'<numerics xmlns="https://foamflow.org">{children}</numerics>',
                                  label(r['region'])))
    return out


__all__ = ['DDT_LABELS', 'CORRECTION_LABELS', 'RELAX_REFUSED', 'NON_ORTH_REFUSED', 'LABEL', 'solves_energy',
           'is_film_region', 'stored_non_orth', 'non_orth_count', 'read', 'refusal', 'stored', 'steps']


# FF-0370: OpenFOAM 13 runs an energy (equation) factor of 0 -- no relaxation
# (fvMatrix.C:601-606) -- so the store takes [0, 1] (region_numerics.validFactor).
RELAX_REFUSED = 'The energy relaxation factor of region "{0}" must be a number from 0 to 1.'

# Section 4 of F4S3: OpenFOAM 13 has no bound on nNonOrthogonalCorrectors
# (nonOrthogonalSolutionControl.C:47-48, lookupOrDefault<label>("nNonOrthogonalCorrectors", 0)).
# It stops only on a value that is not a whole number (the label read). A negative
# count runs but never enters the corrector loop (correctNonOrthogonal,
# nonOrthogonalSolutionControl.C:84-96: corrNonOrth_ 0 > nCorrNonOrth_ ends it at once),
# so the pressure equation is not solved: accepted with a warning.
NON_ORTH_REFUSED = ('Non-orthogonal correctors of region "{0}" must be a whole number, or blank '
                    'to use the case setting.')
NON_ORTH_NEGATIVE = ('Non-orthogonal correctors of region "{0}" is {1}: OpenFOAM 13 then never enters the '
                     'non-orthogonal corrector loop, so the pressure equation is not solved. Enter 0 or more '
                     'to solve it.')
_non_orth_count_0_to_10 = non_orth_count


def non_orth_count(text):
    """'' for blank, the whole number as plain digits (a sign kept), None if v13
    cannot read it as a label."""
    import re
    text = (text or '').strip()
    if not text:
        return ''
    if not (text.isascii() and re.fullmatch(r'[+-]?[0-9]+', text)):
        return None
    return str(int(text))


non_orth_count.__wrapped__ = _non_orth_count_0_to_10


def non_orth_warnings(rows) -> list:
    """The warning of each stored row whose count is negative."""
    out = []
    for r in rows:
        count = r.get('non_orthogonal_correctors') or ''
        if count and int(count) < 0:
            out.append(NON_ORTH_NEGATIVE.format(r['region'], count))
    return out


__all__ = __all__ + ['NON_ORTH_NEGATIVE', 'non_orth_warnings']


# GW.7 PF-39: the correction combo of a solid or fluid region (openfoam/system/region_numerics.applySnGradScheme);
# the film region keeps CORRECTION_LABELS, whose blank is the film writer's `corrected`.
REGION_CORRECTION_LABELS = {'': 'Case setting', 'corrected': 'corrected', 'orthogonal': 'orthogonal',
                            'uncorrected': 'uncorrected'}
CORRECTION_TIP = ('Non-orthogonal correction of the laplacian and surface-normal gradient schemes of this region. '
                  'It takes the place of the case-wide default, also of a default row in Advanced Schemes. '
                  'An Advanced Schemes row for one field wins over this choice.')
FILM_CORRECTION_TIP = 'Non-orthogonal correction of the laplacian and surface-normal gradient schemes of the film.'


def correction_labels(rname) -> dict:
    return CORRECTION_LABELS if is_film_region(rname) else REGION_CORRECTION_LABELS


__all__ = __all__ + ['REGION_CORRECTION_LABELS', 'CORRECTION_TIP', 'FILM_CORRECTION_TIP', 'correction_labels']
