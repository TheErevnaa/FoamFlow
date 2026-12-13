# -*- coding: utf-8 -*-
"""Rules of the Advanced Scheme Overrides dialog
(``solution/numerical_conditions/scheme_overrides_dialog.py``, work package
S4-2), as plain functions. The dialog and the operations (``scheme_ops.py``)
call the same functions.

The dialog edits the whole table (family, term, scheme per row) and OK
replaces the stored ``numericalConditions/schemeOverrides`` block: a row is
kept when it has a family and a term and either a scheme or is a bare word
(``fluxRequired`` with a term other than ``default``, ``cache`` with a term
other than ``active``); term and scheme are stripped. OK then asks the two
FF-0103 questions with the rows it proposes (alpha ddt, steady ddt) and
refuses with the answer when one says there is a conflict; otherwise the old
block goes and a new one is added when a row is kept (kept rows keep their
order, duplicates included).
"""
from __future__ import annotations

from xml.sax.saxutils import escape, quoteattr

from ..inputs import _steps

# value -> caption of the family combo, in the order the dialog offers them
FAMILIES = {
    'div': 'div',
    'grad': 'grad',
    'laplacian': 'laplacian',
    'snGrad': 'snGrad',
    'interpolation': 'interpolation',
    'ddt': 'ddt',
    'd2dt2': 'd2dt2',
    'wallDist': 'wallDist',
    'fluxRequired': 'fluxRequired',
    'cache': 'cache (fvSolution)',
}
LABEL = 'Scheme overrides'
CONFLICT_TITLE = 'Unsupported Combination'


def shown_family(family) -> str:
    """The family combo shows a stored family it does not know as the first one."""
    return family if family in FAMILIES else next(iter(FAMILIES))


def read(db) -> list:
    """The stored overrides as the table shows them, in order."""
    from foamflow.coredb.numerical_db import NumericalDB
    return [{'family': shown_family(o['family']), 'key': o['key'], 'scheme': o['scheme']}
            for o in NumericalDB.iterSchemeOverrides(db)]


def kept(rows) -> list:
    """The rows OK stores, as ``(family, key, scheme)``: term and scheme stripped; a row with no family or no
    term is dropped, and so is one with no scheme unless it is a bare word (BFS-085, GAP-V01-81)."""
    out = []
    for r in rows:
        family = r.get('family')
        key = (r.get('key') or '').strip()
        scheme = (r.get('scheme') or '').strip()
        # BFS-085: `p ;` in fluxRequired is a bare word, so the scheme may be empty.
        if family and key and (scheme or (family == 'fluxRequired' and key != 'default')
                               or (family == 'cache' and key != 'active')):  # GAP-V01-81: cache bare words
            out.append((family, key, scheme))
    return out


def conflict(db, rows) -> str:
    """FF-0103: the reason the proposed ``rows`` would stop OpenFOAM v13, or ''. The other half of what v13
    checks is the sub-cycle count on the Numerical Conditions page, which is why the text names both."""
    from foamflow.coredb.numerical_db import NumericalDB
    return NumericalDB.alphaDdtConflict(db, overrides=rows) or NumericalDB.steadyDdtConflict(db, overrides=rows)


def steps(db, rows, label=LABEL) -> list:
    """OK's writes for the kept ``rows``: remove the stored block, then add the new one (none when no row
    is kept)."""
    from foamflow.coredb.numerical_db import NumericalDB
    out = []
    if db.exists(NumericalDB.SCHEME_OVERRIDES_XPATH):
        out.append(_steps.remove(NumericalDB.SCHEME_OVERRIDES_XPATH))
    if rows:
        overrides = ''.join(
            f'<override family={quoteattr(family)} key={quoteattr(key)}>'
            f'<scheme>{escape(scheme)}</scheme></override>'
            for family, key, scheme in rows
        )
        out.append(_steps.add(NumericalDB.NUMERICAL_CONDITIONS_XPATH,
                              f'<schemeOverrides xmlns="https://foamflow.org">{overrides}</schemeOverrides>', label))
    return out


__all__ = ['FAMILIES', 'LABEL', 'CONFLICT_TITLE', 'shown_family', 'read', 'kept', 'conflict', 'steps']
