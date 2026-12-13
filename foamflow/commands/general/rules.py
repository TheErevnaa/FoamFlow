# -*- coding: utf-8 -*-
"""The General page's rule: what one save writes, in which order, and what it
refuses (``foamflow.view.setup.general.general_page.GeneralPage.save``).

The settings are one plain dict (``KEYS``). ``read`` gives the stored
settings the way the page shows them; ``merged`` lays the given keys over
them; ``refusals`` checks the dict's shape before anything is written; the
store checks the values themselves (numbers, ranges) and ``ops.set_`` writes
them in the page's order.
"""
from __future__ import annotations

from ..errors import FieldError

GENERAL = '/general'
OPERATING = '/general/operatingConditions'
GRAVITY = OPERATING + '/gravity/direction'
REFERENCE_HEIGHT = OPERATING + '/referenceHeight'
HIGH_SPEED = '/general/highSpeedCompressible'
ENERGY_RELAXATION = '/numericalConditions/underRelaxationFactors/energy'
PRESSURE_MODE = '/models/pressureMode'
BUOYANCY = '/models/buoyancyForce'
BUOYANCY_NAMES = 'buoyancyForceNames'
NS = 'https://foamflow.org'

FLOW_TYPES = ('incompressible', 'compressible')
SOLVER_ALGORITHMS = ('pressure_based', 'density_based')
SOLVER_WRAPPERS = ('', 'functions')
PRESSURE_MODES = ('p', 'p_rgh', 'ph_rgh')

# key -> (English label, kind). The labels are the page's; a refusal names the
# value by the caller's label when ``labels`` gives one.
KEYS = {
    'time_transient': ('Time Transient', 'bool'),
    'gravity': ('Gravity', 'vector'),
    'operating_pressure': ('Operating Pressure', 'number'),
    'reference_height': ('Reference Height', 'number'),
    'flow_type': ('Flow Type', FLOW_TYPES),
    'high_speed': ('High-speed flow', 'bool'),
    'solver_algorithm': ('Solver Algorithm', SOLVER_ALGORITHMS),
    'solver_wrapper': ('Solver Wrapper', SOLVER_WRAPPERS),
    'pressure_mode': ('Pressure Formulation', PRESSURE_MODES),
    'buoyancy_force': ('Buoyancy Force', 'bool'),
    'buoyancy_force_names': ('Buoyancy Force Field Names', 'text'),
}
GRAVITY_LABELS = ('Gravity X', 'Gravity Y', 'Gravity Z')
STEADY_REFUSED = 'Steady mode is not available on LES/DES models.'
READ_ONLY = ('buoyancy_state',)     # in the answer of general.settings.get; ignored by set


def high_speed_energy_relaxation(was_high_speed: bool, is_high_speed: bool, current):
    """WB-017: ticking High-speed compressible makes 0.9 the energy relaxation
    (squareBend's stable value) when the current one is looser; None when
    nothing changes. A value entered afterwards is written as entered."""
    if was_high_speed or not is_high_speed:
        return None
    try:
        return '0.9' if float(str(current).strip()) > 0.9 else None
    except (TypeError, ValueError):
        return '0.9'


def _optional(db, xpath: str, absent=''):
    try:
        return db.getValue(xpath) if db.exists(xpath) else absent
    except (LookupError, ValueError, TypeError):
        return absent


def read(db) -> dict:
    """The stored settings as the page shows them (absent optional leaves as
    their "not set" value), plus the buoyancy source's applicability."""
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.openfoam.feature_availability import FeatureAvailability
    availability = FeatureAvailability.from_db()
    mode = _optional(db, PRESSURE_MODE, 'p')
    return {
        'time_transient': GeneralDB.isTimeTransient(),
        'gravity': [db.getValue(f'{GRAVITY}/{c}') for c in 'xyz'],
        'operating_pressure': db.getValue(OPERATING + '/pressure'),
        'reference_height': _optional(db, REFERENCE_HEIGHT, '0'),
        'flow_type': 'compressible' if GeneralDB.isCompressible() else 'incompressible',
        'high_speed': _optional(db, HIGH_SPEED) == 'true',
        'solver_algorithm': GeneralDB.getSolverAlgorithm().value,
        'solver_wrapper': GeneralDB.getSolverWrapper(),
        'pressure_mode': mode if mode in PRESSURE_MODES else 'p',
        'buoyancy_force': availability.configured('buoyancy_force'),
        'buoyancy_force_names': _optional(db, f'/models/{BUOYANCY_NAMES}') or '',
        'buoyancy_state': availability.state('buoyancy_force').value,
    }


def _text(value):
    if isinstance(value, bool) or value is None or isinstance(value, (list, dict)):
        raise TypeError(value)
    return value if isinstance(value, str) else str(value)


def refusals(settings: dict, labels: dict) -> list:
    """Shape errors of the dict (unknown keys, wrong JSON types, values not
    among the choices). The numbers themselves are the store's to check."""
    out = []
    for key, value in settings.items():
        if key in READ_ONLY:
            continue
        if key not in KEYS:
            out.append(FieldError(f'settings.{key}', 'unknown_field', f'{key!r} is not a General setting'))
            continue
        label, kind = KEYS[key]
        label = labels.get(key, label)
        if kind == 'bool' and not isinstance(value, bool):
            out.append(FieldError(f'settings.{key}', 'wrong_type', f'{label}: give true or false'))
        elif kind == 'vector':
            if not isinstance(value, (list, tuple)) or len(value) != 3:
                out.append(FieldError(f'settings.{key}', 'wrong_type', f'{label}: give [x, y, z]'))
            else:
                for c, item in zip('xyz', value):
                    try:
                        _text(item)
                    except TypeError:
                        out.append(FieldError(f'settings.{key}.{c}', 'wrong_type', f'{label} {c}: give a number'))
        elif kind in ('number', 'text'):
            try:
                _text(value)
            except TypeError:
                out.append(FieldError(f'settings.{key}', 'wrong_type', f'{label}: give a {kind}'))
        elif isinstance(kind, tuple) and value not in kind:
            out.append(FieldError(f'settings.{key}', 'not_a_choice', f'{label}: {value!r} is not one of {list(kind)}',
                                  choices=list(kind)))
    return out


def merged(stored: dict, settings: dict) -> dict:
    out = {k: stored[k] for k in KEYS}
    out.update({k: v for k, v in settings.items() if k in KEYS})
    out['gravity'] = [_text(v) for v in out['gravity']]
    for key in ('operating_pressure', 'reference_height', 'buoyancy_force_names'):
        out[key] = _text(out[key])
    return out


def raise_hidden(settings: dict, stored: dict, merged_: dict, labels: dict) -> None:
    """A value for a control the page hides or does not offer is refused per
    field (API_CONVENTIONS.md 4.3), unless it is what the save keeps anyway:
    ``high_speed`` true while the flow is not compressible (the box is hidden;
    the save would store false) -> ``not_applicable``; ``buoyancy_state`` other
    than the stored state (shown, never written) -> ``read_only``."""
    from ..errors import ValidationFailed
    errors = []
    if settings.get('high_speed') is True and merged_['flow_type'] != 'compressible':
        label = labels.get('high_speed', KEYS['high_speed'][0])
        errors.append(FieldError('settings.high_speed', 'not_applicable',
                                 f'{label}: offered only for a compressible flow'))
    if 'buoyancy_state' in settings and settings['buoyancy_state'] != stored.get('buoyancy_state'):
        errors.append(FieldError('settings.buoyancy_state', 'read_only',
                                 'buoyancy_state is read only (the answer of general.settings.get)'))
    if errors:
        raise ValidationFailed(errors=errors)


# ---------------------------------------------------------------------------- HS-1: high speed needs a transonic module
# High-speed flow writes `transonic yes` and makes the pressure matrix asymmetric (fv_solution
# pressure_matrix_is_transonic). Only the modules of fv_solution.V13_TRANSONIC_PRESSURE_MODULES have a
# transonic pressure formulation in OpenFOAM 13; on compressibleMultiphaseVoF the switch changes nothing,
# so the box is not offered there (the page asks high_speed_refusal_for, as general.settings.set does).
HIGH_SPEED_NO_TRANSONIC_CITATIONS = {
    'compressibleMultiphaseVoF': 'compressibleMultiphaseVoF/pressureCorrector.C:84-106 assembles p_rgh from '
                                 'psi*correction(fvm::ddt(p_rgh)) and fvm::laplacian(rAUf, p_rgh) only; the '
                                 '`transonic` switch is read (fluidSolutionControl.C:52) and never used',
}
HIGH_SPEED_ACCEPTED = ('Accepted with the two-phase compressibleVoF module (one secondary phase; '
                       'compressibleVoF/pressureCorrector.C:96), or with a single-phase compressible module '
                       '(multiphase off: fluid, multicomponentFluid or XiFluid; isothermalFluid/correctPressure.C:100).')


def high_speed_refusal(module) -> str:
    """Why High-speed flow is not offered for the v13 ``module`` ('' when it is): a module that solves
    a pressure equation without a transonic formulation."""
    from foamflow.openfoam.system.fv_solution import V13_PRESSURE_MODULES, V13_TRANSONIC_PRESSURE_MODULES
    if module not in V13_PRESSURE_MODULES or module in V13_TRANSONIC_PRESSURE_MODULES:
        return ''
    cite = HIGH_SPEED_NO_TRANSONIC_CITATIONS.get(module, 'its pressure corrector adds no fvm::div(phid, p) term')
    return f'OpenFOAM 13 {module} has no transonic pressure formulation ({cite}). {HIGH_SPEED_ACCEPTED}'


def high_speed_refusal_for(compressible=None, solver_algorithm=None) -> str:
    """``high_speed_refusal`` of the module these settings resolve to ('' for a flow that is not
    compressible and pressure-based: the box is hidden there). None reads the stored value."""
    import logging
    from foamflow.coredb.general_db import GeneralDB
    try:
        if compressible is None:
            compressible = GeneralDB.isCompressible()
        if solver_algorithm is None:
            solver_algorithm = GeneralDB.getSolverAlgorithm().value
        if not compressible or solver_algorithm != 'pressure_based':
            return ''
        from foamflow.openfoam.solver import previewSolver
        module = previewSolver(compressible=True, solver_algorithm=solver_algorithm).solver_module
    except Exception:                                    # noqa: BLE001 - no module resolved: nothing to judge
        logging.getLogger(__name__).debug('high-speed module probe failed', exc_info=True)
        return ''
    return high_speed_refusal(module)


def stored_high_speed_refusal() -> str:
    """``high_speed_refusal_for`` the stored case when it has High-speed flow on ('' otherwise)."""
    from foamflow.coredb import coredb
    if _optional(coredb.CoreDB(), HIGH_SPEED) != 'true':
        return ''
    return high_speed_refusal_for()


def raise_high_speed_refusal(merged_: dict, labels: dict) -> None:
    """general.settings.set: High-speed flow on (given, or kept from the store) for settings that resolve
    to a module without a transonic pressure formulation -> not_applicable, before anything is written."""
    from ..errors import ValidationFailed
    if not merged_.get('high_speed'):
        return
    why = high_speed_refusal_for(merged_.get('flow_type') == 'compressible', merged_.get('solver_algorithm'))
    if why:
        label = labels.get('high_speed', KEYS['high_speed'][0])
        raise ValidationFailed(errors=[FieldError('settings.high_speed', 'not_applicable', f'{label}: {why}')])
