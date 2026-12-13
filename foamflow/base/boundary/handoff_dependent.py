# -*- coding: utf-8 -*-
"""Values the person applied that depend on the file's geometry (HO3 wave 4 lane W4B, plan G7).

The re-import summary lists a geometry change only where a value the person applied depended on it
(owner, wave 4). Today that is the inlet velocity the Velocity Inlet dialog fills from a flow rate and the
opening's area (W3A: velocity = flow rate / area): when the person presses "Fill velocity" and OK stores
that velocity, the record keeps ``openingFlowRate`` = {flowRate, area, specification, velocity} by the
patch's stable id. On a re-import whose opening area changed, an inlet that still holds that velocity is
listed with the velocity the same flow rate gives over the new area; the value itself is kept (it is the
person's applied value, never rewritten from carried data). A velocity the person changed since is no
longer dependent and is dropped from the record.

The other dependent value, the reference area from the 2D depth, is W2A's (foammesh_reimport, W2A block).
"""
from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)

FIELD_OPENING_FLOW_RATE = 'openingFlowRate'
RELATIVE_XPATH = '/velocityInlet/velocity'


def velocityOf(db, bcid) -> Optional[dict]:
    """``{specification, velocity}`` the store holds for a velocity inlet: the magnitude text for
    Magnitude (normal), the three component texts for Component; None for another specification."""
    from foamflow.coredb.boundary_db import BoundaryDB
    xpath = BoundaryDB.getXPath(bcid) + RELATIVE_XPATH
    try:
        spec = db.getValue(xpath + '/specification')
        if spec == 'magnitudeNormal':
            return {'specification': spec, 'velocity': db.getValue(xpath + '/magnitudeNormal/constant')}
        if spec == 'component':
            return {'specification': spec,
                    'velocity': [db.getValue(f'{xpath}/component/constant/{c}') for c in 'xyz']}
    except Exception:  # noqa: BLE001 - not a velocity inlet: nothing depends on the opening
        logger.debug('velocity of boundary %s not readable', bcid, exc_info=True)
    return None


def _same(a, b) -> bool:
    def num(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return v
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(num(x) == num(y) for x, y in zip(a, b))
    return num(a) == num(b)


def recordOpeningFill(bcid, applied: dict) -> bool:
    """After OK stored the dialog: the velocity filled from a flow rate (``applied`` = {flowRate, area,
    specification, velocity}) is recorded when the store holds exactly that velocity. True when recorded."""
    from foamflow.base.boundary import handoff_values as hv
    from foamflow.coredb import coredb
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.openfoam.polymesh import foammesh_handoff
    if not applied:
        return False
    now = velocityOf(coredb.CoreDB(), bcid)
    if now is None or now['specification'] != applied.get('specification') \
            or not _same(now['velocity'], applied.get('velocity')):
        return False
    handoff = foammesh_handoff.current()
    if handoff is None:
        return False
    rname, name = BoundaryDB.getBoundaryRegion(bcid), BoundaryDB.getBoundaryName(bcid)
    value = {'flowRate': str(applied['flowRate']), 'area': float(applied['area']),
             'specification': now['specification'], 'velocity': now['velocity']}
    return hv.fill_from_offer(handoff.patchStableId(rname, name), FIELD_OPENING_FLOW_RATE, value,
                              target=hv.patch_target(rname, name), page=hv.PAGE_BOUNDARY_CONDITIONS)


def newVelocity(entry: dict, area: Optional[float]):
    """The velocity the recorded flow rate gives over ``area``, in the recorded specification's shape
    (texts), or None."""
    from foamflow.base.boundary import handoff_setup
    speed = handoff_setup.velocityFromFlowRate(entry.get('flowRate'), area)
    if speed is None:
        return None
    if entry.get('specification') == 'component':
        try:
            old = [float(v) for v in entry.get('velocity') or []]
            mag = sum(v * v for v in old) ** 0.5
            return [handoff_setup.fmt(speed * v / mag) for v in old] if mag > 0.0 else None
        except (TypeError, ValueError):
            return None
    return handoff_setup.fmt(speed)


# ------------------------------------------------- HO3 lane W5 (owner decision 2026-12-07, item 3; module tail)
# One code path for the person and the API: the boundary save operation (``boundary.fields.set``) takes the
# optional ``opening_flow_rate`` the Velocity Inlet dialog's "Fill velocity" takes. The operation fills the
# velocity from it (flow rate / the opening's area, along the inward normal for Component), writes it with
# the dialog's own checks and records ``openingFlowRate`` (recordOpeningFill above), so a re-import lists the
# dependent velocity whichever way it was saved. The dialog's OK passes the flow rate to the operation and no
# longer records it itself. Filling stays a convenience: the velocity is a fixed value, it does not follow
# the flow rate. To hold the flow rate itself, v13's native inlet is flowRateInletVelocity (FoamFlow's Flow
# Rate Inlet), with volumetricFlowRate or massFlowRate
# (ref_OpenFOAM-13 src/finiteVolume/fields/fvPatchFields/derived/flowRateInletVelocity/
# flowRateInletVelocityFvPatchVectorField.H:45-46, .C:169-189); FoamFlow never switches a boundary to it.
# Appended so no cited line moves (FF-H712).
PARAM_OPENING_FLOW_RATE = 'opening_flow_rate'
NATIVE_INLET_NOTE = ('To hold the flow rate itself constant (the velocity then follows the opening area), use '
                     'the Flow Rate Inlet boundary: v13 flowRateInletVelocity with volumetricFlowRate or '
                     'massFlowRate. FoamFlow does not switch the boundary for you.')
_TOLERANCE = 1e-9


def _num(value) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _close(a, b) -> bool:
    x, y = _num(a), _num(b)
    return x is not None and y is not None and abs(x - y) <= _TOLERANCE * max(1.0, abs(x), abs(y))


def planOpeningFill(bcid, flowRate, values: dict, stored: dict) -> dict:
    """The velocity ``flowRate`` (m³/s) fills on velocity inlet ``bcid``, as the dialog's "Fill velocity"
    fills it: ``{'values': {field: text}, 'applied': {flowRate, area, specification, velocity}}``.

    ``values`` are the call's own values (they win over ``stored``, the boundary's stored values) for the
    specification, coordinate system and profile. Raises ``ValueError(field, code, message)`` (a tuple in
    ``args``) when the flow rate is refused, with the reason and what makes it accepted."""
    from foamflow.base.boundary import handoff_setup
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.commands.boundary import velocity_inlet as vi
    P = PARAM_OPENING_FLOW_RATE
    offer = handoff_setup.openingOffer(BoundaryDB.getBoundaryRegion(bcid), BoundaryDB.getBoundaryName(bcid))
    area = offer.get('area') if offer else None
    if area is None:
        raise ValueError(P, 'not_applicable',
                         f'{P} is refused: the FoamMesh file gives this patch no opening area. Accepted on a '
                         f'velocity inlet whose .foammesh file gives the opening\'s area (mesh.handoff.offers '
                         f'lists it); otherwise give the velocity itself.')
    speed = handoff_setup.velocityFromFlowRate(flowRate, area)
    if speed is None:
        raise ValueError(P, 'out_of_range', f'{P} is refused: {flowRate!r} is not a positive volumetric flow rate. '
                                            f'Enter a number above 0 (m³/s).')
    merged = {**(stored or {}), **(values or {})}
    spec, coord, profile = merged.get('specification'), merged.get('coordinate_system'), merged.get('profile')
    if spec == vi.MAGNITUDE and profile == vi.CONSTANT:
        fill = {'magnitude': handoff_setup.fmt(speed)}
        velocity = fill['magnitude']
    elif spec == vi.COMPONENT and coord == vi.CARTESIAN and profile == vi.CONSTANT:
        inward = offer.get('inward')
        if inward is None:
            raise ValueError(P, 'not_applicable',
                             f'{P} is refused for Component: the FoamMesh file gives this opening no normal. '
                             f'Accepted with specification magnitudeNormal, or give the components yourself.')
        velocity = [handoff_setup.fmt(speed * float(n)) for n in inward]
        fill = {f'constant_{a}': v for a, v in zip('xyz', velocity)}
    else:
        raise ValueError(P, 'not_applicable',
                         f'{P} is refused: it fills a constant velocity, and this inlet is {spec} / {coord} / '
                         f'{profile}. Accepted with profile constant and specification magnitudeNormal, or '
                         f'component in cartesian coordinates.')
    for name, text in fill.items():
        given = (values or {}).get(name)
        if given not in (None, '') and not _close(given, text):
            raise ValueError(P, 'cross_field',
                             f'{P} is refused: it gives {name} = {text}, and values.{name} gives {given}. '
                             f'Accepted with one of them, or with the velocity the flow rate gives.')
    return {'values': fill, 'applied': {'flowRate': str(flowRate).strip(), 'area': float(area),
                                        'specification': spec, 'velocity': velocity}}
