# -*- coding: utf-8 -*-
"""fvModels groups (the FvModelEditor groups of the Models dialogs).

A group is one fvModel under /models/fvModels/<modelKey>, edited by an
FvModelEditor (foamflow/view/setup/models/fvmodel_editor.py). Its leaves are
the FieldSpec rows of ``fvmodel_specs.editor_specs()[group]``.

``group_values(db, group)`` -- what the editor shows when it opens.
``save_group(db, group, values)`` -- the editor's save, from a plain dict
    ``{'enabled': bool, '<leaf>': text | bool | [x, y, z]}``; a leaf left out
    keeps what the editor would show. The group is written only when the
    feature is active for the case as it stands in the open transaction
    (as the editor did); the return value says whether it was written.

The commands that own a dialog (models.energy.save, models.turbulence.save)
call these inside their own transaction.
"""
from __future__ import annotations

from dataclasses import replace

from ..errors import FieldError, ValidationFailed

FV_MODELS_XPATH = '/models/fvModels'

# group (the editor's feature name) -> the element under /models/fvModels
MODEL_KEYS = {
    'buoyancy_energy': 'buoyancyEnergy',
    'viscous_heating': 'viscousHeating',
    'heat_transfer': 'heatTransfer',
    'ou_force': 'ouForce',
}


def specs(group):
    from .fvmodel_specs import editor_specs
    return editor_specs()[group]


def _xpath(group):
    return f'{FV_MODELS_XPATH}/{MODEL_KEYS[group]}'


def _default(spec):
    if spec.kind == 'vector':
        value = spec.default if isinstance(spec.default, (tuple, list)) else (0, 0, 0)
        return [str(c) for c in value]
    if spec.kind == 'combo':
        datas = [v for _l, v in spec.choices]
        return spec.default if spec.default in datas else (datas[0] if datas else '')
    if spec.kind in ('bool', 'bool_yes'):
        return bool(spec.default)
    return str(spec.default)


def group_values(db, group) -> dict:
    """FvModelEditor.load, without widgets."""
    xpath = _xpath(group)
    try:
        enabled = db.getAttribute(xpath, 'disabled') == 'false'
    except Exception:  # noqa: BLE001 - as the editor
        enabled = False
    configured = db.exists(xpath)
    out = {'enabled': enabled}
    for spec in specs(group):
        path = f'{xpath}/{spec.key}'
        try:
            if spec.kind == 'vector':
                out[spec.key] = [str(c) for c in db.getVector(path)]
            else:
                value = db.getValue(path)
                if spec.kind == 'combo':
                    datas = [v for _l, v in spec.choices]
                    if value in datas or value not in (None, ''):
                        out[spec.key] = value
                    else:
                        out[spec.key] = datas[0] if datas else ''
                elif spec.kind in ('bool', 'bool_yes'):
                    out[spec.key] = str(value).lower() in ('true', 'yes', 'on', '1')
                else:
                    out[spec.key] = str(value if value is not None else spec.default)
        except Exception:  # noqa: BLE001 - as the editor: a missing leaf shows its default
            out[spec.key] = _default(spec)
        if not configured and spec.new_default is not None:
            out[spec.key] = _default(replace(spec, default=spec.new_default))
    return out


def check_group_values(group, values, field_prefix) -> None:
    """Shape of a group's plain dict: known leaves, the right kinds."""
    if values is None:
        return
    if not isinstance(values, dict):
        raise ValidationFailed(errors=[FieldError(field_prefix, 'wrong_type', 'an object is expected')])
    kinds = {s.key: s for s in specs(group)}
    errors = []
    for key, value in values.items():
        where = f'{field_prefix}.{key}'
        if key == 'enabled':
            if not isinstance(value, bool):
                errors.append(FieldError(where, 'wrong_type', 'a boolean is expected'))
            continue
        spec = kinds.get(key)
        if spec is None:
            errors.append(FieldError(where, 'unknown_field', f'{group} has no leaf {key!r}'))
        elif spec.kind == 'vector':
            if not (isinstance(value, list) and len(value) == 3 and all(isinstance(c, str) for c in value)):
                errors.append(FieldError(where, 'wrong_type', 'a list of three texts is expected'))
        elif spec.kind in ('bool', 'bool_yes'):
            if not isinstance(value, bool):
                errors.append(FieldError(where, 'wrong_type', 'a boolean is expected'))
        elif not isinstance(value, str):
            # A combo value outside spec.choices is not refused here: the editor
            # re-saves a stored value it does not list, and the store checks it.
            errors.append(FieldError(where, 'wrong_type', 'a text is expected'))
    if errors:
        raise ValidationFailed(errors=errors)


def _ensure(db, parent, tag, inner=''):
    from foamflow.coredb import coredb
    path = f'{parent}/{tag}'
    if not db.exists(path):
        # FF-0025: the container is seeded with the children its type requires.
        db.addElementFromString(parent, coredb.required_element_xml(parent, tag, inner))


def save_group(db, group, values=None) -> bool:
    """FvModelEditor.save on a plain dict (leaves left out keep the shown value)."""
    from foamflow.openfoam.feature_availability import ApplicabilityState, FeatureAvailability
    shown = group_values(db, group)
    v = dict(shown)
    v.update(values or {})
    state = FeatureAvailability.from_db(db).state(group)
    if state is not ApplicabilityState.ACTIVE:
        return False
    xpath = _xpath(group)
    # FF-0314: an unchanged group writes nothing, and a group that is not stored and stays
    # disabled is not created (it would only add a disabled element holding the defaults).
    if v == shown or (not db.exists(xpath) and not v['enabled']):
        return False
    check_numbers(group, v, shown, group)
    if not db.exists(xpath):
        _ensure(db, FV_MODELS_XPATH, MODEL_KEYS[group])
    write_leaves(db, xpath, specs(group), v)
    return True


def _is_number(text) -> bool:
    """A finite number, or a $parameter of the case (CoreDB batch parameters)."""
    import math
    import re
    text = str(text).strip()
    if re.fullmatch(r'\$\w+', text):
        return True
    try:
        return math.isfinite(float(text))
    except ValueError:
        return False


def check_numbers(group, v, shown, field_prefix) -> None:
    """FF-0315: the leaves OpenFOAM 13 reads as a number (fvmodel_specs.NUMBER_LEAVES) are
    refused unless they are a number or a $parameter; a required one is refused blank while the
    group is enabled.  A disabled group's leaves are checked only where they change."""
    from .fvmodel_specs import NUMBER_LEAVES
    labels = {s.key: s.label for s in specs(group)}
    errors = []
    for leaf, required, source, when in NUMBER_LEAVES.get(group, ()):
        if leaf not in v:
            continue
        if when and any(str(v.get(k)) != want for k, want in when.items()):
            continue
        if not v['enabled'] and v[leaf] == shown.get(leaf):
            continue
        text = str(v[leaf]).strip()
        where = f'{field_prefix}.{leaf}'
        if not text:
            if required and v['enabled']:
                errors.append(FieldError(where, 'empty', f'{labels.get(leaf, leaf)} is required: OpenFOAM 13 '
                                         f'reads it with no default ({source}); enter a number'))
        elif not _is_number(text):
            errors.append(FieldError(where, 'not_a_number', f'{labels.get(leaf, leaf)} must be a number or a '
                                     f'$parameter: OpenFOAM 13 reads it as a scalar ({source})'))
    from .fvmodel_specs import ONE_OF_LEAVES
    one_of = ONE_OF_LEAVES.get(group)
    if one_of and v.get('enabled') and all(k in v for k in one_of[0]):
        leaves, source = one_of
        if not any(str(v[k]).strip() for k in leaves):
            names = ' or '.join(labels.get(k, k) for k in leaves)
            errors.append(FieldError(f'{field_prefix}.{leaves[0]}', 'empty',
                                     f'{names} is required: OpenFOAM 13 stops without an area per unit '
                                     f'volume ({source}); enter Av (or AoV)'))
    if errors:
        raise ValidationFailed(errors=errors)


def write_leaves(db, xpath, field_specs, v) -> None:
    """FvModelEditor.save after the group element exists: the disabled
    attribute from ``v['enabled']``, then every leaf of ``field_specs`` from
    ``v`` (a blank omit_blank leaf is removed), creating missing elements the
    way the editor does."""
    from xml.sax.saxutils import escape
    db.setAttribute(xpath, 'disabled', 'false' if v['enabled'] else 'true')
    for spec in field_specs:
        value = v[spec.key]
        if spec.omit_blank and not value.strip():
            if db.exists(f'{xpath}/{spec.key}'):
                db.removeElement(f'{xpath}/{spec.key}')
            continue
        parent = xpath
        tags = spec.key.split('/')
        path = parent
        for i, tag in enumerate(tags):
            path = f'{parent}/{tag}'
            if not db.exists(path):
                inner = ''
                if spec.kind == 'vector' and path == f'{xpath}/{spec.key}':
                    # GAP-V05-34: a new vector leaf is seeded with its components
                    inner = ''.join(f'<{a}>{c.strip() or 0}</{a}>' for a, c in zip('xyz', value))
                elif i == len(tags) - 1 and spec.kind not in ('vector', 'combo', 'bool_yes', 'bool'):
                    # FA-A02-8: a new leaf is created holding its value
                    inner = escape(value)
                _ensure(db, parent, tag, inner)
            parent = path
        if spec.kind == 'vector':
            for axis, component in zip(('x', 'y', 'z'), value):
                axis_path = f'{path}/{axis}'
                if not db.exists(axis_path):
                    _ensure(db, path, axis)
                db.setValue(axis_path, component, axis)
        elif spec.kind == 'combo':
            db.setValue(path, value, spec.label)
        elif spec.kind == 'bool_yes':
            db.setValue(path, 'yes' if value else 'no', spec.label)
        elif spec.kind == 'bool':
            db.setValue(path, 'true' if value else 'false', spec.label)
        else:
            db.setValue(path, value, spec.label)


def deactivate(model_key) -> dict:
    """FvModelEditor.deactivate: mark /models/fvModels/<model_key> disabled
    (an fvModel that is not there stays absent)."""
    from foamflow.coredb import coredb
    if not isinstance(model_key, str) or not model_key.strip() or '/' in model_key:
        raise ValidationFailed(errors=[FieldError('model_key', 'wrong_type',
                                                  'the fvModel element name under /models/fvModels')])
    db = coredb.CoreDB()
    xpath = f'{FV_MODELS_XPATH}/{model_key}'
    present = db.exists(xpath)
    if present:
        db.setAttribute(xpath, 'disabled', 'true')
    return {'model_key': model_key, 'deactivated': present}


def operations() -> list:
    from ..operations import Operation, Param
    return [
        Operation('models.fvmodels.deactivate', 'models', deactivate,
                  (Param('model_key', 'string', description='the fvModel element under /models/fvModels, '
                                                             'e.g. buoyancyEnergy, heatTransfer, ouForce'),),
                  result='object', errors=('validation_failed', 'no_case', 'persistence_failed'),
                  description='{model_key, deactivated}: the Deactivate button of an fvModel group '
                              '(sets disabled="true"; an absent fvModel stays absent)',
                  writes=True, transaction='command',
                  source='foamflow/view/setup/models/fvmodel_editor.py FvModelEditor.deactivate'),
    ]
