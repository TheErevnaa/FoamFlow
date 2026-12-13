# -*- coding: utf-8 -*-
"""FF-H1365 (step OD, item B1, 2026-11-27): a free-stream boundary with the region started at another
velocity.

What OpenFOAM 13 does (ref_OpenFOAM-13 tag 20260212):

* freestreamVelocity and freestreamPressure are mixed conditions whose value fraction follows the
  flux direction of each face, ``0.5 -/+ 0.5*(Up & nf)/|Up|``
  (src/finiteVolume/fields/fvPatchFields/derived/freestreamVelocity/freestreamVelocityFvPatchVectorField.C:96-107,
  .../freestreamPressure/freestreamPressureFvPatchScalarField.C:130-141). Where the flow leaves or turns
  back at a face, the face's p is left to the solution (step Q2 group B, G3 / G5).
* The v13 tutorials that use the pair start the internal field at the free-stream value:
  tutorials/incompressibleFluid/airFoil2D/0/U:18 (internalField uniform (25.75 3.62 0), freestreamValue
  $internalField :25,31), tutorials/incompressibleFluid/rotor2D/0/U:19 (uniform (1 0 0), :34
  $internalField), tutorials/fluid/aerofoilNACA0012/0/U:20 (uniform $Uinlet, :27 $Uinlet) and
  tutorials/fluid/aerofoilNACA0012Steady/0/U:29 (uniform $Uinlet, :36). The one exception,
  tutorials/incompressibleFluid/drivaerFastback/0/U:25 (uniform (0 0 0)), fixes the inlet velocity
  (fixedValue, :32) and uses freestream only on the far field (:40).
* Step Q2 (group B, G5): six r1b cases with a free-stream boundary started from rest diverged in the first
  steps; the same cases with the initial velocity set to the free-stream value ran (c97b, c57b).
  0012@s13 (the same pair, from rest) runs, so the start is not refused.

The owner's decision (Q2-B Q1, 2026-11-27): no default changes; the Initialization panel warns when a region
has a free-stream boundary and its initial velocity differs from the free-stream value, and offers one action,
``initialization.free_stream_velocity.apply``, that sets the initial velocity to it. The panel's button calls
the same operation an API client calls (one code path); the write itself is the page's own save
(``initialization.page.save``, ``page_ops.page_save_all``) with the three velocity boxes.

Not warned (nothing to compare): a solid region, a free stream fixed in an MRF frame (its value is relative to
the rotating zone, MRFFreestreamVelocityFvPatchVectorField.C:41), a free stream with no speed or a zero
direction (generation refuses it), an initial velocity that is not a plain number, and Hybrid initialization
(potentialFoam computes the initial U from the boundaries).
"""
from __future__ import annotations

import math

from ..errors import NotFound, PreconditionFailed
from . import page_rules as rules

WARNING = ('The free stream {boundary} is ({fs}) m/s, but the initial velocity of region [{region}] is ({u0}) '
           'm/s. A free-stream boundary switches each face between fixed velocity and fixed pressure with the '
           'flow direction (freestreamVelocityFvPatchVectorField.C:96-107, '
           'freestreamPressureFvPatchScalarField.C:130-141); started at another velocity, the run can diverge '
           'in its first steps. The OpenFOAM 13 free-stream tutorials start the internal field at the '
           'free-stream value (incompressibleFluid/airFoil2D/0/U:18). Use "Set initial velocity to the '
           'free-stream value" to do the same.')
ACTION = 'Set initial velocity to the free-stream value'
NO_FREE_STREAM = ('Region [{region}] has no free-stream boundary whose velocity can be read (a Free Stream '
                  'boundary with a speed and a non-zero direction, not fixed in an MRF frame). Accepted on a '
                  'region with such a boundary.')
NOT_A_FREE_STREAM = ('{boundary!r} is not a readable free-stream boundary of region [{region}]; '
                     'accepted: {names}.')

_COMPONENTS = ('x_velocity', 'y_velocity', 'z_velocity')


def _num(text):
    try:
        value = float(str(text).strip())
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _fmt(vec) -> str:
    return ' '.join(f'{c:g}' for c in vec)


def free_stream_velocity(reader, bcid):
    """The vector the writer puts in ``freestreamValue`` (u.py ``_constructFreestreamVelocity``: speed times
    the unit flow direction), or None when it cannot be read here (no speed, a zero direction, an MRF frame)."""
    from foamflow.coredb.boundary_db import BoundaryDB
    xpath = BoundaryDB.getXPath(bcid) + '/freeStream'
    try:
        if reader.exists(xpath + '/mrfFrame') and reader.getValue(xpath + '/mrfFrame') == 'true':
            return None
        dx, dy, dz = reader.getFlowDirection(xpath + '/flowDirection')
        speed = _num(reader.getValue(xpath + '/speed'))
    except (LookupError, ValueError, TypeError):
        return None
    mag = math.sqrt(dx ** 2 + dy ** 2 + dz ** 2)
    if speed is None or mag <= 0:
        return None
    return [speed * dx / mag, speed * dy / mag, speed * dz / mag]


def free_streams(reader, region) -> list:
    """``[(boundary name, velocity)]`` of the region's free-stream boundaries that can be read, in order."""
    out = []
    for bcid, name, bctype in reader.getBoundaryConditions(region):
        if bctype == 'freeStream':
            vec = free_stream_velocity(reader, bcid)
            if vec is not None:
                out.append((name, vec))
    return out


def _same(a, b) -> bool:
    scale = max(1.0, *(abs(c) for c in a), *(abs(c) for c in b))
    return all(math.isclose(x, y, rel_tol=1e-6, abs_tol=1e-9 * scale) for x, y in zip(a, b))


def state(region, values=None, reader=None) -> dict:
    """``{region, warning, boundary, free_stream_velocity, initial_velocity}``: the panel's warning ('' for
    none) against the stored initial velocity, or against ``values`` ({x_velocity, y_velocity, z_velocity}
    texts as the boxes show them) when given."""
    from foamflow.coredb.coredb_reader import CoreDBReader
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    reader = reader or CoreDBReader()
    out = {'region': region, 'warning': '', 'boundary': '', 'free_stream_velocity': None,
           'initial_velocity': None}
    if region not in [r for r, _t in rules.tabs(reader)]:
        raise NotFound(f'no region {region!r}', field='region')
    if not MaterialDB.isFluid(RegionDB.getMaterial(region)):
        return out
    streams = free_streams(reader, region)
    if not streams:
        return out
    name, vec = streams[0]
    out['boundary'], out['free_stream_velocity'] = name, vec
    texts = rules.initial_values_read(reader, region)
    texts.update({k: v for k, v in (values or {}).items() if k in _COMPONENTS})
    u0 = [_num(texts.get(k)) for k in _COMPONENTS]
    if any(c is None for c in u0):
        return out
    out['initial_velocity'] = u0
    first = rules.regions(reader)[0]
    hybrid = rules.potential_flow_read(reader, first).get('hybrid') and rules.hybrid_availability(reader)['enabled']
    if hybrid or _same(u0, vec):
        return out
    out['warning'] = WARNING.format(boundary=name, fs=_fmt(vec), region=rules.region_label(region), u0=_fmt(u0))
    return out


def get(region: str, values=None) -> dict:
    from ..transaction import require_case
    require_case()
    return state(region, values)


def apply(region: str, boundary=None) -> dict:
    """Sets the region's initial velocity to the free stream's (the first readable one, or ``boundary``)
    through the page's own save; the other boxes keep what is stored."""
    from foamflow.coredb import coredb
    from foamflow.coredb.coredb_reader import CoreDBReader
    from . import page_ops
    db = coredb.CoreDB()
    if region not in [r for r, _t in rules.tabs(db)]:
        raise NotFound(f'no region {region!r}', field='region')
    streams = free_streams(CoreDBReader(), region)
    label = rules.region_label(region)
    if not streams:
        raise PreconditionFailed(NO_FREE_STREAM.format(region=label), reason='no_free_stream')
    if boundary:
        chosen = [s for s in streams if s[0] == boundary]
        if not chosen:
            raise NotFound(NOT_A_FREE_STREAM.format(boundary=boundary, region=label,
                                                    names=', '.join(n for n, _v in streams)), field='boundary')
        name, vec = chosen[0]
    else:
        name, vec = streams[0]
    texts = {k: repr(float(c)) for k, c in zip(_COMPONENTS, vec)}
    page_ops.page_save_all(regions={region: {'values': texts}})
    return dict(state(region), applied={'boundary': name, 'values': texts})


_STATE = {'type': 'object', 'additionalProperties': False, 'properties': {
    'region': {'type': 'string'}, 'warning': {'type': 'string'}, 'boundary': {'type': 'string'},
    'free_stream_velocity': {'type': ['array', 'null'], 'items': {'type': 'number'}},
    'initial_velocity': {'type': ['array', 'null'], 'items': {'type': 'number'}},
    'applied': {'type': 'object', 'additionalProperties': False, 'properties': {
        'boundary': {'type': 'string'},
        'values': {'type': 'object', 'additionalProperties': {'type': 'string'}}}}}}


def operations() -> list:
    from ..operations import Operation, Param
    wg = 'view.solution.initialization.initialization_widget.InitializationWidget'
    region = Param('region', 'string', description="the region's name ('' for a single-region case)")
    return [
        Operation('initialization.free_stream_velocity.get', 'initialization', get, (
            region,
            Param('values', 'object', required=False, default=None, nullable=True,
                  description='{x_velocity, y_velocity, z_velocity}: box texts to compare instead of the stored '
                  'initial velocity')),
                  result='object', result_schema=_STATE, errors=('not_found', 'no_case', 'validation_failed'),
                  description='the free-stream start warning of a region tab: a free-stream boundary whose '
                  'velocity differs from the initial velocity (warning "" when none, or when Hybrid '
                  'initialization computes U)', source=wg + '._updateFreeStreamWarning'),
        Operation('initialization.free_stream_velocity.apply', 'initialization', apply, (
            region,
            Param('boundary', 'string', required=False, default=None, nullable=True,
                  description='the free-stream boundary to take the velocity from (default: the first)')),
                  result='object', result_schema=_STATE,
                  errors=('precondition_failed', 'validation_failed', 'not_applicable', 'not_found', 'busy',
                          'no_case', 'persistence_failed'), writes=True, transaction='command',
                  refused_while_solver_runs=True,
                  description='"' + ACTION + '": the region\'s initial velocity is set to the free-stream '
                  'velocity (speed times the unit flow direction, as freestreamValue is written) through the '
                  "page's save; the other boxes keep what is stored", source=wg + '._applyFreeStreamVelocity'),
    ]
