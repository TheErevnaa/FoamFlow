# -*- coding: utf-8 -*-
"""Table ``thermoCoupledWall`` of ``boundary.fields``: the thermally coupled
wall dialog (thermo_coupled_wall_dialog.py), in one transaction:

* ``coupled_boundary`` -- the partner, paired both ways first
  (``cyclic.pair_plan``: old partners released, a partner of another type
  retyped; note ``partner_type_changed``);
* ``slip_interface`` -- the interface's shear condition (slip / noSlip);
* ``moving_mapped_wall`` -- movingMappedWallVelocity: the wall moves with the
  partner region's mesh (offered only when that region has a moving mesh and
  the interface is not slip); stored as the wall motion (movingWall with
  meshMotion, else stationaryWall);
* ``wall_function`` / ``thermal_wall_function`` -- the nut and alphat wall
  function choices (an existing leaf is updated with the dialog's label, an
  absent one created only for a choice other than auto);
* ``coupledQs``, ``coupledQ``, ``multiphaseTemperature``,
  ``solidRadiationEmissivity`` -- the thermal extras (thermal_extras.py; the
  multiphase type offered only on multiphaseEuler, saved false otherwise);
* ``wall_layers_on`` / ``wall_layers`` -- with the energy model on, the wall
  layers ``[[thickness, thermal conductivity], ...]`` (wall_layers.py); the
  partner's are switched off and take the reversed lists.

The only refusal of the dialog's own is a missing partner ("Select Coupled
Boundary"); the store refuses the numbers with the dialog's labels.
"""
from __future__ import annotations

from typing import Optional

from . import _bsteps
from . import thermal_extras as _extras
from . import wall_layers as _layers
from .coupled import PARTNER, _pair, missing_partner, partners
from .fields import Field, Table

NS = 'https://foamflow.org'
WALL_FUNCTIONS = ('auto', 'spalding', 'logLaw', 'nutk', 'resolved')
THERMAL_WALL_FUNCTIONS = ('auto', 'standard', 'jayatilleke')
EXTRAS = ('coupledQs', 'coupledQ', 'multiphaseTemperature', 'solidRadiationEmissivity')
LAYERS = '/thermoCoupledWall/temperature/wallLayers'
LABELS = {'wall_function': 'Wall Function Option', 'thermal_wall_function': 'Thermal Wall Function',
          **_layers.LABELS}


def energy_on(db) -> bool:
    from foamflow.coredb.models_db import ModelsDB
    return ModelsDB.isEnergyModelOn(db)


def neighbour_moves(partner) -> bool:
    """The partner's region has a moving mesh (the dialog's offer of the moving-mapped wall)."""
    if not partner or str(partner) == '0':
        return False
    try:
        from foamflow.coredb.boundary_db import BoundaryDB
        from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
        return bool(DynamicMeshService().hasMotionForRegion(BoundaryDB.getBoundaryRegion(str(partner))))
    except Exception:                                # noqa: BLE001 - the dialog's own fallback: not offered
        return False


def multiphase_offered(rname=None) -> bool:
    from foamflow.openfoam.boundary_conditions import gbcs_thermal
    return bool(gbcs_thermal.multiphase_euler(rname))


def moving_mapped_on(values) -> bool:
    return bool(values.get('moving_mapped_wall')) and not values.get('slip_interface') and neighbour_moves(
        values.get('coupled_boundary'))


def optional_choice_steps(db, xpath: str, rel: str, value: str, name: str, label) -> list:
    """An optional leaf of wall/turbulence: updated when present, created only off its default auto."""
    leaf = xpath + rel
    if db.exists(leaf):
        return [_bsteps.setNoted(leaf, value, name, label)]
    if value != 'auto':
        parent, tag = leaf.rsplit('/', 1)
        return [_bsteps.add(parent, f'<{tag} xmlns="{NS}">{value}</{tag}>', name)]
    return []


def extras_values(values) -> dict:
    """{leaf: text} of the extras in the widget's order (edits, then ticks)."""
    out = {'coupledQs': str(values.get('coupledQs') or '').strip(),
           'coupledQ': str(values.get('coupledQ') or '').strip()}
    multiphase = bool(values.get('multiphaseTemperature')) and multiphase_offered()
    out['multiphaseTemperature'] = 'true' if multiphase else 'false'
    out['solidRadiationEmissivity'] = 'true' if values.get('solidRadiationEmissivity') else 'false'
    return out


def shear_steps(xpath: str, slip: bool) -> list:
    from foamflow.coredb.boundary_db import ShearCondition
    return [_bsteps.setNoted(xpath + '/wall/velocity/shearCondition',
                             (ShearCondition.SLIP if slip else ShearCondition.NO_SLIP).value, 'slip_interface', None)]


def motion_steps(xpath: str, on: bool) -> list:
    """The wall motion: movingWall with meshMotion when the moving-mapped wall is on, else stationaryWall."""
    from foamflow.coredb.boundary_db import MovingWallMotion, WallMotion
    out = [_bsteps.setNoted(xpath + '/wall/velocity/wallMotion/type',
                            (WallMotion.MOVING_WALL if on else WallMotion.STATIONARY_WALL).value,
                            'moving_mapped_wall', None)]
    if on:
        out.append(_bsteps.setNoted(xpath + '/wall/velocity/wallMotion/movingWall/motion',
                                    MovingWallMotion.MESH_MOTION.value, 'moving_mapped_wall', None))
    return out


def wall_function_steps(db, xpath: str, value, label=LABELS['wall_function']) -> list:
    return optional_choice_steps(db, xpath, '/wall/turbulence/wallFunction', value or 'auto', 'wall_function', label)


def thermal_wall_function_steps(db, xpath: str, value, label=LABELS['thermal_wall_function']) -> list:
    return optional_choice_steps(db, xpath, '/wall/turbulence/thermalWallFunction', value or 'auto',
                                 'thermal_wall_function', label)


def steps(db, xpath: str, partner_xpath: Optional[str], values: dict, labels: Optional[dict] = None,
          energy: Optional[bool] = None) -> list:
    """The dialog's writes after the pair, in its order."""
    labels = {**LABELS, **(labels or {})}
    out = shear_steps(xpath, bool(values.get('slip_interface')))
    out += motion_steps(xpath, moving_mapped_on(values))
    out += thermal_wall_function_steps(db, xpath, values.get('thermal_wall_function'),
                                       labels['thermal_wall_function'])
    out += wall_function_steps(db, xpath, values.get('wall_function'), labels['wall_function'])
    out += _extras.steps(db, xpath, extras_values(values))
    if energy_on(db) if energy is None else energy:
        layers_on = bool(values.get('wall_layers_on'))
        out += _layers.steps(xpath + LAYERS, layers_on, values.get('wall_layers'), labels)
        if partner_xpath:
            out += _layers.partner_steps(partner_xpath + LAYERS, layers_on, values.get('wall_layers'))
    return out


# ----------------------------------------------------------------- the table
def _read(db, ctx):
    from foamflow.coredb.boundary_db import BoundaryDB, MovingWallMotion, ShearCondition, WallMotion
    x = ctx['xpath']
    partner = db.getValue(x + '/coupledBoundary')
    partner = None if partner in (None, '', '0') else int(partner)

    def opt(rel):
        return db.getValue(x + rel) if db.exists(x + rel) else 'auto'
    out = {'coupled_boundary': partner,
           'slip_interface': db.getValue(x + '/wall/velocity/shearCondition') == ShearCondition.SLIP.value,
           'moving_mapped_wall': (db.getValue(x + '/wall/velocity/wallMotion/type') == WallMotion.MOVING_WALL.value
                                  and db.getValue(x + '/wall/velocity/wallMotion/movingWall/motion')
                                  == MovingWallMotion.MESH_MOTION.value),
           'wall_function': opt('/wall/turbulence/wallFunction'),
           'thermal_wall_function': opt('/wall/turbulence/thermalWallFunction'),
           **_extras.read(db, x, EXTRAS)}
    layers = _layers.read(db, x + LAYERS)
    on = layers['on']
    if partner is not None:
        p = BoundaryDB.getXPath(str(partner)) + LAYERS
        on = on or (db.exists(p) and db.getAttribute(p, 'disabled') == 'false')
    out.update({'wall_layers_on': on, 'wall_layers': layers['rows']})
    return out


def _check(values, env=None) -> Optional[tuple]:
    return missing_partner(values)


def _write(db, ctx, values, labels, env) -> list:
    return steps(db, ctx['xpath'], env.get('partner_xpath'), values, labels)


def _choices(db, ctx) -> dict:
    return {'coupled_boundary': partners(db, ctx['bcid'], PARTNER_IN_REGION), 'wall_function': list(WALL_FUNCTIONS),
            'thermal_wall_function': list(THERMAL_WALL_FUNCTIONS)}


def _energy(values, env=None):
    return env is None or energy_on(env['db'])


def _moving_offered(values, env=None):
    return not values.get('slip_interface') and neighbour_moves(values.get('coupled_boundary'))


def _multiphase(values, env=None):
    return multiphase_offered(((env or {}).get('ctx') or {}).get('region'))


TABLES = [Table(
    key='thermoCoupledWall', types=('thermoCoupledWall',), what='the thermally coupled wall', check=_check,
    read=_read, choices=_choices, before=_pair('thermoCoupledWall'), write=_write, notes=('partner_type_changed',),
    fields=(PARTNER,
            Field('slip_interface', '/wall/velocity/shearCondition', 'bool', 'Slip Interface', leaf=False,
                  description='the interface shear condition: slip, else noSlip'),
            Field('moving_mapped_wall', '', 'bool', "Wall moves with the coupled region's mesh", leaf=False,
                  when=_moving_offered,
                  when_text="the partner's region has a moving mesh and the interface is not slip",
                  description='movingMappedWallVelocity (wall motion movingWall / meshMotion)'),
            Field('wall_function', '/wall/turbulence/wallFunction', 'choice', LABELS['wall_function'],
                  choices=WALL_FUNCTIONS, leaf=False),
            Field('thermal_wall_function', '/wall/turbulence/thermalWallFunction', 'choice',
                  LABELS['thermal_wall_function'], choices=THERMAL_WALL_FUNCTIONS, leaf=False),
            Field('coupledQs', '', 'text', 'Coupled interface heat flux qs [W/m2]', leaf=False,
                  description='empty: none'),
            Field('coupledQ', '', 'text', 'Coupled interface heat power Qs [W]', leaf=False,
                  description='empty: none'),
            Field('multiphaseTemperature', '', 'bool', 'Multiphase (per-phase) temperature BC', leaf=False,
                  when=_multiphase, when_text='the solver is multiphaseEuler'),
            Field('solidRadiationEmissivity', '', 'bool', 'Radiation emissivity from the neighbouring solid',
                  leaf=False),
            Field('wall_layers_on', '', 'bool', 'Wall Layers', leaf=False, when=_energy,
                  when_text='the energy model is on'),
            Field('wall_layers', '', 'table', 'Wall Layers', leaf=False, when=_energy,
                  when_text='the energy model is on',
                  description='rows [thickness, thermal conductivity]; the partner takes them reversed')))]


__all__ = ['WALL_FUNCTIONS', 'THERMAL_WALL_FUNCTIONS', 'EXTRAS', 'LAYERS', 'LABELS', 'neighbour_moves',
           'moving_mapped_on', 'optional_choice_steps', 'extras_values', 'shear_steps', 'motion_steps',
           'wall_function_steps', 'thermal_wall_function_steps', 'steps', 'TABLES']


# T8-S6 follow-up: one partner rule for the dialog's selector and boundary.fields. OpenFOAM 13
# coupledTemperature validates its map with mappedPatchBaseBase::from::differentPatch only
# (coupledTemperatureFvPatchScalarField.C:148-154; mappedPatchBaseBaseTemplates.C:73-75): the partner
# may be in any region, only not the patch itself. The API offered the boundary's own region only.
PARTNER_IN_REGION = False
__all__ = __all__ + ['PARTNER_IN_REGION']


# ---- FF-0769 (amendment 2): the structural constraint of a coupled boundary of a structural region ------------
# A Thermo-Coupled Wall or Region Interface of a solid region that runs solidDisplacement keeps its thermal side
# (coupledTemperature) and writes D from the same structural leaves a plain wall uses (constraint clamped |
# traction | free, traction, pressure; d_displacement.py). OpenFOAM 13 has no mechanical coupling across a region
# interface, so the default is free (zero-traction tractionDisplacement, tractionDisplacementFvPatchVectorField.C
# :56-66; owner Q1). One operation for the thermo-coupled wall and the interface dialogs (one code path).
# Appended so no register-cited line moves.
STRUCTURAL_TYPES = ('thermoCoupledWall', 'interface')
STRUCTURAL_CONSTRAINTS = ('clamped', 'traction', 'free', 'hydrostatic')
STRUCTURAL_DEFAULT = 'free'


def structural_refusal_text(bname, rname, module) -> str:
    return (f'Boundary "{bname}" is in region "{rname}", which runs {module}; the structural constraint is read '
            f'only by solidDisplacement.')


def _structural_ctx(db, bcid):
    from . import applies
    return applies.require(db, bcid, STRUCTURAL_TYPES, what='the structural constraint of a coupled boundary')


def _region_is_structural(rname) -> bool:
    from .wall import structural_on
    return bool(structural_on(rname or None))


def _region_module(rname):
    try:
        from foamflow.coredb.region_db import RegionDB
        if RegionDB.isMultiRegion():
            from foamflow.coredb.region_solver_rule import region_solver_module
            return region_solver_module(rname)
        from foamflow.openfoam.solver import findSolver
        return findSolver().solver_module
    except Exception:  # noqa: BLE001 - only the label of a refusal text
        return 'another module'


def not_region_interface_text(bname) -> str:
    return (f'Boundary "{bname}" is an interface that is not a Region Interface; only a Thermo-Coupled Wall or a '
            f'Region Interface of a structural region carries a structural constraint.')


def _constraint_leaf(db, ctx):
    """structural/coupledConstraint (CONTRACT.md section 1; StructuralDB.structuralConstraintLeaf), or None for an
    interface in another mode."""
    from foamflow.coredb.structural_db import StructuralDB
    return StructuralDB.structuralConstraintLeaf(db, ctx['xpath'], ctx['type'])


def structural_get(bcid) -> dict:
    from ..transaction import require_case
    from ..models.structural_region import no_fsi_notice
    from .wall import gravity_on, hydrostatic_stored
    db = require_case()
    ctx = _structural_ctx(db, bcid)
    sx = ctx['xpath'] + '/structural'

    def leaf(name):
        return db.getValue(f'{sx}/{name}') if db.exists(f'{sx}/{name}') else None
    cleaf = _constraint_leaf(db, ctx)
    on = cleaf is not None and _region_is_structural(ctx['region'])
    stored = db.getValue(cleaf) if cleaf is not None and db.exists(cleaf) else None
    out = {'bcid': int(ctx['bcid']), 'region': ctx['region'], 'type': ctx['type'], 'offered': on,
           'constraint': stored or STRUCTURAL_DEFAULT, 'stored': bool(stored),
           'traction': leaf('traction') or '0 0 0', 'pressure': leaf('pressure') or '0'}
    out.update(hydrostatic_stored(db, sx))
    out.update({'gravity_on': gravity_on(db), 'default_constraint': STRUCTURAL_DEFAULT,
                'choices': list(STRUCTURAL_CONSTRAINTS), 'notices': [no_fsi_notice(ctx['region'])] if on else []})
    if on and out['constraint'] == 'hydrostatic':
        from ..models.structural_region import hydrostatic_notice
        from .wall import gravity_text
        out['notices'].append(hydrostatic_notice(ctx['region'], [ctx['name']]))
        if not out['gravity_on']:
            out['notices'].append(gravity_text(ctx['name'], ctx['region']))
    return out


def _structural_errors(constraint, traction, pressure, hydro=None, db=None, ctx=None) -> list:
    from ..errors import FieldError
    from .patch_interaction import number_refusal
    from .wall import shear_vector
    errors = []
    if constraint not in STRUCTURAL_CONSTRAINTS:
        errors.append(FieldError('constraint', 'not_a_choice', f'{constraint!r} is not one of '
                                 f'{", ".join(STRUCTURAL_CONSTRAINTS)}', choices=list(STRUCTURAL_CONSTRAINTS)))
        return errors
    if constraint == 'hydrostatic':
        from .wall import hydrostatic_errors
        ctx = ctx or {}
        return hydrostatic_errors(hydro or {}, db=db, bname=ctx.get('name'), rname=ctx.get('region'))
    if constraint != 'traction':
        return errors
    if traction is not None and str(traction).strip():
        try:
            shear_vector(str(traction))
        except ValueError as e:
            errors.append(FieldError('traction', 'wrong_type', str(e)))
    if pressure is not None and str(pressure).strip():
        msg = number_refusal(str(pressure), 'Pressure')
        if msg:
            errors.append(FieldError('pressure', 'not_a_number', msg))
    return errors


def _snapshot(db, sx) -> dict:
    from .wall import STRUCTURAL_LEAVES
    return {k: (db.getValue(f'{sx}/{k}') if db.exists(f'{sx}/{k}') else None) for k in STRUCTURAL_LEAVES}


def structural_set(bcid, constraint: str, traction: str = None, pressure: str = None, rho_liquid=None,
                   liquid_surface_pressure=None, liquid_surface_point=None) -> dict:
    """The whole structural element is written in one replace (schema order kept); ``written`` names the leaves
    that changed (coupledConstraint for the constraint)."""
    from foamflow.coredb import coredb
    from lxml import etree
    from ..errors import FieldError, ValidationFailed
    from .wall import STRUCTURAL_LEAVES, hydrostatic_leaves, structural_xml
    db = coredb.CoreDB()
    ctx = _structural_ctx(db, bcid)
    rname = ctx['region']
    if _constraint_leaf(db, ctx) is None:
        msg = not_region_interface_text(ctx['name'])
        raise ValidationFailed(msg, errors=[FieldError('bcid', 'not_applicable', msg, reason='not_region_interface')])
    if not _region_is_structural(rname):
        msg = structural_refusal_text(ctx['name'], rname, _region_module(rname))
        raise ValidationFailed(msg, errors=[FieldError('bcid', 'not_applicable', msg, reason='not_structural')])
    hydro = {'rho_liquid': rho_liquid, 'liquid_surface_pressure': liquid_surface_pressure,
             'liquid_surface_point': liquid_surface_point}
    errors = _structural_errors(constraint, traction, pressure, hydro, db, ctx)
    if errors:
        raise ValidationFailed('; '.join(e['message'] for e in errors), errors=errors)
    sx = ctx['xpath'] + '/structural'
    leaves = {'coupledConstraint': constraint}
    if constraint == 'traction':
        leaves['traction'] = (str(traction).strip() if traction is not None else '') or '0 0 0'
        leaves['pressure'] = (str(pressure).strip() if pressure is not None else '') or '0'
    elif constraint == 'hydrostatic':
        leaves.update(hydrostatic_leaves(hydro))
    before = _snapshot(db, sx)
    xml = structural_xml(db, sx, leaves)
    if db.exists(sx):
        db.replaceElement(sx, etree.fromstring(xml))
    else:
        db.addElementFromString(ctx['xpath'], xml)
    after = _snapshot(db, sx)
    order = ['coupledConstraint'] + [k for k in STRUCTURAL_LEAVES if k != 'coupledConstraint']
    return {'bcid': int(ctx['bcid']), 'written': [k for k in order if before[k] != after[k]]}


def operations() -> list:
    from ..operations import Operation, Param
    from .applies import BCID_DESCRIPTION
    src = ('foamflow/view/setup/boundary_conditions/thermo_coupled_wall_dialog.py, interface dialog '
           '(Structural Constraint group)')
    bcid = Param('bcid', 'integer', description=BCID_DESCRIPTION + ' (a Thermo-Coupled Wall or Region Interface)')
    return [
        Operation('boundary.structural.get', 'boundary', structural_get, (bcid,), result='object',
                  errors=('validation_failed', 'not_found', 'not_applicable', 'no_case'), reads=True,
                  description='{bcid, region, type, offered, constraint, stored, traction, pressure, '
                              'rho_liquid, liquid_surface_pressure, liquid_surface_point, gravity_on, '
                              'default_constraint, choices, notices}: the structural constraint of a coupled '
                              'boundary (leaf structural/coupledConstraint); offered when it is a Thermo-Coupled Wall '
                              'or a Region Interface and its region runs solidDisplacement; default free (OpenFOAM 13 '
                              'has no mechanical coupling across the interface)', source=src),
        Operation('boundary.structural.set', 'boundary', structural_set,
                  (bcid, Param('constraint', 'string', choices=STRUCTURAL_CONSTRAINTS,
                               description='clamped (fixedValue D = 0), traction (tractionDisplacement), free '
                                           '(zero traction) or hydrostatic (hydrostaticDisplacement: the liquid head '
                                           'from the case gravity; refused while gravity is off)'),
                   Param('traction', 'string', required=False, nullable=True,
                         description="traction only: 'x y z' (blank = 0 0 0)"),
                   Param('pressure', 'string', required=False, nullable=True,
                         description='traction only: a number (blank = 0)'),
                   Param('rho_liquid', 'string', required=False, nullable=True,
                         description='hydrostatic only, required: rhoLiquid [kg/m3], a number '
                                     '(hydrostaticDisplacementFvPatchVectorField.C:41)'),
                   Param('liquid_surface_pressure', 'string', required=False, nullable=True,
                         description='hydrostatic only, required: liquidSurfacePressure [Pa], a number (:42-45)'),
                   Param('liquid_surface_point', 'any', required=False, nullable=True,
                         schema={'oneOf': [{'type': 'string'},
                                           {'type': 'array', 'items': {'type': 'number'}, 'minItems': 3,
                                            'maxItems': 3}]},
                         description="hydrostatic only, required: liquidSurfacePoint [m], 'x y z' or [x, y, z] "
                                     '(:46)')),
                  result='object', errors=('validation_failed', 'not_found', 'not_applicable', 'no_case',
                                           'persistence_failed'),
                  description='{bcid, written}: the D condition of the coupled boundary of a structural region, '
                              'in one transaction; written names the changed leaves (coupledConstraint, traction, '
                              'pressure, rhoLiquid, liquidSurfacePressure, liquidSurfacePoint)', writes=True,
                  transaction='command', source=src),
    ]


__all__ = __all__ + ['STRUCTURAL_TYPES', 'STRUCTURAL_CONSTRAINTS', 'STRUCTURAL_DEFAULT', 'structural_refusal_text',
                     'not_region_interface_text', 'structural_get', 'structural_set',
                     'operations']


# ------------------------------------------------------- GW.6 NEW-DF-X2 (owner yes 2026-12-07; module tail)
# The wall layers start empty; while they are on (energy model on), an empty layer list or cell is refused with
# the v13 reason (coupledTemperatureFvPatchScalarField.C:156-159) and what to enter (wall_layers.blank_refusal).
def _check_x2(values, env=None) -> Optional[tuple]:
    got = _check(values, env)
    if got is None and 'wall_layers_on' in values:
        got = _layers.blank_refusal(values.get('wall_layers_on'), values.get('wall_layers'))
    return got


def _gw6_x2_tables():
    import dataclasses
    return [dataclasses.replace(t, check=_check_x2) if t.key == 'thermoCoupledWall' else t for t in TABLES]


TABLES = _gw6_x2_tables()
