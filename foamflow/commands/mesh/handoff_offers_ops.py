# -*- coding: utf-8 -*-
"""The offers of a .foammesh hand-off, for an API client (HO3 wave 4 lane W4B; owner decision 2026-12-06
night, W3B question 4).

* ``mesh.handoff.offers`` (read only) -- everything the pages offer from the open case's FoamMesh file
  (W2A and W3A): the 2D / wedge set-up, each rotating part's zone, centre and axis, the force-monitor
  centre and axes, gravity, the domain bounds and the region / zone boxes, the reference lengths, and per
  boundary the opening (inlet flow rate -> mean velocity), a cylindrical wall's axis, the rotational
  periodic transform and the rotating zones a wall touches. Nothing is applied: each offer names the
  operation that applies it (``applies_through``), the same Save operation the page's button uses.
* ``mesh.handoff.dimensionality.apply`` (writes) -- the Boundary Conditions page's 2D / wedge banner:
  each pending front/back or wedge patch through ``boundary.type.set`` (the picker's path), and every
  patch of the offer recorded as filled from the file (``boundaryType``), so the reset arrow
  (``boundary.type.reset``) brings the type back after the person changes it.

One code path: the page's banner calls the apply operation, and every list here is read through the
same functions the pages call (base/boundary/handoff_offers.py, handoff_setup.py, zone_links.py).
"""
from __future__ import annotations

import logging
from typing import Optional

from ..operations import Operation, Param

logger = logging.getLogger(__name__)

FAMILY = 'mesh'
BASIS_DIMENSIONALITY = 'dimensionality'

APPLIES_THROUGH = {
    'dimensionality': 'mesh.handoff.dimensionality.apply',
    'rotating_parts': 'the Cell Zone Conditions save (cell zone MRF / motion operations)',
    'force': 'monitors.force.create / monitors.force.edit',
    'gravity': 'the General page save (general operations)',
    'bounds': 'the Initialization save (initialization operations)',
    'boxes': 'the Initialization / cell zone save that takes the box',
    'reference_lengths': 'the Reference Values save (reference values operations)',
    'opening': 'the velocity inlet save (boundary conditions save)',
    'cylinder_axis': 'the wall save (rotating wall motion)',
    'periodic': 'the interface save (rotational periodic transform)',
    'wall_zones': 'the wall save (rotating wall motion)',
}


def _require_case():
    from ..transaction import require_case
    require_case()


def _gravityTexts(db) -> Optional[list]:
    from foamflow.coredb.general_db import GeneralDB
    xpath = GeneralDB.OPERATING_CONDITIONS_XPATH + '/gravity/direction'
    try:
        return [db.getValue(f'{xpath}/{c}') for c in 'xyz'] if db.exists(xpath) else None
    except Exception:  # noqa: BLE001 - no gravity in the store: standard magnitude
        return None


def _bcids(db, bcid=None) -> list:
    """``[(bcid, region, name)]``: every boundary, or the one given (ValidationFailed when unknown)."""
    from ..errors import FieldError, ValidationFailed
    out = []
    for rname in db.getRegions():
        for b, name, _type in db.getBoundaryConditions(rname):
            out.append((int(b), rname, name))
    if bcid is not None:
        out = [o for o in out if o[0] == int(bcid)]
        if not out:
            raise ValidationFailed(errors=[FieldError('bcid', 'not_a_choice', f'no boundary {bcid}', reason='not_found')])
    return out


def _safe(fn, *args, default=None, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception:  # noqa: BLE001 - an offer that cannot be worked out is not offered
        logger.debug('offer %s not worked out', getattr(fn, '__name__', fn), exc_info=True)
        return default


def boundaryOffers(db, bcid: int, rname: str, name: str, flow_rate=None) -> Optional[dict]:
    """The offers of one boundary, or None when it has none."""
    from foamflow.base.boundary import handoff_setup, zone_links
    out = {'bcid': bcid, 'region': rname, 'name': name}
    opening = _safe(handoff_setup.openingOffer, rname, name)
    if opening is not None:
        opening = dict(opening)
        if flow_rate is not None:
            v = handoff_setup.velocityFromFlowRate(flow_rate, opening.get('area'))
            opening['flow_rate'] = flow_rate
            opening['velocity'] = handoff_setup.fmt(v) if v is not None else None
        out['opening'] = opening
    for key, fn in (('cylinder_axis', handoff_setup.cylinderAxisOffer), ('periodic', handoff_setup.periodicOffer)):
        value = _safe(fn, rname, name)
        if value is not None:
            out[key] = value
    zones = _safe(zone_links.wallZoneOffers, bcid, db, default=[])
    if zones:
        out['wall_zones'] = zones
    return out if len(out) > 3 else None


def offers(flow_rate=None, bcid=None) -> dict:
    """Everything the open case's FoamMesh file offers the pages, and the operation that applies each."""
    from foamflow.base.boundary import handoff_offers, handoff_setup, zone_links
    from foamflow.coredb import coredb
    from ..errors import FieldError, ValidationFailed
    _require_case()
    if flow_rate is not None:
        try:
            if float(flow_rate) <= 0.0:
                raise ValueError
        except (TypeError, ValueError):
            raise ValidationFailed(errors=[FieldError('flow_rate', 'out_of_range',
                                                      'flow_rate must be a positive number (m³/s)')]) from None
    db = coredb.CoreDB()
    dims = _safe(handoff_offers.dimensionality_offer, db=db)
    if dims is not None:
        dims = dict(dims, depth=_safe(handoff_offers.reference_depth))
    boxes = {}
    for rname in db.getRegions():
        found = _safe(handoff_offers.box_offers, rname, default=[])
        if found:
            boxes[rname] = found
    boundaries = [b for b in (boundaryOffers(db, *row, flow_rate=flow_rate) for row in _bcids(db, bcid)) if b]
    return {
        'dimensionality': dims,
        'rotating_parts': _safe(handoff_setup.rotatingParts, default=[]),
        'force': {'file': _safe(handoff_setup.forceOffers, default=[]),
                  'zones': _safe(zone_links.forceZoneOffers, None, db, default=[])},
        'gravity': _safe(handoff_setup.gravityOffer, _gravityTexts(db)),
        'bounds': _safe(handoff_setup.boundsOffer),
        'boxes': boxes,
        'reference_lengths': _safe(handoff_setup.referenceLengthOffers, default=[]),
        'boundaries': boundaries,
        'applies_through': dict(APPLIES_THROUGH),
    }


def applyDimensionality() -> dict:
    """The 2D / wedge banner's apply: pending patches through boundary.type.set, every patch of the offer
    recorded as filled from the file. ValidationFailed when the file offers no 2D / wedge set-up."""
    from foamflow.base.boundary import handoff_offers, handoff_values
    from foamflow.coredb import coredb
    from foamflow.openfoam.polymesh import foammesh_handoff
    from ..errors import FieldError, ValidationFailed
    from ..session import session
    _require_case()
    offer = handoff_offers.dimensionality_offer(db=coredb.CoreDB())
    if offer is None:
        raise ValidationFailed(errors=[FieldError(
            'dimensionality', 'not_applicable', "the open case's FoamMesh file offers no 2D or wedge set-up "
            '(a 3D mesh, no file, or a mesh changed since FoamMesh wrote it)')])
    reloaded, applied = set(), []
    for bcid in offer['pending']:
        result = session().call('boundary.type.set', {'bcid': int(bcid), 'type': offer['type']})
        applied.append(int(bcid))
        reloaded.update(int(r) for r in (result or {}).get('reloaded') or [])
    record = handoff_values.for_case()
    handoff = foammesh_handoff.current()
    if record is not None and handoff is not None:
        for p in offer['patches']:
            target = dict(handoff_values.patch_target(p['region'], p['name']), basis=BASIS_DIMENSIONALITY)
            record.set_filled(handoff.patchStableId(p['region'], p['name']), handoff_values.FIELD_BOUNDARY_TYPE,
                              offer['type'], target=target, page=handoff_values.PAGE_BOUNDARY_CONDITIONS)
        try:
            record.save()
        except OSError:
            logger.warning('The record of hand-off values could not be written.', exc_info=True)
    return {'dimensionality': offer['dimensionality'], 'type': offer['type'], 'applied': applied,
            'recorded': [int(p['bcid']) for p in offer['patches']], 'reloaded': sorted(reloaded - set(applied))}


def operations() -> list:
    return [
        Operation('mesh.handoff.offers', FAMILY, offers,
                  (Param('flow_rate', 'number', required=False, default=None, nullable=True,
                         description='a volumetric inlet flow rate (m³/s): each opening offer then carries the '
                                     'mean velocity flow rate / area'),
                   Param('bcid', 'integer', required=False, default=None, nullable=True,
                         description='only this boundary\'s offers; all boundaries when empty')),
                  result='object', reads=True, errors=('no_case', 'validation_failed'),
                  description="what the open case's FoamMesh file offers the pages, read only: {dimensionality "
                  '(2D / wedge patches, pending, depth), rotating_parts [{zone, origin, axis, diameter...}], force '
                  '{file: [{label, drag, lift, pitch, centre}], zones: [{czid, zone, centre, axis}]}, gravity '
                  '{vector, basis, text}, bounds {min, max}, boxes {region: [{kind, name, min, max}]}, '
                  'reference_lengths [{label, length}], boundaries [{bcid, region, name, opening {area, inward, '
                  'velocity}, cylinder_axis, periodic, wall_zones}], applies_through {offer: operation}}. Nothing '
                  'is applied: each offer is applied through the Save operation named in applies_through',
                  source='foamflow.base.boundary.handoff_offers'),
        Operation('mesh.handoff.dimensionality.apply', FAMILY, applyDimensionality, (), result='object',
                  reads=False, writes=True, transaction='command', refused_while_solver_runs=True,
                  errors=('no_case', 'validation_failed', 'not_found', 'persistence_failed', 'busy'),
                  description="apply the 2D / wedge set-up the open case's FoamMesh file offers (the Boundary "
                  "Conditions page's banner): each front/back or wedge patch takes Empty or Wedge through "
                  'boundary.type.set, and is recorded as filled from the file so boundary.type.reset restores '
                  'it. {dimensionality, type, applied: [bcid], recorded: [bcid], reloaded: [bcid]}',
                  source='foamflow.base.boundary.handoff_offers.dimensionality_offer'),
    ]


OPERATION_IDS = ('mesh.handoff.offers', 'mesh.handoff.dimensionality.apply')
