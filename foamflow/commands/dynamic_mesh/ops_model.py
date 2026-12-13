# -*- coding: utf-8 -*-
"""``dynamic_mesh.model.set``: the whole dynamic-mesh model in one call (R-DM2, owner's
answer to Q-RDM-1 of 2026-11-18, option B).

The Dynamic Mesh page edits a draft; its Save applies every panel to a staged copy of the
draft and sends that copy here. An API client sends the same thing: the model as the XML
``dynamic_mesh.model.get`` returns. One path:

1. the XML is read into a model (``DynamicMesh.fromElement``); text that is not a
   ``dynamicMesh`` element is refused;
2. every part that differs from the stored model (the root of a single-region case, each
   ``regionMotion`` of a multi-region case, the root's own settings) is checked by the rules
   the page's Save applies, in the Save's order (``_applyPanels``): the motion solver
   group, the raw advanced dictionary, Topology Tools, the remesh settings, the inkJet /
   interpolator page (that mover only), the multiValveEngine page (that mover only), the
   rigid-body Solver group and the ramp / pointZones options (rigid body dynamics only).
   Each rule runs on a scratch copy with the values the panel would show for that part;
   the first refusal is the answer, with the page's sentence, and nothing is stored;
3. the model is adopted into the shared model (``rules.adopt``: regions only the stored
   model has stay) and stored at ``/dynamicMesh`` in the command's transaction.

Within a changed part, the bodies, joints, restraints and motion definitions that changed
are checked by their dialogs' rules too (D-DM3 item 1, the owner's answer to Q-RDM2-1;
``model_items``); an item equal to the stored item is not checked again.

Six-DoF tables imported in the Six-DoF Motion dialog are held in the page's draft and come
with the model as ``imports`` (D-DM3 item 2, the owner's answer to Q-RDM2-2;
``held_imports``): checked with their function and stored with the model, all or nothing.
"""
from __future__ import annotations

import copy

from ..errors import ValidationFailed, FieldError
from ..operations import Operation, Param
from . import ops, rules

FAMILY = ops.FAMILY

_XML_SCHEMA = {'type': 'string', 'description': "the model as the 'xml' of dynamic_mesh.model.get"}
_RESULT = {'type': 'object', 'required': ['changed', 'checked', 'regions'], 'properties': {
    'changed': {'type': 'boolean', 'description': 'the store changed'},
    'checked': {'type': 'array', 'items': {'type': 'string'},
                'description': "the parts checked because they differ from the stored model: '' the root, "
                               'else a region name'},
    'regions': {'type': 'array', 'items': {'type': 'string'}},
    'imports': {'type': 'array', 'items': {'type': 'string'},
                'description': 'the motion functions whose imported six-DoF table was stored'},
    'warnings': {'type': 'array', 'items': {'type': 'object'},
                 'description': 'accepted values OpenFOAM 13 runs but whose physics breaks (DMPHYS A1-A3)'}}}
_IMPORTS_SCHEMA = {'type': 'array', 'items': {
    'type': 'object', 'additionalProperties': False, 'required': ['function', 'file_name', 'text'],
    'properties': {'function': {'type': 'string', 'description': 'the uuid of a sixDoFMotion function of the model'},
                   'file_name': {'type': 'string', 'description': "the table's name in constant/"},
                   'text': {'type': 'string', 'description': "the table's text"}}}}


def parse(xml: str):
    """The model the XML text holds; ValidationFailed (reason not_dynamic_mesh_xml) otherwise."""
    from lxml import etree
    from foamflow.base.dynamic_mesh.dynamic_mesh import DynamicMesh

    def refuse(why):
        return ValidationFailed(f'not a dynamicMesh model: {why}',
                                errors=[FieldError('xml', 'schema_refused', f'not a dynamicMesh model: {why}',
                                                   reason='not_dynamic_mesh_xml')])
    if not isinstance(xml, str) or not xml.strip():
        raise refuse('empty')
    try:
        element = etree.fromstring(xml.encode('utf-8'))
    except etree.XMLSyntaxError as e:
        raise refuse(str(e)) from None
    if etree.QName(element).localname != 'dynamicMesh':
        raise refuse(f'the root element is {etree.QName(element).localname!r}')
    try:
        model = DynamicMesh.fromElement(element)
    except Exception as e:      # a missing or malformed child the model cannot read
        where = _failed_element_path(e, element)     # DMPHYS item 6: name the element
        raise refuse(f'{type(e).__name__}: {e}' + (f' (at {where})' if where else '')) from None
    faithful(model, element)
    return model


def _element_path(el) -> str:
    """``/dynamicMesh/rigidBodyDynamics/bodies/body[2]/mass``: local names, with the position
    among siblings of the same name when there are several (1-based, as XPath)."""
    parts = []
    while el is not None:
        name = _local(el)
        parent = el.getparent()
        if parent is not None:
            same = [c for c in parent if _local(c) == name]
            if len(same) > 1:
                name += f'[{same.index(el) + 1}]'
        parts.append(name)
        el = parent
    return '/' + '/'.join(reversed(parts))


def _failed_element_path(error, root) -> str:
    """The element whose read raised ``error`` (the innermost frame of the read holding an
    element of ``root``'s tree, e.g. PFloat.fromElement(e) on a text that is not a number); ''
    when none is found."""
    import traceback
    from lxml import etree
    found = None
    for frame, _ in traceback.walk_tb(error.__traceback__):
        for value in frame.f_locals.values():
            if isinstance(value, etree._Element) and value.getroottree().getroot() is root:
                found = value
    return _element_path(found) if found is not None else ''


def _local(el) -> str:
    from lxml import etree
    return etree.QName(el).localname if isinstance(el.tag, str) else ''


def _child(el, name):
    return next((c for c in el if _local(c) == name), None) if el is not None else None


def _number(token: str):
    import re
    return int(token) if re.fullmatch(r'[-+]?\d+', token) else float(token)


def _walk(obj, seen=None):
    """Every model object reachable from ``obj`` (dataclass fields, lists, dicts)."""
    import dataclasses
    seen = set() if seen is None else seen
    if id(obj) in seen:
        return
    seen.add(id(obj))
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        yield obj
        for f in dataclasses.fields(obj):
            yield from _walk(getattr(obj, f.name, None), seen)
    elif isinstance(obj, (list, tuple)):
        for x in obj:
            yield from _walk(x, seen)
    elif isinstance(obj, dict):
        for x in obj.values():
            yield from _walk(x, seen)


def faithful(model, element) -> None:
    """Read back what ``toElement`` wrote where ``fromElement`` reads it differently, so that
    the model sent is the model stored (the Save stored the page's model object itself):

    * an empty ``topoChanger/rawCoeffs`` is ``{}`` (``fromElement`` puts ``{'type': ...}``);
    * refiner settings kept under a topoChanger of another type stay (``fromElement`` reads
      them only for the refiner type; ``toElement`` writes them whenever they exist);
    * the numbers of a manual position table keep their form (``0`` stays ``0``, not ``0.0``);
    * an empty name of a motion definition or a body is ``''`` (``fromElement`` gives None,
      which ``toElement`` cannot write).
    """
    from foamflow.base.dynamic_mesh.motion_definition import MotionDefinition
    from foamflow.base.dynamic_mesh.motion_function import MotionFunction, Positions
    from foamflow.base.dynamic_mesh.rigid_body_dynamics import Body

    parts = [(model, element)]
    rms = _child(element, 'regionMotions')
    if rms is not None:
        parts += list(zip(model.regionMotions, [c for c in rms if _local(c) == 'regionMotion']))
    for part, el in parts:
        topo = _child(el, 'topoChanger')
        raw = _child(topo, 'rawCoeffs')
        if topo is not None and not (raw is not None and (raw.text or '').strip()):
            part.topoChanger.rawCoeffs = {}
        refiner = _child(topo, 'refiner')
        if refiner is not None and part.topoChanger.refiner is None:
            from foamflow.base.dynamic_mesh.refiner import RefinerTopoChanger
            part.topoChanger.refiner = RefinerTopoChanger.fromElement(refiner)

    positions = {}
    for fe in element.iter():
        if _local(fe) == 'motionFunction':
            uid, pos = _child(fe, 'uuid'), _child(fe, 'positions')
            if uid is not None and pos is not None:
                positions[(uid.text or '').strip()] = pos
    for obj in list(_walk(model)):
        if isinstance(obj, MotionFunction) and isinstance(obj.positions, Positions):
            pos = positions.get(str(obj.uuid))
            if pos is not None:
                for name in ('t', 'surge', 'sway', 'heave', 'roll', 'pitch', 'yaw'):
                    col = _child(pos, name)
                    if col is not None:
                        setattr(obj.positions, name, [_number(v) for v in (col.text or '').split()])
        elif isinstance(obj, (MotionDefinition, Body)) and obj.name is None:
            obj.name = ''


def _element(part):
    from foamflow.base.dynamic_mesh.dynamic_mesh import DynamicMesh
    if isinstance(part, DynamicMesh):
        own = copy.copy(part)
        own.regionMotions = []
        return own.toElement('dynamicMesh')
    return part.toElement()


def _same(a, b) -> bool:
    from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
    return DynamicMeshService._sameElement(_element(a), _element(b))


def changed_parts(model, stored) -> list:
    """``[(region, part)]`` of ``model`` that differ from ``stored``: ('', root) first (its own
    settings, without the region motions), then each region motion."""
    out = []
    if not _same(model, stored):
        out.append(('', model))
    known = {rm.region: rm for rm in stored.regionMotions}
    for rm in model.regionMotions:
        old = known.get(rm.region)
        if old is None or not _same(rm, old):
            out.append((rm.region, rm))
    return out


def check_part(model, region: str, part) -> None:
    """The rules of the page's Save (``DynamicMeshPage._applyPanels``) on a scratch copy of
    ``part`` with the values each panel would show for it. Raises the first refusal."""
    from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType, MoverType, resolveMotionSolverFlavor, \
        resolveMoverType
    from . import page_rules, rbd_rules, engine_rules, topology_rules
    from ..remesh import rules as remesh_rules

    root = copy.deepcopy(model)
    motion = root if part is model else root.ensureRegionMotion(region)
    options = motion.advancedOptions
    rules.apply_motion_solver(options, rules.motion_solver_values(options))
    page_rules.apply_raw_advanced(options, page_rules.raw_advanced_values(options))
    topology_rules.apply_topology(motion, topology_rules.topology_values(motion))
    remesh_rules.apply_values(root, region if motion is not root else '',
                              remesh_rules.to_dict(remesh_rules.stored(root, region if motion is not root else '')))
    mover = resolveMoverType(motion)
    if mover in (MoverType.INK_JET, MoverType.INTERPOLATOR):
        rules.apply_simple_mover(options, rules.simple_mover_values(options))
    if mover == MoverType.MULTI_VALVE_ENGINE:
        engine_rules.apply_engine(motion, engine_rules.engine_values(motion))
    if resolveMotionSolverFlavor(motion) == MotionType.RIGID_BODY_DYNAMICS:
        rbd = motion.rigidBodyDynamics
        rbd_rules.apply_solver(rbd, rbd_rules.solver_values(rbd))
        rbd_rules.apply_extra_options(rbd, rbd_rules.extra_options_values(rbd))
    # DMPHYS A1: a stored Newmark beta OpenFOAM 13 would replace is refused at Save (the moving
    # boundaries' Rigid Body Motion too; rigid body dynamics is refused by apply_solver above)
    from .solver_limits import STORED_REASONS, motion_refusals
    for _where, field, sentence in motion_refusals(motion):    # phase 3: + a missing or zero six-DoF mass / moment
        raise rules.DynamicMeshInputError(sentence, field=field, reason=STORED_REASONS.get(sentence, 'replaced_by_openfoam'))


def stored_part(stored, region: str, part):
    """The stored counterpart of ``part`` (the root, or the region motion of ``region``)."""
    from foamflow.base.dynamic_mesh.dynamic_mesh import DynamicMesh
    if isinstance(part, DynamicMesh):
        return stored
    return next((rm for rm in stored.regionMotions if rm.region == region), None)


def check(model, stored, imports=None) -> list:
    """Check every changed part (``changed_parts``): the page's Save rules, then the changed
    items by their dialogs' rules (``model_items``); the regions checked."""
    from . import model_items
    checked = []
    for region, part in changed_parts(model, stored):
        try:
            check_part(model, region, part)
            model_items.check_items(part, stored_part(stored, region, part), imports)
        except rules.DynamicMeshInputError as e:
            raise ops.refused(e) from None
        checked.append(region)
    return checked


def model_set(xml: str, imports=None) -> dict:
    """D-DM3 item 2: ``imports`` are the six-DoF tables the page's draft holds (held_imports);
    each is checked with its function (the Six-DoF Motion dialog's OK) and stored with the
    model in the command's transaction, so a refusal stores neither."""
    from . import held_imports
    model = parse(xml)
    try:
        resolved = held_imports.resolve(imports, model)
    except rules.DynamicMeshInputError as e:
        raise ops.refused(e) from None
    m = ops._model()
    from .solver_limits import collecting
    with collecting() as warnings:     # DMPHYS A1-A3: accepted values whose physics breaks
        checked = check(model, m.shared(), {uid: imp for uid, (_, imp) in resolved.items()})
    try:
        held_imports.check(resolved)
    except rules.DynamicMeshInputError as e:
        raise ops.refused(e) from None
    from foamflow.coredb import coredb
    from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
    with m.editing() as root:
        rules.adopt(root, model)
        changed = not DynamicMeshService._sameElement(coredb.CoreDB().getElement(m.DYNAMIC_MESH_PATH),
                                                      root.toElement('dynamicMesh'))
        held_imports.store(resolved)
    return {'changed': changed or bool(resolved), 'checked': checked, 'regions': m.regions(),
            'imports': sorted(resolved), 'warnings': warnings}


def operations() -> list:
    return [
        Operation('dynamic_mesh.model.set', FAMILY, model_set,
                  (Param('xml', 'string', schema=_XML_SCHEMA,
                         description="the whole dynamic-mesh model, as the 'xml' of dynamic_mesh.model.get"),
                   Param('imports', 'array', required=False, default=[], schema=_IMPORTS_SCHEMA,
                         description='six-DoF tables imported for motion functions of the model (the Six-DoF '
                         "Motion dialog's Import...), stored with the model")),
                  result='object', result_schema=_RESULT,
                  errors=('validation_failed', 'conflict', 'precondition_failed', 'persistence_failed'),
                  reads=True, writes=True,
                  transaction='command',
                  description="the Dynamic Mesh page's Save: the whole model, checked by the rules the Save "
                  'applies (each part that differs from the stored model) and stored at once, all or nothing; '
                  'regions the XML leaves out keep their stored values',
                  source='view.setup.dynamic_mesh.dynamic_mesh_page.DynamicMeshPage.save'),
    ]


# FF-0583 (owner decision 2026-11-24: warn, do not refuse), at the tail (FF-H712): the page Save of a changed
# part that moves the mesh in a steady run is accepted with rbd_rules.STEADY_MESH_MOTION_WARNING, returned
# in ``warnings`` with the page's other accepted-with-a-warning values (model_set collects them).
_check_part_before_ff0583 = check_part


def check_part(model, region: str, part) -> None:     # noqa: F811
    from .rbd_rules import steady_motion_warning
    from .solver_limits import warn
    _check_part_before_ff0583(model, region, part)
    if text := steady_motion_warning(part):
        warn('mode', f'{region}: {text}' if region else text)


check_part.__wrapped__ = _check_part_before_ff0583
