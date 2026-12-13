# -*- coding: utf-8 -*-
"""Per-patch boundary type of the velocity potential
(``<region>/initialization/potentialFlow/patchTreatments/patch[name]``).

'' (Automatic) reproduces potentialFoam's inference from the pressure field
and writes nothing. Rule: with no stored ``patchTreatments`` and every patch
automatic, nothing is written; otherwise the element is created, a stored row
takes the choice ('' included), and a patch with no row gets one only for a
non-empty choice.

The stand-alone command also creates the ``potentialFlow`` block (schema
defaults) when it is missing and a choice is not automatic, as the
initialization page's save does.
"""
from __future__ import annotations

from . import _steps

RELATIVE_XPATH = '/initialization/potentialFlow/patchTreatments'
CHOICES = ('', 'fixedValue', 'zeroGradient')
POTENTIAL_FLOW_DEFAULTS = ('<potentialFlow xmlns="https://foamflow.org"><enabled>false</enabled>'
                           '<nNonOrthogonalCorrectors>5</nNonOrthogonalCorrectors><writePhi>false</writePhi>'
                           '<initialiseUBCs>false</initialiseUBCs><writeP>false</writeP></potentialFlow>')


def region_xpath(rname) -> str:
    from foamflow.coredb.region_db import RegionDB
    return RegionDB.getXPath(rname)


def leaf_path(base: str, name) -> str:
    leaf = f'{base}/patch[name="{name}"]/treatment'
    return leaf


def read(db, rname, names) -> dict:
    """{patch name: choice} as stored ('' when there is no row). One read for
    the patches that have a stored choice, instead of one lookup per patch
    (S15-2)."""
    base = region_xpath(rname) + RELATIVE_XPATH
    stored = set(db.getList(base + '/patch/name')) if db.exists(base) else set()
    out = {}
    for name in names:
        leaf = f'{base}/patch[name="{name}"]/treatment'
        out[name] = (db.getValue(leaf) or '') if name in stored and db.exists(leaf) else ''
    return out


def stored_state(db, rname, names) -> dict:
    base = region_xpath(rname) + RELATIVE_XPATH
    if not db.exists(base):
        return {'base': False, 'rows': {}}       # no element, so no stored row
    return {'base': True, 'rows': {n: bool(db.exists(leaf_path(base, n))) for n in names}}


def plan(rname, choices: dict, stored: dict, labels: dict) -> list:
    """Steps for {patch name: choice}; ``labels`` = {'group': text,
    'patch': text with {} for the patch name}."""
    base = region_xpath(rname) + RELATIVE_XPATH
    steps = []
    if not stored['base']:
        if all(not v for v in choices.values()):
            return steps          # every patch automatic: write nothing
        steps.append(_steps.add(region_xpath(rname) + '/initialization/potentialFlow',
                                '<patchTreatments xmlns="https://foamflow.org"/>', labels['group']))
    for name, value in choices.items():
        value = value or ''
        leaf = f'{base}/patch[name="{name}"]/treatment'
        label = labels['patch'].format(name)
        if stored['rows'].get(name):
            steps.append(_steps.setValue(leaf, value, label))
        elif value:
            steps.append(_steps.add(base, (
                '<patch xmlns="https://foamflow.org">'
                f'<name>{name}</name>'
                f'<treatment>{value}</treatment>'
                '</patch>'), label))
    return steps


LABELS = {'group': 'Potential Boundary by Patch', 'patch': 'Potential Boundary on {}'}


def _context(db, region):
    from ..errors import NotFound
    if not db.exists(region_xpath(region)):
        raise NotFound(f'no region {region!r}', field='region')
    return [name for _, name, _ in db.getBoundaryConditions(region)]


def get(region: str) -> dict:
    from ..transaction import require_case
    db = require_case()
    names = _context(db, region)
    return {'region': region, 'values': read(db, region, names)}


def set_(region: str, values: dict) -> dict:
    from foamflow.coredb import coredb
    from ..errors import FieldError, ValidationFailed
    db = coredb.CoreDB()
    names = _context(db, region)
    errors = [FieldError(f'values.{k}', 'unknown_field', f'no patch {k!r} in region {region!r}')
              for k in values if k not in names]
    errors += [FieldError(f'values.{k}', 'not_a_choice', f'{v!r} is not one of {list(CHOICES)}')
               for k, v in values.items() if k in names and v not in CHOICES]
    if errors:
        raise ValidationFailed(errors=errors)
    shown = read(db, region, names)
    choices = {n: values.get(n, shown[n]) for n in names}
    steps = []
    flow = region_xpath(region) + '/initialization/potentialFlow'
    if not db.exists(flow) and any(choices.values()):
        steps.append(_steps.add(region_xpath(region) + '/initialization', POTENTIAL_FLOW_DEFAULTS,
                                'Potential flow'))
    steps += plan(region, choices, stored_state(db, region, names), LABELS)
    _steps.apply_in_command(db, steps)
    return {'region': region, 'written': [s['xpath'] for s in steps]}


def operations() -> list:
    from ..operations import Operation, Param
    region = Param('region', 'string', description="the region's name ('' for a single-region case)")
    errors = ('validation_failed', 'not_found', 'no_case')
    return [
        Operation('inputs.potential_patches.get', 'inputs', get, (region,), result='object', errors=errors,
                  description="{region, values}: each patch's potential boundary type ('' automatic)",
                  source=__name__),
        Operation('inputs.potential_patches.set', 'inputs', set_,
                  (region, Param('values', 'object',
                                 description='{patch name: "" | "fixedValue" | "zeroGradient"}; patches '
                                             'left out keep their choice')),
                  result='object', errors=errors + ('persistence_failed',), writes=True,
                  transaction='command',
                  description="write the patches' potential boundary types in one transaction",
                  source=__name__),
    ]


__all__ = ['RELATIVE_XPATH', 'CHOICES', 'LABELS', 'leaf_path', 'read', 'stored_state', 'plan', 'operations']


# FF-0309 (2026-11-19): going back to Automatic ('') on a patch with a stored row removed nothing:
# the row was kept with an empty <treatment/>.  Automatic writes nothing (potentialFoam infers the
# type from the pressure field), so the stored row is removed instead.  Re-bound here so the
# register-cited lines above stay where they are (FF-H712); the former plan is plan.__wrapped__.
def _plan_removing_automatic(rname, choices: dict, stored: dict, labels: dict) -> list:
    base = region_xpath(rname) + RELATIVE_XPATH
    steps = []
    for s in _plan_removing_automatic.__wrapped__(rname, choices, stored, labels):
        if s['op'] == 'set' and not s['value'] and s['xpath'].startswith(base + '/patch[') \
                and s['xpath'].endswith(']/treatment'):
            steps.append(_steps.remove(s['xpath'][:-len('/treatment')]))
        else:
            steps.append(s)
    return steps


_plan_removing_automatic.__wrapped__ = plan
plan = _plan_removing_automatic


# ------------------------------------------------------- BND2 (local API review G-S2, 2026-11-19; module tail)
# inputs.potential_patches.set writes the setup the running solver works on (boundary.fields.set delegates its group here),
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
