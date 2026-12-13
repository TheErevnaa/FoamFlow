# -*- coding: utf-8 -*-
"""Operations of the family ``general``: the General page.

* ``general.settings.get`` -- the stored settings, as the page shows them;
* ``general.settings.set`` -- one save of the page (rule in ``rules.py``);
* ``general.buoyancy.deactivate`` -- the "Deactivate setting" button: turn off
  a buoyancy source that is configured but inactive for the solver family;
* ``general.steady_result.plan`` / ``general.steady_result.to_initial`` -- after
  a steady case with results is switched to transient: what using the final
  steady result as the initial values does, and doing it (destructive: the
  other time folders and postProcessing are moved to the steady history).
"""
from __future__ import annotations

from ..errors import ExecutionFailed, NotReady, PreconditionFailed, ValidationFailed
from ..operations import Operation, Param
from . import rules
from .writes import Writes, labels_param_description

FAMILY = 'general'
PAGE = 'foamflow.view.setup.general.general_page.GeneralPage'

SETTINGS_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'properties': {
        'time_transient': {'type': 'boolean'},
        'gravity': {'type': 'array', 'minItems': 3, 'maxItems': 3, 'items': {'type': ['number', 'string']},
                    'description': 'x, y, z (m/s2)'},
        'operating_pressure': {'type': ['number', 'string'], 'description': 'Pa'},
        'reference_height': {'type': ['number', 'string'], 'description': 'hRef (m), written to constant/hRef'},
        'flow_type': {'type': 'string', 'enum': list(rules.FLOW_TYPES)},
        'high_speed': {'type': 'boolean', 'description': 'transonic / supersonic; true only for a compressible case'},
        'solver_algorithm': {'type': 'string', 'enum': list(rules.SOLVER_ALGORITHMS)},
        'solver_wrapper': {'type': 'string', 'enum': list(rules.SOLVER_WRAPPERS)},
        'pressure_mode': {'type': 'string', 'enum': list(rules.PRESSURE_MODES)},
        'buoyancy_force': {'type': 'boolean',
                           'description': 'written only while the buoyancy source applies (state active)'},
        'buoyancy_force_names': {'type': 'string', 'description': "optional 'phase=water; U=Uw'; blank = defaults"},
        'buoyancy_state': {'type': 'string', 'description': 'read only (the answer of get): only the stored state'},
    },
}
_SETTINGS = Param('settings', 'object', required=False, default={}, schema=SETTINGS_SCHEMA,
                  description='the General settings; keys left out keep their stored value')
_LABELS = Param('labels', 'object', required=False, nullable=True,
                description=labels_param_description(list(rules.KEYS) + ['gravity_x', 'gravity_y', 'gravity_z']))


def get() -> dict:
    from foamflow.coredb import coredb
    return rules.read(coredb.CoreDB())


def _labels(labels) -> dict:
    out = {k: label for k, (label, _kind) in rules.KEYS.items()}
    out.update({f'gravity_{c}': label for c, label in zip('xyz', rules.GRAVITY_LABELS)})
    out.update({k: v for k, v in (labels or {}).items() if isinstance(v, str)})
    return out


def set_(settings: dict = None, labels: dict = None) -> dict:
    from foamflow.coredb import coredb
    from foamflow.coredb.general_db import GeneralDB, SolverAlgorithm
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
    from foamflow.openfoam.feature_availability import ApplicabilityState, FeatureAvailability
    settings = dict(settings or {})
    words = _labels(labels)
    errors = rules.refusals(settings, words)
    if errors:
        raise ValidationFailed(errors=errors)
    db = coredb.CoreDB()
    stored = rules.read(db)
    s = rules.merged(stored, settings)
    rules.raise_hidden(settings, stored, s, words)          # hidden / read-only values (API_CONVENTIONS.md 4.3)
    was_transient = stored['time_transient']

    # A2-03: steady is refused on LES/DES before anything is written
    if not s['time_transient'] and was_transient \
            and TurbulenceModelsDB.getModel() in (TurbulenceModel.LES, TurbulenceModel.DES):
        raise PreconditionFailed(rules.STEADY_REFUSED, reason='steady_not_available_on_les_des')

    # 1. time, gravity, operating conditions: the window writer's rule
    w = Writes(db)
    w.value('settings.time_transient', GeneralDB.GENERAL_XPATH + '/timeTransient',
            'true' if s['time_transient'] else 'false', words['time_transient'])
    for c, text in zip('xyz', s['gravity']):
        w.value(f'settings.gravity.{c}', f'{rules.GRAVITY}/{c}', text, words[f'gravity_{c}'])
    w.value('settings.operating_pressure', rules.OPERATING + '/pressure', s['operating_pressure'],
            words['operating_pressure'])
    if not db.exists(rules.REFERENCE_HEIGHT):              # GG-017: optional leaf
        w.add('settings.reference_height', rules.OPERATING,
              f'<referenceHeight xmlns="{rules.NS}">0</referenceHeight>')
    w.value('settings.reference_height', rules.REFERENCE_HEIGHT, s['reference_height'], words['reference_height'])
    w.raise_if_refused()

    # 2. formulation
    algorithm = SolverAlgorithm(s['solver_algorithm'])
    compressible = s['flow_type'] == 'compressible'
    GeneralDB.setFlowType(compressible, db)
    GeneralDB.setSolverAlgorithm(algorithm, db)
    high_speed = compressible and s['high_speed']
    try:
        was_high_speed = db.getValue(rules.HIGH_SPEED) == 'true'
    except LookupError:
        was_high_speed = False
    energy = rules.high_speed_energy_relaxation(was_high_speed, high_speed, db.getValue(rules.ENERGY_RELAXATION))
    if energy is not None:
        db.setValue(rules.ENERGY_RELAXATION, energy)
    try:
        db.setValue(rules.HIGH_SPEED, 'true' if high_speed else 'false')
    except LookupError:                                      # optional leaf: seeded only when on
        if high_speed:
            db.addElementFromString(rules.GENERAL,
                                    f'<highSpeedCompressible xmlns="{rules.NS}">true</highSpeedCompressible>')
    GeneralDB.setSolverWrapper(s['solver_wrapper'] or '', db)
    mode = s['pressure_mode'] or 'p'
    try:                                                     # optional leaf: seeded only when not p
        db.setValue(rules.PRESSURE_MODE, mode)
    except LookupError:
        if mode != 'p':
            db.addElementFromString('/models', f'<pressureMode xmlns="{rules.NS}">{mode}</pressureMode>')
    if algorithm is SolverAlgorithm.DENSITY_BASED:
        ModelsDB.setEnergyModel(enabled=True, db=db)

    # 3. the buoyancy source, when it applies to what was just written
    buoyancy = FeatureAvailability.from_db().state('buoyancy_force') is ApplicabilityState.ACTIVE
    if buoyancy:
        db.setValue(rules.BUOYANCY, 'true' if s['buoyancy_force'] else 'false', words['buoyancy_force'])
        _write_optional_leaf(db, '/models', rules.BUOYANCY_NAMES, s['buoyancy_force_names'],
                             words['buoyancy_force_names'])
    return {'settings': {k: s[k] for k in rules.KEYS}, 'buoyancy_written': buoyancy,
            'became_transient': bool(s['time_transient'] and not was_transient)}


def _write_optional_leaf(db, parent: str, tag: str, text, label) -> None:
    from xml.sax.saxutils import escape
    text = (text or '').strip()
    path = f'{parent}/{tag}'
    if db.exists(path):
        db.setValue(path, text, label or tag)
    elif text:
        db.addElementFromString(parent, f'<{tag} xmlns="{rules.NS}">{escape(text)}</{tag}>')


def deactivate_buoyancy(label: str = None) -> dict:
    from foamflow.coredb import coredb
    coredb.CoreDB().setValue(rules.BUOYANCY, 'false', label or rules.KEYS['buoyancy_force'][0])
    return {'buoyancy_force': False}


def _facade():
    from ..adapters.workflow import _facade as facade
    inst = facade()
    if inst is None:
        raise NotReady('the window is not ready', reason='no_window')
    return inst


def steady_result_plan() -> dict:
    """What switching to transient does with the steady results."""
    from foamflow.openfoam.file_system import FileSystem
    has_results = bool(_facade().has_calculation_results())
    latest = None
    if has_results:
        try:
            latest = FileSystem.latestTime()
        except Exception:                                    # noqa: BLE001 - the page says "the latest time"
            latest = None
    return {'applies': has_results, 'latest_time': latest,
            'history': str(FileSystem.steadyHistoryRoot() / 'steady_<date-time>'),
            'does': 'the latest time becomes the new time 0; the other time folders (the current 0 included) '
                    'and postProcessing, with the monitor history, are moved (not deleted) to the steady history'}


def steady_result_to_initial() -> dict:
    from pathlib import Path
    try:
        moved = _facade().latest_time_to_zero()
    except Exception as exc:                                 # noqa: BLE001 - FF-0253: the facade raises its failure
        moved = exc
    if isinstance(moved, Path):
        return {'moved': True, 'history': str(moved)}
    if isinstance(moved, Exception):                         # FF-0870: a single action raises its failure
        raise ExecutionFailed(f'the steady history could not be moved: {moved}', reason='steady_history_not_moved',
                              error=str(moved), cause=moved)
    return {'moved': False, 'history': None}


def operations() -> list:
    return [
        Operation('general.settings.get', FAMILY, get, (), result='object', errors=('no_case',),
                  description='the General settings as the page shows them (absent optional leaves as their '
                              '"not set" value) and buoyancy_state (the buoyancy source: active, '
                              'inactive_configured or hidden_default)',
                  source=PAGE + '._load'),
        Operation('general.settings.set', FAMILY, set_, (_SETTINGS, _LABELS), result='object',
                  errors=_SET_ERRORS, writes=True,
                  transaction='command', refused_while_solver_runs=True,
                  description='one save of the General page, in one transaction: time, gravity, operating '
                              'pressure, reference height (every refusal listed, nothing kept), then flow type, '
                              'solver algorithm, high speed (with the energy relaxation it implies), wrapper, '
                              'pressure formulation, then the buoyancy source when it applies. Steady is '
                              'refused on LES/DES (precondition_failed)',
                  source=PAGE + '.save'),
        Operation('general.buoyancy.deactivate', FAMILY, deactivate_buoyancy,
                  (Param('label', 'string', required=False, nullable=True,
                         description='the word a refusal names the value by'),),
                  result='object', errors=_WRITE_ERRORS, writes=True, transaction='command',
                  refused_while_solver_runs=True,
                  description='turn the buoyancy source off (/models/buoyancyForce false)',
                  source=PAGE + '._deactivateBuoyancy'),
        Operation('general.steady_result.plan', FAMILY, steady_result_plan, (), result='object',
                  errors=('not_ready', 'no_case'),
                  description='{applies (the case has results), latest_time, history, does}: what using the '
                              'final steady result as the initial values of a transient run does',
                  source=PAGE + '._offerSteadyResultAsInitialValues'),
        Operation('general.steady_result.to_initial', FAMILY, steady_result_to_initial, (), result='object',
                  errors=_DESTRUCTIVE_ERRORS + ('execution_failed',), writes=True, destructive=True,
                  refused_while_solver_runs=True, plan_op='general.steady_result.plan',
                  description='make the latest steady time the new time 0 and move the other time folders and '
                              'postProcessing to the steady history: {moved, history}; a move that fails '
                              'raises execution_failed (details.error: why)',
                  source=PAGE + '._offerSteadyResultAsInitialValues'),
    ]


# declared errors (API_CONVENTIONS.md 10): the session's codes that follow from the flags included
_SET_ERRORS = ('validation_failed', 'precondition_failed', 'persistence_failed', 'no_case', 'busy')
_WRITE_ERRORS = ('persistence_failed', 'validation_failed', 'no_case', 'busy')
_DESTRUCTIVE_ERRORS = ('not_ready', 'no_case', 'busy', 'confirm_required')


# ---------------------------------------------------------------------------- defect stage (tail, cited lines keep their place)
_set_writes_buoyancy_when_active = set_


def set_(settings: dict = None, labels: dict = None) -> dict:     # noqa: F811
    """FF-0261: a buoyancy value other than the stored one, given while the
    buoyancy source does not apply to the settings saved, is refused per field
    (not_applicable) instead of being accepted and dropped. The refusal comes
    after the save's writes, so the session's transaction takes them back."""
    from foamflow.coredb import coredb
    from ..errors import FieldError
    given = dict(settings or {})
    stored = rules.read(coredb.CoreDB())
    out = _set_writes_buoyancy_when_active(settings, labels)
    if out['buoyancy_written']:
        return out
    words = _labels(labels)
    errors = []
    if 'buoyancy_force' in given and bool(given['buoyancy_force']) != bool(stored['buoyancy_force']):
        errors.append(FieldError('settings.buoyancy_force', 'not_applicable',
                                 f"{words['buoyancy_force']}: the buoyancy source does not apply to these settings"))
    if 'buoyancy_force_names' in given and \
            (given['buoyancy_force_names'] or '').strip() != (stored['buoyancy_force_names'] or '').strip():
        errors.append(FieldError('settings.buoyancy_force_names', 'not_applicable',
                                 f"{words['buoyancy_force_names']}: the buoyancy source does not apply to "
                                 'these settings'))
    if errors:
        raise ValidationFailed(errors=errors)
    return out


set_.__wrapped__ = _set_writes_buoyancy_when_active


# T8-S2 (owner decision 2026-11-23): a flow-type change that turns a VoF case into
# compressibleVoF / compressibleMultiphaseVoF while Energy is off is refused with the
# module's reason (v13/solved_equations.energy_off_refusal), in the same transaction.
_set_before_energy_off_rule = set_


def set_(settings: dict = None, labels: dict = None) -> dict:     # noqa: F811
    from ..models.energy import energy_off_state, refuse_created_energy_off_state
    before = energy_off_state()
    out = _set_before_energy_off_rule(settings, labels)
    refuse_created_energy_off_state(before, 'this flow type')
    return out


set_.__wrapped__ = _set_before_energy_off_rule


# FF-0583 (owner decision 2026-11-24: warn, do not refuse): a save that leaves the case steady while a motion
# moves the mesh is accepted with dynamic_mesh/rbd_rules.STEADY_MESH_MOTION_WARNING (a steady run ignores the
# mesh-motion flux, steadyStateDdtScheme.C:322-347), returned in ``warnings``.
_set_before_steady_motion_warning = set_


def steady_motion_warnings() -> list:
    """The FF-0583 warnings of the stored case (one per mesh-moving motion; [] when transient or no motion)."""
    try:
        from ..dynamic_mesh import model
        from ..dynamic_mesh.rbd_rules import stored_steady_motion_warnings
        found = stored_steady_motion_warnings(model.shared())
    except Exception:                                    # noqa: BLE001 - no dynamic-mesh model read: no warning
        import logging
        logging.getLogger(__name__).debug('steady mesh-motion warning not judged', exc_info=True)
        return []
    out = []
    for where, text in found:
        row = {'field': 'mode', 'text': f'{where}: {text}' if where else text}
        if row not in out:
            out.append(row)
    return out


def set_(settings: dict = None, labels: dict = None) -> dict:     # noqa: F811
    out = _set_before_steady_motion_warning(settings, labels)
    return {**out, 'warnings': steady_motion_warnings()}


set_.__wrapped__ = _set_before_steady_motion_warning


# HS-1: High-speed flow on settings that resolve to a module without a transonic pressure formulation
# (compressibleMultiphaseVoF) is refused per field (not_applicable) with the reason and what is accepted,
# before anything is written (rules.raise_high_speed_refusal; the page disables the box by the same rule).
_set_before_high_speed_rule = set_


def set_(settings: dict = None, labels: dict = None) -> dict:     # noqa: F811
    from foamflow.coredb import coredb
    given = dict(settings or {})
    words = _labels(labels)
    if not rules.refusals(given, words):                 # shape errors: the inner save names them
        rules.raise_high_speed_refusal(rules.merged(rules.read(coredb.CoreDB()), given), words)
    return _set_before_high_speed_rule(settings, labels)


set_.__wrapped__ = _set_before_high_speed_rule


# T9-O2 (step O): general.settings.set refuses at save what the writers of MRFProperties refuse at generate
# (foamflow/commands/writer_save_rules.py), with the writer's own text; the store keeps nothing.
from ..save_rules import carries as _carries  # noqa: E402

set_ = _carries('general.settings.set', 'U-O2-MRF')(set_)
