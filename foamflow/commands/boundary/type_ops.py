# -*- coding: utf-8 -*-
"""The boundary list, the type picker and a boundary's type
(view/setup/boundary_conditions/boundary_conditions_page.py,
boundary_type_picker.py).

* ``boundary.list`` -- every boundary (bcid, name, region, type);
  ``filter`` is the page's name filter;
* ``boundary.type.offered`` -- the types and custom presets the picker
  offers for one boundary;
* ``boundary.type.set`` -- change a boundary's type (the picker's click).
  Applies when the type is offered for the boundary now; a type that needs a
  coupled boundary keeps or clears the couple by the rule of
  ``plan_type_change`` (below). A type filled from the FoamMesh hand-off
  is an ordinary field (Q-F6, 2026-12-06): the change marks it changed in
  the record of filled values (base/boundary/handoff_values.py), which the
  reset arrow and re-import use;
* ``boundary.presets.apply`` -- apply a custom preset (the picker's Custom
  Types section; writes the case's custom-BC file, not the store).

The type change is made against the store alone (the region cache is
refreshed when it holds the boundary): the window's path asked the cache,
which needs the mesh on disk; the cache's boundary data is read from the
same store.
"""
from __future__ import annotations

import logging
from typing import Optional

from . import applies

logger = logging.getLogger(__name__)


def scoped_name(rname: str, name: str) -> str:
    return name if rname == '' else f'{rname}:{name}'


# ---------------------------------------------------------------- list
def boundaries(db, name_filter: str = '') -> list:
    # Q-F6 (2026-12-06): a type filled from the FoamMesh hand-off is an ordinary editable type; a row
    # carries no 'unconfirmed' note (the page shows no "(proposed)" mark). The file's value is kept in
    # the record of filled values (base/boundary/handoff_values.py) for the reset arrow and re-import.
    text = (name_filter or '').lower()
    out = []
    for rname in db.getRegions():
        for bcid, name, kind in db.getBoundaryConditions(rname):
            if text not in name.lower():
                continue
            out.append({'bcid': int(bcid), 'name': name, 'region': rname, 'type': kind,
                        'scoped_name': scoped_name(rname, name)})
    return out


def list_(filter: str = '') -> dict:                                    # noqa: A002 - the parameter's name
    from ..transaction import require_case
    return {'boundaries': boundaries(require_case(), filter)}


# ---------------------------------------------------------------- offered
def is_mapped_mesh_patch(rname: str, name: str) -> bool:
    from foamflow.openfoam.polymesh.mapped_patch import isMappedMeshPatch, meshPatchEntry
    try:
        return isMappedMeshPatch(meshPatchEntry(rname, name))
    except Exception:                                    # noqa: BLE001 - unreadable mesh: not mapped
        return False


def offered_types(ctx: dict) -> tuple:
    """The picker's types for this boundary, in its order (Mapped only on a
    mapped mesh patch)."""
    from foamflow.services.setup_api.rules import offered_boundary_types_now
    offered = tuple(offered_boundary_types_now())
    if is_mapped_mesh_patch(ctx['region'], ctx['name']):
        offered += ('mapped',)
    return offered


def offered(bcid) -> dict:
    from ..transaction import require_case
    db = require_case()
    ctx = applies.context(db, bcid)
    from . import presets
    return {'bcid': int(ctx['bcid']), 'type': ctx['type'], 'types': list(offered_types(ctx)),
            'presets': presets.offered(ctx)}


# ---------------------------------------------------------------- set
def _refuse_not_offered(ctx, new_type, offered):
    from ..errors import FieldError, ValidationFailed
    reason = f'{new_type} is not offered for boundary {ctx["bcid"]} ({ctx["name"]}) in this case'
    if new_type == 'freeStream':
        from foamflow.services.setup_api.rules import free_stream_refusal
        reason = free_stream_refusal() or reason
    # API_CONVENTIONS 4.3: a type that exists but is not offered here is refused per field
    raise ValidationFailed(errors=[FieldError('type', 'not_applicable', reason, bcid=ctx['bcid'],
                                              offered=list(offered))])


def plan_type_change(db, ctx: dict, new_type: str) -> list:
    """The ``BoundaryTypeAndCouplePatch`` list of the change (the rule of
    ``boundary.type.set``; BoundaryService's copy was deleted), read from the store."""
    from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
    from foamflow.services.boundary.boundary_service import BoundaryTypeAndCouplePatch
    new = BoundaryType(new_type)
    couple = db.getValue(ctx['xpath'] + '/coupledBoundary')
    keep = True
    if couple != '0':
        couple_xpath = BoundaryDB.getXPath(couple)
        couple_region = db.getValue(couple_xpath + '/../../name')
        couple_of_couple = db.getValue(couple_xpath + '/coupledBoundary')
        if (not BoundaryDB.needsCoupledBoundary(new)
                or (new != BoundaryType.THERMO_COUPLED_WALL and ctx['region'] != couple_region)
                or ctx['bcid'] != couple_of_couple):
            keep = False
    own = BoundaryTypeAndCouplePatch(bcid=ctx['bcid'], bctype=new)
    other = BoundaryTypeAndCouplePatch(bcid=couple)
    if keep:
        other.bctype = new
    else:
        own.coupledBoundary = '0'
        other.coupledBoundary = '0'
    return [own] + ([other] if other.bcid != '0' else [])


def released_by_type_change(db, ctx: dict, patches) -> list:
    """BAF defect 3: when the change drops the boundary's couple, a thermal baffle pair is released
    whole (commands/boundary/wall_heat_transfer.py ``couple_dropped_steps``): the partner naming it
    back loses its thermalBaffle1D mode as well as its couple, and the boundary's own stored baffle
    mode goes back to adiabatic, so no wall is left a baffle without a partner. Read before the
    patches are applied (they zero the couples the release follows)."""
    if not patches or patches[0].coupledBoundary != '0':
        return []
    from . import wall_heat_transfer as _wht
    return _wht.couple_dropped_steps(db, ctx['bcid'])


def reload_cache(bcids) -> None:
    """Refresh the region cache's copy of these boundaries (when it holds them)."""
    from foamflow.base.region.regions_cache import regionCache
    from foamflow.services.region.region_service import RegionService
    for b in bcids:
        if str(b) in regionCache.boundaries:
            RegionService.reloadBoundary(str(b))


class _UndoOnRollback:
    """FF-0863: a transaction listener that undoes set_type's side effects outside the store (the region cache, the
    record of hand-off values) when a transaction around them rolls back (a later save rule, PersistenceFailed): the
    record file is put back as it was and the cache re-read from the restored tree. A commit of the outermost
    transaction just drops it."""

    def __init__(self, db, bcids):
        from foamflow.base.boundary import handoff_values
        self.db, self.bcids = db, [str(b) for b in bcids]
        self.level = len(getattr(db, '_backupTree', ()))
        record = handoff_values.for_case()
        self.path = getattr(record, 'path', None)
        self.prior = self.path.read_text(encoding='utf-8') if self.path is not None and self.path.is_file() else None

    def on_transaction_enter(self):
        pass

    def on_transaction_exit(self, is_rollback):
        open_now = len(getattr(self.db, '_backupTree', ()))
        if is_rollback and open_now < self.level:
            self.db.unregisterTransactionListener(self)
            if self.path is not None:
                if self.prior is None:
                    self.path.unlink(missing_ok=True)
                else:
                    from foamflow.core_utils.atomic_io import atomic_write_text
                    atomic_write_text(self.path, self.prior)
            reload_cache(self.bcids)
        elif open_now == 0:
            self.db.unregisterTransactionListener(self)


def undo_on_rollback(db, bcids) -> None:
    """FF-0863: register the undo of set_type's cache reload and record change (see _UndoOnRollback)."""
    add = getattr(db, 'registerTransactionListener', None)
    if add is not None and getattr(db, '_backupTree', None):
        add(_UndoOnRollback(db, bcids))


def note_filled_types(db, bcids) -> None:
    """The types of these boundaries were set: a type filled from the FoamMesh hand-off is marked changed in the
    record of filled values, or unchanged again when set back to the file's value (handoff_values). A record that
    cannot be written is logged: the store change stands, the record only feeds the reset arrow and re-import.

    ``bcids`` are every boundary set_type changed (the boundary and, by the coupling rule, its couple), so
    a couple whose type followed is noted too. Only the types are noted here: FoamFlow never fills a
    boundary-condition value from carried data, so nothing else of the boundary is in the record. This
    replaces the Confirm step of the old boundary-hints store (owner decision Q-F6, 2026-12-06): there
    is nothing to confirm, a filled type is an ordinary editable type.
    """
    from foamflow.base.boundary import handoff_values
    from foamflow.coredb.boundary_db import BoundaryDB
    changes = []
    for b in bcids:
        xpath = BoundaryDB.getXPath(b)
        if db.exists(xpath):
            changes.append((db.getValue(xpath + '/../../name'), db.getValue(xpath + '/name'),
                            db.getValue(xpath + '/physicalType')))
    try:
        handoff_values.note_boundary_types(changes)
    except OSError:
        logger.warning('The record of hand-off values could not be written.', exc_info=True)


def set_type(bcid, type: str) -> dict:                                 # noqa: A002 - the parameter's name
    from foamflow.coredb import coredb
    from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
    from foamflow.services.boundary.boundary_service import BoundaryService
    from ..errors import FieldError, ValidationFailed
    db = coredb.CoreDB()
    ctx = applies.context(db, bcid)
    try:
        new = BoundaryType(type)
    except ValueError:
        raise ValidationFailed(errors=[FieldError('type', 'not_a_choice', f'{type!r} is not a boundary type',
                                                  choices=[t.value for t in BoundaryType])]) from None
    result = {'bcid': int(ctx['bcid']), 'type': new.value, 'previous': ctx['type'], 'changed': False,
              'couple': db.getValue(ctx['xpath'] + '/coupledBoundary'),
              'needs_couple': BoundaryDB.needsCoupledBoundary(new), 'reloaded': []}
    if ctx['type'] == new.value:
        return result
    offered = offered_types(ctx)
    if new.value not in offered:
        _refuse_not_offered(ctx, new.value, offered)
    patches = plan_type_change(db, ctx, new.value)
    released = released_by_type_change(db, ctx, patches)
    for p in patches:
        BoundaryService.updateTypeAndCoupleWithPatch(db, p)
    if released:
        from . import _bsteps
        _bsteps.apply_to_db(db, released)
    undo_on_rollback(db, [p.bcid for p in patches])     # FF-0863: before the side effects below
    reload_cache([p.bcid for p in patches])
    result.update(changed=True, couple=db.getValue(ctx['xpath'] + '/coupledBoundary'),
                  reloaded=[int(p.bcid) for p in patches])
    note_filled_types(db, [p.bcid for p in patches])
    return result


# boundary.hints.confirm was removed with the Confirm step (owner decision Q-F6, 2026-12-06): a type
# filled from the FoamMesh hand-off is an ordinary editable type, set with boundary.type.set like any
# other. The file's value is kept in the record of filled values (base/boundary/handoff_values.py);
# reset_boundary_type (at the end of this module) writes it back; a type the person changed is told
# apart from the file's by the record's changed flag, which note_filled_types keeps.


def operations() -> list:
    from foamflow.coredb.boundary_db import BoundaryType
    from ..operations import Operation, Param
    bcid = Param('bcid', 'integer', description=applies.BCID_DESCRIPTION)
    return [
        Operation('boundary.list', 'boundary', list_,
                  (Param('filter', 'string', required=False, default='',
                         description="keep the boundaries whose name contains this text (any case)"),),
                  result='object', errors=('validation_failed', 'no_case'),
                  description='{boundaries: [{bcid, name, region, type, scoped_name}]}: every '
                              'boundary, as the Boundary Conditions page lists them', source=__name__),
        Operation('boundary.type.offered', 'boundary', offered, (bcid,), result='object',
                  errors=('validation_failed', 'not_found', 'no_case'),
                  description='{bcid, type, types, presets}: the boundary types and custom presets the type '
                              'picker offers for a boundary now', source=__name__),
        Operation('boundary.type.set', 'boundary', set_type,
                  (bcid, Param('type', 'string', choices=tuple(t.value for t in BoundaryType),
                               description='the new physical type (BoundaryType value)')),
                  result='object', errors=('validation_failed', 'not_found', 'no_case', 'persistence_failed', 'busy'),
                  writes=True, transaction='command', refused_while_solver_runs=True,
                  description='change a boundary\'s type (and its couple\'s, by the coupling rule); '
                              '{bcid, type, previous, changed, couple, needs_couple, reloaded}. '
                              'A type that needs a coupled boundary is configured next with that type\'s command',
                  source=__name__),
    ]


__all__ = ['boundaries', 'offered_types', 'plan_type_change', 'released_by_type_change', 'reload_cache',
           'note_filled_types', 'set_type', 'operations', 'scoped_name']


# ------------------------------------------------ FF-0410 / FF-0411 (module tail)
# When the change drops the couple, the partner is released only when it names
# this boundary back (FF-0410: a partner paired elsewhere keeps its own couple),
# and a thermoCoupledWall partner released goes back to a plain wall (FF-0411:
# a thermoCoupledWall with no couple is refused by the case generator).
# Installed at the tail so no cited line moves (FF-H712).
_plan_type_change_zeroing_any_partner = plan_type_change


def _plan_type_change_releasing(db, ctx: dict, new_type: str) -> list:
    """The ``BoundaryTypeAndCouplePatch`` list of the change, read from the store."""
    from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
    patches = _plan_type_change_zeroing_any_partner(db, ctx, new_type)
    if len(patches) < 2 or patches[0].coupledBoundary != '0':
        return patches
    own, other = patches
    partner = BoundaryDB.getXPath(other.bcid)
    if str(db.getValue(partner + '/coupledBoundary')) != str(ctx['bcid']):
        return [own]
    if db.getValue(partner + '/physicalType') == BoundaryType.THERMO_COUPLED_WALL.value:
        other.bctype = BoundaryType.WALL
    return patches


_plan_type_change_releasing.__wrapped__ = _plan_type_change_zeroing_any_partner
plan_type_change = _plan_type_change_releasing


# ------------------------------------------------- BND2 Q3 (owner, 2026-11-19; module tail)
# (a) A patch whose MESH type is a constraint type that FoamMesh owns
# (openfoam/polymesh/boundary.py:46-61 keeps such a patch's type as FoamMesh
# wrote it) is offered only the boundary types whose field writer writes that
# constraint's patchField: OpenFOAM 13 stops on any other with "inconsistent
# patch and patchField types" (src/finiteVolume/fields/fvPatchFields/
# fvPatchField/fvPatchFieldNew.C:147-170). The other types are not offered at
# all (boundary.type.offered, the type picker); boundary.type.set refuses them
# with that reason.
# (b) A change that drops the couple of a pair the GUI made (the partner names
# this boundary back) is refused unless the partner's new type is given
# (``partner_type``): the partner of a cyclic pair left cyclic without its
# couple is refused by the case writer, and a thermal-baffle partner turned
# into a plain wall silently loses its coupling. With ``partner_type`` both
# halves change in the one command transaction (all or nothing).

# the constraint patchFields of OpenFOAM 13 (src/finiteVolume/fields/fvPatchFields/constraint)
CONSTRAINT_MESH_TYPES = ('cyclic', 'cyclicSlip', 'empty', 'internal', 'nonConformalCyclic', 'nonConformalError',
                         'nonConformalProcessorCyclic', 'processor', 'processorCyclic', 'symmetry',
                         'symmetryPlane', 'wedge')
# the field writers follow these mesh types (openfoam/boundary_conditions/boundary_condition.py: a cyclic
# condition becomes cyclicSlip on a cyclicSlip mesh patch, symmetry becomes symmetryPlane)
_FOLLOWS_MESH = {'cyclicSlip': 'cyclic', 'symmetryPlane': 'symmetry'}


def mesh_constraint(ctx: dict):
    """The FoamMesh-owned constraint mesh type of the boundary's patch, else None."""
    try:
        from foamflow.openfoam.polymesh import foammesh_handoff
        handoff = foammesh_handoff.current()
        if handoff is None or handoff.patch(ctx['region'], ctx['name']) is None:
            return None
        mesh_type = handoff.meshType(ctx['region'], ctx['name'])
    except Exception:                                    # noqa: BLE001 - no readable hand-off: not owned
        return None
    return mesh_type if mesh_type in CONSTRAINT_MESH_TYPES else None


def compatible_types(mesh_type: str) -> tuple:
    """The boundary types whose field writer writes ``mesh_type``'s patchField."""
    from foamflow.coredb.boundary_db import TYPE_MAP
    if mesh_type == 'cyclicSlip':
        return ('cyclic',)      # only a plain cyclic condition is rewritten as cyclicSlip (no jump types)
    geometry = _FOLLOWS_MESH.get(mesh_type, mesh_type)
    return tuple(t.value for t, g in TYPE_MAP.items() if g.value == geometry)


_offered_types_any_mesh = offered_types


def _offered_types_on_mesh(ctx: dict) -> tuple:
    """The picker's types for this boundary, in its order (Mapped only on a
    mapped mesh patch; only the compatible types on a FoamMesh constraint patch)."""
    offered = _offered_types_any_mesh(ctx)
    mesh_type = mesh_constraint(ctx)
    if mesh_type is None:
        return offered
    allowed = compatible_types(mesh_type)
    return tuple(t for t in offered if t in allowed)


_offered_types_on_mesh.__wrapped__ = _offered_types_any_mesh
offered_types = _offered_types_on_mesh

_refuse_not_offered_plain = _refuse_not_offered


def _refuse_not_offered_on_mesh(ctx, new_type, offered):
    from ..errors import FieldError, ValidationFailed
    mesh_type = mesh_constraint(ctx)
    if mesh_type is None or new_type in compatible_types(mesh_type):
        _refuse_not_offered_plain(ctx, new_type, offered)
    reason = (f'type is refused: {new_type} is not offered for boundary {ctx["bcid"]} ({ctx["name"]}) because its '
              f'mesh patch is a {mesh_type} patch made by FoamMesh, and OpenFOAM 13 stops on a {new_type} '
              f'condition there ("inconsistent patch and patchField types", fvPatchFieldNew.C:147-170); '
              f'accepted only for a type the {mesh_type} patch takes: {", ".join(offered) or "none in this case"} '
              f'(or once the patch is made a patch or wall in FoamMesh)')
    raise ValidationFailed(errors=[FieldError('type', 'not_applicable', reason, bcid=ctx['bcid'],
                                              offered=list(offered), mesh_type=mesh_type)])


_refuse_not_offered_on_mesh.__wrapped__ = _refuse_not_offered_plain
_refuse_not_offered = _refuse_not_offered_on_mesh


def pair_partner(db, ctx: dict):
    """``(partner bcid, partner context)`` when the boundary is one half of a pair (its couple
    names it back), else ``(None, None)``."""
    from foamflow.coredb.boundary_db import BoundaryDB
    x = ctx['xpath'] + '/coupledBoundary'
    couple = str(db.getValue(x) or '0') if db.exists(x) else '0'
    if couple == '0' or couple == str(ctx['bcid']) or not db.exists(BoundaryDB.getXPath(couple)):
        return None, None
    other = applies.context(db, couple)
    back = other['xpath'] + '/coupledBoundary'
    if not db.exists(back) or str(db.getValue(back)) != str(ctx['bcid']):
        return None, None
    return couple, other


def _pair_kind(other: dict) -> str:
    return 'thermal baffle pair' if other['type'] == 'wall' else f'{other["type"]} pair'


# B2 (owner, 2026-11-19): the types OpenFOAM 13 accepts on the partner patch once its couple is
# dropped. Not a FoamFlow default: two v13 rules decide it.
# - The patch's own type: on a FoamMesh constraint patch only the patchField of that constraint
#   (fvPatchFieldNew.C:147-170, "inconsistent patch and patchField types"): offered_types above.
# - No coupled type without its couple: a cyclic needs its neighbourPatch (cyclicPolyPatch.C:207-211
#   "No neighbourPatch provided", 315-319 "Illegal neighbourPatch name"); a coupled temperature needs
#   the same condition on the neighbour patch (coupledTemperatureFvPatchScalarField.C:330-339); a
#   thermal baffle needs its mapped partner patch (thermalBaffle1DFvPatchScalarField.C:65-71).
#   BoundaryDB.needsCoupledBoundary names those types.
V13_COUPLE_RULES = ('cyclicPolyPatch.C:207-211, 315-319', 'coupledTemperatureFvPatchScalarField.C:330-339',
                    'thermalBaffle1DFvPatchScalarField.C:65-71')
V13_PATCH_RULE = 'fvPatchFieldNew.C:147-170'


def partner_choices(other: dict) -> tuple:
    """The types OpenFOAM 13 accepts on the partner patch ``other`` once it has no couple."""
    from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
    return tuple(t for t in offered_types(other) if not BoundaryDB.needsCoupledBoundary(BoundaryType(t)))


def orphan_refusal(db, ctx: dict, new_type: str, partner_type=None):
    """The refusal of a change that would leave the partner of a GUI-made pair without its couple
    (``(field, code, message, extra)``), else None."""
    patches = plan_type_change(db, ctx, new_type)
    if not patches or patches[0].coupledBoundary != '0':
        return None                                  # the couple is kept: both halves change together
    partner, other = pair_partner(db, ctx)
    if partner is None:
        return None
    from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
    pname = scoped_name(other['region'], other['name'])
    choices = partner_choices(other)
    if partner_type is None:
        return ('partner_type', 'missing',
                f'type is refused: changing boundary {ctx["bcid"]} ({ctx["name"]}) to {new_type} leaves its partner '
                f'{pname} (bcid {partner}, {other["type"]}) without its couple, and OpenFOAM 13 stops on a coupled '
                f'condition without its partner patch ({"; ".join(V13_COUPLE_RULES)}); accepted when both halves '
                f'change together: give partner_type, the new type of {pname}, one of the types OpenFOAM 13 '
                f'accepts there: {", ".join(choices) or "none"}',
                {'partner': int(partner), 'partner_type': other['type'], 'partner_choices': list(choices)})
    try:
        ptype = BoundaryType(partner_type)
    except ValueError:
        return ('partner_type', 'not_a_choice', f'{partner_type!r} is not a boundary type',
                {'choices': [t.value for t in BoundaryType]})
    poffered = offered_types(other)
    if ptype.value not in poffered:
        return ('partner_type', 'not_applicable',
                f'partner_type is refused: OpenFOAM 13 does not take a {ptype.value} condition on the partner '
                f'{pname} (bcid {partner}): its patch type allows only {", ".join(poffered)} ({V13_PATCH_RULE}); '
                f'accepted for one of {", ".join(choices) or "none"}',
                {'offered': list(poffered), 'partner_choices': list(choices)})
    if BoundaryDB.needsCoupledBoundary(ptype):
        return ('partner_type', 'not_applicable',
                f'partner_type is refused: a {ptype.value} condition needs its partner patch and this change drops '
                f'the couple of {pname} (bcid {partner}); OpenFOAM 13 stops on it ({"; ".join(V13_COUPLE_RULES)}); '
                f'accepted for one of {", ".join(choices) or "none"}, or give boundary {ctx["bcid"]} a coupled '
                f'type both halves can share', {'offered': list(poffered), 'partner_choices': list(choices)})
    return None


def _set_type_with_partner(bcid, type: str, partner_type: str = None) -> dict:   # noqa: A002 - the parameter's name
    from foamflow.coredb import coredb
    from foamflow.coredb.boundary_db import BoundaryType
    from ..errors import FieldError, ValidationFailed
    db = coredb.CoreDB()
    ctx = applies.context(db, bcid)
    try:
        new = BoundaryType(type)
    except ValueError:
        new = None                                   # the one-half path answers not_a_choice
    if new is not None and ctx['type'] != new.value and new.value in offered_types(ctx):
        refused = orphan_refusal(db, ctx, new.value, partner_type)
        if refused:
            raise ValidationFailed(errors=[FieldError(refused[0], refused[1], refused[2], bcid=ctx['bcid'],
                                                      **refused[3])])
    partner, before = pair_partner(db, ctx) if partner_type is not None else (None, None)
    result = _set_type_one_half(bcid, type)
    if partner is not None and result.get('changed') and result.get('couple') in ('0', None, ''):
        from foamflow.services.boundary.boundary_service import BoundaryService, BoundaryTypeAndCouplePatch
        pctx = applies.context(db, partner)              # the one-half path may have released it already
        if pctx['type'] != partner_type:
            BoundaryService.updateTypeAndCoupleWithPatch(
                db, BoundaryTypeAndCouplePatch(bcid=str(partner), bctype=BoundaryType(partner_type),
                                               coupledBoundary='0'))
        undo_on_rollback(db, [partner])                  # FF-0863
        reload_cache([partner])
        note_filled_types(db, [partner])
        result['partner'] = {'bcid': int(partner), 'type': partner_type, 'previous': before['type']}
    return result


_set_type_one_half = set_type
_set_type_with_partner.__wrapped__ = _set_type_one_half
set_type = _set_type_with_partner

_operations_one_half = operations


def operations() -> list:                                      # noqa: F811 - wraps the operations above
    import dataclasses
    from foamflow.coredb.boundary_db import BoundaryType
    from ..operations import Param
    out = []
    for op in _operations_one_half():
        if op.id == 'boundary.type.set':
            op = dataclasses.replace(
                op, fn=set_type,
                params=tuple(op.params) + (Param(
                    'partner_type', 'string', required=False, default=None, nullable=True,
                    choices=tuple(t.value for t in BoundaryType),
                    description='the new type of the partner when the change drops the couple of a pair (the '
                                'partner names this boundary back): both halves change in one transaction; '
                                'without it such a change is refused'),),
                description=op.description + ". A change that drops the couple of a pair is refused unless "
                                             "partner_type gives the partner's new type; on a FoamMesh "
                                             'constraint patch only the types that patch takes are offered')
        out.append(op)
    return out


operations.__wrapped__ = _operations_one_half


# T8-S6 (A4-2, A4-3, A4-5): a type the offer rule of services/setup_api/rules.py
# withholds in this case (ablInlet with a turbulence model no v13 ABL inlet
# serves, supersonicInflow in a multiphase case, thermoCoupledWall in a
# single-region case) is refused with that rule's reason and what makes it
# accepted, the sentence the type picker's hidden button stands for.
_refuse_not_offered_plain_before_t8_s6 = _refuse_not_offered_plain


def _refuse_not_offered_plain(ctx, new_type, offered):  # noqa: F811 -- T8-S6 end-of-file override
    from foamflow.services.setup_api.rules import boundary_type_refusal
    why = boundary_type_refusal(new_type)
    if why:
        from ..errors import FieldError, ValidationFailed
        raise ValidationFailed(errors=[FieldError('type', 'not_applicable', f'type is refused: {why}',
                                                  bcid=ctx['bcid'], offered=list(offered))])
    _refuse_not_offered_plain_before_t8_s6(ctx, new_type, offered)


# ------------------------------------------------------- S11 (T8 sweep area4-0010, 2026-11-23; module tail)
# Supersonic Freestream on a fluid whose written equation of state has psi = 0 (rhoConst, Boussinesq,
# incompressiblePerfectGas, icoPolynomial, icoTabulated) stops OpenFOAM 13 in sigFpe: the patch takes the
# gas constant as 1/(psi*T) (supersonicFreestreamFvPatchVectorField.C:136-138). The change is refused per
# field with the reason and what makes it accepted (services/setup_api/rules.py,
# supersonic_freestream_psi_refusal); generation refuses a stored one the same way.
_set_type_before_ssf_psi = set_type


def set_type(bcid, type: str, partner_type: str = None) -> dict:   # noqa: A002,F811 - wraps set_type above
    if type == 'supersonicFreestream':
        from foamflow.coredb import coredb
        from foamflow.services.setup_api.rules import supersonic_freestream_psi_refusal
        from ..errors import FieldError, ValidationFailed
        ctx = applies.context(coredb.CoreDB(), bcid)
        if ctx['type'] != type:
            reason = supersonic_freestream_psi_refusal(ctx['region'])
            if reason:
                raise ValidationFailed(errors=[FieldError('type', 'not_applicable', reason, bcid=ctx['bcid'])])
    return _set_type_before_ssf_psi(bcid, type, partner_type)


set_type.__wrapped__ = _set_type_before_ssf_psi


# ------------------------------------------------------- T9-W2 (v13 support table, kind boundary_type; module tail)
# boundary.type.offered and boundary.type.set read the OpenFOAM v13 support table
# (foamflow/openfoam/v13_support.py) through commands/boundary/v13_type_support.py: a type the table
# refuses in the solver module of the boundary's region is not offered, and setting it is refused with
# the table's reason (what makes it accepted) and its v13 citation. The type picker shows this
# operation's offer (boundary_type_picker.py, T9-W2 tail), so the table is read in one place.
# Importing v13_type_support registers its save rule (U-V13-BOUNDARY-TYPE).
from . import v13_type_support as _v13_types  # noqa: E402

_offered_types_before_v13_table = offered_types


def _offered_types_v13(ctx: dict) -> tuple:
    """The picker's types for this boundary, in its order, without the types the v13 support table
    refuses in the solver module of the boundary's region."""
    return _v13_types.filter_offered(_offered_types_before_v13_table(ctx), ctx.get('region', ''))


_offered_types_v13.__wrapped__ = _offered_types_before_v13_table
offered_types = _offered_types_v13

_refuse_not_offered_before_v13_table = _refuse_not_offered


def _refuse_not_offered_v13(ctx, new_type, offered):
    why = _v13_types.refusal(new_type, ctx.get('region', ''))
    if why:
        from ..errors import FieldError, ValidationFailed
        raise ValidationFailed(errors=[FieldError(
            'type', 'not_applicable', f'type is refused: {new_type} is not accepted by OpenFOAM 13 in the solver '
            f'module of region {ctx.get("region") or "(single region)"}: {why}', bcid=ctx['bcid'],
            offered=list(offered))])
    _refuse_not_offered_before_v13_table(ctx, new_type, offered)


_refuse_not_offered_v13.__wrapped__ = _refuse_not_offered_before_v13_table
_refuse_not_offered = _refuse_not_offered_v13


# ---- MRMP / FF-P034 (lane C, owner yes 2026-12-02): supersonicInflow per region ------------------------------
# The blanket multiphase refusal is gone (services/setup_api/rules.py supersonic_inflow_multiphase_refusal):
# the type is offered on a boundary of a multiphase region that runs a compressible module and has a
# perfect-gas phase; otherwise it is not offered there, and setting it is refused with that reason and what
# makes it accepted. Appended so no cited line moves.
_offered_types_before_ffp034 = offered_types


def _offered_types_ffp034(ctx: dict) -> tuple:
    from foamflow.services.setup_api.rules import supersonic_inflow_multiphase_refusal
    offered = _offered_types_before_ffp034(ctx)
    if 'supersonicInflow' in offered and supersonic_inflow_multiphase_refusal(ctx.get('region', '')):
        return tuple(t for t in offered if t != 'supersonicInflow')
    return offered


_offered_types_ffp034.__wrapped__ = _offered_types_before_ffp034
offered_types = _offered_types_ffp034

_refuse_not_offered_before_ffp034 = _refuse_not_offered


def _refuse_not_offered_ffp034(ctx, new_type, offered):
    if getattr(new_type, 'value', new_type) == 'supersonicInflow':
        from foamflow.services.setup_api.rules import supersonic_inflow_multiphase_refusal
        why = supersonic_inflow_multiphase_refusal(ctx.get('region', ''))
        if why:
            from ..errors import FieldError, ValidationFailed
            raise ValidationFailed(errors=[FieldError('type', 'not_applicable', f'type is refused: {why}',
                                                      bcid=ctx['bcid'], offered=list(offered))])
    _refuse_not_offered_before_ffp034(ctx, new_type, offered)


_refuse_not_offered_ffp034.__wrapped__ = _refuse_not_offered_before_ffp034
_refuse_not_offered = _refuse_not_offered_ffp034


# ------------------------------------------------- HO3 G4 (owner Q-F6, 2026-12-06; module tail)
# The reset arrow of a boundary type filled from the FoamMesh hand-off: the record of filled values
# (base/boundary/handoff_values.py) gives the file's value back, and it is written through
# boundary.type.set's own path (set_type: offer rule, couple rule, the record marked unchanged again),
# so the person and the API take one path. The arrow beside the field is wave 2 (G5/G6).
def reset_boundary_type(bcid) -> dict:
    """Restore the type the hand-off file gave this boundary. ValidationFailed when its type was not
    filled from the file; otherwise set_type's result."""
    from foamflow.base.boundary import handoff_values
    from foamflow.coredb import coredb
    from ..errors import FieldError, ValidationFailed
    db = coredb.CoreDB()
    ctx = applies.context(db, bcid)
    record = handoff_values.for_case()
    sid = handoff_values.boundary_type_entry(record, ctx['region'], ctx['name'])
    if sid is None:
        raise ValidationFailed(errors=[FieldError(
            'bcid', 'not_applicable', f'boundary {ctx["bcid"]} ({ctx["name"]}) has no type from the FoamMesh '
            f'hand-off file to restore', bcid=ctx['bcid'])])
    result = set_type(bcid, record.file_value(sid, handoff_values.FIELD_BOUNDARY_TYPE))
    note_filled_types(db, [ctx['bcid']])      # already the file's type: the flag is cleared all the same
    return result


__all__ = __all__ + ['reset_boundary_type']


# ------------------------------------------------- HO3 G4/G5 wave 2 (module tail)
# boundary.type.reset: the reset arrow beside a boundary type that was filled from the FoamMesh
# hand-off file and later changed. The Boundary Conditions page's arrow calls this operation, so the
# person and the API take one path: reset_boundary_type, which writes the file's value through
# set_type (offer rule, couple rule) and marks the record's field unchanged again.
_operations_before_type_reset = operations


def _operations_with_type_reset() -> list:
    from ..operations import Operation, Param
    ops = _operations_before_type_reset()
    ops.append(Operation(
        'boundary.type.reset', 'boundary', reset_boundary_type,
        (Param('bcid', 'integer', description=applies.BCID_DESCRIPTION),),
        result='object', errors=('validation_failed', 'not_found', 'no_case', 'persistence_failed', 'busy'),
        writes=True, transaction='command', refused_while_solver_runs=True,
        description="restore the boundary type the FoamMesh hand-off file gave this boundary (the reset "
                    "arrow beside a changed type); refused when its type was not filled from the file. "
                    "{bcid, type, previous, changed, couple, needs_couple, reloaded}, as boundary.type.set",
        source=__name__))
    return ops


_operations_with_type_reset.__wrapped__ = _operations_before_type_reset
operations = _operations_with_type_reset
