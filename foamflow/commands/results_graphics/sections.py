# -*- coding: utf-8 -*-
"""The section tool of the Results workspace as operations (family
``results.sections``; rewrite stream S6A, S6-4 part 4c).

Store operation (no window needed):

* ``plane_save`` -- a plane surface moved to an origin / normal
  (``section_save.save_plane``: one store write, one ``scaffoldUpdated``,
  through ``ResultsObjectsService.update_scaffold``).

The tool's other writes reuse the routes that already exist: Copy plane here
is the Surfaces editor's Save (``results.surfaces.save``, mode add), a
section's eye and Add are ``results.graphic_edit.item_apply`` /
``item_add``.

Window operations (the open section tool, through ``shell.host``):
section_tool.py attaches a provider as the part ``results_section``. No
section tool open: ``precondition_failed`` (reason ``no_section_tool``); the
tool not active on a plane: ``precondition_failed`` (reason ``not_active``).
Nothing here opens a dialog or a menu.
"""
from __future__ import annotations

import dataclasses
import math
from typing import Iterable

from ..errors import FieldError, NotFound, ValidationFailed
from ..operations import Operation, Param
from ..shell import host

FAMILY = 'results.sections'
PART = 'results_section'
_SRC = 'view.results.workspace.'

PRESETS = ('x', 'y', 'z', 'view')
UNITS = ('m', 'cm', 'mm', 'in')
DRAG_AXES = ('free', 'x', 'y', 'z', 'normal')
QUICK = ('contour', 'vectors', 'pathlines')


def _bad(field: str, code: str, message: str, **extra) -> ValidationFailed:
    return ValidationFailed(message, errors=[FieldError(field, code, message, **extra)])


def _fmt(value) -> str:
    return f'{float(value):.12g}'  # section_save._fmt (surface_preview_controller._format)


def _vector(field: str, label: str, value) -> tuple:
    """section_save._vector, its texts."""
    try:
        vec = tuple(float(v) for v in value)
    except (TypeError, ValueError):
        raise _bad(field, 'wrong_type', f'{label} must be three numbers.') from None
    if len(vec) != 3 or not all(math.isfinite(v) for v in vec):
        raise _bad(field, 'not_a_number', f'{label} must be three finite numbers.')
    return vec


def _live_plane(scaffold):
    from uuid import UUID
    from foamflow.base.scaffold.plane_scaffold import PlaneScaffold
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    try:
        uid = UUID(str(scaffold))
    except (TypeError, ValueError, AttributeError):
        raise _bad('scaffold', 'wrong_type', 'a surface uuid') from None
    live = ScaffoldsDB().findScaffold(uid)
    if live is None:
        raise NotFound(f'no surface {uid}', field='scaffold', id=str(uid))
    if not isinstance(live, PlaneScaffold):
        raise _bad('scaffold', 'not_a_choice', f'Scaffold {uid} is not a plane.', rule='not_a_plane')
    return live


async def plane_save(scaffold, origin, normal) -> dict:
    """Save origin / normal on the plane (section_save.save_plane, line for
    line): a zero or non-finite vector, or anything the store's check
    rejects, writes nothing."""
    from foamflow.services.results.results_objects_service import ResultsObjectsService
    live = _live_plane(scaffold)
    o = _vector('origin', 'Origin', origin)
    n = _vector('normal', 'Normal', normal)
    if math.sqrt(sum(v * v for v in n)) == 0.0:
        raise _bad('normal', 'schema_refused', 'Normal must not be the zero vector.', rule='invalid')
    values = {f'origin{a}': _fmt(v) for a, v in zip('XYZ', o)}
    values.update({f'normal{a}': _fmt(v) for a, v in zip('XYZ', n)})
    from foamflow.base.scaffold.plane_scaffold import movedBoxFields
    draft = dataclasses.replace(live, **values, **movedBoxFields(live, o, n))     # RG-149
    await ResultsObjectsService.update_scaffold(live, draft)
    return {'scaffold': str(live.uuid), 'name': live.name,
            'origin': [float(values[f'origin{a}']) for a in 'XYZ'],
            'normal': [float(values[f'normal{a}']) for a in 'XYZ']}


# --------------------------------------------------------------------------- window operations
def _live(op_id: str, method: str, params: Iterable[Param] = (), *, result: str = 'object',
          description: str = '', errors: Iterable[str] = (), writes: bool = False, transaction: str = 'none',
          check=None, asynchronous: bool = False) -> Operation:
    if asynchronous:
        async def fn(**kwargs):
            if check is not None:
                kwargs = check(**kwargs) or kwargs
            return await host.call(PART, method, **kwargs)
    else:
        def fn(**kwargs):
            if check is not None:
                kwargs = check(**kwargs) or kwargs
            return host.call(PART, method, **kwargs)
    fn.__name__ = op_id.replace('.', '_')
    fn.__qualname__ = fn.__name__
    errs = set(errors) | {'precondition_failed', 'validation_failed'}
    return Operation(op_id, FAMILY, fn, tuple(params), result=result, errors=tuple(sorted(errs)),
                     description=description, reads=True, writes=writes, needs_case=False,
                     long_running=asynchronous, transaction=transaction, paths_declared=True,
                     source=f'window:{PART}.{method}')


def _opt(name, type_, description='', **kw):
    return Param(name, type_, required=False, default=kw.pop('default', None), nullable=True,
                 description=description, **kw)


def _check_place(preset=None, flip=None, offset=None, step=None, steps=None, origin=None, normal=None):
    if origin is not None:
        origin = list(_vector('origin', 'Origin', origin))
    if normal is not None:
        normal = list(_vector('normal', 'Normal', normal))
        if not any(normal):
            raise _bad('normal', 'schema_refused', 'Normal must not be the zero vector.', rule='invalid')
    if step is not None and not step > 0:
        raise _bad('step', 'out_of_range', 'step is a positive length')
    if (origin is None) != (normal is None):
        raise _bad('origin' if origin is None else 'normal', 'missing', 'origin and normal go together')
    return {'preset': preset, 'flip': flip, 'offset': offset, 'step': step, 'steps': steps,
            'origin': origin, 'normal': normal}


def _check_sweep(steps=20, export=False):
    if not 2 <= steps <= 1000:
        raise _bad('steps', 'out_of_range', 'steps must be within 2..1000')
    return {'steps': steps, 'export': export}


_VEC = {'type': ['array', 'null'], 'items': {'type': 'number'}, 'minItems': 3, 'maxItems': 3}


def operations() -> list:
    return [
        Operation('results.sections.plane_save', FAMILY, plane_save,
                  (Param('scaffold', 'string', description='the plane surface uuid',
                         schema={'type': 'string', 'format': 'uuid'}),
                   Param('origin', 'array', description='[x, y, z] in metres',
                         schema={'type': 'array', 'items': {'type': 'number'}, 'minItems': 3, 'maxItems': 3}),
                   Param('normal', 'array', description='[x, y, z] (not zero)',
                         schema={'type': 'array', 'items': {'type': 'number'}, 'minItems': 3, 'maxItems': 3})),
                  result='object', errors=('validation_failed', 'not_found'), writes=True, transaction='layer',
                  needs_case=False, long_running=True,
                  description='edit: move a plane surface to this origin / normal (the section tool\'s save: one '
                              'store write, one surface update; values kept to 12 significant digits). Result '
                              '{scaffold, name, origin, normal}',
                  source=_SRC + 'section_save.save_plane'),
        _live('results.sections.state', 'state',
              description='query: the section tool now -- active, the plane (uuid, origin, normal, offset, '
                          'range), step, unit, lock, rescale, the sections the graphic draws, sweeping, status'),
        _live('results.sections.place', 'place',
              (_opt('preset', 'string', 'x | y | z: the normal along the axis; view: facing the camera (the origin kept)',
                    choices=PRESETS),
               _opt('flip', 'boolean', 'true: reverse the normal'),
               _opt('offset', 'number', 'the offset along the normal (metres, clamped to the model)'),
               _opt('step', 'number', 'the nudge step (metres, positive)'),
               _opt('steps', 'integer', 'nudge by this many steps (negative: back)'),
               _opt('origin', 'array', 'with normal: the plane exactly (metres)', schema=_VEC),
               _opt('normal', 'array', 'with origin', schema=_VEC)),
              check=_check_place, writes=True, transaction='layer', errors=('execution_failed',), asynchronous=True,
              description='edit: move the active section plane (preset, flip, axis offset / slider, -/+ steps, '
                          'the origin / normal boxes) and save it where it lands, as the panel does. Result: '
                          'the state'),
        _live('results.sections.options_set', 'setOptions',
              (_opt('unit', 'string', 'the panel\'s length unit', choices=UNITS),
               _opt('drag_axis', 'string', 'restrict a drag of the plane to one direction', choices=DRAG_AXES),
               _opt('locked', 'boolean', 'lock the plane: drag and the slider are blocked'),
               _opt('rescale', 'boolean', 'an auto-range legend follows the plane on release'),
               _opt('more', 'boolean', 'show the origin / normal boxes')),
              description='the panel\'s options. Result: the state'),
        _live('results.sections.copy', 'copy', writes=True, transaction='layer', errors=('execution_failed',),
              asynchronous=True,
              description='edit: Copy plane here -- a new plane surface with the source\'s settings where the '
                          'section is (results.surfaces.save, mode add), drawn as a second section. Result '
                          '{scaffold, name}'),
        _live('results.sections.sweep', 'sweep',
              (Param('steps', 'integer', required=False, default=20, description='2..1000'),
               Param('export', 'boolean', required=False, default=False,
                     description='also record the frames into the case\'s media folder')),
              check=_check_sweep, errors=('execution_failed',),
              description='Sweep: play the planes across the model (nothing saved; the plane goes back). Result '
                          '{started, steps, export}'),
        _live('results.sections.quick_graphic', 'quickGraphic',
              (Param('preset', 'string', choices=QUICK, description='Contour, Vectors or Streamlines'),),
              writes=True, transaction='layer', errors=('not_found', 'execution_failed'),
              description='edit: a graphic on this plane in one action (the plane saved where it is, then the '
                          'preset graphic created and shown). Result {preset, started}'),
        _live('results.sections.section_set', 'setSection',
              (Param('scaffold', 'string', description='a plane the graphic draws',
                     schema={'type': 'string', 'format': 'uuid'}),
               _opt('shown', 'boolean', 'tick: show or hide every display item drawing it'),
               _opt('edit', 'boolean', 'true: the section tool moves to this plane')),
              writes=True, transaction='layer', errors=('not_found',),
              description='edit: a row of the Sections group (its tick, its Edit). Result: the state'),
    ]
