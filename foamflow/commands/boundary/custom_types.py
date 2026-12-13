# -*- coding: utf-8 -*-
"""Custom boundary types: user presets and named Field BCs
(view/setup/boundary_conditions/manage_custom_types_dialog.py), and the aids
of the Custom BC editor (custom_bc_editor.py, catalog_parameter_form.py).

The presets and Field BCs live in the case's custom-BC file
(``CustomBCModel``, ``custom_boundary_conditions.json``), not in the store:
the writing operations run in that layer (transaction ``layer``). The
dialog's model is the project's own (no bundled library), so is the
commands'.

Rules (functions over plain values; the dialog calls the same ones with its
own model, then shows the refusal's text under its own translation):

* ``save_preset(model, values)`` -- ``values``: ``name``, ``field_bcs``
  ({field: dictionary text}; empty texts are dropped), ``allowed_geometry``,
  ``allowed_solver_modules``, ``replaces`` (the name being edited: a rename
  drops it first, as the dialog does -- also when the new entry is then
  refused, D-S2-3). Refusals: ``name`` ``empty``; ``field_bcs`` ``empty``;
  ``field_bcs`` ``schema_refused`` (the model's check: a field without a
  ``type`` entry or with a patch type v13 does not know).
* ``save_field_bc(model, values)`` -- ``name``, ``field``, ``text``,
  ``replaces``; the same refusals (``text`` ``empty``).
* ``delete_preset`` / ``delete_field_bc`` -- remove and save.
* ``check_text(text)`` -- the editor's "Validate Syntax":
  ``{ok, level, message}``.
* ``catalog(field, ...)`` / ``template_text(...)`` -- the patch types offered
  for a field, a type's entries (defaults as the form shows them) and the
  dictionary "Insert Template" writes.
"""
from __future__ import annotations

import re

# The fields the editor offers (CustomBCEditor.STANDARD_FIELDS; a test keeps them equal).
STANDARD_FIELDS = ('U', 'p', 'T', 'k', 'epsilon', 'omega', 'nut', 'alphat', 'nuTilda')
GEOMETRIES = ('patch', 'wall')

# FA-RL2-17 (catalog_parameter_form._ranked): a field-valued key's scalar zero
# becomes a vector zero on a vector field.
FIELD_VALUED_KEYS = frozenset({'value', 'inletValue', 'outletValue', 'refValue', 'refGradient', 'gradient',
                               'freestreamValue', 'uniformValue', 'uniformInletValue', 'fixedValue',
                               'fieldInf', 'jump', 'uniformGradient', 'jumpTable'})
VECTOR_FIELDS = frozenset({'U', 'D', 'pointDisplacement', 'cellDisplacement'})


def ranked_default(key: str, default: str, field) -> str:
    if key in FIELD_VALUED_KEYS and (field or '').split('.')[0] in VECTOR_FIELDS \
            and default.split() in (['uniform', '0'], ['0'], ['constant', '0']):
        return default.replace('0', '(0 0 0)')
    return default


# ----------------------------------------------------------------- refusals
def _refuse(field: str, code: str, message: str, cause=None, **extra):
    from ..errors import FieldError, ValidationFailed
    raise ValidationFailed(errors=[FieldError(field, code, message, cause=cause, **extra)])


# ----------------------------------------------------------------- model
def model_for_case():
    from foamflow.openfoam.boundary_conditions.custom_bc_model import CustomBCModel
    from foamflow.openfoam.file_system import FileSystem
    return CustomBCModel(FileSystem.caseRoot())


def _strings(value, what: str) -> list:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)) or not all(isinstance(v, str) for v in value):
        _refuse(what, 'wrong_type', f'{what} must be a list of texts')
    return list(value)


# ----------------------------------------------------------------- presets
def save_preset(model, values: dict) -> dict:
    """The dialog's "Save Preset" rule (see the module text)."""
    from foamflow.openfoam.boundary_conditions.custom_bc_model import PROVENANCE_USER
    name = (values.get('name') or '').strip()
    if not name:
        _refuse('name', 'empty', 'Enter a preset name.')
    field_bcs = {f: t for f, t in (values.get('field_bcs') or {}).items() if t and t.strip()}
    if not field_bcs:
        _refuse('field_bcs', 'empty', 'Define at least one field BC.')
    replaces = values.get('replaces')
    if replaces and replaces != name:
        model.remove_preset(replaces)
    try:
        model.add_preset(name, field_bcs, provenance=PROVENANCE_USER, required_fields=sorted(field_bcs.keys()),
                         allowed_geometry=list(values.get('allowed_geometry') or []),
                         allowed_solver_modules=list(values.get('allowed_solver_modules') or []),
                         validate=True)
    except ValueError as e:
        _refuse('field_bcs', 'schema_refused', f'Cannot save: {e}', cause=e, model_message=str(e))
    model.save()
    return {'name': name}


def delete_preset(model, name: str) -> dict:
    model.remove_preset(name)
    model.save()
    return {'name': name}


# ----------------------------------------------------------------- Field BCs
def save_field_bc(model, values: dict) -> dict:
    """The dialog's "Save Field BC" rule (see the module text)."""
    name = (values.get('name') or '').strip()
    if not name:
        _refuse('name', 'empty', 'Enter a Field BC name.')
    scope = (values.get('field') or '').strip()
    text = values.get('text') or ''
    if not text.strip():
        _refuse('text', 'empty', 'Define a custom dictionary.')
    replaces = values.get('replaces')
    if replaces and replaces != name:
        model.remove_field_bc(replaces)
    try:
        model.add_field_bc(name, scope, text, validate=True)
    except ValueError as e:
        _refuse('text', 'schema_refused', f'Cannot save: {e}', cause=e, model_message=str(e))
    model.save()
    return {'name': name, 'field': scope}


def delete_field_bc(model, name: str) -> dict:
    model.remove_field_bc(name)
    model.save()
    return {'name': name}


def field_scopes(model) -> list:
    """The fields the Field BC tab offers: the standard ones, then the scope
    of any saved Field BC (the tab adds one when a record is selected)."""
    out = list(STANDARD_FIELDS)
    for name in model.list_field_bcs():
        scope = (model.get_field_bc(name) or {}).get('field_scope') or 'U'
        if scope not in out:
            out.append(scope)
    return out


# ----------------------------------------------------------------- editor aids
def check_text(text: str) -> dict:
    """The editor's "Validate Syntax" (brace count, a v13 catalog ``type``)."""
    if not text.strip():
        return {'ok': False, 'level': 'warning', 'message': '⚠️ Empty — standard BC will be used'}
    open_count, close_count = text.count('{'), text.count('}')
    if open_count != close_count:
        return {'ok': False, 'level': 'danger',
                'message': f'❌ Brace mismatch: {open_count} open, {close_count} close'}
    m = re.search(r'\btype\b\s+([A-Za-z0-9_:]+)\s*;', text)
    if not m:
        return {'ok': False, 'level': 'warning', 'message': '⚠️ No "type" entry found'}
    from foamflow.openfoam.v13 import bc_catalog
    if not bc_catalog.is_valid_patchfield(m.group(1)):
        return {'ok': False, 'level': 'danger',
                'message': f'⚠️ "{m.group(1)}" is not in the FoamFlow patch type catalog'}
    return {'ok': True, 'level': 'success', 'message': '✅ Syntax OK'}


def offered_types(field: str, solver_module=None, mesh_patch_type=None) -> list:
    from foamflow.openfoam.v13 import bc_catalog
    return [e.get('name', '') for e in bc_catalog.entries_for_field(field, solver_module or None,
                                                                     mesh_patch_type or None)]


def form_entries(patch_type: str, field) -> dict:
    """The parameter form of a type: ``required`` / ``optional`` {key: default
    as shown}, ``either_or`` pairs, ``source``, ``description``."""
    from foamflow.openfoam.v13 import bc_catalog
    if not patch_type:
        return {'required': {}, 'optional': {}, 'either_or': [], 'source': '', 'description': ''}
    required = {k: ranked_default(k, str(v), field or '')
                for k, v in bc_catalog.parameters_for_field(patch_type, field).items()}
    optional = {k: ranked_default(k, str(v), field or '')
                for k, v in bc_catalog.optional_parameters_for_field(patch_type, field).items()}
    if '.' in (field or '') and 'alpha' in required:          # FA-RP1-5: the phase's alpha
        required['alpha'] = 'alpha.' + field.split('.', 1)[1]
    return {'required': required, 'optional': optional,
            'either_or': [list(p) for p in bc_catalog.either_or_pairs(patch_type)],
            'source': bc_catalog.source_of(patch_type), 'description': bc_catalog.describe(patch_type)}


def template_text(patch_type: str, values: dict, chosen, field) -> str:
    """The dictionary of the form (``CatalogParameterForm.text``)."""
    from foamflow.openfoam.v13 import bc_catalog
    return bc_catalog.build_text(patch_type, values, list(chosen), field)


# ----------------------------------------------------------------- operations
def _model_names(model, kind: str) -> list:
    return sorted(model._presets) if kind == 'preset' else model.list_field_bcs()


def _require_name(model, kind: str, name, what='name'):
    from ..errors import NotFound
    if not isinstance(name, str) or name not in _model_names(model, kind):
        raise NotFound(f'no custom {"preset" if kind == "preset" else "Field BC"} {name!r}', field=what,
                       reason=kind)


def op_list(field: str = None) -> dict:
    from ..transaction import require_case
    require_case()
    model = model_for_case()
    return {'presets': model.list_presets(),
            'field_bcs': [{'name': n, 'field': (model.get_field_bc(n) or {}).get('field_scope', '?'),
                           'patch_type': (model.get_field_bc(n) or {}).get('patchField_type', '?')}
                          for n in model.list_field_bcs(field)],
            'fields': list(STANDARD_FIELDS), 'field_bc_fields': field_scopes(model)}


def op_preset_get(name: str) -> dict:
    from ..transaction import require_case
    require_case()
    model = model_for_case()
    _require_name(model, 'preset', name)
    return {'name': name, **model.get_preset(name)}


def op_field_bc_get(name: str) -> dict:
    from ..transaction import require_case
    require_case()
    model = model_for_case()
    _require_name(model, 'field_bc', name)
    return model.get_field_bc(name)


def op_preset_save(name: str, field_bcs: dict, allowed_geometry=None, allowed_solver_modules=None,
                   replaces: str = None) -> dict:
    from ..transaction import require_case
    require_case()
    if not isinstance(field_bcs, dict) or not all(isinstance(v, str) for v in field_bcs.values()):
        _refuse('field_bcs', 'wrong_type', 'field_bcs must map a field name to its dictionary text')
    unknown = sorted(set(field_bcs) - set(STANDARD_FIELDS))
    if unknown:
        _refuse('field_bcs', 'not_a_choice', f'fields not offered: {", ".join(unknown)}',
                choices=list(STANDARD_FIELDS))
    geometry = _strings(allowed_geometry, 'allowed_geometry') if allowed_geometry is not None else ['patch']
    bad = sorted(set(geometry) - set(GEOMETRIES))
    if bad:
        _refuse('allowed_geometry', 'not_a_choice', f'not a geometry: {", ".join(bad)}', choices=list(GEOMETRIES))
    modules = [s.strip() for s in _strings(allowed_solver_modules, 'allowed_solver_modules') if s.strip()]
    model = model_for_case()
    if replaces is not None:
        _require_name(model, 'preset', replaces, 'replaces')
    return save_preset(model, {'name': name, 'field_bcs': field_bcs, 'allowed_geometry': geometry,
                               'allowed_solver_modules': modules, 'replaces': replaces})


def op_preset_delete(name: str) -> dict:
    from ..transaction import require_case
    require_case()
    model = model_for_case()
    _require_name(model, 'preset', name)
    return delete_preset(model, name)


def op_field_bc_save(name: str, field: str, text: str, replaces: str = None) -> dict:
    from ..transaction import require_case
    require_case()
    model = model_for_case()
    scopes = field_scopes(model)
    if field not in scopes:
        _refuse('field', 'not_a_choice', f'{field!r} is not a field the tab offers', choices=scopes)
    if replaces is not None:
        _require_name(model, 'field_bc', replaces, 'replaces')
    return save_field_bc(model, {'name': name, 'field': field, 'text': text, 'replaces': replaces})


def op_field_bc_delete(name: str) -> dict:
    from ..transaction import require_case
    require_case()
    model = model_for_case()
    _require_name(model, 'field_bc', name)
    return delete_field_bc(model, name)


def op_check_text(text: str) -> dict:
    if not isinstance(text, str):
        _refuse('text', 'wrong_type', 'text must be a text')
    return check_text(text)


def op_catalog(field: str, solver_module: str = '', mesh_patch_type: str = '', patch_type: str = '') -> dict:
    types = offered_types(field, solver_module, mesh_patch_type)
    out = {'field': field, 'types': types}
    if patch_type:
        if patch_type not in types:
            _refuse('patch_type', 'not_a_choice', f'{patch_type!r} is not offered for {field!r}', choices=types)
        out.update(patch_type=patch_type, **form_entries(patch_type, field))
    return out


def op_template(field: str, patch_type: str, values: dict = None, optional=None) -> dict:
    if patch_type not in offered_types(field):
        _refuse('patch_type', 'not_a_choice', f'{patch_type!r} is not offered for {field!r}')
    form = form_entries(patch_type, field)
    values = dict(values or {})
    chosen = _strings(optional, 'optional')
    unknown = sorted((set(values) | set(chosen)) - set(form['required']) - set(form['optional']))
    if unknown:
        _refuse('values', 'unknown_field', f'{patch_type} reads no entry {", ".join(unknown)}')
    out = {k: str(values.get(k, d)).strip() for k, d in form['required'].items()}
    for k in chosen:
        out[k] = str(values.get(k, form['optional'][k])).strip()
    return {'text': template_text(patch_type, out, chosen, field)}


_STR_ARRAY = {'type': 'array', 'items': {'type': 'string'}}
_REC = {'type': 'object'}
RESULTS = {
    'boundary.custom_types.list': ({'type': 'object', 'required': ['presets', 'field_bcs'], 'properties': {
        'presets': _STR_ARRAY, 'fields': _STR_ARRAY, 'field_bc_fields': _STR_ARRAY,
        'field_bcs': {'type': 'array', 'items': {'type': 'object', 'properties': {
            'name': {'type': 'string'}, 'field': {'type': 'string'}, 'patch_type': {'type': 'string'}}}}}}),
    'boundary.custom_types.preset.get': ({'type': 'object', 'properties': {
        'name': {'type': 'string'}, 'field_bcs': {'type': 'object', 'additionalProperties': {'type': 'string'}},
        'provenance': {'type': 'string'}, 'origin': {'type': 'string'}, 'required_fields': _STR_ARRAY,
        'optional_fields': _STR_ARRAY, 'allowed_geometry': _STR_ARRAY, 'allowed_solver_modules': _STR_ARRAY}}),
    'boundary.custom_types.field_bc.get': ({'type': 'object', 'properties': {
        'name': {'type': 'string'}, 'field_scope': {'type': 'string'}, 'patchField_type': {'type': 'string'},
        'dictionary': {'type': 'string'}, 'provenance': {'type': 'string'}, 'origin': {'type': 'string'}}}),
}


def operations() -> list:
    from ..operations import Operation, Param
    w_err = ('validation_failed', 'not_found', 'no_case', 'persistence_failed')
    name = Param('name', 'string', description='the preset or Field BC name')
    fb = {'type': 'object', 'additionalProperties': {'type': 'string'}, 'propertyNames': {'enum': list(STANDARD_FIELDS)}}
    return [
        Operation('boundary.custom_types.list', 'boundary', op_list,
                  (Param('field', 'string', required=False, default=None, nullable=True,
                         description='only the Field BCs of this field'),),
                  result='object', errors=('validation_failed', 'no_case'), reads=True,
                  result_schema=RESULTS['boundary.custom_types.list'],
                  description='the custom presets and named Field BCs of the case; {presets, field_bcs: [{name, '
                              'field, patch_type}], fields, field_bc_fields}', source=__name__),
        Operation('boundary.custom_types.preset.get', 'boundary', op_preset_get, (name,), result='object',
                  errors=('validation_failed', 'not_found', 'no_case'), reads=True, result_schema=RESULTS['boundary.custom_types.preset.get'],
                  description='one custom preset: field_bcs, allowed_geometry, allowed_solver_modules, provenance',
                  source=__name__),
        Operation('boundary.custom_types.field_bc.get', 'boundary', op_field_bc_get, (name,), result='object',
                  errors=('validation_failed', 'not_found', 'no_case'), reads=True, result_schema=RESULTS['boundary.custom_types.field_bc.get'],
                  description='one named Field BC: field_scope, patchField_type, dictionary', source=__name__),
        Operation('boundary.custom_types.preset.save', 'boundary', op_preset_save,
                  (name, Param('field_bcs', 'object', description='{field: dictionary text}; empty texts are dropped',
                               schema=fb),
                   Param('allowed_geometry', 'array', required=False, default=None,
                         description="'patch' and/or 'wall' (default ['patch'])",
                         schema={'type': 'array', 'items': {'enum': list(GEOMETRIES)}}),
                   Param('allowed_solver_modules', 'array', required=False, default=None,
                         description='solver module names (none: any)', schema=_STR_ARRAY),
                   Param('replaces', 'string', required=False, default=None, nullable=True,
                         description='the saved preset this one renames (it is removed)')),
                  result='object', errors=w_err, reads=True, writes=True, transaction='layer',
                  description="create or replace a user preset in the case's custom-BC file; {name}",
                  source=__name__),
        Operation('boundary.custom_types.preset.delete', 'boundary', op_preset_delete, (name,), result='object',
                  errors=('validation_failed', 'not_found', 'no_case', 'persistence_failed', 'confirm_required'),
                  reads=True, writes=True, destructive=True, plan_op='boundary.custom_types.preset.get', transaction='layer',
                  description="remove a preset from the case's custom-BC file; {name}", source=__name__),
        Operation('boundary.custom_types.field_bc.save', 'boundary', op_field_bc_save,
                  (name, Param('field', 'string', description='the field the Field BC is for'),
                   Param('text', 'string', description='the patch-field dictionary text'),
                   Param('replaces', 'string', required=False, default=None, nullable=True,
                         description='the saved Field BC this one renames (it is removed)')),
                  result='object', errors=w_err, reads=True, writes=True, transaction='layer',
                  description="create or replace a named Field BC in the case's custom-BC file; {name, field}",
                  source=__name__),
        Operation('boundary.custom_types.field_bc.delete', 'boundary', op_field_bc_delete, (name,),
                  result='object', errors=('validation_failed', 'not_found', 'no_case', 'persistence_failed',
                                           'confirm_required'), reads=True, writes=True,
                  destructive=True, plan_op='boundary.custom_types.field_bc.get', transaction='layer',
                  description="remove a named Field BC from the case's custom-BC file; {name}", source=__name__),
        Operation('boundary.custom_types.check_text', 'boundary', op_check_text,
                  (Param('text', 'string', description='a patch-field dictionary text'),),
                  result='object', errors=('validation_failed',), needs_case=False,
                  description="the editor's Validate Syntax: {ok, level (success, warning, danger), message}",
                  source=__name__),
        Operation('boundary.custom_types.catalog', 'boundary', op_catalog,
                  (Param('field', 'string', description='a field name (U, p, alpha.water, ...)'),
                   Param('solver_module', 'string', required=False, default='',
                         description='only types valid for this solver module'),
                   Param('mesh_patch_type', 'string', required=False, default='',
                         description='only types valid on this mesh patch type'),
                   Param('patch_type', 'string', required=False, default='',
                         description="one offered type: add its entries (required / optional {key: default}, "
                                     'either_or, source, description)')),
                  result='object', errors=('validation_failed',), needs_case=False,
                  description='the v13 patch types offered for a field, and one type\'s entries', source=__name__),
        Operation('boundary.custom_types.template', 'boundary', op_template,
                  (Param('field', 'string', description='the field'),
                   Param('patch_type', 'string', description='an offered v13 patch type'),
                   Param('values', 'object', required=False, default=None,
                         description='{entry: text}; unnamed required entries take their defaults',
                         schema={'type': 'object', 'additionalProperties': {'type': 'string'}}),
                   Param('optional', 'array', required=False, default=None,
                         description='the optional entries to write', schema=_STR_ARRAY)),
                  result='object', errors=('validation_failed',), needs_case=False,
                  description="Insert Template: the dictionary text of a type with its entries; {text}",
                  source=__name__),
    ]


__all__ = ['STANDARD_FIELDS', 'GEOMETRIES', 'ranked_default', 'model_for_case', 'save_preset', 'delete_preset',
           'save_field_bc', 'delete_field_bc', 'field_scopes', 'check_text', 'offered_types', 'form_entries',
           'template_text', 'operations']


# ------------------------------------------------- FF-0327 / FF-0328 (module tail)
# A refused rename (the new name refused by the schema check) put the entry it
# replaces back: the old preset / Field BC stays listed. Installed at the tail
# so no cited line moves (FF-H712).
def _keeping_replaced(save, store_attr):
    def wrapped(model, values: dict) -> dict:
        replaces = (values or {}).get('replaces')
        store = getattr(model, store_attr, None)
        kept = store.get(replaces) if (replaces and isinstance(store, dict)) else None
        try:
            return save(model, values)
        except Exception:
            store = getattr(model, store_attr, None)
            if kept is not None and isinstance(store, dict) and replaces not in store:
                store[replaces] = kept
            raise
    wrapped.__wrapped__ = save
    wrapped.__doc__ = save.__doc__
    wrapped.__name__ = save.__name__
    return wrapped


save_preset = _keeping_replaced(save_preset, '_presets')
save_field_bc = _keeping_replaced(save_field_bc, '_field_bcs')


# ------------------------------------------------- BND2 Q1 (owner, 2026-11-19; module tail)
# The four writing operations write <caseRoot>/custom_boundary_conditions.json,
# the file boundary.presets.apply and boundary.custom_fields.set write, which
# are refused while the solver runs: these are refused the same way (the
# session's ``busy``, reason ``solver_running``), with the reason and when the
# change is accepted. The window (manage_custom_types_dialog.py) refuses with
# the same text (``busy_refusal``).
WRITING_OPS = ('boundary.custom_types.preset.save', 'boundary.custom_types.preset.delete',
               'boundary.custom_types.field_bc.save', 'boundary.custom_types.field_bc.delete')
BUSY_WHY = ("it changes the case's custom boundary conditions file (custom_boundary_conditions.json), "
            'from which the boundary conditions of the running case were written')


def busy_refusal():
    """The refusal text while the solver runs, else None (the window's check)."""
    from ..run_state import solver_busy
    if not solver_busy():
        return None
    return f'This change is refused while the solver runs: {BUSY_WHY}; accepted once the run stops'


def _register_busy_why():
    import importlib
    _session = importlib.import_module('foamflow.commands.session')
    for op_id in WRITING_OPS:
        _session.BUSY_WHY[op_id] = BUSY_WHY


_operations_without_busy = operations


def operations() -> list:                                      # noqa: F811 - wraps the operations above
    import dataclasses
    _register_busy_why()
    out = []
    for op in _operations_without_busy():
        if op.id in WRITING_OPS:
            op = dataclasses.replace(op, refused_while_solver_runs=True,
                                     errors=tuple(op.errors) + (('busy',) if 'busy' not in op.errors else ()))
        out.append(op)
    return out


operations.__wrapped__ = _operations_without_busy
