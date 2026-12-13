# -*- coding: utf-8 -*-
"""The baffle workflow (createBaffles) of a region as a plain dict.

The keys are the element names of ``<baffleWorkflow>`` in the store, so the
dict reads like the document:

    {'enabled': bool, 'internalFacesOnly': bool, 'updateFields': bool,
     'baffles': [{'name', 'sourceType', 'zoneName', 'surfaceType', 'point1',
                  'point2', 'radius', 'normal', 'ownerPatch', 'neighbourPatch',
                  'ownerPatchType', 'neighbourPatchType'}, ...]}

Enumerations go by their stored value (``faceZone``, ``cylinder``, ``wall``...).
"""
from __future__ import annotations

from ..errors import FieldError, ValidationFailed

WORKFLOW_FLAGS = ('enabled', 'internalFacesOnly', 'updateFields')
_TEXT = ('name', 'zoneName', 'point1', 'point2', 'radius', 'normal', 'ownerPatch', 'neighbourPatch')
_ENUMS = {'sourceType': 'BaffleSourceType', 'surfaceType': 'BaffleSurfaceType',
          'ownerPatchType': 'BafflePatchType', 'neighbourPatchType': 'BafflePatchType'}
BAFFLE_KEYS = ('name', 'sourceType', 'zoneName', 'surfaceType', 'point1', 'point2', 'radius', 'normal',
               'ownerPatch', 'neighbourPatch', 'ownerPatchType', 'neighbourPatchType')


def _model():
    from foamflow.base.mesh_interfaces import baffle_interface
    return baffle_interface


def choices(key: str) -> list:
    return [m.value for m in getattr(_model(), _ENUMS[key])]


def baffle_schema() -> dict:
    defaults = baffle_to_dict(_model().BaffleInterface())
    out = {}
    for key in BAFFLE_KEYS:
        out[key] = {'type': 'string', 'default': defaults[key]}
        if key in _ENUMS:
            out[key]['choices'] = choices(key)
    return out


def workflow_schema() -> dict:
    defaults = workflow_to_dict(_model().BaffleWorkflow())
    out = {key: {'type': 'boolean', 'default': defaults[key]} for key in WORKFLOW_FLAGS}
    out['baffles'] = {'type': 'array', 'items': baffle_schema(), 'default': []}
    return out


def baffle_to_dict(b) -> dict:
    return {key: (getattr(b, key).value if key in _ENUMS else getattr(b, key)) for key in BAFFLE_KEYS}


def workflow_to_dict(wf) -> dict:
    out = {key: bool(getattr(wf, key)) for key in WORKFLOW_FLAGS}
    out['baffles'] = [baffle_to_dict(b) for b in wf.baffles]
    return out


def baffle_from_dict(values, base=None, where: str = 'baffle'):
    """A ``BaffleInterface`` from a plain dict; keys not given keep ``base`` (default: a new baffle)."""
    m = _model()
    if not isinstance(values, dict):
        raise ValidationFailed('a baffle must be an object',
                               errors=[FieldError(where, 'wrong_type', 'a baffle must be an object')])
    errors, kwargs = [], {}
    for key, value in values.items():
        field = f'{where}.{key}'
        if key not in BAFFLE_KEYS:
            errors.append(FieldError(field, 'unknown_field', f'unknown baffle key {key!r}'))
        elif key in _ENUMS:
            enum = getattr(m, _ENUMS[key])
            try:
                kwargs[key] = enum(value)
            except ValueError:
                errors.append(FieldError(field, 'not_a_choice',
                                         f'{key} must be one of {", ".join(choices(key))}'))
        elif not isinstance(value, str):
            errors.append(FieldError(field, 'wrong_type', f'{key} must be a string'))
        else:
            kwargs[key] = value.strip()
    if errors:
        raise ValidationFailed(errors[0]['message'], errors=errors)
    import dataclasses
    return dataclasses.replace(base if base is not None else m.BaffleInterface(), **kwargs)


def workflow_from_dict(values, base=None):
    """A ``BaffleWorkflow`` from a plain dict; flags not given keep ``base``;
    ``baffles``, when given, replaces the whole list."""
    m = _model()
    if not isinstance(values, dict):
        raise ValidationFailed('the workflow must be an object',
                               errors=[FieldError('workflow', 'wrong_type', 'the workflow must be an object')])
    base = base if base is not None else m.BaffleWorkflow()
    errors, kwargs = [], {}
    for key, value in values.items():
        if key in WORKFLOW_FLAGS:
            if not isinstance(value, bool):
                errors.append(FieldError(key, 'wrong_type', f'{key} must be true or false'))
            else:
                kwargs[key] = value
        elif key == 'baffles':
            if not isinstance(value, list):
                errors.append(FieldError(key, 'wrong_type', 'baffles must be a list'))
                continue
            items = []
            for i, item in enumerate(value):
                try:
                    items.append(baffle_from_dict(item, where=f'baffles[{i}]'))
                except ValidationFailed as e:
                    errors.extend(e.errors)
            kwargs['baffles'] = items
        else:
            errors.append(FieldError(key, 'unknown_field', f'unknown workflow key {key!r}'))
    if errors:
        raise ValidationFailed(errors[0]['message'], errors=errors)
    import copy
    import dataclasses
    return dataclasses.replace(copy.deepcopy(base), **kwargs)


def baffle_problems(baffle) -> list:
    """The sentences that stop the baffle dialog's OK (``BaffleInterface.validate``)."""
    return list(baffle.validate())


__all__ = ['WORKFLOW_FLAGS', 'BAFFLE_KEYS', 'choices', 'baffle_schema', 'workflow_schema', 'baffle_to_dict',
           'workflow_to_dict', 'baffle_from_dict', 'workflow_from_dict', 'baffle_problems']
