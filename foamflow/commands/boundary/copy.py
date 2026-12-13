# -*- coding: utf-8 -*-
"""Copy one boundary's conditions onto others
(view/setup/boundary_conditions/copy_dialog.py and the page's Copy button).

* ``boundary.copy.plan`` -- what a copy would overwrite (the dialog's
  question names the source and the targets);
* ``boundary.copy`` -- the copy (destructive: every target's conditions are
  replaced; the window asks first). Each target keeps its name and
  geometrical type (``CoreDB.copyBoundaryConditions``), all in one
  transaction.

Applies when: the source exists and its type does not need a coupled
boundary (the page refuses those: "... boundary conditions cannot be
copied."), at least one target is named, every target exists and none is the
source. The page's Copy button is disabled while the solver runs.
"""
from __future__ import annotations

from . import applies
from .type_ops import scoped_name


def _ctx(db, source, targets):
    from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
    from ..errors import FieldError, PreconditionFailed, ValidationFailed
    src = applies.context(db, source)
    if BoundaryDB.needsCoupledBoundary(BoundaryType(src['type'])):
        raise PreconditionFailed(f'{BoundaryDB.dbBoundaryTypeToText(BoundaryType(src["type"]))} boundary '
                                 f'conditions cannot be copied.', reason='coupled', field='source',
                                 bcid=src['bcid'], physical_type=src['type'])
    if not isinstance(targets, (list, tuple)) or not targets:
        raise ValidationFailed(errors=[FieldError('targets', 'missing', 'Select Target Boundaries')])
    tgts = []
    for t in targets:
        ctx = applies.context(db, t)
        if ctx['bcid'] == src['bcid']:
            raise ValidationFailed(errors=[FieldError('targets', 'wrong_type',
                                                      'the source is not a target')])
        tgts.append(ctx)
    return src, tgts


def plan(source, targets) -> dict:
    from ..transaction import require_case
    db = require_case()
    src, tgts = _ctx(db, source, targets)
    return {'source': {'bcid': int(src['bcid']), 'scoped_name': scoped_name(src['region'], src['name'])},
            'targets': [{'bcid': int(t['bcid']), 'scoped_name': scoped_name(t['region'], t['name']),
                         'type': t['type']} for t in tgts],
            'overwrites': 'every condition of each target (its name and geometrical type are kept)'}


def copy_all(db, source: str, targets) -> list:
    """The dialog's write, in the caller's transaction."""
    done = []
    for t in targets:
        db.copyBoundaryConditions(str(source), str(t))
        done.append(str(t))
    return done


def copy(source, targets) -> dict:
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    src, tgts = _ctx(db, source, targets)
    done = copy_all(db, src['bcid'], [t['bcid'] for t in tgts])
    return {'source': int(src['bcid']), 'copied': [int(b) for b in done]}


def operations() -> list:
    from ..operations import Operation, Param
    params = (Param('source', 'integer', description='the bcid to copy from'),
              Param('targets', 'array', description='the bcids to copy onto',
                    schema={'type': 'array', 'items': {'type': 'integer'}, 'minItems': 1}))
    errors = ('validation_failed', 'not_found', 'precondition_failed', 'no_case')
    return [
        Operation('boundary.copy.plan', 'boundary', plan, params, result='object', errors=errors,
                  description='{source, targets, overwrites}: what boundary.copy would overwrite', source=__name__),
        Operation('boundary.copy', 'boundary', copy, params, result='object',
                  errors=errors + ('persistence_failed', 'busy', 'confirm_required'), writes=True,
                  destructive=True,
                  plan_op='boundary.copy.plan', refused_while_solver_runs=True, transaction='command',
                  description="copy a boundary's conditions onto the targets in one transaction; "
                              '{source, copied}', source=__name__),
    ]


__all__ = ['plan', 'copy_all', 'copy', 'operations']


# ------------------------------------------------------- FF-0408 (module tail)
# A copy never leaves a one-way pair: before a target is overwritten its old
# partner (when it names the target back) is released whole, and the couple the
# target takes from the source is released on the target (coupledBoundary 0, a
# thermalBaffle1D mode back to adiabatic) -- the source keeps its own pair; a
# boundary has one partner. Installed at the tail so no cited line moves
# (FF-H712).
_copy_all_keeping_couples = copy_all


def _copy_all_releasing(db, source: str, targets) -> list:
    """The dialog's write, in the caller's transaction."""
    from . import _bsteps
    from . import wall_heat_transfer as _wht
    done = []
    for t in targets:
        _bsteps.apply_steps(db, _wht.release_steps(db, str(t)))
        _copy_all_keeping_couples(db, source, [t])
        _bsteps.apply_steps(db, _wht.unpair_steps(db, str(t)))
        done.append(str(t))
    return done


_copy_all_releasing.__wrapped__ = _copy_all_keeping_couples
copy_all = _copy_all_releasing


# ------------------------------------------------------- BND2 Q4 (owner, 2026-11-19; module tail)
# A wall that is one half of a thermal baffle pair is neither copied from nor
# copied onto, as a coupled type is not copied from: OpenFOAM 13's
# thermalBaffle1D condition needs its mapped partner patch in the same region
# (thermalBaffle1DFvPatchScalarField.C:65-72, validateMapForField with
# from::sameRegion & from::differentPatch), and the layer's solid and thickness
# sit on one half only (owner(), :165-170, :219-236), so a copy would carry half
# a pair or break one. The same holds for a target that is one half of any other
# pair (cyclic, thermoCoupledWall, interface, ...) whose partner is not a target
# too (BND2 Q3: a change never orphans the partner of a pair); with both halves
# among the targets both are overwritten and no half is left alone.
_ctx_unpaired = _ctx


def _baffle_partner(db, ctx):
    from .type_ops import pair_partner
    if ctx['type'] != 'wall':
        return None, None
    return pair_partner(db, ctx)


def _pair_refusal(db, src, tgts):
    from .type_ops import pair_partner
    from ..errors import PreconditionFailed
    released = ('accepted once the pair is released (set the heat transfer of either wall to a mode other '
                'than thermal baffle, which releases both halves)')
    partner, other = _baffle_partner(db, src)
    if partner is not None:
        raise PreconditionFailed(
            f'source is refused: {scoped_name(src["region"], src["name"])} is one half of the thermal baffle '
            f'pair with {scoped_name(other["region"], other["name"])}, and a thermalBaffle1D wall needs its '
            f'mapped partner patch in the same region (thermalBaffle1DFvPatchScalarField.C:65-72), so its '
            f'conditions cannot be copied; {released}',
            reason='baffle_pair', field='source', bcid=src['bcid'], partner=int(partner))
    ids = {str(t['bcid']) for t in tgts}
    for t in tgts:
        partner, other = _baffle_partner(db, t)
        if partner is not None:
            raise PreconditionFailed(
                f'targets is refused: {scoped_name(t["region"], t["name"])} is one half of the thermal baffle '
                f'pair with {scoped_name(other["region"], other["name"])}, and a thermalBaffle1D wall needs its '
                f'mapped partner patch in the same region (thermalBaffle1DFvPatchScalarField.C:65-72), so a copy '
                f'cannot overwrite it; {released}',
                reason='baffle_pair', field='targets', bcid=t['bcid'], partner=int(partner))
        partner, other = pair_partner(db, t)
        if partner is not None and str(partner) not in ids:
            pname = scoped_name(other['region'], other['name'])
            raise PreconditionFailed(
                f'targets is refused: {scoped_name(t["region"], t["name"])} is one half of the {t["type"]} pair '
                f'with {pname}, and overwriting it alone leaves {pname} without its couple; accepted when '
                f'{pname} is a target too (both halves overwritten together)',
                reason='coupled_pair', field='targets', bcid=t['bcid'], partner=int(partner))


def _ctx_refusing_pairs(db, source, targets):
    src, tgts = _ctx_unpaired(db, source, targets)
    _pair_refusal(db, src, tgts)
    return src, tgts


_ctx_refusing_pairs.__wrapped__ = _ctx_unpaired
_ctx = _ctx_refusing_pairs
