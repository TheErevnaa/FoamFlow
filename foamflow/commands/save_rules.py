# -*- coding: utf-8 -*-
"""Save-time rules (T9-U, fault class C3): the generate-time refusals, raised by the save
of the operation whose choice completes the refused combination.

The owner's rule: one code path for person and API. A setting that generation refuses is
refused when it is saved, by the operation that saves it, with the same text; generation
keeps the check as the backstop. Dialogs commit through their operation, so the person
path gets the refusal from the same place as an API caller.

How it works
------------
* Each :class:`SaveRule` wraps the generator's own check function (the function
  ``CaseGenerator._validate`` calls), so the text cannot drift: there is one function,
  called by generation and by the save.
* :func:`install` wraps ``Session._invoke_in`` once. For an operation that owns at least
  one rule, the operation runs inside one outer store transaction; the owned rules are
  judged on the store before and after the operation's writes; a message that is present
  after and was not present before refuses the save (:class:`SaveRuleRefused`, a
  ``validation_failed``), and the whole transaction rolls back: the store is unchanged.
* "Not present before": a save refuses only the violation it introduces. A project that
  already holds a refused combination (loaded from disk) is not blocked on an unrelated
  save; generation still refuses it (backstop).
* A rule whose check cannot answer (an exception inside the probe, a half-built case)
  answers no messages: a probe that cannot read the case must not block a save.
* A rule marked ``generate_only`` is listed for the inventory and the guard (with the
  reason in ``note``) but never run at save: it would refuse a state that is only
  incomplete on the way to a case v13 accepts (the companion setting is normally made
  after this one).

Interface (stream T reads it; see T9_INTERFACE_U.md): :func:`rules`, :func:`rule`,
:func:`check_for_op`, :func:`check_all`, :func:`register`, :class:`SaveRule`
(``id``, ``owner_ops``, ``owner_op``, ``check``, ``generate_only``, ``note``).
"""
from __future__ import annotations

import contextlib
import inspect
import logging
from dataclasses import dataclass, field as _dc_field
from types import SimpleNamespace
from typing import Callable, Optional

from .errors import FieldError, ValidationFailed

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SaveRule:
    id: str
    owner_ops: tuple
    check: Callable = _dc_field(compare=False)
    generate_only: bool = False
    note: str = ''
    source: str = ''            # the generator function the check calls (file:function)
    register_ids: tuple = ()    # register / audit ids the rule carries

    @property
    def owner_op(self) -> str:
        return self.owner_ops[0] if self.owner_ops else ''

    def messages(self, db=None) -> list:
        """The rule's messages on the store as it is now ([] = accepted, or the probe could not answer)."""
        try:
            out = self.check(db)
        except Exception:                       # noqa: BLE001 - a probe that cannot read the case must not block
            logger.debug('save rule %s could not answer', self.id, exc_info=True)
            return []
        if not out:
            return []
        if isinstance(out, str):
            out = [out]
        return [str(m).strip() for m in out if m and str(m).strip()]


class SaveRuleRefused(ValidationFailed):
    """A save refused by one or more save rules; nothing was saved."""

    def __init__(self, op_id: str, found: list):
        self.op_id = op_id
        self.messages = [m for _r, m in found]
        errors = [FieldError(r.id, 'cross_field', m, rule=r.id, fields=[], reason='save_rule') for r, m in found]
        super().__init__('\n'.join(self.messages), errors=errors, reason='save_rule',
                         rules=sorted({r.id for r, _m in found}), operation=op_id)


_RULES: dict = {}
_enabled = [True]

# FF-0857: an operation that saves the same controls as another one (the window's save of its whole state)
# owns every rule of that operation too, wherever the rule is registered (one code path for person and API).
_SAME_CONTROLS = {'numerics.page.save': ('numerics.page.save_shown',)}


def register(r: SaveRule) -> SaveRule:
    if r.id in _RULES:
        raise ValueError(f'save rule {r.id} is registered twice')
    if not r.owner_ops:
        raise ValueError(f'save rule {r.id} names no owner operation')
    if r.generate_only and not r.note:
        raise ValueError(f'save rule {r.id} is generate-only and gives no reason')
    twins = tuple(t for op in r.owner_ops for t in _SAME_CONTROLS.get(op, ()) if t not in r.owner_ops)
    if twins:
        from dataclasses import replace
        r = replace(r, owner_ops=r.owner_ops + twins)
    _RULES[r.id] = r
    return r


def rules() -> tuple:
    return tuple(_RULES.values())


def rule(rule_id: str) -> SaveRule:
    return _RULES[rule_id]


def rules_for_op(op_id: str) -> tuple:
    return tuple(r for r in _RULES.values() if op_id in r.owner_ops and not r.generate_only)


def owner_ops() -> frozenset:
    return frozenset(op for r in _RULES.values() if not r.generate_only for op in r.owner_ops)


def _judge(found_rules, db) -> list:
    return [(r, m) for r in found_rules for m in r.messages(db)]


def check_for_op(op_id: str, db=None) -> list:
    """The messages of the rules ``op_id`` owns, on the store as it is now."""
    return [m for _r, m in _judge(rules_for_op(op_id), db)]


def check_all(db=None, include_generate_only: bool = True) -> list:
    """Every rule's messages (the generator's backstop view)."""
    chosen = [r for r in _RULES.values() if include_generate_only or not r.generate_only]
    return [m for _r, m in _judge(chosen, db)]


@contextlib.contextmanager
def disabled():
    """Turn the save-time hook off (tests: what the save does without it)."""
    _enabled[0] = False
    try:
        yield
    finally:
        _enabled[0] = True


# ------------------------------------------------------------------ the executor hook
def _is_async_fn(fn) -> bool:
    while fn is not None:
        if inspect.iscoroutinefunction(fn):
            return True
        fn = getattr(fn, '__wrapped__', None)
    return False


def install(session_cls) -> None:
    """Wrap ``session_cls._invoke_in`` once (idempotent)."""
    current = session_cls._invoke_in
    if getattr(current, '_t9_save_rules', False):
        return

    def _invoke_in_with_save_rules(self, op, kwargs: dict):
        owned = rules_for_op(op.id) if _enabled[0] else ()
        if not owned or _is_async_fn(op.fn):
            return current(self, op, kwargs)
        from .transaction import command_transaction
        with command_transaction() as tx:
            before = {(r.id, m) for r, m in _judge(owned, tx.db)}
            value, nested = current(self, op, kwargs)
            if inspect.isawaitable(value):          # cannot judge a write that has not happened yet
                return value, nested
            new = [(r, m) for r, m in _judge(owned, tx.db) if (r.id, m) not in before]
            if new:
                raise SaveRuleRefused(op.id, new)
        return value, nested

    _invoke_in_with_save_rules.__wrapped__ = current
    _invoke_in_with_save_rules._t9_save_rules = True
    session_cls._invoke_in = _invoke_in_with_save_rules


# ------------------------------------------------------------------ the rules
# Each check calls the generator's own function; `_gen(db)` gives the CaseGenerator
# methods the one attribute they read (`_db`).
def _reader(db):
    from foamflow.coredb.coredb_reader import CoreDBReader
    return CoreDBReader()


def _gen(db):
    return SimpleNamespace(_db=_reader(db))


def _v13() -> bool:
    from foamflow.openfoam.backend import OpenFoamBackend, get_backend
    return get_backend() == OpenFoamBackend.OPENFOAM_V13


def _cg():
    from foamflow.openfoam import case_generator
    return case_generator


def _steady_ddt(db):
    return [_cg().steadyDdtError(_reader(db))] if _v13() else []


def _alpha_ddt(db):
    return [_cg().alphaDdtSubCycleError(_reader(db))] if _v13() else []


def _structural_lts(db):
    return [_cg().structuralTimeSchemeError()] if _v13() else []


def _film_lts(db):
    return [_cg().filmTimeSchemeError()] if _v13() else []


def _combustion_turbulence(db):
    return [_cg().CaseGenerator._combustionTurbulenceError(_gen(db))] if _v13() else []


def _combustion_species(db):
    return [_cg().CaseGenerator._combustionSpeciesError(_gen(db))] if _v13() else []


def _grey_mean(db):
    return [_cg().CaseGenerator._greyMeanAbsorptionError(_gen(db))] if _v13() else []


def _impure_phase_change(db):
    return [_cg().impurePhaseChangeError(_reader(db))] if _v13() else []


def _solidification(db):
    return [_cg().solidificationMeltingError(_reader(db))] if _v13() else []


def _lagrangian(db):
    if not _v13():
        return []
    from foamflow.base.model.DPM_model import DPMModelManager
    if not DPMModelManager.properties().enabled:
        return []
    from foamflow.openfoam.v13.services.lagrangian_validation_service import LagrangianValidationService
    errors = LagrangianValidationService.validate_config()
    return ['\n'.join(errors)] if errors else []


def _wave_conditions(db):
    return [_cg().CaseGenerator._waveConditionErrors(_gen(db))]


def _granular(db):
    return [_cg().CaseGenerator._granularMomentumTransportError(_gen(db))] if _v13() else []


def _structural_anchor(db):
    return [_cg().structuralThermalAnchorError()] if _v13() else []


def _structural_material(db):
    return [_cg().structuralMaterialError()] if _v13() else []


def _tabulated(db):
    return [_cg()._tabulatedMaterialErrors()]


def _attachments(db):
    return [_cg()._missingAttachmentErrors()]


def _setup_rule(helper: str):
    """A refusal helper of services/setup_api/rules.py (``generation_refusals`` joins their
    messages one per line; a save refuses the same lines)."""
    def check(db):
        from foamflow.coredb import coredb
        from foamflow.services.setup_api import rules as setup_rules
        return [r['message'] for r in getattr(setup_rules, helper)(db if db is not None else coredb.CoreDB())]
    check.__name__ = helper
    return check


_SR = 'foamflow/services/setup_api/rules.py'
_CG = 'foamflow/openfoam/case_generator.py'
_DDT_OPS = ('numerics.page.save', 'numerics.scheme_overrides.set')

for _r in (
    SaveRule('U-STEADY-DDT', ('general.settings.set',) + _DDT_OPS, _steady_ddt,
             source=f'{_CG}:steadyDdtError'),
    SaveRule('U-ALPHA-DDT-SUBCYCLE', _DDT_OPS, _alpha_ddt,
             source=f'{_CG}:alphaDdtSubCycleError', register_ids=('FF-0103',)),
    SaveRule('U-STRUCTURAL-LTS', ('models.structural.save',) + _DDT_OPS, _structural_lts,
             source=f'{_CG}:structuralTimeSchemeError', register_ids=('FF-0130',)),
    SaveRule('U-FILM-LTS', ('models.film.save',) + _DDT_OPS, _film_lts,
             source=f'{_CG}:filmTimeSchemeError', register_ids=('FF-0164',)),
    # models.species_combustion.save is not an owner: the combustion model is normally chosen
    # before the turbulence model and the species are set (recorded S1 species sets
    # r_inf_fast, r_diffusion, r_fsd), so refusing it there would be a false refusal.
    SaveRule('U-COMBUSTION-TURBULENCE', ('models.turbulence.save',),
             _combustion_turbulence, source=f'{_CG}:CaseGenerator._combustionTurbulenceError',
             register_ids=('FF-0066',)),
    SaveRule('U-COMBUSTION-SPECIES', ('materials.mixture.set', 'materials.species.remove'),
             _combustion_species, source=f'{_CG}:CaseGenerator._combustionSpeciesError',
             register_ids=('FF-0042',)),
    SaveRule('U-GREY-MEAN-SPECIES', ('models.radiation.save',), _grey_mean, generate_only=True,
             note='the region material is normally made a mixture after radiation is set (recorded S1 '
                  'radiation set refused at save); the completer that removes the mixture is a material '
                  'op, wire it there once a region-material op exists',
             source=f'{_CG}:CaseGenerator._greyMeanAbsorptionError', register_ids=('FF-0067',)),
    # Step O1: the Phase Change editor save refuses the pair itself (fvmodel_editors.py,
    # heatTransferLimitedPuritySentence); this adds the other completers, a phase made a mixture or
    # multicomponent (the multiphase save, the region's materials). v13 heatTransferLimitedPhaseChange.H:38
    # "only supports pure phases", .C:158 passes no species, phaseChange.C:181-195 stops on one.
    SaveRule('U-IMPURE-PHASE-CHANGE', ('models.fvmodels.save', 'models.multiphase.save', 'cell_zones.condition.set'),
             _impure_phase_change, source=f'{_CG}:impurePhaseChangeError'),
    SaveRule('U-SOLIDIFICATION', ('models.solidification.save',), _solidification, generate_only=True,
             note='SolidificationDB.generation_report mixes contradictions with entries not yet complete, and '
                  'the page saves entries one change at a time (changes / pending); a save-time check would refuse '
                  'half-entered entries. Needs the report split into contradictions and incomplete entries',
             source=f'{_CG}:solidificationMeltingError'),
    # The cloud side (models.dpm.save) is moved by stream S5 (cloud_rule_errors); this rule
    # covers the other half of the combination: energy or species switched off under a cloud
    # that uses them.
    SaveRule('U-LAGRANGIAN-CARRIER', ('models.energy.save', 'models.species_combustion.save'),
             _lagrangian, source='foamflow/openfoam/v13/services/lagrangian_validation_service.py:'
                                 'LagrangianValidationService.validate_config'),
    SaveRule('U-WAVE-CONDITIONS', ('models.wave_conditions.save',), _wave_conditions,
             source=f'{_CG}:CaseGenerator._waveConditionErrors', register_ids=('FA-RE-004',)),
    # services/setup_api/rules.py generation_refusals: value-local rules (a malformed or refused
    # stored value), so the save of the value is the only completer.
    SaveRule('U-SETUP-TEMPERATURE', ('boundary.fields.set', 'boundary.window.save'),
             _setup_rule('_temperature_refusals'), source=f'{_SR}:_temperature_refusals',
             register_ids=('rule.positiveAbsoluteTemperature',)),
    SaveRule('U-SETUP-DENSITY', ('materials.material.set',), _setup_rule('_density_refusals'),
             source=f'{_SR}:_density_refusals', register_ids=('rule.zeroPolynomial',)),
    # FF-0860: the fit, the restore and the generic field write store a density too
    SaveRule('U-SETUP-DENSITY-WRITERS', ('materials.material.apply_fit', 'materials.material.restore', 'fields.set'),
             _setup_rule('_density_refusals'), source=f'{_SR}:_density_refusals',
             register_ids=('rule.zeroPolynomial', 'FF-0860')),
    SaveRule('U-SETUP-GAMG-AGGLOMERATION', ('numerics.linear_solvers.set',),
             _setup_rule('_gamg_proc_agglomeration_refusals'), source=f'{_SR}:_gamg_proc_agglomeration_refusals',
             register_ids=('numerics.gamgProcessorAgglomeration',)),
    SaveRule('U-SETUP-FILM-RESIDUAL', ('numerics.page.save',), _setup_rule('_film_residual_control_refusals'),
             source=f'{_SR}:_film_residual_control_refusals', register_ids=('numerics.filmResidualControl',)),
    SaveRule('U-SETUP-FUNCTION1-UNITS', ('boundary.fields.set', 'boundary.window.save',
                                         'boundary.flow_rate_functions.set'),
             _setup_rule('_function1_unit_refusals'), source=f'{_SR}:_function1_unit_refusals',
             register_ids=('RV-BC-3',)),
    SaveRule('U-SETUP-LINEAR-SOLVER-PAIR', ('numerics.linear_solvers.set',),
             _setup_rule('_linear_solver_pair_refusals'), source=f'{_SR}:_linear_solver_pair_refusals',
             register_ids=('LS-2',)),
    SaveRule('U-SETUP-BAFFLE-PAIR', ('boundary.window.save', 'boundary.wall.set'),
             _setup_rule('_one_way_baffle_refusals'), generate_only=True,
             note='the second side of a thermal baffle pair is saved after the first; refusing the first '
                  'side would refuse a pair on its way to a valid one',
             source=f'{_SR}:_one_way_baffle_refusals', register_ids=('SH-033',)),
    SaveRule('U-SETUP-FAN-CURVE', ('boundary.window.save',),
             _setup_rule('_fan_curve_refusals'), generate_only=True,
             note='the curve is entered in the fan dialog after the boundary type is chosen; the fan ops '
                  'already refuse a curve-mode save without a curve (commands/boundary/fan.py, outlets.py)',
             source=f'{_SR}:_fan_curve_refusals', register_ids=('FF-0830',)),
    SaveRule('U-SETUP-VELOCITY-PROFILE', ('boundary.window.save',),
             _setup_rule('_dropped_velocity_profile_refusals'), generate_only=True,
             note='the profile is dropped by a change elsewhere (the case it no longer fits); the inlet '
                  'dialog shows the dropped-profile note and generation names the boundary',
             source=f'{_SR}:_dropped_velocity_profile_refusals', register_ids=('boundary.velocityProfile',)),
    # generate-only, with the reason
    SaveRule('U-GRANULAR-OVERRIDE', ('models.euler_pair.save',), _granular, generate_only=True,
             note='the raw per-phase momentum-transport override has no writer in the product (import or '
                  'hand edit only), so no save can introduce it; generation refuses a loaded project',
             source=f'{_CG}:CaseGenerator._granularMomentumTransportError', register_ids=('FF-0131',)),
    SaveRule('U-STRUCTURAL-THERMAL-ANCHOR', ('models.structural.save', 'boundary.window.save'),
             _structural_anchor, generate_only=True,
             note='the boundary that fixes the temperature level is normally set after the analysis type; '
                  'refusing the structural save would refuse a case on its way to a valid one',
             source=f'{_CG}:structuralThermalAnchorError'),
    SaveRule('U-STRUCTURAL-MATERIAL', ('models.structural.save',), _structural_material, generate_only=True,
             note='the solid material of the region is normally assigned after the analysis type is chosen '
                  '(the Structural dialog itself only warns); refusing would block a case on its way',
             source=f'{_CG}:structuralMaterialError'),
    SaveRule('U-TABULATED-MATERIAL', ('materials.material.set',), _tabulated, generate_only=True,
             note='checks the (p, T) tables against the case states (initial and boundary values), which '
                  'are set on other pages after the table; a table save cannot know the final states',
             source=f'{_CG}:_tabulatedMaterialErrors'),
    SaveRule('U-ATTACHMENTS', ('models.attached_files.attach',), _attachments, generate_only=True,
             note='an attached external file can be moved or deleted on disk after the save; only '
                  'generation can see that the file is missing',
             source=f'{_CG}:_missingAttachmentErrors', register_ids=('AJ AT P1-03',)),
):
    register(_r)
del _r


# T9-GH: the v13 LagrangianSchemes writer refuses a cloud with no or an unknown tracking scheme
# (openfoam/lagrangian/v13_writers.py ``_refuse``, text lagrangian_validation_service.tracking_message;
# OpenFOAM 13 src/Lagrangian/cloud/cloud/cloud.C:538 lookup<word>("tracking"), no default,
# cloud.C:504-505 linear | parabolic). The cloud save is the only completer: the same text refuses it.
def _lagrangian_tracking(db):
    if not _v13():
        return []
    from foamflow.base.model.DPM_model import DPMModelManager
    props = DPMModelManager.properties()
    if not getattr(props, 'enabled', False):
        return []
    from foamflow.openfoam.v13.services.lagrangian_validation_service import tracking_message
    return [m for m in (tracking_message(c) for c in (props.clouds or [])
                        if getattr(c, 'framework', '') == 'v13Lagrangian') if m]


register(SaveRule('U-LAGRANGIAN-TRACKING', ('models.dpm.save',), _lagrangian_tracking,
                  source='foamflow/openfoam/lagrangian/v13_writers.py:_refuse', register_ids=('T9-R1',)))


__all__ = ['SaveRule', 'SaveRuleRefused', 'register', 'rules', 'rule', 'rules_for_op', 'owner_ops',
           'check_for_op', 'check_all', 'disabled', 'install']


# T9-R2 B: the premixed Xi profile model. v13 reads flameWrinkling.profile.model with no
# default for the Xi models transport and equilibrium (XiProfileNew.C:36-38, transport.C:70,
# equilibrium.C:63); the Species & Combustion save is the only place it is chosen.
def _xi_profile_model(db):
    if not _v13():
        return []
    from foamflow.openfoam.constant.combustion_properties_xi import xiProfileModelError
    return [xiProfileModelError(_reader(db))]


register(SaveRule('U-XI-PROFILE-MODEL', ('models.species_combustion.save',), _xi_profile_model,
                  source='foamflow/openfoam/constant/combustion_properties_xi.py:xiProfileModelError + CombustionPropertiesXi.build'))


# T8-M2P (FF-0729, FF-0730): two generate-only refusals added on api-t8-m2p, with the reason each
# cannot be refused at the save that introduces it.
def _remesh_outer_distance(db):
    return []       # the limit is the buffer of the protected zones, built from the mesh at Generate


register(SaveRule(
    'U-SETUP-FREE-STREAM-VALUE', ('boundary.type.set', 'boundary.window.save'),
    _setup_rule('_free_stream_blank_refusals'), generate_only=True,
    note='a boundary is made a free stream before its speed and pressure are entered (v13 reads '
         'freestreamValue with no default); the Free Stream dialog save itself refuses a blank '
         '(free_stream.state_values), so only a case left blank is refused, at Generate',
    source=f'{_SR}:_free_stream_blank_refusals', register_ids=('FF-0729',)))
register(SaveRule(
    'U-SETUP-FREE-STREAM-P-LEVEL', ('boundary.type.set', 'boundary.window.save'),
    _setup_rule('_free_stream_p_level_refusals'), generate_only=True,
    note='whether any open boundary fixes the pressure is a property of the whole boundary set (and of '
         'steady/transient and the equation of state); boundaries are typed one at a time, so refusing one '
         'save would refuse a case on its way to a valid one; the steady free-stream case with nothing '
         'fixing p is refused at Generate, with the reason and what makes it accepted',
    source=f'{_SR}:_free_stream_p_level_refusals', register_ids=('FF-0732',)))
register(SaveRule(
    'U-REMESH-OUTER-DISTANCE', ('dynamic_mesh.rigid_body.body.add', 'dynamic_mesh.rigid_body.body.update'),
    _remesh_outer_distance, generate_only=True,
    note='the outer-distance limit of a remeshed body is the buffer of the protected zones, which are '
         'planned from the mesh when the case is generated; a body save cannot know it',
    source='foamflow/openfoam/constant/dynamic_mesh_dict.py:_remesh_outer_distance_refusal '
           '_buildRigidBodyDynamics', register_ids=('FF-0730',)))


# T8-M4 (FF-0735, FF-0736, FF-0737): the refusals added on api-t8-m4. The motion rules are refused by
# every edit of the motion (dynamic_mesh/ops.edit) and the page Save; these rules add the save that
# completes the pair from the other side (the multiphase model) and list them for the inventory.
def _dynamic_mesh_now():
    from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
    return DynamicMeshService().getDynamicMesh()


def _multiphase_rigid(db):
    from foamflow.commands.dynamic_mesh.rbd_rules import multiphase_rigid_refusal
    dm = _dynamic_mesh_now()
    return [t for m in [dm] + list(getattr(dm, 'regionMotions', None) or []) if (t := multiphase_rigid_refusal(m))]


def _mover_refiner(db):
    from foamflow.commands.dynamic_mesh.topology_rules import mover_refiner_refusal
    dm = _dynamic_mesh_now()
    return [t for m in [dm] + list(getattr(dm, 'regionMotions', None) or []) if (t := mover_refiner_refusal(m))]


register(SaveRule(
    'U-RIGID-BODY-MULTIPHASE-EULER', ('models.multiphase.save',),
    _multiphase_rigid,
    source='foamflow/commands/dynamic_mesh/rbd_rules.py:multiphase_rigid_refusal', register_ids=('FF-0735',)))
register(SaveRule(
    'U-MOVER-REFINER', ('dynamic_mesh.topology.set', 'dynamic_mesh.motion_type.set',
                        'dynamic_mesh.motion_solver.set', 'dynamic_mesh.simple_mover.set'),
    _mover_refiner, generate_only=True,
    note='not run by this registry: the pair is made only by dynamic-mesh edits, and every one of them is '
         'already refused, with the same text and nothing changed, by the operation itself '
         '(dynamic_mesh/ops.edit, combination_refusals) and by the page Save (solver_limits.motion_refusals); '
         'Generate keeps it as the backstop',
    source='foamflow/commands/dynamic_mesh/topology_rules.py:mover_refiner_refusal', register_ids=('FF-0736',)))
register(SaveRule(
    'U-SETUP-FLOW-RATE-OUTLET-FROM-REST', ('boundary.type.set', 'boundary.window.save'),
    _setup_rule('_flow_rate_outlet_from_rest_refusals'), generate_only=True,
    note='whether the initial flux balances is a property of the whole boundary set, the pressure boundaries '
         'and the initial velocity; boundaries are typed one at a time and the initial velocity is set on '
         'another page, so refusing one save would refuse a case on its way to a valid one; the case is '
         'refused at Generate with the reason and what makes it accepted',
    source=f'{_SR}:_flow_rate_outlet_from_rest_refusals', register_ids=('FF-0737',)))


# T9-O2 (step O, "refuse at save, not at generate"): op-level carriers. The hook above refuses a rule's
# new message when the op runs through the executor; a carrier makes the owning operation itself judge the
# rule around its own writes, so the op refuses with the same text (the rule's check, which is the
# generator's function) wherever it is called from, and its transaction rolls the store back.
def carries(op_id: str, *rule_ids: str):
    """Decorate an operation function: the rules ``rule_ids`` are judged on the store before and after the
    function's writes, inside one command transaction; a message new after the writes refuses the call
    (:class:`SaveRuleRefused`) and nothing is kept. A message already present before is not refused (a
    loaded project is not blocked on an unrelated save; generation stays the backstop), as in the hook."""
    import functools

    def decorate(fn):
        @functools.wraps(fn)
        def carried(*args, **kwargs):
            from foamflow.coredb import coredb
            if not coredb.loaded():
                return fn(*args, **kwargs)          # no store to judge: the operation answers as before
            found = [rule(i) for i in rule_ids]
            from .errors import CommandError
            from .transaction import command_transaction

            class _Raised(CommandError):            # carries the operation's own exception through the
                pass                                # transaction unchanged (rolled back, then re-raised)

            try:
                with command_transaction() as tx:
                    before = {(r.id, m) for r, m in _judge(found, tx.db)}
                    try:
                        value = fn(*args, **kwargs)
                    except BaseException as exc:    # noqa: BLE001
                        raise _Raised(cause=exc) from exc
                    new = [(r, m) for r, m in _judge(found, tx.db) if (r.id, m) not in before]
                    if new:
                        raise SaveRuleRefused(op_id, new)
            except _Raised as wrapped:
                raise wrapped.cause
            return value
        carried._t9_carries = tuple(rule_ids)
        return carried
    return decorate


def carried_rules(fn) -> tuple:
    """The rule ids an operation function carries itself (``carries``), () when none."""
    while fn is not None:
        ids = getattr(fn, '_t9_carries', None)
        if ids:
            return ids
        fn = getattr(fn, '__wrapped__', None)
    return ()


__all__ += ['carries', 'carried_rules']


# T9-O2: the writer-level setting refusals moved to save (commands/writer_save_rules.py) register here.
from . import writer_save_rules as _writer_save_rules  # noqa: E402,F401

# Step O1: the S-stream combination refusals (S1, S2, S3, S4, S6, S7), registered by their own module.
from . import combination_save_rules  # noqa: E402,F401


# CW4 int (guard C3): the two writer refusals cw4-d added (FF-0891, FF-0889).
# FF-0891: zoneCombustion builds its child as a combustion model (v13 zoneCombustion.C:132-137); the
# Species & Combustion save chooses the child and its op refuses it too (v13_species_support.refusal).
# One rule for both: combustion_registry.zone_child_refusal.
def _zone_combustion_child(db):
    if not _v13():
        return []
    from foamflow.coredb import coredb
    from foamflow.openfoam.v13.combustion_registry import combustion_key, zone_child_refusal
    src = db if db is not None else coredb.CoreDB()
    if (combustion_key(src.getValue('/models/combustionModels/model') or '') or '') != 'zoneCombustion':
        return []
    why = zone_child_refusal(src.getValue('/models/combustionModels/zoneCombustion/model') or 'PaSR')
    return [why] if why else []


def _radiation_cloud_names(db):
    return []       # the clouds are set on the DPM page; the writer refuses at Generate with the reason


register(SaveRule('U-ZONE-COMBUSTION-CHILD', ('models.species_combustion.save',), _zone_combustion_child,
                  source='foamflow/openfoam/constant/combustion_properties.py:CombustionProperties._child_model_data',
                  register_ids=('FF-0891',)))
register(SaveRule(
    'U-RADIATION-CLOUD-NAMES', ('models.radiation.save', 'models.dpm.save'), _radiation_cloud_names,
    generate_only=True,
    note='a cloud radiation sub-model reads the parcel clouds of its region, which are defined on the DPM page, '
         'normally after radiation is set; refusing the radiation save would refuse a case on its way to a '
         'valid one, and removing a cloud is not the save that chose the cloud model; Generate refuses an '
         'empty cloud list with the region, the reason and the fix',
    source='foamflow/openfoam/constant/radiation_properties.py:RadiationProperties._cloudNamesOrRefuse',
    register_ids=('FF-0889',)))


# ---- MRMP lane Z: the two writer refusals the per-region multiphase lanes added ------------------------------------
def _no_save_time_check(db):
    return []       # generate-only: the reason is in the rule's note


register(SaveRule(
    'U-SUPERSONIC-GAS-PHASE', ('boundary.fields.set', 'boundary.window.save'), _no_save_time_check,
    generate_only=True,
    note='the boundary save already refuses what the writer refuses (commands/boundary/outlets.py '
         'ssf_gas_phase_refusal: a module with no psi, no perfect-gas phase, a chosen phase that is not a perfect '
         'gas, several perfect gases with none chosen), with the same reasons; a later change of the region module '
         'or its materials is not the save that chose the boundary, and refusing it would refuse a case on its way '
         'to a valid one; Generate refuses with the boundary, the reason and what makes it accepted',
    source='foamflow/openfoam/boundary_conditions/u.py:supersonic_freestream_gas_phase',
    register_ids=('FF-0841',)))
register(SaveRule(
    'U-MULTICOMPONENT-PHASE-EDDY-DIFFUSIVITY', ('models.euler_pair.save',), _no_save_time_check,
    generate_only=True,
    note='a phase becomes multicomponent when its mixture gains species (materials.mixture.set), normally after '
         'the phase transport is chosen; refusing the pair save would refuse a case on its way to a valid one, '
         'and the species save is not the save that chose eddyDiffusivity; Generate refuses with the phase, the '
         'v13 reason (eddyDiffusivity.C:105-136) and the three models that are accepted',
    source='foamflow/openfoam/constant/thermophysical_transport_phase.py:_turbulent_model_ff0874',
    register_ids=('FF-0874',)))


# ---- FF-0769: the structural rules are also owned by the region type save ---------------------------------------
# Making a solid region of a multi-region case structural (models.structural_region.save) completes the same refused
# combinations as the case dialog does: localEuler in a module that stops on LTS (solid.C:87-93), the steady thermal-
# stress singular-matrix guard, the structural material. The generator's own checks judge them per region.
def _add_owner(rule_id: str, op_id: str) -> None:
    from dataclasses import replace
    r = _RULES[rule_id]
    if op_id not in r.owner_ops:
        _RULES[rule_id] = replace(r, owner_ops=r.owner_ops + (op_id,))


for _rid in ('U-STRUCTURAL-LTS', 'U-STRUCTURAL-THERMAL-ANCHOR', 'U-STRUCTURAL-MATERIAL'):
    _add_owner(_rid, 'models.structural_region.save')
del _rid


# ---- HO3 wave 4 lane W4B: nothing names a missing patch, zone or region (module tail) ---------------------------
# A .foammesh re-import that removes an item resets only what names it; this rule refuses a save after which
# a monitor, user-defined scalar, particle injection or expression names something the mesh no longer has.
from foamflow.mesh import reimport_references as _w4b_reimport_references  # noqa: E402
_w4b_reimport_references.registerSaveRule()


# ---- NEW-G3-1 (AB1.C2-FIX round 3 G5, owner 2026-12-07): a structural region needs the material's E and nu -------
# v13 solidDisplacement reads E and nu with no default (solidDisplacementThermo.C:47-48), and FoamFlow no longer
# invents them. Refused at the save that completes the combination, with the generator's own text
# (case_generator.structuralMechanicalError): making a region / the case structural (models.structural.save,
# models.structural_region.save), giving a structural region a material without them (cell_zones.condition.set), or
# blanking them on the material of a structural region (materials.material.set; its own check refuses a blank first).
# Not generate-only: unlike the non-solid material (U-STRUCTURAL-MATERIAL), the region's material is already chosen
# when it is made structural, and the person is told what makes the save accepted.
def _structural_mechanical(db):
    return [_cg().structuralMechanicalError()] if _v13() else []


register(SaveRule('U-STRUCTURAL-MECHANICAL',
                  ('models.structural_region.save', 'models.structural.save', 'cell_zones.condition.set',
                   'materials.material.set'),
                  _structural_mechanical, source=f'{_CG}:structuralMechanicalError', register_ids=('NEW-G3-1',)))


# ---- GW6W-FX4 (2026-12-09): the executor hook carries the operation's own exception through unchanged -------------
# The hook above opens a command transaction around an owned operation, and command_transaction turns any exception
# that is not a CommandError into persistence_failed. A 'layer' operation answers with its layer's typed errors (the
# Results API's ConflictError is `conflict`, errors.RESULTS_CLASS_MAP), so since HO3 W4B made
# expressions.expression.edit an owner of U-HO3-MISSING-REFERENCE, a stale edit answered persistence_failed, a code
# the operation does not declare (tests/test_app_cmd_s4_expressions_commands.py ErrorCodes). Same rule as
# `carries`: the operation's exception is rolled back with the transaction, then re-raised as it was. Redefined at the
# module tail (the hook's lines are cited in the defect register); session.py installs it after this module loaded.
_install_before_fx4 = install


def install(session_cls) -> None:  # noqa: F811 - GW6W-FX4, see above
    """Wrap ``session_cls._invoke_in`` once (idempotent)."""
    current = session_cls._invoke_in
    if getattr(current, '_t9_save_rules', False):
        return

    def _invoke_in_with_save_rules(self, op, kwargs: dict):
        owned = rules_for_op(op.id) if _enabled[0] else ()
        if not owned or _is_async_fn(op.fn):
            return current(self, op, kwargs)
        from .errors import CommandError
        from .transaction import command_transaction

        class _Raised(CommandError):            # carries the operation's own exception through the transaction
            pass

        try:
            with command_transaction() as tx:
                before = {(r.id, m) for r, m in _judge(owned, tx.db)}
                try:
                    value, nested = current(self, op, kwargs)
                except BaseException as exc:    # noqa: BLE001 - rolled back, then re-raised unchanged
                    raise _Raised(cause=exc) from exc
                if inspect.isawaitable(value):  # cannot judge a write that has not happened yet
                    return value, nested
                new = [(r, m) for r, m in _judge(owned, tx.db) if (r.id, m) not in before]
                if new:
                    raise SaveRuleRefused(op.id, new)
        except _Raised as wrapped:
            raise wrapped.cause
        return value, nested

    _invoke_in_with_save_rules.__wrapped__ = current
    _invoke_in_with_save_rules._t9_save_rules = True
    session_cls._invoke_in = _invoke_in_with_save_rules


install.__wrapped__ = _install_before_fx4

# ---- GW6W-FX6 (2026-12-09, guard C3): the Generate refusals GW.6 and AB1.C2-FIX2 added to the case writers ----------
# Each raise below stops a blank or no-longer-valid entry that OpenFOAM 13 reads with no default. None is a new save
# refusal: either the save that sets the entry already refuses the same input inside its operation (the Generate raise
# is the backstop for a project loaded from disk or a state no save made), or the owner placed the refusal at Generate
# on purpose (DF-10 / DF-21, v13 audit item 25). The note of each rule gives which, with the file and line. Generate-only:
# never run at save (the operations refuse with their own rules), listed for the inventory and the guard.
_FX6_BC = 'foamflow/openfoam/boundary_conditions'
for _r in (
    SaveRule(
        'U-GW6-WALL-T-BLANK', ('boundary.wall.set', 'boundary.window.save'), _no_save_time_check, generate_only=True,
        note='backstop: both wall saves refuse the empty value the chosen heat-transfer mode reads, with the same v13 '
             'reason (commands/boundary/wall_heat_transfer.py:479 and :515 blank_refusal, chained in check :492; '
             'boundary.wall.set runs it at wall_whole.py:87, boundary.window.save through the table check :371/:402). '
             'A wall starts adiabatic (boundary_condition.xml:236), so no type change makes the blank; only a project '
             'loaded with it reaches Generate, which refuses with the wall and the dialog tab (DF-15, NEW-DF-X1)',
        source=f'{_FX6_BC}/t.py:_constructWallT_df15 _constructWallT_x1', register_ids=('DF-15', 'NEW-DF-X1')),
    SaveRule(
        'U-GW6-SUPERSONIC-INFLOW-BLANK', ('boundary.type.set', 'boundary.window.save'), _no_save_time_check,
        generate_only=True,
        note='the supersonic inflow velocity, static pressure and static temperature start blank (DF-14) and the '
             'boundary save refuses a blank one (commands/boundary/outlets.py:713 supersonic_inflow_refusal, the '
             'table check :729/:745); a boundary is made supersonicInflow (boundary.type.set) before its values are '
             'entered, so refusing the type change would refuse a case on its way to a valid one; Generate refuses a '
             'blank left behind with the patch, the v13 reason (fvPatchField.C:89-103) and the dialog. '
             'supersonic_inflow_blank is the same check as a callable',
        source=f'{_FX6_BC}/v13_blank_guards.py:install_supersonic_inflow_guard supersonic_inflow_blank',
        register_ids=('DF-14',)),
    SaveRule(
        'U-GW6-POROUS-JUMP-BLANK', ('boundary.type.set', 'boundary.window.save'), _no_save_time_check,
        generate_only=True,
        note='the porous jump D, I and length start blank (DF-16) and the boundary save refuses a blank one '
             '(commands/boundary/coupled.py:233 pj_blank_refusal, pj_check :243 in the table :252); the boundary is '
             'made a porous jump before its coefficients are entered, so refusing the type change would refuse a case '
             'on its way to a valid one; Generate refuses a blank left behind with the patch and the v13 reason '
             '(porousBafflePressureFvPatchField.C:56/62/68)',
        source=f'{_FX6_BC}/v13_blank_guards.py:porous_jump_blank', register_ids=('DF-16',)),
    SaveRule(
        'U-GW6-PASR-CMIX', ('models.species_combustion.save',), _no_save_time_check, generate_only=True,
        note='backstop: the Species & Combustion save refuses a blank Cmix while PaSR is the model or the Zone '
             'Combustion submodel (species_combustion.py _pasr_cmix_refusal, :1258 and its fx8 module-tail override; '
             'the per-phase editor: fvmodel_editors.py _refuse_blank_pasr_cmix, zoneCombustion childModel too); '
             'Generate refuses a project loaded with it blank (PaSR.C:52, DF-05; the submodel reads it from '
             'PaSRCoeffs in zoneCombustionProperties, zoneCombustion.C:130-137)',
        source='foamflow/openfoam/constant/combustion_properties.py:_set_model_df05_generate', register_ids=('DF-05',)),
    SaveRule(
        'U-GW6-DROPLET-LIQUID-INPUTS', ('materials.material.set', 'materials.mixture.set'), _no_save_time_check,
        generate_only=True,
        note='owner-approved placement (DF-10, DF-21, planning/defaults_audit_2026-12-07/DEFAULTS_DECISIONS.md:24, '
             ':27): Tt, Pt, Tb and the mixture Mass Diffusivity may be stored empty (Material and Mixture dialogs, '
             'no v13 default, liquidProperties.C:78-80) and are refused only where a droplet cloud reads them; '
             'whether a cloud uses the material as a droplet liquid is set on the DPM page, normally after the '
             'material, so the material save cannot know; Generate refuses with the material and what to enter',
        source='foamflow/openfoam/constant/liquid_properties.py:_refuseEmptyDropletInputs',
        register_ids=('DF-10', 'DF-21')),
    SaveRule(
        'U-GW6-FICKIAN-DM', ('materials.mixture.set', 'models.species_combustion.save',
                             'models.species_combustion.save_transport'), _no_save_time_check, generate_only=True,
        note='owner-approved placement (DF-21, owner yes 2026-12-07; v13 audit item 25, owner yes 2026-12-08, commit '
             '7e726ba5, GUI change register row 321): the mixture Mass Diffusivity and a per-specie Dm may be left '
             'empty (species_combustion_dialog.py:2271 "empty stays empty (refused at Generate)"); Fickian with '
             'mixture coefficients reads them with no default (Fickian.C:172-193), and that model is chosen on '
             'Species & Combustion apart from the material, so neither save can know; Generate refuses with the region '
             'and what to enter',
        source='foamflow/openfoam/constant/thermophysical_transport.py:ThermophysicalTransport._dmFromMixture '
               'ThermophysicalTransport._dmOrRefuse', register_ids=('DF-21', 'v13 audit 25')),
    SaveRule(
        'U-GW6-FORCE-PITCH-AXIS', ('monitors.force.create', 'monitors.force.edit'), _no_save_time_check,
        generate_only=True,
        note='backstop: the force monitor save refuses a blank or zero pitch axis with the same text '
             '(commands/monitors/rules.py:546 pitch_axis_refusal, run by build :562 from rules.save, which '
             'monitors.force.create / .edit call; the dialog and the results API apply the same pitchAxisRefusal, '
             'services/results_api/monitors.py:977); dragCrossLift is the "Set drag x lift" helper, refused by its '
             'operation (rules.py:579) and caught inside pitchAxisRefusal, so it never stops Generate; Generate '
             'refuses a project loaded with a refused axis (forceCoeffs.C:167-168, DF-23)',
        source='foamflow/openfoam/function_objects/force_coeffs.py:resolvePitchAxis pitchAxisInFrame dragCrossLift',
        register_ids=('DF-23',)),
    SaveRule(
        'U-GW6-FREE-STREAM-VELOCITY-PHASE', ('boundary.window.save', 'models.multiphase.save'), _no_save_time_check,
        generate_only=True,
        note='the Free Stream save refuses a velocity phase that is not a moving phase of the region '
             '(commands/boundary/free_stream.py:160 velocity_phase_refusal, the table check :215-231); a stored '
             'choice becomes refused only by a later change elsewhere (the phase made stationary or removed on the '
             'multiphase page), which is not the save that chose it, so refusing it would refuse a case on its way '
             'to a valid one; Generate refuses with the reason and what makes it accepted (AB1.C2-FIX2 F1)',
        source='foamflow/openfoam/v13/euler_bc_policy.py:free_stream_velocity_phase', register_ids=('C2FIX2-F1',)),
):
    register(_r)
del _r


# ---- GW6W-FX11 (guard C3): the two Generate refusals of the DF-23 rework (fx7 eaeda1a9) ----------------------------
# Both are refused when they are saved, by the operation that saves them, with the writer's text (one code path for
# the dialog and the API); the rules are the generate-time backstop for a project stored before (FF-0952, FF-0953).
for _r in (
    SaveRule(
        'U-FX11-FORCE-FRAME', ('monitors.force.create', 'monitors.force.edit'), _no_save_time_check,
        generate_only=True,
        note='backstop: carryPitchAxis (run by pitchAxisInFrame from the case writer, control_dict.py '
             '_monitorPitchAxis) refuses a zero pitch axis, a zero drag / lift direction and, in the angle-of-attack '
             'mode, a parallel pair (a parallel pair in the direct mode is written, v13 reads the three directions '
             'apart); the force monitor save refuses them with the same text (commands/monitors/rules.py:601 '
             'pitch_axis_refusal: the pre-fx11 rule :546 for the axis, then force_coeffs.py:307 forceFrameRefusal '
             'for the pair, run by build from rules.save, which monitors.force.create / .edit and the dialog call; '
             'the results API applies the same rule, services/results_api/monitors.py:994); the Results force '
             'report callers (_geometry.py pitch_axis_for, force_report_dialog.py) catch it; Generate refuses only '
             'a project stored before (forceCoeffs.C:161-168)',
        source='foamflow/openfoam/function_objects/force_coeffs.py:carryPitchAxis', register_ids=('DF-23', 'FF-0952')),
    SaveRule(
        'U-FX11-RAW-FORCECOEFFS-PITCH-AXIS', ('monitors.function_object.create', 'monitors.function_object.edit'),
        _no_save_time_check, generate_only=True,
        note='backstop: the writer refuses a raw forceCoeffs dict without a pitchAxis or with a zero one '
             '(force_coeffs.rawPitchAxisRefusal; v13 forceCoeffs.C:167-168 reads it with no default). The only '
             'raw forceCoeffs dict FoamFlow stores is a custom function-object monitor, and its OK refuses it with '
             'the same text (commands/monitors/fo_rules.py:382 _options -> function_objects/custom.py:200 '
             'customPitchAxisRefusal, run by build from fo_rules.save, which monitors.function_object.create / .edit '
             'and the dialog call); the user function objects of results.surfaces.function_object_set and the plot '
             'editor are surfaces / sets objects, never forceCoeffs; Generate refuses only a project stored before',
        source='foamflow/openfoam/system/writers/control_dict_writers.py:_normalise_v13_fo_selectors',
        register_ids=('DF-23', 'FF-0953')),
):
    register(_r)
del _r


# ---- GW.7 sr (guard C3): the two refusals of the point / region surface function objects (GW.7 r3, 64561219) ------
# The stored object is planned when it is saved, so a refused one is never stored; case generation writes the stored
# entries as they are (control_dict.py merges UserFunctionObjectsDB) and does not plan again.
for _id, _source in (
    ('U-GW7-POINT-REGION-NAME', 'foamflow/openfoam/function_objects/point_region_sampling.py:regionCellZone'),
    ('U-GW7-POINT-REGION-OPTIONS',
     'foamflow/openfoam/function_objects/surface_options.py:_applyPointRegionOptions'),
):
    register(SaveRule(
        _id, ('results.surfaces.function_object_set',), _no_save_time_check,
        generate_only=True,
        note='refused at the save itself: results.surfaces.function_object_set plans the object before it stores it '
             '(surface_function_objects.addFunctionObject -> functionObjectsFor -> pointRegionFunctions and '
             'applySurfaceOptions), and the refusal (no cell zone or set name, a region chosen by an expression, no '
             'operation over the cells: volFieldValue.C:207 reads it with no default) reaches the caller with this '
             'text; results.scaffolds.plan_function_object refuses with the same text; Generate never runs them',
        source=_source, register_ids=('GW7-R3',)))
del _id, _source


# ---- GW.7 PF-2 (guard C3): the injection size distribution's weighting exponent Q ---------------------------------
# OpenFOAM 13 distribution.C:85-95 reads Q with no default and stops on a negative one; the cloud writer refuses it
# (openfoam/constant/cloud_properties.py sizeExponentQ). The injection is saved by models.dpm.save (the Injection
# dialog's OK refuses the same input first): the same function, over every injection of the project, refuses it.
def _injection_size_exponent_q(db):
    from foamflow.base.model.DPM_model import DPMModelManager
    from foamflow.openfoam.constant.cloud_properties import sizeExponentQ
    props = DPMModelManager.properties()
    injections = list(DPMModelManager.injections())
    for cloud in (getattr(props, 'clouds', None) or []):
        injections += list(getattr(cloud, 'injections', None) or [])
    out = []
    for injection in injections:
        distribution = getattr(injection, 'diameterDistribution', None)
        if distribution is None:
            continue
        try:
            sizeExponentQ(distribution)
        except ValueError as e:
            name = str(getattr(injection, 'name', '') or '').strip() or '(unnamed)'
            msg = f"Injection '{name}': {e} It is accepted when Q is a number >= 0."
            if msg not in out:
                out.append(msg)
    return out


register(SaveRule('U-GW7-INJECTION-Q', ('models.dpm.save',), _injection_size_exponent_q,
                  source='foamflow/openfoam/constant/cloud_properties.py:sizeExponentQ', register_ids=('GW7-PF-2',)))


# FF-1118h (R11.16 w2): the loadBalancer distributor with no CPU load source, from the other side: the
# chemistry or cloud save that turns the last cpuLoad off (or removes the last cloud recording one) while the
# Topology Tools distributor is loadBalancer. The dynamic-mesh side is refused by every motion edit and the
# page Save (rbd_rules.combination_refusals); v13 loadBalancer_fvMeshDistributor.C:89-95.
def _load_balancer_cpu_load(db):
    from foamflow.commands.dynamic_mesh.topology_rules import load_balancer_cpu_load_refusal
    dm = _dynamic_mesh_now()
    return list(dict.fromkeys(t for m in [dm] + list(getattr(dm, 'regionMotions', None) or [])
                              if (t := load_balancer_cpu_load_refusal(m))))


register(SaveRule(
    'U-LOAD-BALANCER-CPU-LOAD', ('models.species_combustion.save', 'models.dpm.save'), _load_balancer_cpu_load,
    source='foamflow/commands/dynamic_mesh/topology_rules.py:load_balancer_cpu_load_refusal',
    register_ids=('FF-1118h',)))


# FF-1118m (R11.16 w4): the Run Conditions save that makes a meshToMesh topoChanger run with an adjustable time
# step under a writeControl other than adjustableRunTime (test_196: the run stepped over both mesh times). The
# motion side (every motion edit, the Topology Tools save) is refused by ops.edit through
# rbd_rules.combination_refusals; this rule is the save that completes the pair from the run controls.
def _mesh_to_mesh_write_control(db):
    from foamflow.commands.dynamic_mesh.rbd_rules import mesh_to_mesh_run_controls
    from foamflow.commands.dynamic_mesh.topology_rules import mesh_to_mesh_write_control_refusal
    controls = mesh_to_mesh_run_controls(db)
    dm = _dynamic_mesh_now()
    return [t for m in [dm] + list(getattr(dm, 'regionMotions', None) or [])
            if (t := mesh_to_mesh_write_control_refusal(m, controls['adaptive'], controls['write_control']))]


register(SaveRule(
    'U-MESH-TO-MESH-WRITE-CONTROL', ('run_conditions.settings.set',), _mesh_to_mesh_write_control,
    source='foamflow/commands/dynamic_mesh/topology_rules.py:mesh_to_mesh_write_control_refusal',
    register_ids=('FF-1118m',)))


# ---- FF-1119l (merge r1118-g1, 2026-12-16): a typed waveTransmissive gamma not above 1 -------------------------------
# The outlet and inlet commands refuse it (pressure_outlet.wave_gamma_text, inlet_groups._p_check), but a boundary
# window save carries raw store steps (an `add` of waveGammaAutomatic=false and waveGamma=0.5 was accepted, probe
# a probe script on test_41), and so does a copy of a boundary, so only Generate refused
# it (boundary_condition._waveGamma). Judged here on every boundary, as the writer reads it: Automatic clear and a
# typed text stored.
def _wave_gamma_typed(db):
    from foamflow.coredb import coredb
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.openfoam.v13 import wave_gamma
    src = db if db is not None else coredb.CoreDB()
    out = []
    for rname in src.getRegions():
        for bcid, name, _ptype in src.getBoundaryConditions(rname):
            bx = BoundaryDB.getXPath(bcid)
            for rel in ('/pressureOutlet', '/velocityInlet', '/flowRateInlet'):
                if not src.exists(bx + rel):
                    continue
                automatic, typed = wave_gamma.stored(src, bx + rel)
                if automatic or not typed:
                    continue
                try:
                    wave_gamma.typed_text(typed, False)
                except ValueError as e:
                    where = f'{name} (region {rname})' if rname else name
                    out.append(f'Boundary {where}: {e}')
    return out


register(SaveRule(
    'U-WAVE-GAMMA-TYPED', ('boundary.window.save', 'boundary.fields.set', 'boundary.copy'), _wave_gamma_typed,
    source='foamflow/openfoam/v13/wave_gamma.py:typed_text',
    register_ids=('FF-1119l',)))
