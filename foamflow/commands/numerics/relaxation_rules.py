# -*- coding: utf-8 -*-
"""Rules of the Relaxation Factor Overrides dialog
(``solution/numerical_conditions/relaxation_overrides_dialog.py``, work
package S4-2), as plain functions. The dialog and the operations
(``relaxation_ops.py``) call the same functions.

The dialog edits the whole table and OK replaces the stored
``numericalConditions/relaxationOverrides`` block: the old block goes, and a
new one is added when at least one row has a field and a factor or a final
factor (rows are kept in table order; text is stripped; the store's schema
checks the numbers).
"""
from __future__ import annotations

import logging
from xml.sax.saxutils import escape, quoteattr

from ..inputs import _steps

logger = logging.getLogger('foamflow.view.solution.numerical_conditions.relaxation_overrides_dialog')

TARGETS = {'auto': 'Auto', 'fields': 'fields', 'equations': 'equations'}
FIELDS = ['p', 'p_rgh', 'rho', 'U', 'h', 'e', 'k', 'epsilon', 'omega', 'nuTilda', 'gammaInt', 'ReThetat',
          'scalar', 'age', 'alpha.*']
LABEL = 'Relaxation overrides'


def _xpaths():
    from foamflow.coredb.numerical_db import NumericalDB
    return NumericalDB.NUMERICAL_CONDITIONS_XPATH, NumericalDB.RELAXATION_OVERRIDES_XPATH


def phase_fields(db=None) -> list:
    """GG-412: alpha.<phase> for each secondary phase of the case."""
    names = []
    try:
        from foamflow.coredb import coredb
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.coredb.region_db import RegionDB
        for rname in (db or coredb.CoreDB()).getRegions():
            for mid in RegionDB.getSecondaryMaterials(rname):
                name = f'alpha.{MaterialDB.getOpenfoamName(mid)}'
                if name not in names:
                    names.append(name)
    except Exception as exc:
        logger.debug('secondary materials unavailable: %s', exc)
    return names


def field_choices(db=None) -> list:
    """The field combo's list (the combo is editable: any text is taken)."""
    return FIELDS + phase_fields(db)


def shown_target(target) -> str:
    """The target combo shows a stored target it does not know as Auto."""
    return target if target in TARGETS else 'auto'


def read(db) -> list:
    """The stored overrides as the table shows them, in order."""
    from foamflow.coredb.numerical_db import NumericalDB
    return [{'field': o['field'], 'target': shown_target(o['target']), 'factor': o['factor'],
             'final_factor': o['finalFactor']} for o in NumericalDB.iterRelaxationOverrides(db)]


def kept(rows) -> list:
    """The rows OK stores: text stripped, a row with no field or with neither
    factor is dropped (no message)."""
    out = []
    for r in rows:
        field = (r.get('field') or '').strip()
        factor = (r.get('factor') or '').strip()
        final = (r.get('final_factor') or '').strip()
        if field and (factor or final):
            out.append({'field': field, 'target': r.get('target'), 'factor': factor, 'final_factor': final})
    return out


def steps(db, rows, label=LABEL) -> list:
    """OK's writes for the kept ``rows``: remove the stored block, then add the
    new one (none when no row is kept)."""
    parent, xpath = _xpaths()
    out = []
    if db.exists(xpath):
        out.append(_steps.remove(xpath))
    if rows:
        overrides = []
        for r in rows:
            children = []
            if r['factor']:
                children.append(f'<factor>{escape(r["factor"])}</factor>')
            if r['final_factor']:
                children.append(f'<finalFactor>{escape(r["final_factor"])}</finalFactor>')
            children.append(f'<target>{escape(r["target"] or "auto")}</target>')
            overrides.append(f'<override field={quoteattr(r["field"])}>{"".join(children)}</override>')
        out.append(_steps.add(parent, '<relaxationOverrides xmlns="https://foamflow.org">' + ''.join(overrides)
                              + '</relaxationOverrides>', label))
    return out


__all__ = ['TARGETS', 'FIELDS', 'LABEL', 'phase_fields', 'field_choices', 'shown_target', 'read', 'kept', 'steps']


# FF-0370: OpenFOAM 13 runs a factor of 0. An equation factor of 0 is no relaxation
# (fvMatrix.C:601-606); a FIELD factor of 0 holds the field at its previous iteration
# (GeometricField.C:1567-1581: prevIter + 0*(field - prevIter)), so the solution never
# moves. Accepted, with this warning.
FIELD_TARGETS = ('p', 'p_rgh', 'rho')       # what 'auto' sends to fields (fv_solution._applyRelaxationOverrides)
ZERO_FIELD_FACTOR = ('{0}: a field relaxation factor of 0 holds the field at its previous iteration, '
                     'so the solution does not change. Enter a factor above 0 to let it move.')


def _is_zero(text) -> bool:
    try:
        return float(text) == 0.0
    except (TypeError, ValueError):
        return False


def zero_field_warnings(rows) -> list:
    """The warning of each kept row whose factor or final factor is 0 for a field."""
    out = []
    for r in kept(rows):
        target = r.get('target') or 'auto'
        field = r['field']
        if target == 'fields' or (target == 'auto' and field in FIELD_TARGETS):
            for key, name in (('factor', field), ('final_factor', field + 'Final')):
                if _is_zero(r[key]):
                    out.append(ZERO_FIELD_FACTOR.format(name))
    return out


__all__ = __all__ + ['zero_field_warnings']
