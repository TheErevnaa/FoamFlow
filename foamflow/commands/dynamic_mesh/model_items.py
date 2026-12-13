# -*- coding: utf-8 -*-
"""D-DM3 item 1 (owner's answer to Q-RDM2-1, 2026-11-19): ``dynamic_mesh.model.set`` checks
the bodies, joints, restraints and motion definitions that changed with the rules their
dialogs apply, so an API client cannot store what the dialogs would refuse.

Granularity: an item equal to the stored item (the same element tree) is not checked again,
so an older project keeps saving whatever it holds. A changed or new item is checked whole,
with the values its dialog would show for it:

* motion definition (by uuid): ``MotionDefinitionDialog._accept`` (the name free among the
  other definitions of that motion, at least one function); each of its motion functions
  that changed (by uuid): the OK of that function's dialog (``apply_motion_function``, the
  six-DoF table with the import the draft holds for it, if any); cell zones the definition
  adds: the ones the Select button offers;
* rigid body (by uuid): ``BodyDialog._accept`` (``apply_body``: the name free among the other
  bodies, at least one boundary, the numbers); boundaries the body adds: the ones the
  dialog offers; parent / merge-with: none or another body (the dialog's combos); each joint
  that changed (by position): the Add Joint menu and that joint's dialog (``build_joint``);
  each restraint that changed (by uuid): a type the Body dialog offers and that restraint's
  dialog (``apply_restraint``);
* a stored body that is gone while another body keeps it as parent or merge target: the
  Bodies list's Remove (``remove_body_issue``);
* each restraint of a moving boundary's rigid-body motion that changed (by uuid): a type the
  Rigid Body Motion dialog offers and that restraint's dialog.

Moving boundaries themselves (DMPHYS item 1, the owner's answer to Q-DDM3-1, 2026-11-19):
each entry of the Moving Boundary list that is new or differs from the stored entry is
checked as the Point Motion dialog's OK checks it (``check_moving_boundaries``), with the
changed-only logic of ``boundary_rules.update_point_motion``: a type that changed must be
one the type dialog offers, a function that is new must be one the Add menu offers, each new
or changed function passes its dialog's OK, a changed rigid body passes the Rigid Body
Motion dialog's OK (``apply_rigid_body``, the solver limits included), a changed
displacement passes the coefficients page; then the dialog's own rules (a prescribed motion
needs a function, the normal). A constraint boundary's entry cannot change (the page shows
it disabled).
"""
from __future__ import annotations

import copy

from .rules import DynamicMeshInputError


def _same(a, b, tag=None) -> bool:
    from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
    ea = a.toElement(tag) if tag else a.toElement()
    eb = b.toElement(tag) if tag else b.toElement()
    return DynamicMeshService._sameElement(ea, eb)


def check_function(mf, imported=None) -> None:
    """The OK of ``mf``'s dialog on the values it shows (nothing kept, nothing changed)."""
    from . import motion_rules
    values = motion_rules.motion_function_values(mf)
    values.pop('type', None)
    values.pop('uuid', None)
    motion_rules.apply_motion_function(copy.deepcopy(mf), values, imported, keep_import=False)


def check_definitions(motion, stored, imports=None) -> None:
    from . import motion_rules
    imports = imports or {}
    old_defs = {str(md.uuid): md for md in stored.motionDefinitions} if stored is not None else {}
    for md in motion.motionDefinitions:
        old = old_defs.get(str(md.uuid))
        pending = [mf for mf in md.motionFunctions if str(mf.uuid) in imports]
        if old is not None and not pending and _same(md, old):
            continue
        old_fns = {str(f.uuid): f for f in old.motionFunctions} if old is not None else {}
        for mf in md.motionFunctions:
            o = old_fns.get(str(mf.uuid))
            imported = imports.get(str(mf.uuid))
            if o is None or imported is not None or not _same(mf, o):
                check_function(mf, imported)
        added = [z for z in md.cellZones if old is None or z not in old.cellZones]
        if added:
            motion_rules.check_cell_zones(added)
        others = {m.name for m in motion.motionDefinitions if m is not md}
        motion_rules.apply_motion_definition(copy.deepcopy(md), md.name, list(md.cellZones),
                                             [copy.deepcopy(f) for f in md.motionFunctions], others)


def _offered_boundaries() -> set:
    from foamflow.coredb.boundary_db import BoundaryDB
    return {str(i.data) for i in BoundaryDB.getMovingBodyBoundarySelectorItems()}


def check_restraint(restraint, offered) -> None:
    """A type the list's Add Restraint menu offers, then that restraint's dialog OK."""
    from . import rbd_rules
    rbd_rules.restraint_type(restraint.restraintType.value, offered)
    values = rbd_rules.restraint_values(restraint)
    values.pop('type', None)
    rbd_rules.apply_restraint(copy.deepcopy(restraint), values)


def _check_restraints(restraints, old_restraints, offered) -> None:
    old = {str(r.uuid): r for r in old_restraints}
    for r in restraints:
        o = old.get(str(r.uuid))
        if o is None or not _same(r, o, 'restraint'):
            check_restraint(r, offered)


def _reference(rbd, body, uuid, old_uuid, stored_uuids, field) -> None:
    """Parent / merge-with: none or another body of the list (the Body dialog's combos). A
    reference the stored body held to a body the stored list did not have either is old
    and is not checked again."""
    from . import rbd_rules
    text = str(uuid)
    if text == rbd_rules.NONE_UUID:
        return
    if any(str(b.uuid) == text for b in rbd.bodies if b is not body):
        return
    if old_uuid is not None and str(old_uuid) == text and text not in stored_uuids:
        return
    raise DynamicMeshInputError(f'{field}: no other body {text!r}', field=field, reason='unknown_body')


def check_bodies(rbd, stored_rbd) -> None:
    from foamflow.base.dynamic_mesh.restraint import rigidBodyRestraintTypes
    from . import rbd_rules
    old_bodies = {str(b.uuid): b for b in stored_rbd.bodies} if stored_rbd is not None else {}
    now = {str(b.uuid) for b in rbd.bodies}
    for uid, gone in old_bodies.items():         # the Bodies list's Remove
        if uid not in now and (issue := rbd_rules.remove_body_issue(rbd, gone)):
            raise DynamicMeshInputError(issue, field='name', reason='body_in_use')
    offered_restraints = rigidBodyRestraintTypes()
    boundaries = None
    for body in rbd.bodies:
        old = old_bodies.get(str(body.uuid))
        if old is not None and _same(body, old, 'body'):
            continue
        added = [b for b in body.boundaries if old is None or b not in old.boundaries]
        if added:
            boundaries = _offered_boundaries() if boundaries is None else boundaries
            for b in added:
                if str(b) not in boundaries:
                    raise DynamicMeshInputError(f'boundary {b!r} cannot belong to a rigid body (offered: '
                                                f'{", ".join(sorted(boundaries))})', field='boundaries',
                                                reason='not_offered')
        _reference(rbd, body, body.parent, old.parent if old else None, set(old_bodies), 'parent')
        _reference(rbd, body, body.mergeWith, old.mergeWith if old else None, set(old_bodies), 'merge_with')
        old_joints = list(old.joints) if old is not None else []
        for i, joint in enumerate(body.joints):
            if i >= len(old_joints) or not _same(joint, old_joints[i], 'joint'):
                rbd_rules.build_joint(rbd_rules.joint_values(joint))
        _check_restraints(body.restraints, old.restraints if old is not None else [], offered_restraints)
        values = {k: v for k, v in rbd_rules.body_values(body).items() if k not in ('joints', 'restraints')}
        others = {b.name for b in rbd.bodies if b is not body}
        rbd_rules.apply_body(copy.deepcopy(body), values, others)


def check_boundary_restraints(motion, stored) -> None:
    from foamflow.base.dynamic_mesh.restraint import sixDoFRestraintTypes
    old = {str(e.boundary): e for e in stored.movingBoundaries} if stored is not None else {}
    offered = sixDoFRestraintTypes()
    for entry in motion.movingBoundaries:
        o = old.get(str(entry.boundary))
        _check_restraints(entry.rigidBodyMotion.restraints, o.rigidBodyMotion.restraints if o is not None else [],
                          offered)


def _entry_values(entry, base) -> dict:
    """The plain dict ``update_point_motion`` would get for the fields of ``entry`` that differ
    from ``base`` (the functions are checked apart, by ``check_moving_boundaries``)."""
    from . import boundary_rules as br
    values = {}
    if entry.pointMotionType != base.pointMotionType:
        values['point_motion_type'] = entry.pointMotionType.value
    if bool(entry.useFixedNormal) != bool(base.useFixedNormal):
        values['use_fixed_normal'] = bool(entry.useFixedNormal)
    if br._texts(entry.normal) != br._texts(base.normal):
        values['normal'] = br._texts(entry.normal)
    if not _same(entry.rigidBodyMotion, base.rigidBodyMotion):
        rigid = br.rigid_body_values(entry.rigidBodyMotion)
        rigid.pop('restraints', None)          # checked by check_boundary_restraints
        values['rigid_body'] = rigid
    if not _same(entry.displacement, base.displacement, 'displacement'):
        values['displacement'] = br.displacement_values(entry.displacement)
    return values


def check_moving_boundaries(motion, stored, imports=None) -> None:
    from foamflow.base.dynamic_mesh.moving_boundary import MovingBoundaryEntry
    from . import boundary_rules as br
    imports = imports or {}
    old = {str(e.boundary): e for e in stored.movingBoundaries} if stored is not None else {}
    for entry in motion.movingBoundaries:
        o = old.get(str(entry.boundary))
        pending = [mf for mf in entry.motionFunctions if str(mf.uuid) in imports]
        if o is not None and not pending and _same(entry, o):
            continue
        base = o if o is not None else MovingBoundaryEntry(boundary=entry.boundary)
        name = br.boundary_name(entry.boundary)
        if br.constrained(entry.boundary):
            raise DynamicMeshInputError(f'{name!r} is a constraint boundary: the page shows it disabled, so its '
                                        'moving-boundary entry keeps what is stored', field='boundary',
                                        reason='constrained_boundary')
        old_fns = {str(f.uuid): f for f in base.motionFunctions}
        offered = None
        for i, mf in enumerate(entry.motionFunctions):
            o_f = old_fns.get(str(mf.uuid))
            if o_f is None:
                offered = br.offered_function_types(entry.boundary) if offered is None else offered
                if mf.functionType.value not in offered:
                    raise DynamicMeshInputError(
                        f'{name}: functions[{i}]: the Add menu does not offer {mf.functionType.value!r} for this '
                        f'boundary; offered: {offered}', field='type', reason='not_offered')
            imported = imports.get(str(mf.uuid))
            if o_f is None or imported is not None or not _same(mf, o_f):
                check_function(mf, imported)
        state = list(br._point_motion_state(base, _entry_values(entry, base), keep_import=False))
        state[3] = [copy.deepcopy(f) for f in entry.motionFunctions]      # checked above
        br.accept_point_motion(copy.deepcopy(base), *state)


def check_items(motion, stored, imports=None) -> None:
    """Every changed item of ``motion`` (the root of a single-region case or one region
    motion) against ``stored`` (the stored counterpart, None when new). Raises the first
    refusal (DynamicMeshInputError with the dialog's sentence)."""
    check_definitions(motion, stored, imports)
    check_bodies(motion.rigidBodyDynamics, stored.rigidBodyDynamics if stored is not None else None)
    check_moving_boundaries(motion, stored, imports)
    check_boundary_restraints(motion, stored)
