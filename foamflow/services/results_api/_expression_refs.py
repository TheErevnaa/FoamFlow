# -*- coding: utf-8 -*-
"""AH RF P2-01: an expression's report consumers, by id, across BOTH report stores.

A report refers to a saved expression in two places:

* ``expressionRefs`` -- the expression uuid (function-object reports in
  ``/reports/functionObjects``; a ``ReportDefinition`` in
  ``/reports/definitions`` carries the same key in its options);
* ``fields`` -- the Classic function-object dialog also adds the expression's
  OUTPUT FIELD name there (``function_object_report_dialog._addSelectedExpression``).

Every helper here resolves the consumer by the expression id (never by the
field name alone) and edits both stores.  The callers run inside one
transaction, so a failure leaves every report as it was.
"""
from __future__ import annotations

from .types import Reference

EXPRESSION_REFS_SLOT = 'report.expressionRefs'


def _words(value) -> list:
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if str(v).strip()]
    return [w for w in str(value or '').replace(',', ' ').split() if w]


def _manager():
    from foamflow.base.report.report import ReportManager
    return ReportManager


def _fo_reports(eid: str) -> list:
    return [c for c in _manager().getFunctionObjectReports() if eid in [str(x) for x in c.expressionRefs]]


def _definitions(eid: str) -> list:
    return [d for d in _manager().getReportDefinitions()
            if eid in _words((d.options or {}).get('expressionRefs'))]


def report_consumers(expression_id) -> list:
    """Reference('report', <id>, <name>, 'report.expressionRefs') for every report,
    in either store, whose expressionRefs hold ``expression_id``."""
    eid = str(expression_id)
    out = [Reference('report', str(c.uuid), c.name, EXPRESSION_REFS_SLOT) for c in _fo_reports(eid)]
    out += [Reference('report', str(d.uuid), d.name, EXPRESSION_REFS_SLOT) for d in _definitions(eid)]
    return out


def report_names(expression_id) -> list:
    return [r.name for r in report_consumers(expression_id)]


def _replace(fields: list, old: str, new: str) -> list:
    out = []
    for f in fields:
        f = new if (old and f == old) else f
        if f and f not in out:
            out.append(f)
    return out


def retarget_report_fields(expression_id, old_field: str, new_field: str) -> list:
    """Rename the output field ``old_field`` -> ``new_field`` in the ``fields`` of
    every report referencing ``expression_id`` (both stores); the references edited."""
    eid = str(expression_id)
    edited = []
    if not old_field or old_field == new_field:
        return edited
    for c in _fo_reports(eid):
        fields = [str(f) for f in c.fields]
        if old_field in fields:
            c.fields = _replace(fields, old_field, new_field)
            _manager().updateFunctionObjectReport(c)
            edited.append(Reference('report', str(c.uuid), c.name, 'report.fields'))
    for d in _definitions(eid):
        options = dict(d.options or {})
        fields = _words(options.get('fields'))
        if old_field in fields:
            options['fields'] = ' '.join(_replace(fields, old_field, new_field))
            d.options = options
            _manager().updateReportDefinition(d)
            edited.append(Reference('report', str(d.uuid), d.name, 'report.options.fields'))
    return edited


def _detach_one(obj, eid: str, field: str, is_fo: bool) -> None:
    if is_fo:
        obj.expressionRefs = [x for x in obj.expressionRefs if str(x) != eid]
        if field:
            obj.fields = [f for f in obj.fields if str(f) != field]
        _manager().updateFunctionObjectReport(obj)
        return
    options = dict(obj.options or {})
    options['expressionRefs'] = ' '.join(w for w in _words(options.get('expressionRefs')) if w != eid)
    if field and 'fields' in options:
        options['fields'] = ' '.join(w for w in _words(options.get('fields')) if w != field)
    obj.options = options
    _manager().updateReportDefinition(obj)


def _output_field(eid: str) -> str:
    from foamflow.base.expression.expression import ExpressionManager
    from foamflow.openfoam.function_objects.expression_resolver import expression_field_name
    x = next((e for e in ExpressionManager.getExpressions() if str(e.uuid) == eid), None)
    return expression_field_name(x) if x is not None else ''


def detach_report(owner_id, expression_id) -> bool:
    """Remove ``expression_id`` -- its id AND its output field -- from the one report
    ``owner_id`` (either store).  True when a report was edited."""
    eid, oid = str(expression_id), str(owner_id)
    field = _output_field(eid)
    for c in _fo_reports(eid):
        if str(c.uuid) == oid:
            _detach_one(c, eid, field, True)
            return True
    for d in _definitions(eid):
        if str(d.uuid) == oid:
            _detach_one(d, eid, field, False)
            return True
    return False


def detach_all_reports(expression_id) -> list:
    """Remove ``expression_id`` (id and output field) from every report in both
    stores; the references removed."""
    eid = str(expression_id)
    field = _output_field(eid)
    removed = report_consumers(eid)
    for c in _fo_reports(eid):
        _detach_one(c, eid, field, True)
    for d in _definitions(eid):
        _detach_one(d, eid, field, False)
    return removed
