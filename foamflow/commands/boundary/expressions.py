# -*- coding: utf-8 -*-
"""Boundary expression binding as the Custom BC editor plans it
(view/setup/boundary_conditions/custom_bc_editor.py: "Bind Expression", the
"Bind" row; ``_bindSpec``).

``boundary.expressions.plan`` runs the editor's own planner
(``boundary_expression_binding.plan_for``) for one boundary field and one
source -- a saved expression (``expression_id``), a user-function call
(``function_call``) or an inline patch expression (``text``) -- and returns
the generated ``codedFixedValue`` entry the editor puts in the field. It
writes nothing: the binding is saved with the boundary's custom fields.

Which source a typed text is: the editor treats ``name(...)`` as a function
call when ``name`` is a user function of the case, else as an inline text
(``source_of_text``); the command takes the source explicitly, or ``text``
with ``auto=True`` for the editor's rule.

The compile check of the editor's "Check" button is the existing
``setup.boundary_expressions.compile_check`` (its schema is attached in
``boundary/schemas.py``).
"""
from __future__ import annotations

import re


def source_of_text(text: str) -> dict:
    """The editor's rule for the Bind row's text (``_bindText``)."""
    m = re.match(r'^\s*([A-Za-z_]\w*)\s*\(', text)
    if m:
        try:
            from foamflow.base.expression.expression import FunctionManager
            if any(f.name == m.group(1) for f in FunctionManager.getFunctions()):
                return {'function_call': text}
        except Exception as error:                             # noqa: BLE001 - FF-H1216: refused, not guessed
            # Unreadable user functions: planning a call of one as inline text would bind the
            # wrong source, so the plan is refused with the reason.
            from ..errors import FieldError, ValidationFailed
            raise ValidationFailed(errors=[FieldError(
                'text', 'schema_refused',   # API_CONVENTIONS 4.2: the fine reason is `reason`
                f"the case's user functions could not be read ({type(error).__name__}: {error}), so "
                f'{m.group(1)!r} cannot be told apart from an inline expression; name function_call or '
                'text explicitly', cause=error, reason='functions_unreadable')]) from error
    return {'text': text}


def plan(bcid, field: str, text: str = None, expression_id: str = None, function_call: str = None,
         auto: bool = False) -> dict:
    from foamflow.openfoam.boundary_conditions.boundary_expression_binding import BindingSpec, plan_for
    from foamflow.openfoam.file_system import FileSystem
    from ..errors import FieldError, ValidationFailed
    from ..transaction import require_case
    from . import applies
    db = require_case()
    ctx = applies.context(db, bcid)
    given = {k: v for k, v in (('text', text), ('expression_id', expression_id),
                               ('function_call', function_call)) if v not in (None, '')}
    if auto and set(given) == {'text'}:
        given = source_of_text(text.strip())
    if len(given) != 1:
        raise ValidationFailed(errors=[FieldError('text', 'missing',
                                                  'name exactly one of text, expression_id, function_call')])
    result = plan_for(int(ctx['bcid']), field, BindingSpec(**given), case_root=FileSystem.caseRoot())
    if not result.ok:
        return {'ok': False, 'errors': [dict(e) for e in result.errors], 'text': '', 'record': {}}
    return {'ok': True, 'errors': [], 'text': result.code.text, 'record': dict(result.record),
            'patch': result.target.patch, 'source_text': result.source_text}


def operations() -> list:
    from ..operations import Operation, Param
    from .applies import BCID_DESCRIPTION
    opt = {'required': False, 'default': None, 'nullable': True}
    return [
        Operation('boundary.expressions.plan', 'boundary', plan,
                  (Param('bcid', 'integer', description=BCID_DESCRIPTION),
                   Param('field', 'string', description='the field of the boundary (U, p, T, ...)'),
                   Param('text', 'string', description='an inline patch expression (or, with auto, the Bind '
                                                       "row's text)", **opt),
                   Param('expression_id', 'string', description='the uuid of a saved expression', **opt),
                   Param('function_call', 'string', description='a call of a user function', **opt),
                   Param('auto', 'boolean', required=False, default=False,
                         description="read text as the editor does: a call of a user function, else inline")),
                  result='object', errors=('validation_failed', 'not_found', 'no_case'), reads=True,
                  result_schema={'type': 'object', 'properties': {
                      'ok': {'type': 'boolean'}, 'errors': {'type': 'array', 'items': {'type': 'object'}},
                      'text': {'type': 'string'}, 'record': {'type': 'object'}, 'patch': {'type': 'string'},
                      'source_text': {'type': 'string'}}},
                  description='plan a boundary expression binding (nothing is written): {ok, errors, text '
                              '(the codedFixedValue entry), record, patch, source_text}', source=__name__),
    ]


__all__ = ['source_of_text', 'plan', 'operations']
