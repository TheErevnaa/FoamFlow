# -*- coding: utf-8 -*-
"""AH RF P2-02: one effective region per report, and every dependency in it.

``ReportsAPI.validate`` compared the planned function objects only with the
separately supplied ``region`` argument; a report whose STORED option says
``region solid`` and whose ``expressionRefs`` name a ``fluid`` expression passed
save, plan and compute, and the runner then skipped the producer-only region
group.  The effective region is resolved once here (the argument, else the
report's stored ``region`` option) and every dependency is checked against it:

* each referenced expression lives in that region (or in none);
* each planned producer function object (an expression's coded function object
  and its transitive producers) carries that region (or none).

A producer without a ``region`` entry runs on whichever mesh the report runs on.
"""
from __future__ import annotations


def effective_region(options: dict, region: str = '') -> str:
    """The region a report runs in: the explicit argument, else its stored option."""
    return str(region or (options or {}).get('region') or '').strip()


def _words(value) -> list:
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if str(v).strip()]
    return [w for w in str(value or '').replace(',', ' ').split() if w]


def _mismatch(message: str) -> dict:
    return {'path': 'options.region', 'code': 'region_mismatch', 'message': message}


def expression_ref_errors(options: dict, region: str) -> list:
    """region_mismatch for every referenced expression stored in another region."""
    refs = _words((options or {}).get('expressionRefs'))
    if not refs:
        return []
    from foamflow.base.expression.expression import ExpressionManager
    by_id = {str(x.uuid): x for x in ExpressionManager.getExpressions()}
    errors = []
    for ref in refs:
        x = by_id.get(ref)
        if x is None:
            continue                      # 'not_found' is reported by the reference check
        own = str(x.region or '')
        if own and own != region:
            errors.append(_mismatch(f"expression '{x.name}' belongs to region '{own}', but the report "
                                    f"runs in region '{region or 'default'}'"))
    return errors


def producer_errors(functions: dict, fo_names, region: str) -> list:
    """region_mismatch for every planned producer whose region entry is not ``region``."""
    wanted = set(fo_names or ())
    errors = []
    for name, fo in (functions or {}).items():
        if name in wanted or not isinstance(fo, dict):
            continue
        own = str(fo.get('region') or '')
        if own and own != region:
            errors.append(_mismatch(f"{name} (a producer this report needs) runs in region '{own}', but the "
                                    f"report runs in region '{region or 'default'}'"))
    return errors


def report_region_errors(kind: str, options: dict, region: str = '') -> list:
    """Every dependency of a ``kind`` report outside its effective region (nothing is written)."""
    if kind != 'functionObject' or not _words((options or {}).get('expressionRefs')):
        return []
    target = effective_region(options, region)
    errors = expression_ref_errors(options, target)
    if errors:
        return errors
    from . import _quantity as qc
    planned_options = dict(options, region=target) if target else dict(options)
    try:
        planned = qc.plan(kind, planned_options)
    except Exception:                      # the planner's refusal is validate's own error
        return []
    return producer_errors(planned.functions, planned.foNames, target)
