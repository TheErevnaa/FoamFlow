# -*- coding: utf-8 -*-
"""Custom boundary presets the type picker offers, and applying one
(view/setup/boundary_conditions/boundary_type_picker.py ``_populatePresets``,
boundary_conditions_page.py ``_applyPreset``).

The presets live in the case's custom-BC file (``CustomBCModel``), not in the
store: ``boundary.presets.apply`` runs in that layer (transaction ``layer``).

The offer rule is the picker's: presets eligible for the normal picker
(``picker_presets``), resolved against the boundary's geometry, the solver
module and the case's editable fields (plus ``pointDisplacement`` when the
region's motion solver reads it); disabled ones are not offered; a preset
that sets an MRF patch field is not offered when the region has no MRF zone.
"""
from __future__ import annotations

import logging

from . import applies

logger = logging.getLogger(__name__)

MRF_PATCH_TYPES = ('MRFslip', 'MRFnoSlip')


def point_motion_case_fields(fields, region):
    """FA-RL1-12: add pointDisplacement when the region's motion solver reads
    the vector field (displacement*, not the component or velocity solvers)."""
    if fields is None:
        return None
    try:
        from foamflow.openfoam.v13.point_motion_fields import configured_motion_solver
        configured = configured_motion_solver(region)
    except Exception:                                          # noqa: BLE001 - as the picker
        configured = None
    solver = configured[0] if configured else ''
    if solver.startswith('displacement') and solver != 'displacementComponentLaplacian':
        return list(fields) + ['pointDisplacement']
    return list(fields)


def drop_mrf_presets_without_zone(bcid, model, entries):
    """FA-RL2-4: hide presets that set an MRF patch field when the boundary's
    region has no MRF zone."""
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.openfoam.boundary_conditions.custom_bc_model import extract_patchfield_type
    from foamflow.openfoam.v13 import wall_bc_availability

    def uses_mrf(name):
        bcs = (model.get_preset(name) or {}).get('field_bcs') or {}
        return any(extract_patchfield_type(t) in MRF_PATCH_TYPES for t in bcs.values())

    if bcid is None or not any(uses_mrf(n) for n, _s, _r in entries):
        return entries
    try:
        rname = BoundaryDB.getBoundaryRegion(int(bcid))
        if wall_bc_availability.mrfZoneCount(rname) >= 1:
            return entries
    except Exception:                                          # noqa: BLE001 - as the picker
        return entries
    return [e for e in entries if not uses_mrf(e[0])]


def solver_module():
    try:
        from foamflow.openfoam.solver import findSolver
        cmd = findSolver()
        return getattr(cmd, 'solver_module', None) if cmd else None
    except Exception:                                          # noqa: BLE001 - as the picker
        return None


def case_fields():
    try:
        from foamflow.openfoam.v13.case_fields import editable_fields
        return editable_fields()
    except Exception:                                          # noqa: BLE001 - as the picker
        return None


def model_for_case():
    from foamflow.openfoam.boundary_conditions.custom_bc_model import CustomBCModel
    from foamflow.openfoam.file_system import FileSystem
    return CustomBCModel(FileSystem.caseRoot(), include_library=True)


def entries(model, bcid, geometry, region) -> list:
    """``[(name, state, reason)]`` the picker lists (disabled ones dropped)."""
    from foamflow.openfoam.boundary_conditions.custom_bc_model import COMPAT_DISABLED, picker_presets
    from foamflow.openfoam.v13.case_fields import GATEABLE_FIELDS
    found = picker_presets(model, geometry=geometry, solver_module=solver_module(),
                           available_fields=point_motion_case_fields(case_fields(), region),
                           gateable_fields=GATEABLE_FIELDS | {'pointDisplacement'})
    found = drop_mrf_presets_without_zone(bcid, model, found)
    return [e for e in found if e[1] != COMPAT_DISABLED]


def offered(ctx, model=None) -> list:
    """``[{'name', 'state', 'reason'}]`` for the boundary of ``ctx``; [] when
    the presets cannot be read (the picker shows none then)."""
    from foamflow.coredb import coredb
    try:
        model = model or model_for_case()
        geometry = coredb.CoreDB().getValue(ctx['xpath'] + '/geometricalType')
        found = entries(model, ctx['bcid'], geometry, ctx['region'])
    except Exception:                                          # noqa: BLE001 - as the picker
        logger.debug('Could not load custom presets', exc_info=True)
        return []
    return [{'name': n, 'state': s, 'reason': r} for n, s, r in found]


def apply_preset(bcid, name: str, model=None) -> None:
    """The page's rule: link the preset to the boundary, save the custom-BC
    file, reset the generator's cached custom-BC store."""
    from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition
    model = model or model_for_case()
    model.apply_preset(str(bcid), name)
    model.save()
    BoundaryCondition.reset_custom_bc_store()


def apply(bcid, name: str) -> dict:
    from ..errors import NotFound
    from ..transaction import require_case
    db = require_case()
    ctx = applies.context(db, bcid)
    model = model_for_case()
    if name not in model.list_presets():
        raise NotFound(f'no custom preset {name!r}', field='name', reason='preset')
    names = [p['name'] for p in offered(ctx, model)]
    if name not in names:
        from ..errors import FieldError, ValidationFailed
        raise ValidationFailed(errors=[FieldError(
            'name', 'not_applicable', f'the preset {name!r} is not offered for boundary {ctx["bcid"]} '
            f'({ctx["name"]})', offered=names)])
    apply_preset(ctx['bcid'], name, model)
    return {'bcid': int(ctx['bcid']), 'preset': name}


def operations() -> list:
    from ..operations import Operation, Param
    return [
        Operation('boundary.presets.apply', 'boundary', apply,
                  (Param('bcid', 'integer', description=applies.BCID_DESCRIPTION),
                   Param('name', 'string', description='a preset name boundary.type.offered lists')),
                  result='object', errors=('validation_failed', 'not_found', 'no_case', 'persistence_failed', 'busy'),
                  reads=True, writes=True, transaction='layer', refused_while_solver_runs=True,
                  description='apply a custom boundary preset to a boundary (the custom-BC file of the case); '
                              '{bcid, preset}', source=__name__),
    ]


__all__ = ['point_motion_case_fields', 'drop_mrf_presets_without_zone', 'entries', 'offered', 'apply_preset',
           'apply', 'operations']
