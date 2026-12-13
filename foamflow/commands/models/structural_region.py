# -*- coding: utf-8 -*-
"""FF-0769: structural solid regions of a multi-region case (the region type on Cell Zone Conditions).

foamMultiRun loads the module of each region by name (regionSolvers.C:118 solver::load, :155 solver::New), so a
solid region may run solidDisplacement (solidDisplacement.C:40) in place of solid. The choice and the region's
thermal / plane stress live in /regions/region[name=R]/structural (StructuralDB, CONTRACT.md sections 1-2).

``models.structural_region.list``  every region: role, module, analysis type, what is offered, the stress switches.
``models.structural_region.get``   one region, plus the notices the panel words.
``models.structural_region.save``  the region's type and switches, in one transaction; nothing is written on a
                                   refusal (single-region case, unknown / film / fluid region, anisotropic
                                   conduction).

A single-region case keeps Models > Structural Mechanics (models.structural.save).
"""
from __future__ import annotations

from ..errors import FieldError, ValidationFailed

ANALYSIS_TYPES = ('thermal', 'structural')

SINGLE_REGION_TEXT = ('Structural regions exist only in a multi-region case; a single-region case sets structural '
                      'analysis in Models > Structural Mechanics.')


# ----------------------------------------------------------------------------- texts
def unknown_region_text(rname) -> str:
    return f'Region "{rname}" does not exist.'


def fluid_region_text(rname, material) -> str:
    return (f'Region "{rname}" holds the fluid material "{material}". solidDisplacement builds a solid thermo '
            f'(solidDisplacement.C:71-75, solidDisplacementThermo); assign a solid material to make the region '
            f'structural.')


def film_region_text(rname) -> str:
    return (f'Region "{rname}" is the film region, which runs film / isothermalFilm; it cannot run '
            f'solidDisplacement.')


def thermal_stress_off_notice(rname) -> str:
    return (f'Thermal stress is off, so region "{rname}" does not solve its temperature (solidDisplacement.C:169-175); '
            f'the neighbouring fluid sees its initial temperature through the coupled patches.')


def no_fixed_displacement_notice(rname) -> str:
    return (f'No boundary of region "{rname}" fixes the displacement (all are free, traction or hydrostatic); the D '
            f'equation then has no reference and may not converge.')


def no_fsi_notice(rname) -> str:
    return (f'OpenFOAM 13 does not pass the fluid pressure to region "{rname}" or move the fluid with its '
            f'displacement; the interface is a traction-free surface unless you set a constraint.')


def hydrostatic_notice(rname, names) -> str:
    listed = ', '.join(f'"{n}"' for n in names)
    return (f'{listed} of region "{rname}" use the hydrostatic displacement constraint: FoamFlow writes '
            f'constant/{rname}/g from the case gravity and a buoyancyForce fvModel entry (registerG) that only '
            f'registers g (hydrostaticDisplacementFvPatchVectorField.C:89-90) and adds no term to D.')


# ----------------------------------------------------------------------------- facts
def _refuse(field, message, code='not_applicable', reason='region_refused'):
    raise ValidationFailed(message, errors=[FieldError(field, code, message, reason=reason)])


def is_multi_region(db) -> bool:
    return len(db.getRegions()) > 1


def material_name(rname) -> str:
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    mid = RegionDB.getMaterial(rname)
    try:
        return MaterialDB.getName(mid)
    except Exception:  # noqa: BLE001 - only the label of a refusal text
        return str(mid)


def require_structural_capable(db, rname, field='region'):
    """The refusals of a region that cannot run solidDisplacement (CONTRACT.md section 3), in their order."""
    from foamflow.coredb.region_solver_rule import ROLE_FILM, ROLE_FLUID, region_role
    if not is_multi_region(db):
        _refuse(field, SINGLE_REGION_TEXT, reason='single_region')
    if rname not in db.getRegions():
        _refuse(field, unknown_region_text(rname), code='not_a_choice', reason='unknown_region')
    role = region_role(rname, db)
    if role == ROLE_FILM:
        _refuse(field, film_region_text(rname), reason='film_region')
    if role == ROLE_FLUID:
        _refuse(field, fluid_region_text(rname, material_name(rname)), reason='fluid_region')


def _partner_region(db, bcid):
    from foamflow.coredb.boundary_db import BoundaryDB
    xpath = BoundaryDB.getXPath(bcid) + '/coupledBoundary'
    try:
        partner = db.getValue(xpath) if db.exists(xpath) else None
        if partner in (None, '', '0'):
            return None
        return BoundaryDB.getBoundaryRegion(str(partner))
    except Exception:  # noqa: BLE001 - an unreadable partner is no partner
        return None


def fluid_neighbours(db, rname) -> list:
    """The fluid regions the region's coupled boundaries (Thermo-Coupled Wall, Region Interface) face."""
    from foamflow.coredb.region_solver_rule import ROLE_FLUID, region_role, thermally_coupled_boundaries
    coupled = set(thermally_coupled_boundaries(rname, db))
    out = []
    for bcid, bname, _btype in db.getBoundaryConditions(rname):
        if bname not in coupled:
            continue
        partner = _partner_region(db, bcid)
        if partner and partner != rname and region_role(partner, db) == ROLE_FLUID and partner not in out:
            out.append(partner)
    return out


def boundary_constraint(db, bcid, btype):
    """The structural constraint the D writer uses for a boundary (StructuralDB.structuralConstraintLeaf): a plain
    wall's structural/constraint (absent = clamped, d_displacement.py:41), a thermo-coupled wall's or a region
    interface's structural/coupledConstraint (absent = free, owner Q1); None for a boundary that reads none."""
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.coredb.structural_db import StructuralDB
    leaf = StructuralDB.structuralConstraintLeaf(db, BoundaryDB.getXPath(bcid), btype)
    if leaf is None:
        return None
    stored = db.getValue(leaf) if db.exists(leaf) else ''
    if stored:
        return stored
    return 'clamped' if leaf.endswith('/constraint') else 'free'


def fixes_displacement(db, rname) -> bool:
    """A boundary of the region writes fixedValue D (a clamped wall, thermo-coupled wall or region interface)."""
    return any(boundary_constraint(db, bcid, btype) == 'clamped'
               for bcid, _bname, btype in db.getBoundaryConditions(rname))


def notices(db, rname) -> list:
    """The panel's notices for a structural region (accepted states, worded to the person)."""
    from foamflow.coredb.structural_db import StructuralDB
    if not StructuralDB.isStructuralRegion(rname, db):
        return []
    out = []
    neighbours = fluid_neighbours(db, rname)
    if neighbours and not StructuralDB.isThermalStressEnabled(rname, db):
        out.append(thermal_stress_off_notice(rname))
    if not fixes_displacement(db, rname):
        out.append(no_fixed_displacement_notice(rname))
    if neighbours:
        out.append(no_fsi_notice(rname))
    hydro = [name for _bcid, name in StructuralDB.hydrostaticBoundaries(rname, db)]
    if hydro:
        out.append(hydrostatic_notice(rname, hydro))
        if StructuralDB.hydrostaticGravity(db) is None:
            from ..boundary.wall import gravity_text
            out += [gravity_text(name, rname) for name in hydro]
    return out


def row(db, rname) -> dict:
    from foamflow.coredb.region_solver_rule import ROLE_SOLID, region_role, region_solver_module
    from foamflow.coredb.structural_db import StructuralDB
    role = region_role(rname, db)
    s = StructuralDB.regionStructural(rname, db)
    try:
        module = region_solver_module(rname, db)
    except Exception:  # noqa: BLE001 - a region whose module cannot be told yet
        module = None
    return {'region': rname, 'role': role, 'module': module,
            'analysis_type': s['analysis_type'] if role == ROLE_SOLID else 'thermal',
            'offered': list(ANALYSIS_TYPES) if role == ROLE_SOLID else [],
            'thermal_stress': bool(s['thermal_stress']), 'plane_stress': bool(s['plane_stress']),
            'seeded_from_case': bool(s['seeded_from_case'])}


# ----------------------------------------------------------------------------- operations
def list_regions() -> dict:
    from ..transaction import require_case
    db = require_case()
    if not is_multi_region(db):
        return {'rows': []}
    return {'rows': [row(db, r) for r in db.getRegions()]}


def get(region: str) -> dict:
    from ..transaction import require_case
    db = require_case()
    if not is_multi_region(db):
        _refuse('region', SINGLE_REGION_TEXT, reason='single_region')
    if region not in db.getRegions():
        _refuse('region', unknown_region_text(region), code='not_a_choice', reason='unknown_region')
    out = row(db, region)
    out['notices'] = notices(db, region)
    return out


def _state(db, rname) -> dict:
    from foamflow.coredb.structural_db import StructuralDB
    has = db.exists(StructuralDB.regionXPath(rname) + '/analysisType')
    s = StructuralDB.regionStructural(rname, db)
    return {'analysisType': s['analysis_type'] if has else None,
            'thermalStress': bool(s['thermal_stress']) if has else None,
            'planeStress': bool(s['plane_stress']) if has else None}


def save(region: str, analysis_type: str, thermal_stress: bool = None, plane_stress: bool = None) -> dict:
    """The region type panel's commit. ``thermal_stress`` / ``plane_stress`` left out keep the stored values (a
    region made structural the first time is seeded from the single-region store, the "plateHole values")."""
    from foamflow.coredb import coredb
    from foamflow.coredb.region_solver_rule import structural_anisotropic_refusal, structural_region_anisotropic
    from foamflow.coredb.structural_db import StructuralDB
    db = coredb.CoreDB()
    require_structural_capable(db, region)
    if analysis_type not in ANALYSIS_TYPES:
        msg = f'analysis_type: {analysis_type!r} is not one of {", ".join(ANALYSIS_TYPES)}'
        raise ValidationFailed(msg, errors=[FieldError('analysis_type', 'not_a_choice', msg,
                                                       reason='choice_refused')])
    if analysis_type == 'structural' and structural_region_anisotropic(region, db):
        _refuse('analysis_type', structural_anisotropic_refusal(region), reason='anisotropic_conduction')
    before = _state(db, region)
    has = before['analysisType'] is not None
    if has or analysis_type == 'structural' or thermal_stress is not None or plane_stress is not None:
        StructuralDB.setRegionStructural(db, region, analysis_type, thermal_stress=thermal_stress,
                                         plane_stress=plane_stress)
    after = _state(db, region)
    written = [k for k in ('analysisType', 'thermalStress', 'planeStress') if before[k] != after[k]]
    return {'region': region, 'written': written, 'notices': notices(db, region)}


def operations() -> list:
    from ..operations import Operation, Param
    src = 'foamflow/view/setup/cell_zone_conditions/materials_widget.py (region type)'
    row_text = ('row = {region, role (fluid|solid|film), module, analysis_type (thermal|structural), offered, '
                'thermal_stress, plane_stress, seeded_from_case}')
    region = Param('region', 'string', description='the region name (a multi-region case)')
    return [
        Operation('models.structural_region.list', 'models', list_regions, (), result='object',
                  errors=('no_case',), reads=True,
                  description='{rows: [row]}: every region of a multi-region case ([] in a single-region case); '
                              + row_text, source=src),
        Operation('models.structural_region.get', 'models', get, (region,), result='object',
                  errors=('validation_failed', 'no_case'), reads=True,
                  description='row + {notices}: one region; notices for a structural region: thermal stress off '
                              'beside a fluid region (T not solved), no boundary fixes D, no fluid-structure '
                              'coupling in OpenFOAM 13, hydrostatic boundaries (g and registerG written; with '
                              'gravity off, the generation refusal per boundary)', source=src),
        Operation('models.structural_region.save', 'models', save,
                  (region,
                   Param('analysis_type', 'string', choices=ANALYSIS_TYPES,
                         description="'thermal' (solid module) or 'structural' (solidDisplacement)"),
                   Param('thermal_stress', 'boolean', required=False, nullable=True,
                         description='physicalProperties thermalStress; left out keeps the stored (or seeded) value'),
                   Param('plane_stress', 'boolean', required=False, nullable=True,
                         description='physicalProperties planeStress; left out keeps the stored (or seeded) value')),
                  result='object', errors=('validation_failed', 'no_case', 'persistence_failed'),
                  description='{region, written, notices}: the solid region runs solidDisplacement (structural) '
                              'or solid (thermal); refused for a single-region case, an unknown, film or fluid '
                              'region, and anisotropic conduction (constSolidThermo.C:372-376)',
                  writes=True, transaction='command', source=src),
    ]


__all__ = ['ANALYSIS_TYPES', 'SINGLE_REGION_TEXT', 'unknown_region_text', 'fluid_region_text', 'film_region_text',
           'thermal_stress_off_notice', 'no_fixed_displacement_notice', 'no_fsi_notice', 'hydrostatic_notice',
           'require_structural_capable',
           'fluid_neighbours', 'boundary_constraint', 'fixes_displacement', 'notices', 'row', 'list_regions', 'get',
           'save', 'operations']
