# -*- coding: utf-8 -*-
"""The Mapped dialog's Mapped Patch group (mapped_dialog.py), group
``mapped_patch`` of ``boundary.fields`` on boundaries of type mapped.

A mapped boundary is a velocity inlet whose mesh-level mapping is edited
here; the inlet values are the Velocity Inlet dialog's. The mapping is the
optional ``<mapped>`` block (written into constant/polyMesh/boundary by
polymesh/boundary.py), removed and added whole (``mappingElement``).

* ``mesh_type`` (read only): the mesh patch's type, ``mapped`` or
  ``mappedInternal`` (anything else, or no mesh, is mappedInternal, as the
  dialog);
* ``neighbour_region``: the sample region (empty: the same region);
* ``mapped``: ``neighbour_patch`` (required) and ``method`` (empty: the
  default conformal search);
* ``mappedInternal``: ``offset_mode`` -- ``direction`` with ``offset_x`` /
  ``_y`` / ``_z``, or ``normal`` with ``distance``.

The values shown are the saved block over the mesh's own entry. ``check``
holds the dialog's three refusals (``mappingData``): "Mapped Patch: the
offset must be three numbers.", "... the distance must be a number.", "... a
mapped patch needs a sample patch.".
"""
from __future__ import annotations

from typing import Optional

from . import _bsteps
from .fields import Field, Table

REFUSALS = {'offset': 'Mapped Patch: the offset must be three numbers.',
            'distance': 'Mapped Patch: the distance must be a number.',
            'patch': 'Mapped Patch: a mapped patch needs a sample patch.'}
AXES = ('offset_x', 'offset_y', 'offset_z')


def mesh_type_of(entry: dict) -> str:
    from foamflow.openfoam.polymesh.mapped_patch import mappingFromMesh
    kind = mappingFromMesh(entry)['meshType']
    return kind if kind in ('mapped', 'mappedInternal') else 'mappedInternal'


def mesh_entry(bcid) -> dict:
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.openfoam.polymesh import mapped_patch
    return mapped_patch.meshPatchEntry(BoundaryDB.getBoundaryRegion(str(bcid)), BoundaryDB.getBoundaryName(str(bcid)))


def data_of(mesh_type: str, raw: dict, texts: Optional[dict] = None):
    """``(data, refusal)``: the mapping as ``mappingElement`` takes it from the
    dialog's texts (``raw``: neighbourRegion, neighbourPatch, method,
    offsetMode, offset (three texts), distance); ``refusal`` is
    ``(field, code, message)`` or None. ``texts``: the dialog's translated
    refusals by key (offset, distance, patch)."""
    texts = {**REFUSALS, **(texts or {})}
    data = {'neighbourRegion': str(raw.get('neighbourRegion') or '').strip(),
            'neighbourPatch': str(raw.get('neighbourPatch') or '').strip(),
            'method': raw.get('method') or '',
            'offsetMode': raw.get('offsetMode'),
            'offset': [0.0, 0.0, 0.0],
            'distance': str(raw.get('distance') or '').strip()}
    if mesh_type == 'mappedInternal':
        if data['offsetMode'] == 'direction':
            try:
                data['offset'] = [float(v) for v in raw.get('offset')]
            except (TypeError, ValueError):
                return data, ('offset', 'not_a_number', texts['offset'])
        else:
            try:
                float(data['distance'])
            except ValueError:
                return data, ('distance', 'not_a_number', texts['distance'])
    elif not data['neighbourPatch']:
        return data, ('neighbour_patch', 'missing', texts['patch'])
    return data, None


def steps(db, xpath: str, mesh_type: str, data: dict) -> list:
    """The ``<mapped>`` block removed (when there) and added whole."""
    from foamflow.openfoam.polymesh.mapped_patch import mappingElement
    out = [{**_bsteps.remove(xpath + '/mapped'), 'label': 'mapped'}] if db.exists(xpath + '/mapped') else []
    return out + [_bsteps.add(xpath, mappingElement(mesh_type, data), 'mapped')]


# ----------------------------------------------------------------- boundary.fields
def _raw(values) -> dict:
    return {'neighbourRegion': values.get('neighbour_region'), 'neighbourPatch': values.get('neighbour_patch'),
            'method': values.get('method'), 'offsetMode': values.get('offset_mode'),
            'offset': [values.get(a) for a in AXES], 'distance': values.get('distance')}


def check(values, env=None) -> Optional[tuple]:
    return data_of(values['mesh_type'], _raw(values))[1]


def _read(db, ctx) -> dict:
    from foamflow.openfoam.polymesh.mapped_patch import mappingFromDB, mappingFromMesh
    entry = mesh_entry(ctx['bcid'])
    mesh = mappingFromMesh(entry)
    saved = mappingFromDB(db, ctx['xpath'])
    data = dict(mesh, **saved) if saved else mesh
    return {'mesh_type': mesh_type_of(entry), 'neighbour_region': data['neighbourRegion'],
            'neighbour_patch': data['neighbourPatch'], 'method': data['method'], 'offset_mode': data['offsetMode'],
            **{a: str(v) for a, v in zip(AXES, data['offset'])}, 'distance': str(data['distance'])}


def _write(db, ctx, values, labels, env) -> list:
    data, _refused = data_of(values['mesh_type'], _raw(values))
    return steps(db, ctx['xpath'], values['mesh_type'], data)


def _mapped(values, env=None):
    return values.get('mesh_type') == 'mapped'


def _internal(values, env=None):
    return values.get('mesh_type') != 'mapped'


def _direction(values, env=None):
    return _internal(values) and values.get('offset_mode') == 'direction'


def _normal(values, env=None):
    return _internal(values) and values.get('offset_mode') != 'direction'


def _table():
    from foamflow.openfoam.polymesh.mapped_patch import METHODS, OFFSET_MODES
    return Table(
        key='mapped_patch', types=('mapped',), group='mapped_patch', what='the Mapped Patch group',
        check=check, read=_read, write=_write,
        fields=(Field('mesh_type', '', 'choice', 'Mesh Patch Type', choices=('mapped', 'mappedInternal'),
                      leaf=False, read_only=True, description="the mesh patch's type (no mesh: mappedInternal)"),
                Field('neighbour_region', '/mapped/neighbourRegion', 'text', 'Sample Region', leaf=False,
                      description='empty: the same region'),
                Field('neighbour_patch', '/mapped/neighbourPatch', 'text', 'Sample Patch', leaf=False,
                      when=_mapped, when_text='mesh_type is mapped'),
                Field('method', '/mapped/method', 'choice', 'Sample Mode (method)', choices=METHODS, leaf=False,
                      when=_mapped, when_text='mesh_type is mapped',
                      description='empty: the default conformal search'),
                Field('offset_mode', '/mapped/offsetMode', 'choice', 'Offset Mode', choices=OFFSET_MODES,
                      leaf=False, when=_internal, when_text='mesh_type is mappedInternal'),
                *(Field(a, f'/mapped/offset/{a[-1]}', 'number', f'Offset {a[-1].upper()}', leaf=False,
                        when=_direction, when_text='mesh_type is mappedInternal and offset_mode is direction')
                  for a in AXES),
                Field('distance', '/mapped/distance', 'number', 'Distance', leaf=False, when=_normal,
                      when_text='mesh_type is mappedInternal and offset_mode is normal')))


TABLES = [_table()]


__all__ = ['REFUSALS', 'AXES', 'mesh_type_of', 'mesh_entry', 'data_of', 'steps', 'check', 'TABLES']
