# -*- coding: utf-8 -*-
"""Read operations of what a .foammesh hand-off offers but never fills (HO3 wave 3 lane W3B, G5).

The dialogs' pickers fill their own fields from these lists, and the dialog's OK or Save stores
them through its own operation; an API client reads the same lists here and passes the values to
that operation. One code path: both read base/boundary/handoff_datums.py and handoff_regions.py.

* ``mesh.handoff.datums`` -- the imported datums (points, axes, planes, coordinate systems) by name;
* ``mesh.handoff.bodies`` -- the regions' carried materials (selected from FoamFlow's materials or
  not), the bodies' mass, centre and inertia (rigid-body inputs), the porous zones and the fan and
  porous-jump surfaces with what was filled on them.
"""
from __future__ import annotations

from ..operations import Operation, Param

FAMILY = 'mesh'
_KINDS = ('point', 'axis', 'plane', 'frame')


def _handoff():
    from ..transaction import require_case
    require_case()
    from foamflow.openfoam.polymesh import foammesh_handoff
    return foammesh_handoff.current()


def datums(kind: str = '') -> dict:
    """The open case's imported datums, of one kind when ``kind`` is given."""
    from foamflow.base.boundary import handoff_datums
    from ..errors import FieldError, ValidationFailed
    if kind and kind not in _KINDS:
        raise ValidationFailed(errors=[FieldError('kind', 'not_a_choice', f'kind must be one of {", ".join(_KINDS)}',
                                                  choices=list(_KINDS))])
    h = _handoff()
    return {'datums': [d.toDict() for d in handoff_datums.datumsOf(h, [kind] if kind else None)],
            'skipped': handoff_datums.skippedDatums(h)}


def bodies() -> dict:
    """Regions, bodies, porous zones and jump surfaces the open case's hand-off carries."""
    from foamflow.base.boundary import handoff_jumps, handoff_regions
    h = _handoff()
    jumps = [{k: j[k] for k in ('name', 'kind', 'relation', 'paired', 'failed', 'reason', 'thickness', 'normal')}
             | {'patches': [{'region': r, 'name': n} for r, n in j['sides']]}
             for j in handoff_jumps.jumpSurfaces(h)]
    return {'materials': handoff_regions.materialStatus(h), 'bodies': handoff_regions.bodies(h),
            'porous_zones': handoff_regions.porousZones(h), 'jump_surfaces': jumps}


def operations() -> list:
    return [
        Operation('mesh.handoff.datums', FAMILY, datums,
                  (Param('kind', 'string', required=False, default='',
                         description='only datums of this kind (point, axis, plane, frame); all when empty'),),
                  result='object', reads=True, errors=('no_case', 'validation_failed'),
                  description="the imported datums of the open case's FoamMesh file, by name: {datums: [{id, name, "
                  'kind, point, direction, e1, e2}], skipped: [{name, reason}]}. A point fills a probe point or the '
                  'reference pressure location, a plane or axis a sampling plane, a frame a porous zone\'s coordinate '
                  'system, through that dialog\'s own operation; nothing is created from a datum by itself',
                  source='foamflow.base.boundary.handoff_datums'),
        Operation('mesh.handoff.bodies', FAMILY, bodies, (), result='object', reads=True,
                  errors=('no_case', 'validation_failed'),
                  description="what the open case's FoamMesh file carries about regions and bodies: {materials: "
                  '[{region, carried, mid, selectable}] (FoamFlow\'s materials decide; none is created), bodies: '
                  '[{id, name, region, mass, centre, inertia}] (rigid-body inputs, offered only), porous_zones: '
                  '[{region, zone}], jump_surfaces: [{name, kind, relation, paired, failed, reason, thickness, '
                  'normal, patches}]}',
                  source='foamflow.base.boundary.handoff_regions'),
    ]


OPERATION_IDS = ('mesh.handoff.datums', 'mesh.handoff.bodies')
