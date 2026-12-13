# -*- coding: utf-8 -*-
"""Per-boundary custom field BCs (view/setup/boundary_conditions/
field_bc_override_widget.py: the "Field Overrides" rows of the Custom BC
dialog and the boundary type dialogs; custom_bc_editor.py ``saveToModel``).

The case's custom-BC file holds, per boundary, the fields written as given
instead of the type's own BC (``CustomBCModel`` instances). Rules (plain
values; the window calls them with its own model):

* ``plan_choices(model, bcid, fields)`` -- what each row offers and shows:
  ``standard``, the saved Field BCs of the field, the boundary's own text
  (``local``, with its expression binding) unless it equals a saved one;
* ``save_choices(model, bcid, choices)`` -- the widget's save: per field
  ``{'kind': 'standard'}`` (cleared), ``{'kind': 'saved', 'name'}``,
  ``{'kind': 'local', 'dictionary', 'binding'?}``; then the file is saved and
  the generator's cached custom-BC store reset;
* ``save_texts(model, bcid, texts, bindings)`` -- the editor's inline save:
  a non-empty text is custom, an empty one is cleared, a text still equal to
  its generated binding keeps the binding;
* ``check_new_custom(model, field, text, name)`` -- "New Custom...": the
  text must be given; with a name it becomes a saved Field BC of the model
  (not yet written: the host's save writes the file).

``boundary.custom_fields.get`` / ``.set`` run them on the case's file
(``CustomBCModel(case root, include_library=True)``: a boundary linked to a
library preset resolves its fields).
"""
from __future__ import annotations

import logging

from .custom_types import _refuse

logger = logging.getLogger(__name__)

STANDARD, SAVED, LOCAL = 'standard', 'saved', 'local'


def model_for_case():
    from foamflow.openfoam.boundary_conditions.custom_bc_model import CustomBCModel
    from foamflow.openfoam.file_system import FileSystem
    return CustomBCModel(FileSystem.caseRoot(), include_library=True)


def row_choices(model, bcid, field) -> dict:
    """``{'offered': [choice...], 'selected': index}`` of one field's row."""
    offered = [{'kind': STANDARD}]
    for name in model.list_field_bcs(field):
        rec = model.get_field_bc(name) or {}
        offered.append({'kind': SAVED, 'name': name, 'patch_type': rec.get('patchField_type', '?')})
    effective = model.effective_field_bcs(bcid).get(field)
    selected = 0
    if effective:
        matched = next((i for i, c in enumerate(offered) if c['kind'] == SAVED
                        and (model.get_field_bc(c['name']) or {}).get('dictionary') == effective), None)
        if matched is not None:
            selected = matched
        else:
            local = {'kind': LOCAL, 'dictionary': effective}
            binding = model.expression_binding(bcid, field)
            if binding is not None:
                local['binding'] = binding
            offered.append(local)
            selected = len(offered) - 1
    return {'offered': offered, 'selected': selected}


def save_choices(model, bcid, choices: dict) -> None:
    for field, data in choices.items():
        kind = (data or {}).get('kind')
        if kind == SAVED:
            model.apply_field_bc(bcid, data.get('name'))
        elif kind == LOCAL and data.get('binding'):
            model.set_expression_binding(bcid, field, data.get('dictionary', ''), data['binding'])
        elif kind == LOCAL:
            model.set_field_custom(bcid, field, data.get('dictionary', ''))
        elif kind == STANDARD:
            model.clear_field(bcid, field)
    model.save()
    try:
        from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition
        BoundaryCondition.reset_custom_bc_store()
    except Exception:                                          # noqa: BLE001 - as the widget
        logger.debug('Could not reset custom BC model singleton', exc_info=True)


def save_texts(model, bcid, texts: dict, bindings: dict) -> None:
    """``bindings``: {field: record} of the fields whose text is still the generated one."""
    for field, text in texts.items():
        binding = bindings.get(field)
        if binding is not None:
            model.set_expression_binding(bcid, field, text, binding)
        elif text and text.strip():
            model.set_field_custom(bcid, field, text)
        else:
            model.clear_field(bcid, field)
    model.save()


def check_new_custom(model, field: str, text: str, name=None) -> None:
    """Refusals: ``text`` ``empty``; ``name`` ``empty`` (a name was asked for);
    ``text`` ``schema_refused`` (the model's check of a named Field BC)."""
    if not text or not text.strip():
        _refuse('text', 'empty', 'Enter a boundary condition dictionary, or Cancel.')
    if name is not None:
        name = name.strip()
        if not name:
            _refuse('name', 'empty', 'Enter a name, or untick "Save as reusable".')
        try:
            model.add_field_bc(name, field, text)
        except ValueError as e:
            _refuse('text', 'schema_refused', f'Cannot save: {e}', cause=e, model_message=str(e))


# ----------------------------------------------------------------- operations
def _fields(fields):
    if fields:
        return list(fields)
    from foamflow.openfoam.v13.case_fields import editable_fields
    from .custom_types import STANDARD_FIELDS
    try:
        return editable_fields(strict=True) or list(STANDARD_FIELDS)
    except Exception as e:                                     # noqa: BLE001 - FieldListReadError and kin
        from ..errors import PreconditionFailed
        raise PreconditionFailed(f'Could not read the field list: {getattr(e, "reason", e)}',
                                 reason='field_list') from e


def op_get(bcid, fields=None) -> dict:
    from ..transaction import require_case
    from . import applies
    ctx = applies.context(require_case(), bcid)
    model = model_for_case()
    rows = {}
    for f in _fields(fields):
        rc = row_choices(model, ctx['bcid'], f)
        rows[f] = {'offered': rc['offered'], 'current': rc['offered'][rc['selected']]}
    return {'bcid': int(ctx['bcid']), 'fields': rows, 'summary': model.instance_summary(ctx['bcid'])}


def op_set(bcid, fields: dict, save_as=None) -> dict:
    """``fields``: {field: {'kind': 'standard'} | {'kind': 'saved', 'name'} |
    {'kind': 'local', 'text', 'binding'?}}; ``save_as``: {field: name} -- a
    local text also saved as a reusable Field BC (then selected)."""
    from ..transaction import require_case
    from . import applies
    ctx = applies.context(require_case(), bcid)
    if not isinstance(fields, dict) or not fields:
        _refuse('fields', 'missing', 'name at least one field')
    model = model_for_case()
    choices = {}
    for f, c in fields.items():
        if not isinstance(c, dict) or c.get('kind') not in (STANDARD, SAVED, LOCAL):
            _refuse('fields', 'not_a_choice', f'{f}: kind must be standard, saved or local',
                    choices=[STANDARD, SAVED, LOCAL])
        if c['kind'] == SAVED:
            if c.get('name') not in model.list_field_bcs(f):
                _refuse('fields', 'not_a_choice', f'{f}: no saved Field BC {c.get("name")!r} for this field',
                        choices=model.list_field_bcs(f))
            choices[f] = {'kind': SAVED, 'name': c['name']}
        elif c['kind'] == LOCAL:
            text = c.get('text')
            if not isinstance(text, str):
                _refuse('fields', 'wrong_type', f'{f}: text must be a text')
            name = (save_as or {}).get(f)
            check_new_custom(model, f, text, name)
            if name is not None:
                choices[f] = {'kind': SAVED, 'name': name.strip()}
            else:
                choices[f] = {'kind': LOCAL, 'dictionary': text, **({'binding': dict(c['binding'])}
                                                                      if c.get('binding') else {})}
        else:
            choices[f] = {'kind': STANDARD}
    save_choices(model, ctx['bcid'], choices)
    return {'bcid': int(ctx['bcid']), 'summary': model.instance_summary(ctx['bcid'])}


def operations() -> list:
    from ..operations import Operation, Param
    from .applies import BCID_DESCRIPTION
    choice = {'type': 'object', 'required': ['kind'], 'properties': {
        'kind': {'enum': [STANDARD, SAVED, LOCAL]}, 'name': {'type': 'string'}, 'text': {'type': 'string'},
        'binding': {'type': 'object'}}}
    return [
        Operation('boundary.custom_fields.get', 'boundary', op_get,
                  (Param('bcid', 'integer', description=BCID_DESCRIPTION),
                   Param('fields', 'array', required=False, default=None, nullable=True,
                         description="the fields (default: every field the case produces)",
                         schema={'type': 'array', 'items': {'type': 'string'}})),
                  result='object', errors=('validation_failed', 'not_found', 'precondition_failed', 'no_case'),
                  reads=True,
                  result_schema={'type': 'object', 'properties': {
                      'bcid': {'type': 'integer'}, 'summary': {'type': 'object'},
                      'fields': {'type': 'object', 'additionalProperties': {'type': 'object', 'properties': {
                          'offered': {'type': 'array', 'items': {'type': 'object'}},
                          'current': {'type': 'object'}}}}}},
                  description="a boundary's field overrides: per field the choices offered (standard, the "
                              'saved Field BCs, its own text) and the current one', source=__name__),
        Operation('boundary.custom_fields.set', 'boundary', op_set,
                  (Param('bcid', 'integer', description=BCID_DESCRIPTION),
                   Param('fields', 'object', description='{field: {kind: standard | saved (name) | local (text, '
                                                         'binding?)}}',
                         schema={'type': 'object', 'additionalProperties': choice}),
                   Param('save_as', 'object', required=False, default=None, nullable=True,
                         description='{field: name}: save that local text as a reusable Field BC and select it',
                         schema={'type': 'object', 'additionalProperties': {'type': 'string'}})),
                  result='object', errors=('validation_failed', 'not_found', 'no_case', 'persistence_failed', 'busy'),
                  reads=True, writes=True, transaction='layer', refused_while_solver_runs=True,
                  description="set a boundary's field overrides in the case's custom-BC file; {bcid, summary}",
                  source=__name__),
    ]


__all__ = ['STANDARD', 'SAVED', 'LOCAL', 'model_for_case', 'row_choices', 'save_choices', 'save_texts',
           'check_new_custom', 'operations']
