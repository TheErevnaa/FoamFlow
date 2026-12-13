# -*- coding: utf-8 -*-
"""Moving-body remeshing settings as a plain dict, and the rules that turn a
plain dict into the settings of a region.

The settings live in ``RemeshSettings`` (base/dynamic_mesh/remesh_settings.py)
on the dynamic-mesh model, per region (``DynamicMesh.storedRemeshForRegion``).
A plain dict has one flat key per setting: a top-level attribute
(``u_ref``), or ``zones.<attr>``, ``trigger.<attr>``, ``recovery.<attr>``,
``advanced.<attr>``. Enums are given by their stored value (``'localWindowRemesh'``).

* :func:`to_dict` / :func:`from_dict` -- settings <-> plain dict;
* :func:`problems` -- the panel's refusal (``RemeshSettings.validate``);
* :func:`apply_values` -- what the panel's ``apply`` does to a model: the
  values on top of the stored settings, checked, then set; nothing is set
  when a value is refused;
* :func:`delete_needs_confirm` -- the question the panel asks before the
  archive mode ``delete`` (deleted results cannot be recovered);
* presets: :func:`preset_values`, :func:`preset_match`.

Moving-body remeshing is FoamFlow's own feature; it has no OpenFOAM keyword
of its own beyond what the remesh driver reads from ``system/remeshDict``.
"""
from __future__ import annotations

import copy
import dataclasses
from enum import Enum

from ..errors import FieldError, ValidationFailed

PREFIX = 'Moving-body remeshing: '
DELETE_CONFIRM_TEXT = ("Deleting old time directories cannot be undone. Only what a restart needs is kept; the "
                       "deleted results are gone for good and cannot be recovered, not even from the Recycle Bin.")
_GROUPS = ('zones', 'trigger', 'recovery')


def _rs():
    from foamflow.base.dynamic_mesh import remesh_settings
    return remesh_settings


def _kind(annotation, default):
    """'bool' | 'int' | 'float' | 'str' | an Enum class | ('optional', Enum class)."""
    text = annotation if isinstance(annotation, str) else getattr(annotation, '__name__', str(annotation))
    rs = _rs()
    if isinstance(default, Enum):
        return type(default)
    if 'Optional[' in text:
        name = text.split('Optional[', 1)[1].rstrip(']').strip()
        return ('optional', getattr(rs, name))
    if isinstance(default, bool):
        return 'bool'
    if 'float' in text:
        return 'float'
    if isinstance(default, int):
        return 'int'
    if isinstance(default, str):
        return 'str'
    return None


def schema() -> dict:
    """{key: kind} of every setting the panel edits, in a fixed order."""
    from foamflow.base.dynamic_mesh import remesh_advanced as ra
    rs = _rs()
    base = rs.RemeshSettings()
    out = {}
    for f in dataclasses.fields(rs.RemeshSettings):
        value = getattr(base, f.name)
        if f.name in _GROUPS:
            for g in dataclasses.fields(type(value)):
                kind = _kind(g.type, getattr(value, g.name))
                if kind is not None:
                    out[f'{f.name}.{g.name}'] = kind
        elif f.name == 'advanced':
            for row in ra.ROWS:
                out['advanced.' + row.attr] = row.kind
        else:
            kind = _kind(f.type, value)
            if kind is not None:
                out[f.name] = kind
    return out


def choices(kind) -> list:
    if isinstance(kind, tuple):
        return [None] + [m.value for m in kind[1]]
    if isinstance(kind, type) and issubclass(kind, Enum):
        return [m.value for m in kind]
    return []


def json_type(kind) -> str:
    if isinstance(kind, tuple) or (isinstance(kind, type) and issubclass(kind, Enum)):
        return 'choice'
    return {'bool': 'boolean', 'int': 'integer', 'float': 'number', 'str': 'string'}[kind]


def _owner(s, key):
    head, _, attr = key.rpartition('.')
    return (getattr(s, head) if head else s), attr


def to_dict(s) -> dict:
    out = {}
    for key, kind in schema().items():
        obj, attr = _owner(s, key)
        value = getattr(obj, attr)
        out[key] = value.value if isinstance(value, Enum) else value
    return out


def _convert(key, kind, value):
    """(python value, None) or (None, FieldError)."""
    def bad(code, message, **extra):
        return None, FieldError(key, code, message, **extra)
    if isinstance(kind, tuple):                       # Optional[Enum]
        if value is None:
            return None, None
        kind = kind[1]
    if isinstance(kind, type) and issubclass(kind, Enum):
        if key == 'contact_lubrication' and value is None:
            value = kind('none').value
        if isinstance(value, kind):
            return value, None
        try:
            return kind(value), None
        except ValueError:
            return bad('not_a_choice', f'{value!r} is not one of {choices(kind)}', choices=choices(kind))
    if kind == 'bool':
        return (value, None) if isinstance(value, bool) else bad('wrong_type', f'{key}: expected a boolean')
    if isinstance(value, bool):
        return bad('wrong_type', f'{key}: expected a {kind}')
    if kind == 'int':
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        return (value, None) if isinstance(value, int) else bad('not_an_integer', f'{key}: expected an integer')
    if kind == 'float':
        return (float(value), None) if isinstance(value, (int, float)) else \
            bad('not_a_number', f'{key}: expected a number')
    if kind == 'str':
        return (value, None) if isinstance(value, str) else bad('wrong_type', f'{key}: expected text')
    return bad('wrong_type', f'{key}: cannot be set')


def from_dict(values: dict, base=None):
    """A new ``RemeshSettings``: ``base`` (default settings when None) with
    ``values`` on top. Raises ``ValidationFailed`` listing every key that is
    unknown or of the wrong type; ``base`` is never changed."""
    from foamflow.base.dynamic_mesh import remesh_advanced as ra
    s = copy.deepcopy(base) if base is not None else _rs().RemeshSettings()
    known = schema()
    errors = []
    for key in sorted(set(values) - set(known)):
        errors.append(FieldError(key, 'unknown_field', f'the remesh settings have no key {key!r}'))
    converted = {}
    for key, kind in known.items():
        if key not in values:
            continue
        value, error = _convert(key, kind, values[key])
        if error is not None:
            errors.append(error)
        else:
            converted[key] = value
    if errors:
        raise ValidationFailed(errors=errors)
    if any(k.startswith('advanced.') for k in converted) and getattr(s, 'advanced', None) is None:
        s.advanced = ra.RemeshAdvanced()
    for key, value in converted.items():
        obj, attr = _owner(s, key)
        setattr(obj, attr, value)
    return s


def problems(s) -> list:
    """The refusal sentences of the settings (empty when usable)."""
    return list(s.validate())


def refusal(errors: list) -> str:
    """The text the dynamic-mesh page shows for a refused remesh panel."""
    return PREFIX + " ".join(errors)


def stored(dynamicMesh, region: str):
    return dynamicMesh.storedRemeshForRegion(region or '')


def apply_values(dynamicMesh, region: str, values: dict):
    """Set ``values`` on the remesh settings of ``region`` in ``dynamicMesh``.

    Raises ``ValidationFailed`` (message: the page's refusal text, details
    ``problems``) and changes nothing when a value is refused."""
    s = from_dict(values, stored(dynamicMesh, region))
    errors = problems(s)
    if errors:
        raise ValidationFailed(refusal(errors), errors=[FieldError('', 'schema_refused', e) for e in errors],
                               problems=errors)
    dynamicMesh.setRemeshForRegion(region or '', s)
    return s


def delete_needs_confirm(previous_mode, new_mode) -> bool:
    """Choosing the archive mode ``delete`` asks first (it was not chosen before)."""
    def v(m):
        return getattr(m, 'value', m)
    return v(new_mode) == 'delete' and v(previous_mode) != 'delete'


# -- presets (four values set in one click; the preset itself is not stored)

def presets() -> list:
    from foamflow.base.dynamic_mesh import remesh_presets as rp
    return [{'key': k, 'label': rp.PRESETS[k].label, 'summary': rp.PRESETS[k].summary,
             'values': preset_values(k)} for k in rp.ORDER]


_PRESET_KEYS = {'check_interval_steps': 'trigger.check_interval_steps',
                'check_mesh_every_step': 'check_mesh_every_step',
                'window_release_distance': 'window_release_distance',
                'max_continuity_error': 'recovery.max_continuity_error'}


def preset_values(key: str) -> dict:
    """The settings (plain-dict keys) preset ``key`` sets."""
    from foamflow.base.dynamic_mesh import remesh_presets as rp
    v = rp.PRESETS[key].values
    return {'trigger.check_interval_steps': int(v['check_interval_steps']),
            'check_mesh_every_step': bool(v['check_mesh_every_step']),
            'window_release_distance': float(v['window_release_distance']),
            'recovery.max_continuity_error': float(v['max_continuity_error'])}


def preset_match(values: dict) -> str:
    """The preset whose four values equal ``values`` (plain-dict or preset keys), else ''."""
    from foamflow.base.dynamic_mesh import remesh_presets as rp
    flat = {p: values.get(p, values.get(k)) for p, k in _PRESET_KEYS.items()}
    return rp.match(flat)


def preset_keys() -> tuple:
    from foamflow.base.dynamic_mesh import remesh_presets as rp
    return tuple(rp.ORDER)


__all__ = ['schema', 'to_dict', 'from_dict', 'problems', 'refusal', 'apply_values', 'delete_needs_confirm',
           'presets', 'preset_values', 'preset_match', 'preset_keys', 'DELETE_CONFIRM_TEXT', 'PREFIX']


# T8-S7 A5-5 (2026-11-23), at the tail: local-window remeshing whose zones fail their rules is
# refused here, with the generation's sentence (case_zones.choice_refusal / refusal_message), not
# only at case generation. remesh.settings.set, remesh.presets.apply and the Dynamic Mesh page Save
# (RemeshPanel.apply) all run this rule; nothing changes when it refuses.
_apply_values_unzoned = apply_values


def apply_values(dynamicMesh, region: str, values: dict):     # noqa: F811
    s = from_dict(values, stored(dynamicMesh, region))
    if not problems(s):
        from foamflow.services.dynamic_mesh.remesh.case_zones import choice_refusal
        if text := choice_refusal(dynamicMesh, region or '', s):
            raise ValidationFailed(text, errors=[FieldError('formulation', 'not_applicable', text, reason='zones_ineligible')],
                                   problems=[text])
    return _apply_values_unzoned(dynamicMesh, region, values)


apply_values.__wrapped__ = _apply_values_unzoned


# ==== FF-0795: a stored U_ref of 0 is settled by one rule for the window and the API =====
_apply_values_unsettled = apply_values


def apply_values(dynamicMesh, region: str, values: dict):   # noqa: F811 -- FF-0795 wrapper
    from foamflow.base.dynamic_mesh.remesh_settings import settle_u_ref
    return _apply_values_unsettled(dynamicMesh, region, settle_u_ref(values, stored(dynamicMesh, region)))


apply_values.__wrapped__ = _apply_values_unsettled
