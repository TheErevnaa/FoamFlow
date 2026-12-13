# -*- coding: utf-8 -*-
"""Group ``patch_interaction`` of ``boundary.fields``: the particle-wall
interaction the wall dialog embeds
(view/setup/boundary_conditions/patch_interaction_widget.py; its values are
saved by the host, wall_dialog.py ``_accept``).

* offered while a particle (DPM) model is on (the wall dialog builds the
  widget only then);
* ``type``: none, reflect, escape, trap. ``recycle`` is not offered (v13 has
  none / rebound / stick / escape only, FA-RF3-10: the widget hides it and
  shows a stored recycle as none);
* ``normal`` / ``tangential``: the coefficients of restitution, 0..1, applied
  when ``type`` is reflect (a ``$name`` batch parameter is accepted as the
  widget accepts it).

Saving rule ``steps(bcid, data)``: the block replaced whole by the
``PatchInteraction`` as updated (``BoundaryService.updatePatchInteractionInDB``),
then the document checked.
"""
from __future__ import annotations

from typing import Optional

from . import _bsteps
from .fields import Field, Table

TYPES = ('none', 'reflect', 'escape', 'trap')
LABELS = {'normal': 'Normal', 'tangential': 'Tangential'}


def offered(db, ctx) -> Optional[str]:
    from foamflow.base.model.DPM_model import DPMModelManager
    return None if DPMModelManager.isModelOn() else 'the particle-wall interaction needs a particle (DPM) model'


def number_refusal(text: str, name: str, low=None, high=None) -> Optional[str]:
    """The message ``BatchableFloatEdit.validate`` raises for ``text``, else None."""
    resolve = _parameter_value          # FF-0285: the family's one $name resolver
    from foamflow_core.validation import validateFloat
    text = (text or '').strip()
    try:
        if text.startswith('$'):
            if len(text) < 2:
                return f'{name} - Invalid Batch Parameter'
            try:
                value = resolve(text[1:])
            except LookupError:
                return f'{name} - Invalid Batch Parameter'
            try:
                validateFloat(value, name, low, high)
            except ValueError as e:
                return f'Invalid default value has been assigned to the batch parameter.\n({e})'
        else:
            validateFloat(text, name, low, high)
    except ValueError as e:
        return str(e)
    return None


def batchable(text: str):
    from foamflow.base.base import BatchableNumber
    resolve = _parameter_value          # FF-0285: the family's one $name resolver
    text = (text or '')
    default = resolve(text.strip()[1:]) if text.strip().startswith('$') else None
    return BatchableNumber(text, default)


def _code(text) -> str:
    text = (text or '').strip()
    if text.startswith('$'):
        resolve = _parameter_value      # FF-0285: the family's one $name resolver
        try:
            default = resolve(text[1:]) if len(text) > 1 else None
        except (LookupError, AttributeError):
            default = None
        if default is None:
            return 'not_a_choice'   # no such batch parameter (the reference names nothing)
        text = str(default)         # the parameter's default is checked as the number
    try:
        float(text)
    except ValueError:
        return 'not_a_number'
    return 'out_of_range'


def check(values: dict, env=None, labels=None) -> Optional[tuple]:
    labels = labels or LABELS
    if values.get('type') == 'reflect':
        for name in ('normal', 'tangential'):
            msg = number_refusal(values.get(name), labels[name], 0, 1)
            if msg:
                return name, _code(values.get(name)), msg
    return None


def steps(bcid, data) -> list:
    """The host's save of the updated ``PatchInteraction`` ``data``."""
    from lxml import etree
    from foamflow.coredb.boundary_db import BoundaryDB
    xml = etree.tostring(data.toElement(), encoding='unicode')
    return [_bsteps.replace(BoundaryDB.getXPath(str(bcid)) + '/patchInteraction', xml, 'patch_interaction'),
            _bsteps.validate()]


def _data(db, ctx):
    from foamflow.base.boundary.boundary import PatchInteraction
    return PatchInteraction.fromElement(db.getElement(ctx['xpath'] + '/patchInteraction'))


def read(db, ctx) -> dict:
    from foamflow.base.boundary.boundary import PatchInteractionType
    d = _data(db, ctx)
    kind = PatchInteractionType.NONE if d.type == PatchInteractionType.RECYCLE else d.type
    return {'type': kind.value, 'normal': d.reflect.normal.text, 'tangential': d.reflect.tangential.text}


def write(db, ctx, values, labels, env) -> list:
    from foamflow.base.boundary.boundary import PatchInteractionType
    d = _data(db, ctx)
    d.type = PatchInteractionType(values['type'])
    if d.type == PatchInteractionType.REFLECT:
        d.reflect.normal = batchable(values['normal'])
        d.reflect.tangential = batchable(values['tangential'])
    return steps(ctx['bcid'], d)


def _reflect(values, env=None) -> bool:
    return values.get('type') == 'reflect'


TABLES = [Table(
    key='patch_interaction', group='patch_interaction', types=('wall',),
    what='the particle-wall interaction', offered=offered, check=check, read=read, write=write,
    fields=(Field('type', '/patchInteraction/type', 'choice', 'Interaction', choices=TYPES),
            Field('normal', '/patchInteraction/reflect/coefficientOfRestitution/normal', 'number', 'Normal',
                  when=_reflect, when_text='type is reflect', description='coefficient of restitution, 0..1'),
            Field('tangential', '/patchInteraction/reflect/coefficientOfRestitution/tangential', 'number',
                  'Tangential', when=_reflect, when_text='type is reflect',
                  description='coefficient of restitution, 0..1')))]


__all__ = ['TYPES', 'offered', 'number_refusal', 'batchable', 'check', 'steps', 'read', 'write', 'TABLES']


# ------------------------------------------------- FF-0285 (2026-11-21; module tail)
# The three $name reads above resolved through BatchParametersDB alone; they now use the boundary
# family's one resolver (_params.parameter_value: the run's parameters, then the store's batch
# parameters), as boundary.fields.set and the outlet tables do. A name neither knows is LookupError,
# as BatchParametersDB.defaultValue answered it.
def _parameter_value(name: str) -> str:
    from ._params import parameter_value
    value = parameter_value(name)
    if value is None:
        raise LookupError(name)
    return value
