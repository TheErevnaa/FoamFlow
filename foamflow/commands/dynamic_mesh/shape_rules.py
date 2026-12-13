# -*- coding: utf-8 -*-
"""One shape for the answers of the family ``dynamic_mesh`` (shape items of
2026-11-18, planning/app_api/API_CONVENTIONS.md sections 3 and 4).

- :func:`command_error` turns a refused value (``DynamicMeshInputError``) into
  the command error the conventions name: a field code of the one vocabulary
  (``errors.FIELD_CODES``) with the family's fine reason kept as the extra key
  ``reason``; a taken name is ``conflict`` (``reason = duplicate_name``); a body
  still in use is ``precondition_failed`` (``reason = referenced``, ``users``).
- :func:`number_text` / :func:`numbers_as_text`: a numeric field takes a JSON
  number or text; a number is kept as its shortest text, a ``$name`` text is a
  batch-parameter reference.
- :func:`number_reason`: why a numeric text was refused (``not_a_number``,
  ``out_of_range`` for a number outside the limits, ``not_a_choice`` for a
  ``$name`` the user parameters do not have).
"""
from __future__ import annotations

import math
import re

from ..errors import FIELD_CODES, Conflict, FieldError, PreconditionFailed, ValidationFailed

# the family's reasons -> the field code of the one vocabulary
FIELD_CODE = {
    # the JSON type is wrong
    'wrong_type': 'wrong_type', 'not_a_list': 'wrong_type', 'not_rows': 'wrong_type',
    'not_a_vector': 'wrong_type', 'not_a_tensor': 'wrong_type', 'not_a_table': 'wrong_type',
    'not_a_dict': 'wrong_type', 'not_a_text': 'wrong_type', 'not_text': 'wrong_type',
    'not_a_flag': 'wrong_type', 'not_an_object': 'wrong_type',
    # numbers
    'not_a_number': 'not_a_number', 'not_an_integer': 'not_an_integer',
    'out_of_range': 'out_of_range', 'zero': 'out_of_range', 'not_positive': 'out_of_range',
    'at_end': 'out_of_range',
    # keys
    'unknown_field': 'unknown_field', 'unknown_key': 'unknown_field',
    # choices and object names
    'not_a_choice': 'not_a_choice', 'unknown_type': 'not_a_choice', 'unknown_restraint': 'not_a_choice',
    'unknown_cell_zone': 'not_a_choice', 'unknown_body': 'not_a_choice', 'unknown_reference': 'not_a_choice',
    # a choice or field that exists but the window does not offer here
    'not_offered': 'not_applicable', 'constrained_boundary': 'not_applicable',
    'preset_not_offered': 'not_applicable', 'remesh_zones_ineligible': 'not_applicable',
    # required / empty
    'required': 'missing', 'missing_keys': 'missing',
    'no_rows': 'empty', 'empty_table': 'empty', 'no_function': 'empty', 'no_geometry': 'empty',
    # form refused by a syntax or store rule
    'table_refused': 'schema_refused', 'bad_row': 'schema_refused', 'invalid': 'schema_refused',
    'not_json': 'schema_refused', 'not_a_path': 'schema_refused', 'not_a_uuid': 'schema_refused',
    'refused': 'schema_refused', 'import_failed': 'schema_refused', 'duplicate_uuid': 'schema_refused',
    # shown, never written
    'type_fixed': 'read_only',
}
assert set(FIELD_CODE.values()) <= set(FIELD_CODES), 'a field code outside the vocabulary'

TAKEN_NAME = ('duplicate_name', 'name_in_use')
IN_USE = ('body_in_use',)


def field_code(reason: str) -> str:
    """The field code of a family reason (an unlisted reason is ``schema_refused``)."""
    return FIELD_CODE.get(reason, 'schema_refused')


def command_error(e):
    """The command error of a refused value ``e`` (a ``DynamicMeshInputError``)."""
    details = dict(getattr(e, 'details', None) or {})
    field = e.field or 'values'
    if e.reason in TAKEN_NAME:
        return Conflict(str(e), field=field, reason='duplicate_name', **details)
    if e.reason in IN_USE:
        return PreconditionFailed(str(e), reason='referenced', field=field, **details)
    return ValidationFailed(str(e), errors=[FieldError(field, field_code(e.reason), str(e), reason=e.reason,
                                                        **details)])


# ---------------------------------------------------------------------------
# Numbers

_REFERENCE = re.compile(r'^\$[A-Za-z_][A-Za-z0-9_]*$')


def is_reference(text) -> bool:
    return isinstance(text, str) and bool(_REFERENCE.match(text.strip()))


def number_text(value):
    """A JSON number as its shortest text (``5`` -> ``'5'``, ``1.5`` -> ``'1.5'``,
    ``2.0`` -> ``'2'``); text and everything else unchanged (booleans stay booleans,
    so the type check refuses them)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            return repr(value)          # refused later: not_a_number
        if value.is_integer() and abs(value) < 1e16:
            return str(int(value))
        return repr(value)
    return str(value)


def numbers_as_text(values, keys):
    """``values`` with the JSON numbers of ``keys`` turned into their text."""
    if not isinstance(values, dict):
        return values
    return {k: (number_text(v) if k in keys else v) for k, v in values.items()}


def finite_number(text) -> bool:
    """``text`` parses as a finite number (``nan`` / ``inf`` do not)."""
    try:
        return math.isfinite(float(str(text).strip()))
    except (TypeError, ValueError):
        return False


def number_reason(text) -> str:
    """Why a numeric field refused ``text``."""
    if is_reference(text):
        return 'unknown_reference'
    return 'out_of_range' if finite_number(text) else 'not_a_number'


def number_check(text, field: str, label: str = ''):
    """Refuse ``nan`` / ``inf`` spellings the parsers let through (not_a_number)."""
    from .rules import DynamicMeshInputError
    t = str(text).strip()
    if not is_reference(t) and t and not finite_number(t):
        try:
            float(t)
        except ValueError:
            return      # the field's own parser gives its sentence
        raise DynamicMeshInputError(f'{label or field} - not a finite number', field=field, reason='not_a_number')


NUMBER_SCHEMA = {'oneOf': [{'type': 'number'}, {'type': 'string'}]}


# ---------------------------------------------------------------------------
# Declared errors (SC-008): every operation names the codes it can return

# operations that can refuse a taken name, or a body still in use
CONFLICT_OPS = ('dynamic_mesh.motion_definition.add', 'dynamic_mesh.motion_definition.update',
                'dynamic_mesh.rigid_body.body.add', 'dynamic_mesh.rigid_body.body.update')
PRECONDITION_OPS = ('dynamic_mesh.rigid_body.body.remove',)


def declare(ops) -> list:
    """``ops`` with their declared errors completed: ``no_case`` for an operation that
    needs a case, ``validation_failed`` and ``persistence_failed`` for a write,
    ``conflict`` / ``precondition_failed`` where the rules raise them."""
    from dataclasses import replace
    out = []
    for op in ops:
        extra = []
        if op.needs_case:
            extra.append('no_case')
        if op.writes:
            extra += ['validation_failed', 'persistence_failed']
        if op.id in CONFLICT_OPS:
            extra.append('conflict')
        if op.id in PRECONDITION_OPS:
            extra.append('precondition_failed')
        errors = tuple(op.errors) + tuple(c for c in dict.fromkeys(extra) if c not in op.errors)
        out.append(replace(op, errors=errors) if errors != tuple(op.errors) else op)
    return out


# ---------------------------------------------------------------------------
# SH-019: a preset sets a point motion type (and a motion function) that the
# boundary's type dialog (and Add menu) must offer

PRESET_TYPES = {
    'fixed': ('fixed', None), 'slip': ('slip', None), 'fixedNormalSlip': ('slip', None),
    'translation': ('prescribedMotion', 'linearTranslation'), 'rotation': ('prescribedMotion', 'rotation'),
    'oscillation': ('prescribedMotion', 'linearOscillation'), 'rigidBody': ('rigidBodyMotion', None),
}


def check_preset_offered(entry, preset: str) -> None:
    """Refuse (``validation_failed``, field ``preset``, code ``not_applicable``) a preset whose
    point motion type the type dialog does not offer for this boundary, or whose motion
    function the Add menu does not offer; the boundary's own type is always accepted."""
    from . import boundary_rules as br
    from .rules import DynamicMeshInputError
    if preset not in PRESET_TYPES:
        return      # the Param's choices refuse it
    ptype, function = PRESET_TYPES[preset]
    current = getattr(entry.pointMotionType, 'value', entry.pointMotionType)
    offered = br.offered_types(entry.boundary)
    if ptype != current and ptype not in offered:
        raise DynamicMeshInputError(f'preset {preset!r} sets the point motion type {ptype!r}, which the type '
                                    f'dialog does not offer for this boundary; offered: {offered}',
                                    field='preset', reason='preset_not_offered', offered_types=offered)
    if function and function not in br.offered_function_types(entry.boundary):
        raise DynamicMeshInputError(f'preset {preset!r} adds the motion function {function!r}, which the Add '
                                    'menu does not offer for this boundary', field='preset',
                                    reason='preset_not_offered')


# R-DM2: the reason of dynamic_mesh.model.set when the text is not a dynamicMesh model (ops_model.parse)
FIELD_CODE['not_dynamic_mesh_xml'] = 'schema_refused'


# D-DM3 item 2: the reasons of dynamic_mesh.model.set's six-DoF imports (held_imports.resolve / check)
FIELD_CODE['not_an_import'] = 'wrong_type'
FIELD_CODE['empty'] = 'empty'
FIELD_CODE['unknown_function'] = 'not_a_choice'
FIELD_CODE['not_six_dof'] = 'not_applicable'
FIELD_CODE['duplicate'] = 'cross_field'
FIELD_CODE['not_referenced'] = 'cross_field'


# DMPHYS item 3 (owner rule 2026-11-19): an inertia tensor OpenFOAM 13 cannot invert (singular,
# forwardDynamics.C:161-162): a rule joining the six components (or mass and L)
FIELD_CODE['not_realisable'] = 'cross_field'


# Coordinator scope (DMPHYS, 2026-11-19): two reasons of boundary_rules.restraints_by_value had no
# code of the one vocabulary: allow_slack on a six-DoF restraint (the field does not apply there)
# and a new type for a stored restraint (the type is fixed once the restraint exists, as type_fixed)
FIELD_CODE['not_applicable'] = 'not_applicable'
FIELD_CODE['type_changed'] = 'read_only'


# DMPHYS A1 (owner rule 2026-11-19): a Newmark beta below 0.25(gamma+0.5)^2, which OpenFOAM 13
# silently replaces (Newmark.C:51-57): the one refusal of the rigid-body solver settings
FIELD_CODE['replaced_by_openfoam'] = 'out_of_range'


# DMPHYS phase 5, FF-0479 (2026-11-20), at the tail (FF-H712: lines 179-197 are cited): the
# refusal of a preset the boundary's type dialog does not offer also says what makes it offered,
# and the Preset dialog (moving_boundary_preset_dialog) disables the same presets with the same
# sentence, so the window and dynamic_mesh.moving_boundary.preset refuse the same thing.
_check_preset_offered_terse = check_preset_offered


def _preset_offered_hint(entry, preset: str) -> str:
    from . import boundary_rules as br
    ptype, _function = PRESET_TYPES.get(preset, (None, None))
    try:
        motion_wall = br.mesh_motion_wall(entry.boundary)
    except Exception:
        motion_wall = True      # not a wall the store can read: no hint
    if ptype in ('prescribedMotion', 'rigidBodyMotion') and not motion_wall:
        return (f' The type dialog offers {ptype} only on a wall whose velocity condition is a Moving Wall '
                'with Mesh Motion: set that in the boundary condition first, then apply the preset.')
    return ''


def check_preset_offered(entry, preset: str) -> None:     # noqa: F811
    from .rules import DynamicMeshInputError
    preset = getattr(preset, 'value', preset)
    try:
        _check_preset_offered_terse(entry, preset)
    except DynamicMeshInputError as exc:
        hint = _preset_offered_hint(entry, preset)
        if not hint:
            raise
        raise DynamicMeshInputError(str(exc) + hint, field=exc.field, reason=exc.reason,
                                    **getattr(exc, 'details', {})) from None


check_preset_offered.__wrapped__ = _check_preset_offered_terse


def preset_offered_problem(entry, preset) -> str:
    """'' when ``preset`` fits the boundary, otherwise the refusal sentence (why, and what makes it
    offered): the Preset dialog's tooltip on a disabled item and its OK refusal."""
    from .rules import DynamicMeshInputError
    try:
        check_preset_offered(entry, getattr(preset, 'value', preset))
    except DynamicMeshInputError as exc:
        return str(exc)
    return ''


# T8-M3 F-1 follow-up (step M, 2026-11-25), at the tail (FF-H712): the multi-region rigid-body
# refusal of ops.edit (reason multi_region) had no code of the one vocabulary and fell back to
# schema_refused; six-DoF or rigid body dynamics does not apply to a named region of a multi-region case.
FIELD_CODE['multi_region'] = 'not_applicable'
