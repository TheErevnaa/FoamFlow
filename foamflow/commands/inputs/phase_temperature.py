# -*- coding: utf-8 -*-
"""Outlet temperature treatment per phase, on a pressure outlet
(``<boundary>/pressureOutlet/phaseTemperatureTreatment/phase[material]``).

Applies when the multiphase model and energy are on, the solver is
multiphaseEuler (FF-P006 b9-2 F3: only it reads the per-phase treatment) and
the region has at least one phase. '' leaves a phase on the patch setting.

Rule: with no stored block and every phase on '', nothing is written;
otherwise the block is created, a stored row takes the choice ('' included),
and a phase with no row gets one only for a non-empty choice.
"""
from __future__ import annotations

import logging
from typing import Optional

from . import _steps
from ._targets import resolve

logger = logging.getLogger(__name__)

RELATIVE_XPATH = '/pressureOutlet/phaseTemperatureTreatment'
CHOICES = ('', 'inletOutlet', 'zeroGradient')


def applies(state: dict) -> Optional[str]:
    """None when the group applies, else the reason. ``state``:
    {'multiphase', 'energy', 'euler': bool, 'phases': [mid, ...]}."""
    if not state['multiphase']:
        return 'the multiphase model is off'
    if not state['energy']:
        return 'energy is off'
    if not state['euler']:
        return 'the solver is not multiphaseEuler'
    if not state['phases']:
        return 'the region has no phase'
    return None


def phase_mids(rname) -> list:
    """The region's phases: the primary material first, then the secondaries."""
    from foamflow.coredb.region_db import RegionDB
    try:
        mids = list(RegionDB.getSecondaryMaterials(rname))
    except Exception:
        return []
    try:
        primary = RegionDB.getMaterial(rname)
        if primary is not None and primary not in mids:
            mids.insert(0, primary)
    except Exception:
        # No primary material yet (a region mid-setup): the secondaries alone
        # are still a usable list, so show those rather than nothing.
        logger.debug('no primary material for region %r; listing secondaries only',
                     rname, exc_info=True)
    return mids


def leaf_path(xpath: str, mid) -> str:
    return f'{xpath}{RELATIVE_XPATH}/phase[material="{mid}"]/treatment'


def read(db, xpath: str, mids) -> dict:
    """{mid: choice} as stored ('' when there is no row)."""
    out = {}
    for mid in mids:
        leaf = leaf_path(xpath, mid)
        out[mid] = (db.getValue(leaf) or '') if db.exists(leaf) else ''
    return out


def stored_state(db, xpath: str, mids) -> dict:
    if not db.exists(xpath + RELATIVE_XPATH):
        return {'base': False, 'rows': {}}       # no element, so no stored row
    return {'base': True, 'rows': {mid: bool(db.exists(leaf_path(xpath, mid))) for mid in mids}}


def plan(xpath: str, choices: dict, stored: dict) -> list:
    """Steps for {mid: choice}; ``stored`` from :func:`stored_state`."""
    base = xpath + RELATIVE_XPATH
    steps = []
    if not stored['base']:
        if all(not v for v in choices.values()):
            return steps          # every phase on the patch setting: write nothing
        steps.append(_steps.add(xpath + '/pressureOutlet',
                                '<phaseTemperatureTreatment xmlns="https://foamflow.org"/>'))
    for mid, value in choices.items():
        value = value or ''
        if stored['rows'].get(mid):
            steps.append(_steps.setValue(leaf_path(xpath, mid), value, None))
        elif value:
            steps.append(_steps.add(base, (
                '<phase xmlns="https://foamflow.org">'
                f'<material>{mid}</material>'
                f'<treatment>{value}</treatment>'
                '</phase>')))
    return steps


def _context(db, target):
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
    from ..errors import NotApplicable
    where = resolve(db, target, kinds=('boundary',))
    if not db.exists(where['xpath'] + '/pressureOutlet') or \
            db.getValue(where['xpath'] + '/physicalType') != 'pressureOutlet':
        raise NotApplicable('the boundary is not a pressure outlet', field='target')
    mids = [str(m) for m in phase_mids(where['region'])]
    reason = applies({'multiphase': ModelsDB.anyMultiphaseRegion(), 'energy': ModelsDB.isEnergyModelOn(),
                      'euler': is_multiphase_euler(rname=where['region']), 'phases': mids})
    if reason:
        raise NotApplicable(reason, field='target')
    return where['xpath'], mids


def get(target: dict) -> dict:
    from ..transaction import require_case
    db = require_case()
    xpath, mids = _context(db, target)
    return {'target': target, 'values': read(db, xpath, mids)}


def set_(target: dict, values: dict) -> dict:
    from foamflow.coredb import coredb
    from ..errors import FieldError, ValidationFailed
    db = coredb.CoreDB()
    xpath, mids = _context(db, target)
    values = {str(k): v for k, v in values.items()}
    errors = [FieldError(f'values.{k}', 'unknown_field', f'material {k!r} is not a phase here')
              for k in values if k not in mids]
    errors += [FieldError(f'values.{k}', 'not_a_choice', f'{v!r} is not one of {list(CHOICES)}')
               for k, v in values.items() if k in mids and v not in CHOICES]
    if errors:
        raise ValidationFailed(errors=errors)
    shown = read(db, xpath, mids)
    choices = {m: values.get(m, shown[m]) for m in mids}
    steps = plan(xpath, choices, stored_state(db, xpath, mids))
    _steps.apply_in_command(db, steps)
    return {'target': target, 'written': [s['xpath'] for s in steps]}


def operations() -> list:
    from ..operations import Operation, Param
    target = Param('target', 'object', description='{"kind": "boundary", "bcid": int}: a pressure outlet')
    errors = ('validation_failed', 'not_found', 'not_applicable', 'no_case')
    return [
        Operation('inputs.phase_temperature.get', 'inputs', get, (target,), result='object', errors=errors,
                  description="{target, values}: each phase's outlet temperature treatment",
                  source=__name__),
        Operation('inputs.phase_temperature.set', 'inputs', set_,
                  (target, Param('values', 'object',
                                 description='{phase material id: "" | "inletOutlet" | "zeroGradient"}; '
                                             'phases left out keep their choice')),
                  result='object', errors=errors + ('persistence_failed',), writes=True,
                  transaction='command',
                  description="write the phases' outlet temperature treatments in one transaction",
                  source=__name__),
    ]


__all__ = ['RELATIVE_XPATH', 'CHOICES', 'applies', 'phase_mids', 'leaf_path', 'read', 'stored_state', 'plan',
           'operations']


# ------------------------------------------------------- BND2 (local API review G-S2, 2026-11-19; module tail)
# inputs.phase_temperature.set writes the setup the running solver works on (boundary.fields.set delegates its group here),
# so it is refused while the solver runs (busy, said with the general reason; accepted once the run
# stops), as boundary.fields.set is. Installed at the tail so no cited line moves (FF-H712).
_operations_without_busy = operations


def operations() -> list:                                      # noqa: F811 - wraps the operations above
    import dataclasses
    out = []
    for op in _operations_without_busy():
        if op.writes:
            op = dataclasses.replace(op, refused_while_solver_runs=True,
                                     errors=tuple(op.errors) + (('busy',) if 'busy' not in op.errors else ()))
        out.append(op)
    return out


operations.__wrapped__ = _operations_without_busy
