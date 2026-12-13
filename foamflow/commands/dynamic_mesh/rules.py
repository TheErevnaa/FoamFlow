# -*- coding: utf-8 -*-
"""Rules of the dynamic-mesh page as functions of a model object and a plain dict
(stream S5, work package S5-1).

The page edits a draft of the shared dynamic-mesh model (P1-07) and the
commands edit the shared model itself (``model.editing``); both call these
rules, so a value reaches the model the same way from either side.

A refused value raises :class:`DynamicMeshInputError` (a ``ValueError``): its
text is the sentence the page shows, ``field`` the plain key at fault. Labels
are translated in the context of the widget class that showed them before, so
the sentence is the same in every language.

Part 1 (motion type, mover type, motion solver, inkJet / interpolator):

* :data:`MODES`, :func:`mode_of`, :func:`types_of`, :func:`motion_type_changes`,
  :func:`set_motion_type` -- the Change Motion Type dialog and its question;
* :func:`motion_solver_values`, :func:`apply_motion_solver` -- the OpenFOAM 13
  Motion Solver group (moving_boundary/solver_group.py);
* :func:`simple_mover_values`, :func:`apply_simple_mover` -- the inkJet /
  interpolator page (simple_mover_page.py);
* :func:`refresh_enabled` -- the page's ``enabled`` flag at save;
* :func:`region_motion`, :func:`adopt`, :func:`commit_draft` -- the draft and its commit.

Motion functions and moving cell zone motion definitions: motion_rules.py.
"""
from __future__ import annotations

import copy

MOTION_TYPE_QUESTION = ('Changing Motion Type changes the dictionary that is written; bodies and motion '
                        'definitions stay stored.\nContinue?')


class DynamicMeshInputError(ValueError):
    """A value the page refuses; ``str()`` is the page's sentence."""

    def __init__(self, message: str, field: str = '', reason: str = 'refused', **details):
        super().__init__(message)
        self.field = field
        self.reason = reason
        self.details = details      # extra keys of the answer (shape_rules.command_error)


def tr(context: str, text: str) -> str:
    from PySide6.QtCore import QCoreApplication
    return QCoreApplication.translate(context, text)


def pfloat(value, label: str, field: str = '', **bounds):
    """``PFloat(text, name=label, **bounds)``; its ValueError keeps its text and names ``field``."""
    from foamflow_core.pfloat import PFloat
    from .shape_rules import number_check, number_reason, number_text
    value = number_text(value)
    if isinstance(value, bool):
        raise DynamicMeshInputError(f'{label} - a number or a text', field=field, reason='wrong_type')
    try:
        number_check(value, field, label)
        return PFloat(str(value), name=label, **bounds)
    except DynamicMeshInputError:
        raise
    except ValueError as e:
        raise DynamicMeshInputError(str(e), field=field, reason=number_reason(value)) from None


def _dm():
    from foamflow.base.dynamic_mesh import dynamic_mesh
    return dynamic_mesh


# ---------------------------------------------------------------------------
# Regions, the draft and its commit

def region_names(db=None) -> list:
    from foamflow.coredb import coredb
    if db is None and not coredb.loaded():
        return []
    return list((db or coredb.CoreDB()).getRegions())


def region_motion(root, region: str = '', regions=None):
    """What the page edits for ``region``: the root on a single-region case, the
    region's motion (added when missing, as the page's selector does) otherwise."""
    regions = region_names() if regions is None else regions
    if len(regions) > 1:
        for rname in regions:
            root.ensureRegionMotion(rname)
        return root.ensureRegionMotion(region)
    return root


def adopt(target, source):
    """Make *target* hold the values of *source*, keeping the identity of *target* and of
    its regionMotion objects (other code holds them). Regions only *target* has stay."""
    for regionMotion in source.regionMotions:
        target.ensureRegionMotion(regionMotion.region).replaceWith(regionMotion)
    regionMotions = target.regionMotions
    target.replaceWith(source)
    target.regionMotions = regionMotions


def commit_draft(draft, shared, staged):
    """The staged copy becomes the draft and, in one step, the shared model."""
    shared_copy = copy.deepcopy(staged)
    adopt(draft, staged)
    adopt(shared, shared_copy)


# ---------------------------------------------------------------------------
# Motion type (motion_type_dialog.py and DynamicMeshPage._motionTypeChanged)

MODES = ('none', 'moving_cell_zone', 'moving_boundary', 'rigid_body_dynamics', 'multi_valve_engine',
         'ink_jet', 'interpolator')


def types_of(mode: str):
    """(MotionType, MoverType) the dialog gives for the radio ``mode``."""
    dm = _dm()
    mt, mv = dm.MotionType, dm.MoverType
    table = {
        'none': (mt.NONE, mv.NONE),
        'moving_cell_zone': (mt.MOVING_CELL_ZONE, mv.MOTION_SOLVER),
        'moving_boundary': (mt.MOVING_BOUNDARY, mv.MOTION_SOLVER),
        'rigid_body_dynamics': (mt.RIGID_BODY_DYNAMICS, mv.MOTION_SOLVER),
        'multi_valve_engine': (mt.NONE, mv.MULTI_VALVE_ENGINE),
        'ink_jet': (mt.NONE, mv.INK_JET),
        'interpolator': (mt.NONE, mv.INTERPOLATOR),
    }
    if mode not in table:
        raise DynamicMeshInputError(f'{mode!r} is not one of {list(MODES)}', field='mode', reason='not_a_choice')
    return table[mode]


def mode_of(motion) -> str:
    """The radio the dialog checks for ``motion`` (the mover first, then the motion type)."""
    dm = _dm()
    mover = dm.resolveMoverType(motion)
    by_mover = {dm.MoverType.MULTI_VALVE_ENGINE: 'multi_valve_engine', dm.MoverType.INK_JET: 'ink_jet',
                dm.MoverType.INTERPOLATOR: 'interpolator'}
    if mover in by_mover:
        return by_mover[mover]
    by_type = {dm.MotionType.NONE: 'none', dm.MotionType.MOVING_CELL_ZONE: 'moving_cell_zone',
               dm.MotionType.MOVING_BOUNDARY: 'moving_boundary',
               dm.MotionType.RIGID_BODY_DYNAMICS: 'rigid_body_dynamics'}
    return by_type[motion.motionType]


def motion_type_changes(motion, values: dict) -> bool:
    """False when the dialog's choice is what ``motion`` has (the page then asks nothing)."""
    new_type, new_mover = types_of(values['mode'])
    return not (new_type == motion.motionType and new_mover == _dm().resolveMoverType(motion))


def set_motion_type(motion, values: dict):
    """What the page writes after the question was answered Yes."""
    dm = _dm()
    new_type, new_mover = types_of(values['mode'])
    motion.motionType = new_type
    motion.moverType = new_mover
    motion.motionSolverFlavor = new_type if new_mover == dm.MoverType.MOTION_SOLVER else dm.MotionType.NONE
    if hasattr(motion, 'enabled'):
        motion.enabled = (new_type != dm.MotionType.NONE or dm.regionCarriesWriterOutput(motion)
                          or new_mover in (dm.MoverType.MULTI_VALVE_ENGINE, dm.MoverType.INK_JET,
                                           dm.MoverType.INTERPOLATOR))


def motion_type_state(motion) -> dict:
    dm = _dm()
    return {'mode': mode_of(motion), 'motion_type': motion.motionType.value,
            'mover_type': dm.resolveMoverType(motion).value,
            'motion_solver_flavor': dm.resolveMotionSolverFlavor(motion).value}


def refresh_enabled(motion):
    """The page's save: a region is enabled when it moves or carries writer output."""
    dm = _dm()
    if not hasattr(motion, 'enabled'):
        return
    mover = dm.resolveMoverType(motion)
    motion.enabled = (dm.resolveMotionSolverFlavor(motion) != dm.MotionType.NONE
                      or mover == dm.MoverType.MULTI_VALVE_ENGINE
                      or mover in (dm.MoverType.INK_JET, dm.MoverType.INTERPOLATOR)
                      or dm.regionCarriesWriterOutput(motion))


def is_simple_mover(motion) -> bool:
    dm = _dm()
    return dm.resolveMoverType(motion) in (dm.MoverType.INK_JET, dm.MoverType.INTERPOLATOR)


# ---------------------------------------------------------------------------
# OpenFOAM 13 Motion Solver group (moving_boundary/solver_group.py)

_SG = 'MovingBoundarySolverGroup'
COMPONENTS = ('x', 'y', 'z')
MOTION_SOLVER_KEYS = (
    'motion_solver', 'diffusivity', 'diffusivity_base', 'diffusivity_alpha', 'diffusivity_file',
    'solver_coeffs', 'component', 'frozen_points_zone', 'rigid_body_report',
    'directional_x', 'directional_y', 'directional_z',
    'six_dof_inner_distance', 'six_dof_outer_distance',
    'six_dof_velocity_x', 'six_dof_velocity_y', 'six_dof_velocity_z',
    'six_dof_angular_momentum_x', 'six_dof_angular_momentum_y', 'six_dof_angular_momentum_z',
)
_TEXT_KEYS = set(MOTION_SOLVER_KEYS) - {'motion_solver', 'diffusivity', 'diffusivity_base', 'component',
                                        'rigid_body_report'}


def motion_solver_choices() -> dict:
    from foamflow.openfoam.v13.dynamic_mesh_options import get_dynamic_mesh_options_registry
    registry = get_dynamic_mesh_options_registry()
    return {'motion_solver': list(registry.motion_solvers),
            'diffusivity': list(registry.diffusivity),
            'diffusivity_base': [b for b in registry.diffusivity if b not in ('quadratic', 'exponential')],
            'component': list(COMPONENTS)}


def _offered(value, choices):
    """The group's combo shows the first item for a value it does not offer."""
    return value if value in choices else choices[0]


def motion_solver_values(options) -> dict:
    """What the group shows for ``options`` (its ``load``), as a plain dict."""
    from foamflow.base.dynamic_mesh.dict_utils import dump_dict_text
    choices = motion_solver_choices()
    directional = (list(options.movingBoundaryDirectionalDiffusivity or []) + ['1', '1', '1'])[:3]
    velocity = (list(options.sixDoFVelocity or []) + ['0', '0', '0'])[:3]
    angular = (list(options.sixDoFAngularMomentum or []) + ['0', '0', '0'])[:3]
    return {
        'motion_solver': _offered(options.movingBoundaryMotionSolver, choices['motion_solver']),
        'diffusivity': _offered(options.movingBoundaryDiffusivity, choices['diffusivity']),
        'diffusivity_base': _offered(options.movingBoundaryDiffusivityBase, choices['diffusivity_base']),
        'diffusivity_alpha': str(options.movingBoundaryDiffusivityAlpha or '1'),
        'diffusivity_file': options.movingBoundaryDiffusivityFile or 'motionDiffusivity',
        'solver_coeffs': dump_dict_text(getattr(options, 'movingBoundarySolverCoeffs', None) or {}),
        'component': _offered(options.movingBoundaryComponent or 'x', choices['component']),
        'frozen_points_zone': options.movingBoundaryFrozenPointsZone or '',
        'rigid_body_report': bool(options.rigidBodyReport),
        'directional_x': str(directional[0]), 'directional_y': str(directional[1]),
        'directional_z': str(directional[2]),
        'six_dof_inner_distance': str(options.sixDoFInnerDistance or '0'),
        'six_dof_outer_distance': str(options.sixDoFOuterDistance or '0'),
        'six_dof_velocity_x': str(velocity[0]), 'six_dof_velocity_y': str(velocity[1]),
        'six_dof_velocity_z': str(velocity[2]),
        'six_dof_angular_momentum_x': str(angular[0]), 'six_dof_angular_momentum_y': str(angular[1]),
        'six_dof_angular_momentum_z': str(angular[2]),
    }


def check_keys(values: dict, keys) -> None:
    unknown = sorted(set(values) - set(keys))
    if unknown:
        raise DynamicMeshInputError(f'unknown keys: {", ".join(unknown)}', field=unknown[0], reason='unknown_field')


def check_choices(values: dict, choices: dict, stored: dict = None) -> None:
    stored = stored or {}
    for key, offered in choices.items():     # a stored value no longer offered is kept (SH-031)
        if key in values and values[key] not in offered and (key not in stored or values[key] != stored[key]):
            raise DynamicMeshInputError(f'{key}: {values[key]!r} is not one of {offered}', field=key,
                                        reason='not_a_choice')


def check_types(values: dict, texts=(), flags=()) -> None:
    for key in texts:
        if key in values and not isinstance(values[key], str):
            raise DynamicMeshInputError(f'{key}: expected a string', field=key, reason='wrong_type')
    for key in flags:
        if key in values and not isinstance(values[key], bool):
            raise DynamicMeshInputError(f'{key}: expected a boolean', field=key, reason='wrong_type')


def apply_motion_solver(options, values: dict):
    """The group's ``apply``: ``values`` (a plain dict of every key, as the group
    sends) into a DynamicMeshAdvancedOptions. Refusals in the group's order."""
    from foamflow.base.dynamic_mesh.dict_utils import load_dict_text
    dm = _dm()
    check_keys(values, MOTION_SOLVER_KEYS)
    values = numbers_as_text(values, MOTION_SOLVER_NUMBER_KEYS)    # a JSON number or text (SH-004)
    check_types(values, texts=_TEXT_KEYS, flags=('rigid_body_report',))
    stored = {**motion_solver_values(options), 'motion_solver': options.movingBoundaryMotionSolver}
    check_choices(values, motion_solver_choices(), stored)
    v = {**stored, **values}    # a stored solver no longer offered is kept until the user changes it (SH-031)
    solver = v['motion_solver']
    options.movingBoundaryMotionSolver = solver
    options.movingBoundaryDiffusivity = v['diffusivity']
    options.movingBoundaryComponent = v['component'] or 'x'
    options.rigidBodyReport = bool(v['rigid_body_report'])
    if solver in dm.FLAT_COEFFS_MOTION_SOLVERS:
        coeffs = load_dict_text(v['solver_coeffs'])
        missing = dm.missingMotionSolverKeys(solver, coeffs)
        if missing:
            raise DynamicMeshInputError(tr(_SG, '%1 needs: %2').replace('%1', solver)
                                        .replace('%2', ', '.join(missing)), field='solver_coeffs',
                                        reason='missing_keys')
        options.movingBoundarySolverCoeffs = coeffs
    else:
        options.movingBoundarySolverCoeffs = {}
    options.movingBoundaryFrozenPointsZone = v['frozen_points_zone'].strip()
    options.movingBoundaryDiffusivityBase = v['diffusivity_base'] or 'inverseDistance'
    options.movingBoundaryDiffusivityFile = v['diffusivity_file'].strip() or 'motionDiffusivity'
    if v['diffusivity'] == 'exponential':
        options.movingBoundaryDiffusivityAlpha = str(
            pfloat(v['diffusivity_alpha'], tr(_SG, 'Exponential Alpha'), 'diffusivity_alpha'))
    dx = pfloat(v['directional_x'], tr(_SG, 'Directional Diffusivity X coefficient'), 'directional_x')
    dy = pfloat(v['directional_y'], tr(_SG, 'Directional Diffusivity Y coefficient'), 'directional_y')
    dz = pfloat(v['directional_z'], tr(_SG, 'Directional Diffusivity Z coefficient'), 'directional_z')
    options.movingBoundaryDirectionalDiffusivity = [str(dx), str(dy), str(dz)]
    if solver == 'sixDoFRigidBodyMotion':
        options.sixDoFInnerDistance = str(
            pfloat(v['six_dof_inner_distance'], tr(_SG, 'Six-DoF Inner Distance'), 'six_dof_inner_distance'))
        options.sixDoFOuterDistance = str(
            pfloat(v['six_dof_outer_distance'], tr(_SG, 'Six-DoF Outer Distance'), 'six_dof_outer_distance'))
        options.sixDoFVelocity = [
            str(pfloat(v['six_dof_velocity_x'], tr(_SG, 'Initial Velocity X'), 'six_dof_velocity_x')),
            str(pfloat(v['six_dof_velocity_y'], tr(_SG, 'Initial Velocity Y'), 'six_dof_velocity_y')),
            str(pfloat(v['six_dof_velocity_z'], tr(_SG, 'Initial Velocity Z'), 'six_dof_velocity_z')),
        ]
        options.sixDoFAngularMomentum = [
            str(pfloat(v['six_dof_angular_momentum_x'], tr(_SG, 'Angular Momentum X'),
                       'six_dof_angular_momentum_x')),
            str(pfloat(v['six_dof_angular_momentum_y'], tr(_SG, 'Angular Momentum Y'),
                       'six_dof_angular_momentum_y')),
            str(pfloat(v['six_dof_angular_momentum_z'], tr(_SG, 'Angular Momentum Z'),
                       'six_dof_angular_momentum_z')),
        ]


# ---------------------------------------------------------------------------
# inkJet / interpolator movers (simple_mover_page.py)

SIMPLE_MOVER_KEYS = ('ink_jet_amplitude', 'ink_jet_frequency', 'ink_jet_ref_plane_x', 'interpolator_field',
                     'interpolator_scheme', 'interpolator_displacement')


def simple_mover_values(options) -> dict:
    return {'ink_jet_amplitude': options.inkJetAmplitude, 'ink_jet_frequency': options.inkJetFrequency,
            'ink_jet_ref_plane_x': options.inkJetRefPlaneX, 'interpolator_field': options.interpolatorField,
            'interpolator_scheme': options.interpolatorScheme,
            'interpolator_displacement': bool(options.interpolatorDisplacement)}


def apply_simple_mover(options, values: dict):
    check_keys(values, SIMPLE_MOVER_KEYS)
    values = numbers_as_text(values, SIMPLE_MOVER_NUMBER_KEYS)     # a JSON number or text (SH-004)
    check_types(values, texts=SIMPLE_MOVER_KEYS[:5], flags=('interpolator_displacement',))
    for key in SIMPLE_MOVER_NUMBER_KEYS:     # the dictionary reads a scalar: an empty text stores 0
        if key in values and values[key].strip() and not finite_number(values[key]):
            raise DynamicMeshInputError(f'{key}: {values[key]!r} is not a number', field=key, reason='not_a_number')
    v = {**simple_mover_values(options), **values}
    options.inkJetAmplitude = v['ink_jet_amplitude'].strip() or '0'
    options.inkJetFrequency = v['ink_jet_frequency'].strip() or '0'
    options.inkJetRefPlaneX = v['ink_jet_ref_plane_x'].strip() or '0'
    options.interpolatorField = v['interpolator_field'].strip() or 'pointDisplacement'
    options.interpolatorScheme = v['interpolator_scheme'].strip() or 'linear'
    options.interpolatorDisplacement = bool(v['interpolator_displacement'])


# ---------------------------------------------------------------------------
# Shape of the answers (shape items 2026-11-18): numeric keys take a JSON number or text

from .shape_rules import finite_number, numbers_as_text  # noqa: E402

MOTION_SOLVER_NUMBER_KEYS = ('diffusivity_alpha', 'directional_x', 'directional_y', 'directional_z',
                             'six_dof_inner_distance', 'six_dof_outer_distance', 'six_dof_velocity_x',
                             'six_dof_velocity_y', 'six_dof_velocity_z', 'six_dof_angular_momentum_x',
                             'six_dof_angular_momentum_y', 'six_dof_angular_momentum_z')
SIMPLE_MOVER_NUMBER_KEYS = ('ink_jet_amplitude', 'ink_jet_frequency', 'ink_jet_ref_plane_x')
