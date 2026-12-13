# -*- coding: utf-8 -*-
"""Rules of the Linear Solvers dialog
(``solution/numerical_conditions/linear_solvers_dialog.py``, work package
S4-2 part 5), as plain functions. The dialog and the operations
(``linear_solver_ops.py``) call the same functions.

The dialog has one page per solver group (``GROUPS``); each page holds the
same 34 controls (``KEYS``: the object-name suffix of the control,
``linearSolver_<group>_<key>``). A group's values are a plain dict over those
keys: combos and boxes as their text, the manual processor-agglomeration table
as ``[[merge level, processor groups], ...]``.

* ``read`` says what the dialog opens with: for each group the shown values
  (the writer's default for the case, then what the store holds, the old names
  a project can hold mapped to what the writer emits, the Phi group's final
  rows cleared, the names v13 refuses for the group's matrix in this case moved
  to their counterpart and disabled), the combos' choices, the disabled names
  with their reason, and whether opening it already marks it changed.
* ``changed`` applies an edit to a group as the dialog's widgets do (a new
  Krylov solver on a group whose preconditioner the dialog picked moves that
  preconditioner; a coupled solver takes DILU).
* ``group_xml`` / ``written`` say what OK stores for a group: the element the
  dialog's save built, with the coupled smooth solver and the processor
  agglomeration leaves as its writer wrappers placed them.
* ``refusal`` is OK's check (procFaces needs nAgglomeratingCells; manual needs
  a complete table whose processors fit the case); ``steps`` OK's writes.
"""
from __future__ import annotations

import logging

from ..inputs import _steps
from . import linear_solver_support as _v13  # T9-W1: the matrix-kind facts come from the v13 support table
logger = logging.getLogger('foamflow.view.solution.numerical_conditions.linear_solvers_dialog')

NS = 'https://foamflow.org'
PARENT = '/numericalConditions/linearSolvers'

#: (group, label) in the dialog's list order
GROUPS = (
    ('p', 'Pressure (p)'),
    ('pcorr', 'Flux Correction (pcorr)'),
    ('p_rgh', 'Pressure (p_rgh)'),
    ('momentum', 'Momentum (U, k, omega, etc.)'),
    ('turbulence', 'Turbulence (k, epsilon, omega, nuTilda)'),
    ('energy', 'Energy (h, e)'),
    ('rho', 'Density (rho)'),
    ('alpha', 'Multiphase (alpha)'),
    ('cloudAlpha', 'Cloud Volume Fraction (cloud:alpha)'),
    ('cellDisplacement', 'Cell Displacement'),
    ('radiation', 'Radiation'),
    ('shock', 'Shock Solver'),
    ('age', 'Residence Time (age)'),
    ('Phi', 'Velocity Potential (Phi)'),
    ('scalar', 'Scalars and Species (T, Yi)'),
    ('alphaDiffusion', 'Alpha Diffusion'),
    ('D', 'Displacement (solidDisplacement D)'),
)
GROUP_NAMES = tuple(g for g, _ in GROUPS)

#: key -> stored leaf (relative to the group element)
COMBO_KEYS = {
    'solver': 'solver', 'preconditioner': 'preconditioner', 'smoother': 'smoother',
    'precondSmoother': 'preconditionerSmoother', 'cacheAgglomeration': 'cacheAgglomeration',
    'agglomerator': 'agglomerator', 'preconditionerCacheAgglomeration': 'preconditionerCacheAgglomeration',
    'directSolveCoarsest': 'directSolveCoarsest', 'interpolateCorrection': 'interpolateCorrection',
    'scaleCorrection': 'scaleCorrection', 'final_solver': 'final/solver',
    'final_preconditioner': 'final/preconditioner', 'final_smoother': 'final/smoother',
    'processorAgglomerator': 'processorAgglomerator',
}
EDIT_KEYS = {
    'tolerance': 'tolerance', 'relTol': 'relTol', 'minIter': 'minIter', 'maxIter': 'maxIter',
    'precondTolerance': 'preconditionerTolerance', 'precondRelTol': 'preconditionerRelTol',
    'nCellsInCoarsestLevel': 'nCellsInCoarsestLevel', 'mergeLevels': 'mergeLevels', 'nSweeps': 'nSweeps',
    'nPreSweeps': 'nPreSweeps', 'nPostSweeps': 'nPostSweeps', 'nVcycles': 'nVcycles',
    'final_tolerance': 'final/tolerance', 'final_relTol': 'final/relTol', 'final_maxIter': 'final/maxIter',
    'final_preconditionerTolerance': 'final/preconditionerTolerance', 'final_nPreSweeps': 'final/nPreSweeps',
    'final_nVcycles': 'final/nVcycles', 'nAgglomeratingCells': 'nAgglomeratingCells',
}
TABLE_KEY = 'processorAgglomeration'
KEYS = tuple(COMBO_KEYS) + tuple(EDIT_KEYS) + (TABLE_KEY,)

# ------------------------------------------------------------------ the names each combo offers
GAMG_AGGLOMERATORS = ('algebraicPair', 'dummy', 'faceAreaPair')
GAMG_PROC_AGGLOMERATORS = ('', 'masterCoarsest', 'eager', 'procFaces', 'manual')
SOLVERS = ('PCG', 'PBiCG', 'PBiCGStab', 'PBiCCCG', 'PBiCICG', 'GAMG', 'smoothSolver', 'diagonal')
KRYLOV = ('PCG', 'PBiCG', 'PBiCGStab')
SEGREGATED_KRYLOV = ('PCG', 'PBiCG', 'PBiCGStab', 'PBiCCCG', 'PBiCICG')
SYMMETRIC_ONLY_TYPE_NAMES = _v13.only_for('symmetric', ('preconditioner', 'smoother'))  # T9-W1: v13 table
ASYMMETRIC_ONLY_TYPE_NAMES = _v13.only_for('asymmetric', _v13.ROLES)
ASYMMETRIC_GROUPS = frozenset({'momentum', 'turbulence', 'scalar'})
SYMMETRIC_GROUPS = frozenset({'pcorr'})
DIAGONAL_GROUPS = frozenset({'rho', 'shock'})
NEVER_SEGREGATED = ('PBiCCCG', 'PBiCICG')
COUPLED_GROUPS = frozenset({'momentum'})
FIXED_KIND_GROUPS = {'age': 'asymmetric', 'cellDisplacement': 'symmetric', 'cellMotion': 'symmetric',
                     'Phi': 'symmetric', 'alphaDiffusion': 'symmetric', 'D': 'symmetric', 'shock': 'mixed'}
FIXED_KIND_REFUSED = {'symmetric': ASYMMETRIC_ONLY_TYPE_NAMES,
                      'asymmetric': ('PCG',) + SYMMETRIC_ONLY_TYPE_NAMES,
                      'mixed': ('PCG', 'PBiCG', 'diagonal') + SYMMETRIC_ONLY_TYPE_NAMES + ASYMMETRIC_ONLY_TYPE_NAMES}
STEPE_PRECONDITIONERS = ('FDIC',)
STEPE_PRECONDITIONERS_EVERY_GROUP = ('diagonal',)
STEPE_SMOOTHERS = ('FDIC', 'nonBlockingGaussSeidel')
COUPLED_SMOOTH_SOLVER = 'SmoothSolver'
COUPLED_SMOOTH_SOLVER_LABEL = 'Coupled smooth solver (SmoothSolver, GaussSeidel)'
COUPLED_SMOOTHER = 'GaussSeidel'
NO_FINAL_GROUPS = frozenset({'Phi'})
FINAL_HIDDEN_GROUPS = frozenset({'age', 'Phi'})
KRYLOV_DEFAULT_GROUPS = frozenset({'alpha'})
KRYLOV_FOLLOW_GROUPS = frozenset({'cloudAlpha', 'cellDisplacement', 'radiation', 'shock', 'Phi'})
_REFUSED_BY_KIND = {'symmetric': 'DILU', 'asymmetric': 'DIC'}
ALPHA_SYMMETRIC_ONLY = _v13.moves('symmetric')  # T9-W1: names v13 registers for symmetric matrices only
ALPHA_ASYMMETRIC_ONLY = _v13.moves('asymmetric')  # T9-W1: ... asymmetric only (-> _v13.COUNTERPART)
KIND_TABLES = {'asymmetric': ALPHA_SYMMETRIC_ONLY, 'symmetric': ALPHA_ASYMMETRIC_ONLY}
#: the combos whose names the matrix-kind offer disables
KIND_COMBOS = ('solver', 'preconditioner', 'smoother', 'precondSmoother', 'final_solver',
               'final_preconditioner', 'final_smoother')
_MULES = 'useSemiImplicitMules'   # MRMP: a leaf of the page region's numerics (_mp_true)
_IPP = 'implicitPhasePressure'     # MRMP: a leaf of the page region's numerics (_mp_true)

# the static map of the dialog (DEFAULT_LINEAR_SOLVER_CONFIGS); the tests hold the two equal
_MOMENTUM = {'solver': 'PBiCGStab', 'preconditioner': 'DILU', 'tolerance': '1e-5', 'relTol': '0.1',
             'minIter': '', 'maxIter': ''}
_GAMG_P = {'solver': 'PCG', 'preconditioner': {'preconditioner': 'GAMG', 'smoother': 'DIC', 'tolerance': '1e-5',
                                               'relTol': '0.1'},
           'tolerance': '1e-6', 'relTol': '0.1', 'minIter': '', 'maxIter': ''}
DEFAULT_LINEAR_SOLVER_CONFIGS = {
    'p': dict(_GAMG_P),
    'pcorr': {'solver': 'PCG', 'preconditioner': 'DIC', 'tolerance': '0.001', 'relTol': '0'},
    'p_rgh': dict(_GAMG_P),
    'momentum': dict(_MOMENTUM),
    'energy': {'solver': 'PBiCGStab', 'preconditioner': {'preconditioner': 'GAMG', 'smoother': 'DILU',
                                                         'tolerance': '1e-5', 'relTol': '0.1'},
               'tolerance': '1e-5', 'relTol': '0.1', 'minIter': '', 'maxIter': ''},
    'rho': {'solver': 'PBiCGStab', 'preconditioner': 'DILU', 'tolerance': '1e-5', 'relTol': '0.1', 'minIter': '',
            'maxIter': ''},
    'alpha': {'solver': 'smoothSolver', 'smoother': 'symGaussSeidel', 'tolerance': '1e-8', 'relTol': '0',
              'minIter': '', 'maxIter': ''},
    'cloudAlpha': {'solver': 'GAMG', 'smoother': 'GaussSeidel', 'tolerance': '1e-06', 'relTol': '0.1'},
    'cellDisplacement': {'solver': 'GAMG', 'smoother': 'GaussSeidel', 'tolerance': '1e-5', 'relTol': '0',
                         'cacheAgglomeration': 'true', 'nCellsInCoarsestLevel': '10',
                         'agglomerator': 'faceAreaPair', 'mergeLevels': '1'},
    'radiation': {'solver': 'GAMG', 'smoother': 'GaussSeidel', 'tolerance': '1e-6', 'relTol': '0.01'},
    'shock': {'solver': 'smoothSolver', 'smoother': 'GaussSeidel', 'tolerance': '1e-06', 'relTol': '0'},
    'age': {'solver': 'PBiCGStab', 'preconditioner': 'DILU', 'tolerance': '1e-7', 'relTol': '0.1'},
    'Phi': {'solver': 'GAMG', 'smoother': 'DIC', 'tolerance': '1e-6', 'relTol': '0.01'},
    'turbulence': dict(_MOMENTUM),
    'scalar': dict(_MOMENTUM),
    'alphaDiffusion': {'solver': 'PCG', 'preconditioner': 'DIC', 'tolerance': '1e-6', 'relTol': '0',
                       'minIter': ''},
    'D': {'solver': 'GAMG', 'smoother': 'GaussSeidel', 'tolerance': '1e-6', 'relTol': '0.9'},
}

# the dialog's texts
PROCFACES_NEEDS_CELLS = 'processorAgglomerator procFaces needs nAgglomeratingCells.'
MANUAL_NEEDS_A_LEVEL = ('The manual processor agglomerator needs at least one merge level with its processor '
                        'groups.')
MANUAL_ROW_INCOMPLETE = 'Every processor agglomeration row needs a merge level and its processor groups.'
REASON_KIND = ('Not available for this equation in this case: it is solved as a {kind} matrix and {name} is '
               'registered for the other kind only in OpenFOAM v13. Use {other}.')
REASON_MULES = ('Not available for the phase fraction while Semi-Implicit MULES is on: its predictor is an '
                'asymmetric matrix and {name} is registered for symmetric matrices only in OpenFOAM v13. '
                'Use {other}.')
REASON_IPP = ('Not available for the phase fraction while Implicit Phase Pressure is on: its pressure system is '
              'a symmetric matrix and {name} is registered for asymmetric matrices only in OpenFOAM v13. '
              'Use {other}.')
REASON_CLOUD_ASYM = ('Not available for the cloud volume fraction while implicit packing applies gravity: its '
                     'packing system is an asymmetric matrix and {name} is registered for symmetric matrices '
                     'only in OpenFOAM v13. Use {other}.')
REASON_CLOUD_SYM = ('Not available for the cloud volume fraction with implicit packing and no gravity: its '
                    'packing system is a symmetric matrix and {name} is registered for asymmetric matrices only '
                    'in OpenFOAM v13. Use {other}.')


def offered(group, names) -> list:
    """The type names a group's combo may offer (the dialog's ``_offered``)."""
    out = [n for n in names if n not in SYMMETRIC_ONLY_TYPE_NAMES] if group in ASYMMETRIC_GROUPS else list(names)
    out = [n for n in out if (n not in NEVER_SEGREGATED or group in COUPLED_GROUPS)
           and (n != 'diagonal' or group in DIAGONAL_GROUPS)]
    if group in ASYMMETRIC_GROUPS:
        out = [n for n in out if n != 'PCG']
    if group in SYMMETRIC_GROUPS:
        out = [n for n in out if n not in ASYMMETRIC_ONLY_TYPE_NAMES]
    refused = FIXED_KIND_REFUSED.get(FIXED_KIND_GROUPS.get(group), ())
    return [n for n in out if n not in refused]


def _add_missing(items, names) -> list:
    return list(items) + [n for n in names if n not in items]


def choices(group) -> dict:
    """{combo key: [names in the combo's order]} for one group."""
    preconds = offered(group, list(STEPE_PRECONDITIONERS)) + list(STEPE_PRECONDITIONERS_EVERY_GROUP)
    smoothers = offered(group, list(STEPE_SMOOTHERS))
    coupled = [COUPLED_SMOOTH_SOLVER_LABEL] if group in COUPLED_GROUPS else []
    return {
        'solver': _add_missing(offered(group, list(SOLVERS)), coupled),
        'preconditioner': _add_missing(offered(group, ['none', 'DIC', 'DILU', 'GAMG']), preconds),
        'smoother': _add_missing(offered(group, ['GaussSeidel', 'symGaussSeidel', 'DIC', 'DILU', 'DICGaussSeidel']),
                                 smoothers),
        'precondSmoother': _add_missing(offered(group, ['DIC', 'DILU', 'GaussSeidel', 'symGaussSeidel',
                                                        'DICGaussSeidel']), smoothers),
        'cacheAgglomeration': ['true', 'false'],
        'agglomerator': list(GAMG_AGGLOMERATORS),
        'preconditionerCacheAgglomeration': ['', 'true', 'false'],
        'directSolveCoarsest': ['', 'yes', 'no'],
        'interpolateCorrection': ['', 'yes', 'no'],
        'scaleCorrection': ['', 'yes', 'no'],
        'final_solver': _add_missing(offered(group, [''] + list(SOLVERS)), coupled),
        'final_preconditioner': _add_missing(offered(group, ['', 'none', 'DIC', 'DILU', 'GAMG']), preconds),
        'final_smoother': _add_missing(offered(group, ['', 'GaussSeidel', 'symGaussSeidel', 'DIC', 'DILU',
                                                       'DICGaussSeidel']), smoothers),
        'processorAgglomerator': list(GAMG_PROC_AGGLOMERATORS),
    }


def xpath(group) -> str:
    return f'{PARENT}/{group}'


# ------------------------------------------------------------------ defaults
def writer_defaults() -> dict:
    """{group: config} as the fvSolution writer emits it for this case (FF-0010:
    the first fluid region answers); empty when no case can be built yet."""
    try:
        from foamflow.coredb import coredb
        from foamflow.coredb.region_db import RegionDB
        from foamflow.openfoam.system.fv_solution import LinearSolverDefaultsProbe
        from foamflow.openfoam.system.region_linear_solvers import asked_regions; rnames = asked_regions(coredb.CoreDB())
        if not rnames:
            return {}
        rname = rnames[0]
        for candidate in rnames:
            if RegionDB.getRegionProperties(candidate).isFluid():
                rname = candidate
                break
        return LinearSolverDefaultsProbe(rname).groupDefaults()
    except Exception:
        logger.debug('writer linear-solver defaults unavailable; showing the static map', exc_info=True)
        return {}


def group_default(group, defaults) -> dict:
    """The writer's default for this group, else the static map's."""
    if defaults and group in defaults:
        return defaults[group]
    return DEFAULT_LINEAR_SOLVER_CONFIGS.get(group, {})


def krylov_default(group, solver):
    from foamflow.openfoam.system.fv_solution import krylov_default_preconditioner
    return krylov_default_preconditioner(group, solver)


# ------------------------------------------------------------------ a group as the dialog holds it
class _Group:
    """A group's controls as plain values, with the combos' rule that a name
    the combo does not hold is not taken (``QComboBox.setCurrentText``)."""

    def __init__(self, group):
        self.group = group
        self.choices = choices(group)
        self.values = {k: (self.choices[k][0] if self.choices[k] else '') for k in COMBO_KEYS}
        self.values.update({k: '' for k in EDIT_KEYS})
        self.values[TABLE_KEY] = []
        self.loading = False
        self.dirty = False
        self.auto_precond = None
        self.disabled = {}
        self.tooltips = {}

    def set(self, key, text) -> bool:
        """Set a control; True when its value changed (the widget's signal)."""
        if key in COMBO_KEYS:
            text = '' if text is None else str(text)
            if text not in self.choices[key] or self.values[key] == text:
                return False
        elif self.values[key] == text:
            return False
        self.values[key] = text
        if not self.loading:
            self.dirty = True
        if key == 'solver':
            self.solver_changed()
        return True

    def precond_state(self):
        return self.values['preconditioner'], self.values['precondSmoother']

    def solver_changed(self):
        """``_onSolverChanged`` (its chain): the Krylov follow, then the coupled
        solvers' preconditioner (visibility is not a value)."""
        solver = self.values['solver']
        if (self.group in KRYLOV_FOLLOW_GROUPS and not self.loading and solver in KRYLOV
                and self.auto_precond == self.precond_state()):
            self._follow_krylov(solver)
            self.auto_precond = self.precond_state()
        if solver in ('PBiCCCG', 'PBiCICG') and self.values['preconditioner'] not in ('DILU', 'none', 'diagonal'):
            self.set('preconditioner', 'DILU')

    def _follow_krylov(self, solver):
        from foamflow.openfoam.system.fv_solution import _SOLVER_SYMMETRY
        kind = _SOLVER_SYMMETRY.get(solver) or follow_case_kind(self.group)
        current = self.values['preconditioner']
        if current != 'none' and current != _REFUSED_BY_KIND.get(kind):
            return
        self._set_precond({'symmetric': 'DIC', 'asymmetric': 'DILU'}.get(
            kind, {'preconditioner': 'GAMG', 'smoother': 'GaussSeidel'}))

    def _set_precond(self, precond):
        if isinstance(precond, dict):
            self.set('preconditioner', precond['preconditioner'])
            self.set('precondSmoother', precond['smoother'])
        else:
            self.set('preconditioner', precond)

    # -- load
    def apply_config(self, config):
        self.set('solver', str(config.get('solver', 'PCG')))
        precond = config.get('preconditioner', 'none')
        if isinstance(precond, dict):
            self.set('preconditioner', str(precond.get('preconditioner', 'GAMG')))
            self.set('precondSmoother', str(precond.get('smoother', 'DIC')))
            self.set('precondTolerance', str(precond.get('tolerance', '')))
            self.set('precondRelTol', str(precond.get('relTol', '')))
        else:
            self.set('preconditioner', str(precond or 'none'))
            self.set('precondTolerance', '')
            self.set('precondRelTol', '')
        self.set('smoother', str(config.get('smoother', 'GaussSeidel')))
        for key in ('tolerance', 'relTol', 'minIter', 'maxIter'):
            self.set(key, str(config.get(key, '')))
        self.set('cacheAgglomeration', str(config.get('cacheAgglomeration', 'true')))
        self.set('nCellsInCoarsestLevel', str(config.get('nCellsInCoarsestLevel', '')))
        self.set('agglomerator', str(config.get('agglomerator', 'faceAreaPair')))
        self.set('mergeLevels', str(config.get('mergeLevels', '')))
        if self.group in KRYLOV_DEFAULT_GROUPS and not config.get('preconditioner'):
            self._set_precond(krylov_default(self.group, 'PBiCGStab'))


def _stored(db, path):
    try:
        return db.getValue(path)
    except LookupError:
        return None


def follow_case_kind(group):
    """'symmetric' / 'asymmetric' for the group's matrix in this case, or None."""
    try:
        if group == 'cloudAlpha':
            from foamflow.openfoam.system.fv_solution import _cloud_alpha_matrix_kind
            return {'sym': 'symmetric', 'asym': 'asymmetric'}.get(_cloud_alpha_matrix_kind())
        if group == 'radiation':
            from foamflow.coredb.models_db import ModelsDB, RadiationModel
            return {RadiationModel.P1: 'symmetric',
                    RadiationModel.FVDOM: 'asymmetric'}.get(ModelsDB.getRadiationModel())
        from foamflow.openfoam.system.fv_solution import _GROUP_MATRIX_KIND
        return _GROUP_MATRIX_KIND.get(group)
    except Exception:
        return None


def _legacy_replacement(group, field, stored, defaults):
    from foamflow.openfoam.system.fv_solution import _LEGACY_SMOOTHER_NAMES, _LEGACY_SOLVER_NAMES
    if field.endswith('solver'):
        if stored == 'diagonal':
            if field == 'final/solver':
                return ''
            return str(group_default(group, defaults).get('solver', 'PBiCGStab'))
        return _LEGACY_SOLVER_NAMES.get(stored)
    return _LEGACY_SMOOTHER_NAMES.get(stored)


def _load(db, group, defaults) -> _Group:
    """The dialog's ``SolverConfigWidget.load`` (its whole chain)."""
    w = _Group(group)
    base = xpath(group)
    # the base load
    w.loading = True
    w.apply_config(group_default(group, defaults))
    for key in ('solver', 'preconditioner', 'smoother'):
        value = _stored(db, f'{base}/{key}')
        if value:
            w.set(key, value)
    for key in ('tolerance', 'relTol', 'minIter', 'maxIter', 'precondTolerance', 'precondRelTol',
                'nCellsInCoarsestLevel', 'mergeLevels', 'nSweeps', 'nPreSweeps', 'nPostSweeps', 'nVcycles'):
        value = _stored(db, f'{base}/{EDIT_KEYS[key]}')
        if value:
            w.set(key, value)
    value = _stored(db, f'{base}/agglomerator')
    if value:
        w.set('agglomerator', value)
    for key in ('final_solver', 'final_preconditioner', 'final_smoother', 'final_tolerance', 'final_relTol',
                'final_maxIter', 'final_preconditionerTolerance', 'final_nPreSweeps', 'final_nVcycles'):
        leaf = COMBO_KEYS.get(key) or EDIT_KEYS[key]
        value = _stored(db, f'{base}/{leaf}')
        if value:
            w.set(key, value)
    value = _stored(db, f'{base}/preconditionerSmoother')
    if value:
        w.set('precondSmoother', value)
    for key in ('directSolveCoarsest', 'interpolateCorrection', 'scaleCorrection'):
        w.set(key, _stored(db, f'{base}/{key}') or '')
    for key in ('preconditionerCacheAgglomeration', 'cacheAgglomeration'):
        value = _stored(db, f'{base}/{key}')
        if value:
            w.set(key, value)
    w.solver_changed()
    w.loading = False
    w.dirty = False
    # the old names a project can hold
    w.loading = True
    moved = False
    for key in ('solver', 'smoother', 'precondSmoother', 'final_solver', 'final_smoother'):
        try:
            stored = db.getValue(f'{base}/{COMBO_KEYS[key]}')
        except LookupError:
            continue
        if not stored or stored in w.choices[key]:
            continue
        new = _legacy_replacement(group, COMBO_KEYS[key], stored, defaults)
        if new is None or new not in w.choices[key]:
            continue
        w.set(key, new)
        moved = True
        if key == 'solver' and new in KRYLOV:
            if not _stored(db, f'{base}/preconditioner'):
                w._set_precond(krylov_default(group, new))
    if moved:
        w.solver_changed()
        w.dirty = True
    w.loading = False
    # the preconditioner the dialog picked follows a new Krylov solver
    w.auto_precond = None if _stored(db, f'{base}/preconditioner') else w.precond_state()
    # Phi has no final rows; clearing a stored one is not a change of the group (FF-0380: an
    # untouched OK stores nothing; the row is dropped when the group is next stored)
    if group in NO_FINAL_GROUPS:
        was, w.loading = w.loading, True
        for key in ('final_solver', 'final_preconditioner', 'final_smoother'):
            if w.values[key]:
                w.set(key, w.choices[key][0])
        for key in ('final_tolerance', 'final_relTol', 'final_maxIter', 'final_preconditionerTolerance',
                    'final_nPreSweeps', 'final_nVcycles'):
            if w.values[key]:
                w.set(key, '')
        w.loading = was
    # the coupled smooth solver
    if group in COUPLED_GROUPS:
        was, w.loading = w.loading, True
        for key in ('solver', 'final_solver'):
            if _stored(db, f'{base}/{COMBO_KEYS[key]}') == COUPLED_SMOOTH_SOLVER:
                w.set(key, COUPLED_SMOOTH_SOLVER_LABEL)
        w.solver_changed()
        w.loading = was
    # processor agglomeration
    w.set('processorAgglomerator', _stored(db, f'{base}/processorAgglomerator') or '')
    w.set('nAgglomeratingCells', _stored(db, f'{base}/nAgglomeratingCells') or '')
    from foamflow.openfoam.system.fv_solution import processor_agglomeration_rows
    w.values[TABLE_KEY] = [[level, groups] for level, groups in
                           processor_agglomeration_rows(_stored(db, f'{base}/processorAgglomeration') or '')]
    return w


def _db_true(db, path):
    try:
        return str(db.getValue(path)).strip().lower() in ('true', 'yes', 'on')
    except Exception:
        return False


def _apply_offer(db, w, table, reason):
    """Disable each name of ``table`` in the group's kind combos, with the
    reason, and move a current one to its counterpart (the dialog's
    ``_apply_alpha_offer``)."""
    was, w.loading = w.loading, True
    moved = False
    for key in KIND_COMBOS:
        for name in w.choices[key]:
            if name in table:
                w.disabled.setdefault(key, {})[name] = reason.format(name=name, other=table[name])
            else:
                w.disabled.get(key, {}).pop(name, None)
        if key in w.disabled and not w.disabled[key]:
            del w.disabled[key]
        current = w.values[key]
        if current in table:
            w.set(key, table[current])
            w.tooltips[key] = reason.format(name=current, other=table[current])
            moved = True
    w.loading = was
    if moved:
        try:
            stored = db.exists(xpath(w.group))
        except Exception:
            stored = False
        if stored:
            w.dirty = True


def _stationary_phase_drops_mules(db):
    try:
        from foamflow.openfoam.system.fv_solution import stationary_phase_drops_mules
        from foamflow.openfoam.system.region_linear_solvers import asked_regions; return any(stationary_phase_drops_mules(r) for r in asked_regions(db))
    except Exception:
        return False


def _is_multiphase_euler():
    try:
        from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler; from .conditions_rules import mp_region
        return bool(is_multiphase_euler(rname=mp_region()))
    except Exception:
        return False


def _restrict(db, w, state=None):
    """The dialog's ``_restrict_alpha_offer`` (matrix kind of the case, then
    the alpha and cloud alpha groups' own tables)."""
    try:
        from foamflow.openfoam.system.fv_solution import linear_solver_matrix_kinds
        kind = linear_solver_matrix_kinds().get(w.group)
    except Exception:
        kind = None
    table = KIND_TABLES.get(kind)
    if table:
        _apply_offer(db, w, table, REASON_KIND.replace('{kind}', kind))
    if w.group == 'cloudAlpha':
        try:
            from foamflow.openfoam.system.fv_solution import _cloud_alpha_matrix_kind
            ckind = _cloud_alpha_matrix_kind()
        except Exception:
            ckind = None
        table, reason = {'asym': (ALPHA_SYMMETRIC_ONLY, REASON_CLOUD_ASYM),
                         'sym': (ALPHA_ASYMMETRIC_ONLY, REASON_CLOUD_SYM)}.get(ckind, ({}, ''))
        _apply_offer(db, w, table, reason)
        return
    if w.group != 'alpha':
        return
    mules, ipp = state if state is not None else (_mp_true(db, _MULES), _mp_true(db, _IPP))
    if mules and _stationary_phase_drops_mules(db):
        mules = False
    if mules:
        table, reason = ALPHA_SYMMETRIC_ONLY, REASON_MULES
    elif ipp and _is_multiphase_euler():
        table, reason = ALPHA_ASYMMETRIC_ONLY, REASON_IPP
    else:
        table, reason = {}, ''
    _apply_offer(db, w, table, reason)


def opened(db, group, defaults=None, state=None) -> _Group:
    """A group as the dialog opens it."""
    w = _load(db, group, defaults)
    _restrict(db, w, state)
    return w


def read(db, state=None) -> list:
    """Every group as the dialog opens it, in its list order."""
    defaults = writer_defaults()
    out = []
    for group, label in GROUPS:
        w = opened(db, group, defaults, state)
        out.append(describe(db, w, label))
    return out


def describe(db, w, label=None) -> dict:
    values = dict(w.values)
    values[TABLE_KEY] = [list(r) for r in values[TABLE_KEY]]
    return {'group': w.group, 'label': label or dict(GROUPS)[w.group], 'values': values,
            'choices': {k: list(v) for k, v in w.choices.items()},
            'disabled': {k: dict(v) for k, v in w.disabled.items()},
            'stored': bool(db.exists(xpath(w.group))), 'changed_on_open': bool(w.dirty),
            'written': written(w.group, values)}


# ------------------------------------------------------------------ an edit
def changed(w: _Group, edits: dict) -> _Group:
    """Apply ``edits`` (key -> value) to an opened group as its widgets do:
    the solver first (its reactions), then the other keys in KEYS order. The
    group is changed (OK writes it) once named, as a touched page is."""
    if 'solver' in edits:
        w.set('solver', edits['solver'])
    for key in KEYS:
        if key == 'solver' or key not in edits:
            continue
        if key == TABLE_KEY:
            w.values[TABLE_KEY] = [list(r) for r in edits[key]]
        elif key in COMBO_KEYS:
            w.set(key, edits[key])
        else:
            w.set(key, edits[key])
    w.dirty = True
    return w


# ------------------------------------------------------------------ what OK writes
def _is_gamg(values) -> bool:
    solver = values.get('solver', '')
    return solver == 'GAMG' or (solver in KRYLOV and values.get('preconditioner') == 'GAMG')


def _text(values, key) -> str:
    return str(values.get(key) or '').strip()


def proc_leaves(values) -> list:
    """The processor agglomeration leaves a group writes; ValueError for a
    manual table OK refuses."""
    leaves = []
    agglomerator = _text(values, 'processorAgglomerator')
    if _is_gamg(values) and agglomerator:
        leaves.append(('processorAgglomerator', agglomerator))
        cells = _text(values, 'nAgglomeratingCells')
        if agglomerator == 'procFaces' and cells:
            leaves.append(('nAgglomeratingCells', cells))
        if agglomerator == 'manual':
            leaves.append(('processorAgglomeration', manual_text(values.get(TABLE_KEY) or [])))
    return leaves


def manual_text(rows) -> str:
    """The stored "level:(p p) (p p);..." text of the manual table; ValueError
    (the dialog's text) when it is empty, a row is incomplete, a rule is broken
    or a processor is outside the case's subdomains."""
    from foamflow.openfoam.system.fv_solution import (parse_processor_agglomeration,
                                                       processor_agglomeration_range_error,
                                                       processor_agglomeration_rows, subdomain_count)
    cells = [tuple(str(c if c is not None else '').strip() for c in (list(r) + ['', ''])[:2]) for r in rows]
    cells = [r for r in cells if any(r)]
    if not cells:
        raise ValueError(MANUAL_NEEDS_A_LEVEL)
    for level, groups in cells:
        if not level or not groups:
            raise ValueError(MANUAL_ROW_INCOMPLETE)
    table = parse_processor_agglomeration(cells)
    text = ';'.join(f'{level}:' + ' '.join('(' + ' '.join(map(str, g)) + ')' for g in grps)
                    for level, grps in table)
    error = processor_agglomeration_range_error(
        parse_processor_agglomeration(processor_agglomeration_rows(text)), subdomain_count())
    if error:
        raise ValueError(error)
    return text


def _base_element(group, values):
    """The element the dialog's own save built (before its writer wrappers)."""
    from lxml import etree
    ns = NS
    group_el = etree.Element(f'{{{ns}}}{group}')

    def sub(name, text):
        etree.SubElement(group_el, f'{{{ns}}}{name}').text = text

    solver = values.get('solver', '')
    precond = values.get('preconditioner', '')
    sub('solver', solver)
    if solver != 'diagonal':
        if solver in SEGREGATED_KRYLOV:
            sub('preconditioner', precond)
        for key in ('tolerance', 'relTol'):
            if _text(values, key):
                sub(key, _text(values, key))
        if solver in SEGREGATED_KRYLOV + ('smoothSolver', 'GAMG'):
            for key in ('minIter', 'maxIter'):
                if _text(values, key):
                    sub(key, _text(values, key))
        if solver in ('smoothSolver', 'GAMG'):
            sub('smoother', values.get('smoother', ''))
        if solver in KRYLOV and precond == 'GAMG':
            sub('preconditionerSmoother', values.get('precondSmoother', ''))
            for key in ('precondTolerance', 'precondRelTol'):
                if _text(values, key):
                    sub(EDIT_KEYS[key], _text(values, key))
        if solver == 'GAMG':
            sub('cacheAgglomeration', values.get('cacheAgglomeration', ''))
            for key in ('nCellsInCoarsestLevel', 'agglomerator', 'mergeLevels'):
                if _text(values, key):
                    sub(key, _text(values, key))
        gamg = _is_gamg(values)
        if solver == 'smoothSolver' and _text(values, 'nSweeps'):
            sub('nSweeps', _text(values, 'nSweeps'))
        if gamg:
            for key in ('nPreSweeps', 'nPostSweeps'):
                if _text(values, key):
                    sub(key, _text(values, key))
            if _text(values, 'nVcycles') and solver != 'GAMG':
                sub('nVcycles', _text(values, 'nVcycles'))
            if solver != 'GAMG' and _text(values, 'preconditionerCacheAgglomeration'):
                sub('preconditionerCacheAgglomeration', _text(values, 'preconditionerCacheAgglomeration'))
            for key in ('directSolveCoarsest', 'interpolateCorrection', 'scaleCorrection'):
                if _text(values, key):
                    sub(key, _text(values, key))
    final_values = [(COMBO_KEYS.get(k, EDIT_KEYS.get(k, ''))[len('final/'):], _text(values, k))
                    for k in ('final_solver', 'final_preconditioner', 'final_smoother', 'final_tolerance',
                              'final_relTol', 'final_maxIter', 'final_preconditionerTolerance',
                              'final_nPreSweeps', 'final_nVcycles')]
    if any(v for _, v in final_values) and group != 'age':
        final_el = etree.SubElement(group_el, f'{{{ns}}}final')
        for name, value in final_values:
            if value:
                etree.SubElement(final_el, f'{{{ns}}}{name}').text = value
    return group_el


_COUPLED_ORDER = ('solver', 'preconditioner', 'tolerance', 'relTol', 'minIter', 'maxIter', 'smoother', 'nSweeps',
                  'final')


def group_xml(group, values) -> str:
    """The XML text OK stores for a group (the element of the dialog's save,
    the coupled smooth solver as v13 reads it, the processor agglomeration
    leaves before <final>). ValueError for a manual table OK refuses."""
    from lxml import etree
    ns = NS
    leaves = proc_leaves(values)
    el = _base_element(group, values)
    if group in COUPLED_GROUPS:
        final = el.find(f'{{{ns}}}final')
        if final is not None:
            node = final.find(f'{{{ns}}}solver')
            if node is not None and node.text == COUPLED_SMOOTH_SOLVER_LABEL:
                node.text = COUPLED_SMOOTH_SOLVER
        if values.get('solver') == COUPLED_SMOOTH_SOLVER_LABEL:
            coupled = {'solver': COUPLED_SMOOTH_SOLVER, 'tolerance': _text(values, 'tolerance'),
                       'relTol': _text(values, 'relTol'), 'minIter': _text(values, 'minIter'),
                       'maxIter': _text(values, 'maxIter'), 'smoother': COUPLED_SMOOTHER,
                       'nSweeps': _text(values, 'nSweeps')}
            rebuilt = etree.Element(el.tag)
            for name in _COUPLED_ORDER:
                if name == 'final':
                    if final is not None:
                        rebuilt.append(final)
                elif coupled.get(name):
                    etree.SubElement(rebuilt, f'{{{ns}}}{name}').text = coupled[name]
            el = rebuilt
    if leaves:
        final_el = el.find(f'{{{ns}}}final')
        for name, value in leaves:
            leaf = etree.Element(f'{{{ns}}}{name}')
            leaf.text = value
            if final_el is not None:
                final_el.addprevious(leaf)
            else:
                el.append(leaf)
    return etree.tostring(el, encoding='utf-8').decode('utf-8')


def written(group, values) -> list:
    """The keys whose value OK stores for these values (the rest are shown or
    kept by the dialog but not written)."""
    from lxml import etree
    ns = NS
    v = dict(values)
    if _is_gamg(v) and _text(v, 'processorAgglomerator') == 'manual':
        try:
            manual_text(v.get(TABLE_KEY) or [])
        except ValueError:
            v[TABLE_KEY] = [['0', '(0)']]
    el = etree.fromstring(group_xml(group, v).encode('utf-8'))
    leaves = {etree.QName(e).localname for e in el if etree.QName(e).localname != 'final'}
    finals = {'final/' + etree.QName(e).localname for e in el.findall(f'{{{ns}}}final/*')}
    out = []
    for key in KEYS:
        leaf = COMBO_KEYS.get(key) or EDIT_KEYS.get(key) or TABLE_KEY
        if leaf in leaves or leaf in finals:
            out.append(key)
    if values.get('solver') == COUPLED_SMOOTH_SOLVER_LABEL:
        out = [k for k in out if k != 'smoother']        # the coupled solve's smoother is fixed
    return out


def refusal(groups: dict):
    """OK's check over the changed groups (group -> values, any order): the
    first procFaces group without nAgglomeratingCells, then the first manual
    table OK refuses, in the dialog's group order. (group, text) or None."""
    ordered = [(g, groups[g]) for g in GROUP_NAMES if g in groups]
    for group, values in ordered:
        if (_is_gamg(values) and _text(values, 'processorAgglomerator') == 'procFaces'
                and not _text(values, 'nAgglomeratingCells')):
            return group, PROCFACES_NEEDS_CELLS
    for group, values in ordered:
        if _is_gamg(values) and _text(values, 'processorAgglomerator') == 'manual':
            try:
                manual_text(values.get(TABLE_KEY) or [])
            except ValueError as error:
                return group, str(error)
    return None


def group_steps(group, values) -> list:
    """One group's writes: its stored element goes, the new one is added."""
    return [_steps.remove(xpath(group)), _steps.add(PARENT, group_xml(group, values))]


def steps(db, groups: dict) -> list:
    """OK's writes for the changed groups (group -> values), in the dialog's
    group order; the linearSolvers element is made first when the store has
    none. Empty when nothing changed."""
    ordered = [g for g in GROUP_NAMES if g in groups]
    if not ordered:
        return []
    out = []
    if not db.exists(PARENT):
        out.append(_steps.add('/numericalConditions', f'<linearSolvers xmlns="{NS}"/>'))
    for group in ordered:
        out.extend(group_steps(group, groups[group]))
    return out


__all__ = ['GROUPS', 'GROUP_NAMES', 'KEYS', 'COMBO_KEYS', 'EDIT_KEYS', 'TABLE_KEY', 'offered', 'choices',
           'writer_defaults', 'group_default', 'opened', 'read', 'describe', 'changed', 'group_xml', 'written',
           'refusal', 'group_steps', 'steps', 'manual_text', 'proc_leaves', 'DEFAULT_LINEAR_SOLVER_CONFIGS']


# ------------------------------------------------------------------ FF-H1187: the solver x preconditioner pairs v13 runs
# OpenFOAM 13 (tag 20260212) accepts a name for a matrix only when its class
# adds itself to that matrix kind's run-time selection table; the lookup
# fails with "Unknown symmetric/asymmetric matrix solver|preconditioner".
#   segregated solvers (src/OpenFOAM/matrices/lduMatrix/solvers):
#     PCG          symmetric only    PCG/PCG.C:34
#     PBiCG        asymmetric only   PBiCG/PBiCG.C:34
#     PBiCGStab    both              PBiCGStab/PBiCGStab.C:34, :37
#     GAMG         both              GAMG/GAMGSolver.C:35, :38
#     smoothSolver both              smoothSolver/smoothSolver.C:34, :37
#     diagonal     neither table (diagonalSolver/diagonalSolver.C:32);
#                  lduMatrix/lduMatrixSolver.C:52 builds it for a diagonal
#                  matrix whatever the name, and any other matrix looks the
#                  name up in its table (:67-:102)
#   preconditioners (src/OpenFOAM/matrices/lduMatrix/preconditioners), read
#   only by PCG, PBiCG and PBiCGStab (PCG.C:122, PBiCG.C:135, PBiCGStab.C:142):
#     DIC, FDIC    symmetric only    DICPreconditioner.C:35, FDICPreconditioner.C:35
#     DILU         asymmetric only   DILUPreconditioner.C:35
#     GAMG         both              GAMGPreconditioner.C:34, :37
#     diagonal     both              diagonalPreconditioner.C:35, :39
#     none         both              noPreconditioner.C:35, :39
#     a diagonal matrix takes noPreconditioner whatever the name
#     (lduMatrix/lduMatrixPreconditioner.C:84)
#   coupled solve (`type coupled`, finiteVolume fvMatrixSolve.C:79-86; the
#   writer emits it for PBiCCCG / PBiCICG on U, fv_solution.COUPLED_SOLVERS):
#   the LduMatrix tables, src/OpenFOAM/matrices/LduMatrix:
#     PBiCCCG, PBiCICG asymmetric only, SmoothSolver both (Solvers/lduSolvers.C:41-49)
#     none, diagonal both, DILU asymmetric only (Preconditioners/lduPreconditioners.C:33-42)
V13_SOLVERS = {k: _v13.registered('solver', k) for k in _v13.MATRIX_KINDS}  # T9-W1: from the v13 support
V13_PRECONDITIONERS = {k: _v13.registered('preconditioner', k) for k in _v13.MATRIX_KINDS}  # table (rows above)
#   T9-W3: the coupled tables are read from the v13 support table too (its coupled pair rows record
#   what the LduMatrix tables register per matrix kind; linear_solver_support.coupled_registered)
V13_COUPLED_SOLVERS = {k: _v13.coupled_registered('solver', k)
                       for k in _v13.MATRIX_KINDS}
V13_COUPLED_PRECONDITIONERS = {k: _v13.coupled_registered('preconditioner', k)
                               for k in _v13.MATRIX_KINDS}
V13_PRECONDITIONED = ('PCG', 'PBiCG', 'PBiCGStab')
MATRIX_KINDS = ('symmetric', 'asymmetric')

PAIR_REFUSED = ('{group}: {solver} with the {precond} preconditioner never runs in OpenFOAM 13: {why}. '
                'It is accepted with {accepted}.')


def group_matrix_kinds(group) -> tuple:
    """The matrix kinds the group's equations can be solved as, whatever the
    case: one fixed kind; 'mixed' for an entry that several equations of both
    kinds read (shock: U diagonal or symmetric, k / epsilon asymmetric), so a
    name must be valid in both tables; 'diagonal' for rho (``fvm::ddt(rho) +
    fvc::div(phi) == fvModels.source(rho)``, isothermalFluid/correctDensity.C:34-39
    and shockFluid/correctDensity.C:35-40: no off-diagonal coefficient); else
    either kind, decided by the case."""
    fixed = FIXED_KIND_GROUPS.get(group)
    if fixed:
        return (fixed,)
    if group in DIAGONAL_GROUPS:
        return ('diagonal',)
    if group in ASYMMETRIC_GROUPS:
        return ('asymmetric',)
    if group in SYMMETRIC_GROUPS:
        return ('symmetric',)
    return MATRIX_KINDS


def is_coupled_solver(group, solver) -> bool:
    """The solver is run as a coupled (LduMatrix) solve on this group."""
    return group in COUPLED_GROUPS and solver in NEVER_SEGREGATED + (COUPLED_SMOOTH_SOLVER_LABEL,
                                                                     COUPLED_SMOOTH_SOLVER)


def _accepts(kind, group, solver, precond) -> bool:
    """One matrix kind: v13 builds the solver and, when the solver reads one,
    the preconditioner (``precond`` None: the solver reads none)."""
    if kind == 'diagonal':
        return True
    if kind == 'mixed':
        return all(_accepts(k, group, solver, precond) for k in MATRIX_KINDS)
    if is_coupled_solver(group, solver):
        name = COUPLED_SMOOTH_SOLVER if solver == COUPLED_SMOOTH_SOLVER_LABEL else solver
        return (name in V13_COUPLED_SOLVERS[kind]
                and (precond is None or precond in V13_COUPLED_PRECONDITIONERS[kind]))
    return _v13.accepts(kind, solver, precond)  # T9-W1: the table's pair row (segregated solve)



def pair_kinds(group, solver, precond) -> tuple:
    """The matrix kinds of ``group`` for which OpenFOAM 13 runs the pair
    (``precond`` None when the writer stores no preconditioner for it)."""
    return tuple(k for k in group_matrix_kinds(group) if _accepts(k, group, solver, precond))


def _reads_preconditioner(group, solver) -> bool:
    return solver in SEGREGATED_KRYLOV and solver != COUPLED_SMOOTH_SOLVER_LABEL


def _registered_for(group, solver, precond) -> str:
    coupled = is_coupled_solver(group, solver)
    solvers = V13_COUPLED_SOLVERS if coupled else V13_SOLVERS
    preconds = V13_COUPLED_PRECONDITIONERS if coupled else V13_PRECONDITIONERS

    def kinds(table, name):
        got = [k for k in MATRIX_KINDS if name in table[k]]
        return ' and '.join(got) + ' matrices' if got else 'no matrix'

    table = 'the coupled (LduMatrix) tables' if coupled else 'the lduMatrix tables'
    return (f'{table} register {solver} for {kinds(solvers, solver)} and {precond} for '
            f'{kinds(preconds, precond)}, and this group solves '
            + ' or '.join({'mixed': 'symmetric and asymmetric equations under one entry'}.get(k, f'a {k} matrix')
                          for k in group_matrix_kinds(group)))


def pair_refusal(group, values):
    """(key, text) for a solver / preconditioner pair OpenFOAM 13 runs for no
    matrix this group can solve (the main pair; the final corrector's when its
    preconditioner is set, under its own solver or the main one), or None. The
    text says why and what is accepted."""
    solver, precond = _text(values, 'solver'), _text(values, 'preconditioner')
    pairs = [('preconditioner', solver, precond)]
    final_solver, final_precond = _text(values, 'final_solver'), _text(values, 'final_preconditioner')
    if final_precond and group not in ('age',) + tuple(NO_FINAL_GROUPS):
        pairs.append(('final_preconditioner', final_solver or solver, final_precond))
    for key, s, p in pairs:
        if not _reads_preconditioner(group, s) or not p:
            continue
        if pair_kinds(group, s, p):
            continue
        offer = choices(group)
        with_s = [q for q in offer['preconditioner'] if q and pair_kinds(group, s, q)]
        with_p = [t for t in offer['solver'] if _reads_preconditioner(group, t) and pair_kinds(group, t, p)]
        accepted = []
        if with_s:
            accepted.append(f'{", ".join(with_s)} under {s}')
        if with_p:
            accepted.append(f'{p} under {", ".join(with_p)}')
        return key, PAIR_REFUSED.format(group=group, solver=s, precond=p, why=_registered_for(group, s, p),
                                        accepted=' or '.join(accepted) or 'no offered pair')
    return None


def pair_refusals(groups: dict):
    """``pair_refusal`` over the changed groups in the dialog's order:
    (group, key, text) of the first, or None."""
    for group in GROUP_NAMES:
        if group in groups:
            got = pair_refusal(group, groups[group])
            if got:
                return (group,) + got
    return None


__all__ += ['V13_SOLVERS', 'V13_PRECONDITIONERS', 'V13_COUPLED_SOLVERS', 'V13_COUPLED_PRECONDITIONERS',
            'group_matrix_kinds', 'pair_kinds', 'pair_refusal', 'pair_refusals']



# ------------------------------------------------------------------ LS-1 / LS-2 (owner answers 2026-11-19)
# LS-1: the preconditioner combos offer only the names OpenFOAM 13 runs with the
# chosen solver for the group's matrix in this case. One rule,
# ``accepted_preconditioners``, is read by the dialog (it hides the other rows),
# by numerics.linear_solvers.get (``accepted``, ``accepted_pairs``) and by
# numerics.linear_solvers.set and OK (``pair_refusal`` with the case's kinds).
# LS-2: a stored pair the rule would hide is never converted: it loads as
# stored, is flagged, and is refused at OK, at project Save and at Run
# (``stored_pair_refusals``) until it is changed by hand.
def _alpha_case_kind(db, state=None):
    """The alpha matrix kind ``_restrict`` offers for: Semi-Implicit MULES makes
    the predictor asymmetric, Implicit Phase Pressure (multiphaseEuler) the
    pressure system symmetric; None when neither decides it."""
    mules, ipp = state if state is not None else (_mp_true(db, _MULES), _mp_true(db, _IPP))
    if mules and _stationary_phase_drops_mules(db):
        mules = False
    if mules:
        return 'asymmetric'
    if ipp and _is_multiphase_euler():
        return 'symmetric'
    return None


def case_matrix_kinds(db, group, state=None) -> tuple:
    """The matrix kinds the group is solved as in this case: the group's own
    (``group_matrix_kinds``) when the equation fixes it, else the kind the case
    decides (``fv_solution.linear_solver_matrix_kinds``, the cloud packing
    system, the alpha MULES / phase-pressure state), else both kinds."""
    base = group_matrix_kinds(group)
    if base != MATRIX_KINDS:
        return base
    kind = None
    try:
        if group == 'alpha':
            kind = _alpha_case_kind(db, state)
        elif group == 'cloudAlpha':
            kind = follow_case_kind(group)
        else:
            from foamflow.openfoam.system.fv_solution import linear_solver_matrix_kinds
            kind = linear_solver_matrix_kinds().get(group)
    except Exception:
        kind = None
    return (kind,) if kind in MATRIX_KINDS else MATRIX_KINDS


def accepted_preconditioners(group, solver, kinds=None, key='preconditioner'):
    """The names of the ``key`` combo (``preconditioner`` or
    ``final_preconditioner``) OpenFOAM 13 runs with ``solver`` for a matrix of
    ``kinds`` (default: every kind the group can be solved as), in the combo's
    order; '' (the final corrector keeps the main preconditioner) is always
    accepted. None when the solver reads no preconditioner (the combo is not
    shown and nothing is filtered)."""
    if not _reads_preconditioner(group, solver):
        return None
    kinds = tuple(kinds) if kinds else group_matrix_kinds(group)
    names = choices(group).get(key, [])
    return [q for q in names if q == '' or any(_accepts(k, group, solver, q) for k in kinds)]


def accepted_pairs(group, kinds=None) -> dict:
    """{solver: [accepted preconditioners]} for every offered solver that reads
    a preconditioner (``accepted_preconditioners``)."""
    out = {}
    for solver in choices(group)['solver']:
        names = accepted_preconditioners(group, solver, kinds)
        if names is not None:
            out[solver] = names
    return out


def _final_solver_of(values) -> str:
    return _text(values, 'final_solver') or _text(values, 'solver')


def pair_refusal(group, values, kinds=None):  # noqa: F811 -- LS-1: the case's kinds
    """(key, text) for a solver / preconditioner pair OpenFOAM 13 runs for no
    matrix of ``kinds`` (default: every kind the group can be solved as): the
    main pair, then the final corrector's when its preconditioner is set, under
    its own solver or the main one. None when both are accepted."""
    kinds = tuple(kinds) if kinds else group_matrix_kinds(group)
    pairs = [('preconditioner', _text(values, 'solver'), _text(values, 'preconditioner'))]
    final_precond = _text(values, 'final_preconditioner')
    if final_precond and group not in ('age',) + tuple(NO_FINAL_GROUPS):
        pairs.append(('final_preconditioner', _final_solver_of(values), final_precond))
    for key, s, p in pairs:
        accepted = accepted_preconditioners(group, s, kinds)
        if accepted is None or not p or p in accepted:
            continue
        offer = choices(group)
        with_s = [q for q in accepted if q]
        with_p = [t for t in offer['solver'] if p in (accepted_preconditioners(group, t, kinds) or [])]
        offer_text = []
        if with_s:
            offer_text.append(f'{", ".join(with_s)} under {s}')
        if with_p:
            offer_text.append(f'{p} under {", ".join(with_p)}')
        why = _registered_for(group, s, p)
        if kinds != group_matrix_kinds(group):
            why += ', solved in this case as ' + ' or '.join(f'a {k} matrix' for k in kinds)
        return key, PAIR_REFUSED.format(group=group, solver=s, precond=p, why=why,
                                        accepted=' or '.join(offer_text) or 'no offered pair')
    return None


def pair_refusals(groups: dict, kinds: dict = None):  # noqa: F811 -- LS-1: the case's kinds
    """``pair_refusal`` over ``groups`` (group -> values) in the dialog's order,
    each with its kinds from ``kinds`` (group -> kinds; default: the group's
    own): (group, key, text) of the first, or None."""
    for group in GROUP_NAMES:
        if group in groups:
            got = pair_refusal(group, groups[group], (kinds or {}).get(group))
            if got:
                return (group,) + got
    return None


def move_target(group, key, solver, current, kinds=None):
    """Where a user's solver change moves a ``key`` preconditioner the new
    solver does not run with for ``kinds``: the kind's Krylov default, the
    writer's Krylov default (a GAMG preconditioner dict), else the first
    accepted; '' for the final one. None when ``current`` stays."""
    accepted = accepted_preconditioners(group, solver, kinds, key)
    if accepted is None or not current or current in accepted:
        return None
    if key == 'final_preconditioner':
        return ''
    kinds = tuple(kinds) if kinds else group_matrix_kinds(group)
    targets = []
    if len(kinds) == 1:
        targets.append({'symmetric': 'DIC', 'asymmetric': 'DILU'}.get(kinds[0]))
    targets.append(krylov_default(group, solver))
    for target in targets:
        name = target['preconditioner'] if isinstance(target, dict) else target
        if name and name in accepted:
            return target
    named = [q for q in accepted if q]
    return named[0] if named else None


def _move_to_accepted(w, key, solver):
    target = move_target(w.group, key, solver, w.values[key], getattr(w, 'case_kinds', None))
    if target is None:
        return
    if key == 'preconditioner':
        w._set_precond(target)
    else:
        w.set(key, target)


def refilter(w):
    """Re-apply the accepted preconditioners after a user's solver change."""
    _move_to_accepted(w, 'preconditioner', w.values['solver'])
    if w.group not in ('age',) + tuple(NO_FINAL_GROUPS):
        _move_to_accepted(w, 'final_preconditioner', _final_solver_of(w.values))


_Group_solver_changed_converting = _Group.solver_changed


def _solver_changed_keeping_stored(self):
    """LS-2: while a group loads, the stored preconditioner is kept as stored
    (the coupled solvers' DILU conversion is no longer applied to it); a user's
    solver change re-filters (LS-1)."""
    if self.loading:
        return
    _Group_solver_changed_converting(self)
    refilter(self)


_solver_changed_keeping_stored.__wrapped__ = _Group_solver_changed_converting
_Group.solver_changed = _solver_changed_keeping_stored

_Group_set_before_final_filter = _Group.set


def _set_refiltering_final(self, key, text) -> bool:
    out = _Group_set_before_final_filter(self, key, text)
    if out and key == 'final_solver' and not self.loading and self.group not in ('age',) + tuple(NO_FINAL_GROUPS):
        _move_to_accepted(self, 'final_preconditioner', _final_solver_of(self.values))
    return out


_set_refiltering_final.__wrapped__ = _Group_set_before_final_filter
_Group.set = _set_refiltering_final

_opened_before_case_kinds = opened


def opened(db, group, defaults=None, state=None) -> _Group:  # noqa: F811 -- LS-1 / LS-2
    """A group as the dialog opens it, with the case's matrix kinds
    (``case_kinds``) and its pair the filter would hide (``refused``: key ->
    text; shown and flagged, refused at OK)."""
    w = _opened_before_case_kinds(db, group, defaults, state)
    w.case_kinds = case_matrix_kinds(db, group, state)
    got = pair_refusal(group, w.values, w.case_kinds)
    w.refused = {got[0]: got[1]} if got else {}
    return w


def _is_stored(db, group) -> bool:
    try:
        return bool(db.exists(xpath(group)))
    except Exception:
        return False


def ok_pair_refusal(opened_groups: dict, stored: dict):
    """OK's pair check (the dialog's and numerics.linear_solvers.set's): every
    group OK writes or the store holds, with its case kinds. ``opened_groups``:
    group -> (values, kinds, changed); ``stored``: group -> bool. (group, key,
    text) of the first refused, or None."""
    values = {g: v for g, (v, _k, ch) in opened_groups.items() if ch or stored.get(g)}
    return pair_refusals(values, {g: k for g, (_v, k, _c) in opened_groups.items()})


def stored_pair_refusals(db, state=None) -> list:
    """(group, key, text) of every stored group whose pair, as the dialog opens
    it, OpenFOAM 13 does not run in this case (LS-2: flagged when a project
    opens, refused at project Save and at Run)."""
    if not db.exists(PARENT):
        return []
    defaults = None
    out = []
    for group in GROUP_NAMES:
        if not _is_stored(db, group):
            continue
        if defaults is None:
            defaults = writer_defaults()
        w = opened(db, group, defaults, state)
        for key, text in w.refused.items():
            out.append((group, key, text))
    return out


STORED_PAIR_NOTICE = ('This project stores a linear solver and preconditioner pair OpenFOAM 13 does not run. '
                      'It is kept as stored; Save and Run refuse it until it is changed in Numerical Conditions '
                      '> Linear Solvers.')

_describe_before_accepted = describe


def describe(db, w, label=None) -> dict:  # noqa: F811 -- LS-1: the accepted pairs
    out = _describe_before_accepted(db, w, label)
    kinds = getattr(w, 'case_kinds', None) or case_matrix_kinds(db, w.group)
    out['matrix_kinds'] = list(kinds)
    out['accepted'] = {'preconditioner': accepted_preconditioners(w.group, w.values['solver'], kinds),
                       'final_preconditioner': accepted_preconditioners(
                           w.group, _final_solver_of(w.values), kinds, 'final_preconditioner')}
    out['accepted_pairs'] = accepted_pairs(w.group, kinds)
    got = pair_refusal(w.group, w.values, kinds)
    out['refused'] = {got[0]: got[1]} if got else {}
    return out


__all__ += ['case_matrix_kinds', 'accepted_preconditioners', 'accepted_pairs', 'move_target', 'refilter',
            'ok_pair_refusal', 'stored_pair_refusals', 'STORED_PAIR_NOTICE']


# ------------------------------------------------------------------ LS-3 (owner answer 2026-11-19)
# The writer no longer rewrites a stored symmetric-only name (DIC, FDIC,
# DICGaussSeidel) on the momentum, turbulence or scalar group, whose every
# equation is convective, hence an asymmetric matrix (fv_solution
# ``_asymmetric_safe`` returns the stored name). The name is loaded as stored
# (the combos never offer it there, so the stored one is added to the group's
# names), flagged, and refused at OK, at Save / Save As and at Run, by the
# LS-2 mechanism, until it is changed by hand.
KEPT_AS_STORED_GROUPS = ASYMMETRIC_GROUPS
KEPT_AS_STORED_KEYS = ('preconditioner', 'smoother', 'precondSmoother')
_SMOOTHER_ROLES = {'smoother': 'smoother', 'precondSmoother': 'GAMG preconditioner smoother'}
SMOOTHER_REFUSED = ('{group}: the {name} {role} never runs in OpenFOAM 13: the lduMatrix tables register {name} '
                    'for symmetric matrices only, and this group solves {kinds}. It is accepted with {accepted}.')


KEPT_NAME_REASON = ('Not offered for this group: OpenFOAM 13 registers {name} for symmetric matrices only, and '
                    'every equation of this group is convective (an asymmetric matrix). Kept as stored; change it.')


def kept_as_stored(group, key, name) -> bool:
    """A stored ``key`` name the combos do not offer on ``group`` that is kept
    as stored (and refused) instead of being rewritten."""
    return group in KEPT_AS_STORED_GROUPS and key in KEPT_AS_STORED_KEYS and name in SYMMETRIC_ONLY_TYPE_NAMES


_load_before_kept_names = _load


def _load(db, group, defaults) -> _Group:  # noqa: F811 -- LS-3: a stored symmetric-only name kept
    w = _load_before_kept_names(db, group, defaults)
    base = xpath(group)
    for key in KEPT_AS_STORED_KEYS:
        stored = _stored(db, f'{base}/{COMBO_KEYS[key]}')
        if not kept_as_stored(group, key, stored):
            continue
        if stored not in w.choices[key]:
            w.choices[key] = list(w.choices[key]) + [stored]
        w.disabled.setdefault(key, {})[stored] = KEPT_NAME_REASON.format(name=stored)
        w.values[key] = stored
    return w


def _smoother_read(group, values, key) -> bool:
    """v13 reads the ``key`` smoother: a segregated GAMG or smoothSolver
    solve's own, or the GAMG preconditioner's under a Krylov solver."""
    solver = _text(values, 'solver')
    if is_coupled_solver(group, solver):
        return False
    if key == 'smoother':
        return solver in ('GAMG', 'smoothSolver')
    return _reads_preconditioner(group, solver) and _text(values, 'preconditioner') == 'GAMG'


def smoother_refusals(group, values, kinds=None) -> list:
    """(key, text) for each smoother v13 reads that is registered for
    symmetric matrices only while the group is solved as no symmetric matrix
    (the kept-as-stored names; LS-3)."""
    if group not in KEPT_AS_STORED_GROUPS:
        return []
    kinds = tuple(kinds) if kinds else group_matrix_kinds(group)
    if 'symmetric' in kinds:
        return []
    out = []
    for key, role in _SMOOTHER_ROLES.items():
        name = _text(values, key)
        if name not in SYMMETRIC_ONLY_TYPE_NAMES or not _smoother_read(group, values, key):
            continue
        accepted = [n for n in choices(group)[key] if n]
        out.append((key, SMOOTHER_REFUSED.format(group=group, name=name, role=role,
                                                 kinds=' or '.join(f'a {k} matrix' for k in kinds),
                                                 accepted=', '.join(accepted) or 'no offered name')))
    return out


_pair_refusal_before_smoothers = pair_refusal


def pair_refusal(group, values, kinds=None):  # noqa: F811 -- LS-3: the kept smoothers too
    """``pair_refusal`` (the solver / preconditioner pairs), then the first
    ``smoother_refusals`` entry."""
    got = _pair_refusal_before_smoothers(group, values, kinds)
    if got:
        return got
    more = smoother_refusals(group, values, kinds)
    return more[0] if more else None


pair_refusal.__wrapped__ = _pair_refusal_before_smoothers
STORED_PAIR_NOTICE = ('This project stores a linear solver, preconditioner or smoother OpenFOAM 13 does not run. '
                      'It is kept as stored; Save, Save As and Run refuse it until it is changed in Numerical '
                      'Conditions > Linear Solvers.')

__all__ += ['KEPT_AS_STORED_GROUPS', 'kept_as_stored', 'smoother_refusals', 'SMOOTHER_REFUSED']


# ------------------------------------------------------------------ LS-4 (2026-11-19): the final corrector's names
# A stored final solver, final preconditioner or final smoother the group's
# combo does not offer (and no legacy name maps) used to be dropped on load: the
# combo showed its default and OK overwrote the stored name with no message,
# while the writer wrote the stored name to <field>Final (OpenFOAM 13 then
# stops at the final corrector when it does not run it). It is now loaded as
# stored, shown and, when v13 does not run it for the group's matrix, flagged
# and refused at OK, numerics.linear_solvers.set, Save, Save As and Run (the
# LS-2 / LS-3 mechanism) until it is changed by hand. Groups without final rows
# (age, Phi) are not concerned.
FINAL_KEPT_KEYS = ('final_solver', 'final_preconditioner', 'final_smoother')
#: lduMatrix smoothers by the table that registers them (src/OpenFOAM/matrices/lduMatrix/smoothers)
V13_SMOOTHERS = {k: _v13.registered('smoother', k) for k in _v13.MATRIX_KINDS}  # T9-W1: from the v13
#   support table (smoother:<kind>:GAMG|smoothSolver/<name> rows, each cited to the lduMatrix
#   smoother table of that kind); FoamFlow keeps no list of its own
#
FINAL_KEPT_REASON = ('Not offered for this group\'s final corrector; kept as stored from the project. '
                     'Change it to one of the offered names.')
FINAL_REFUSED = ('{group}: the final corrector\'s {role} {name} never runs in OpenFOAM 13: the lduMatrix tables '
                 'register {name} for {registered}, and this group solves {kinds}. It is accepted with {accepted}.')
_FINAL_ROLES = {'final_solver': 'solver', 'final_smoother': 'smoother'}


def _final_loadable(group, key, name) -> bool:
    offer = choices(group)[key]
    if name in offer:
        return True
    if key == 'final_solver' and group in COUPLED_GROUPS and name == COUPLED_SMOOTH_SOLVER:
        return True                                   # shown as the coupled smooth solver's label
    try:
        new = _legacy_replacement(group, COMBO_KEYS[key], name, None)
    except Exception:
        new = None
    return new is not None and new in offer


def final_kept(group, key, name) -> bool:
    """A stored final-corrector name the combo cannot load, kept as stored."""
    return (bool(name) and key in FINAL_KEPT_KEYS and group not in FINAL_HIDDEN_GROUPS
            and not _final_loadable(group, key, name))


_kept_as_stored_before_finals = kept_as_stored


def kept_as_stored(group, key, name) -> bool:  # noqa: F811 -- LS-4: the final corrector's names too
    return _kept_as_stored_before_finals(group, key, name) or final_kept(group, key, name)


kept_as_stored.__wrapped__ = _kept_as_stored_before_finals
_load_before_final_names = _load


def _load(db, group, defaults) -> _Group:  # noqa: F811 -- LS-4: a stored final name kept
    w = _load_before_final_names(db, group, defaults)
    base = xpath(group)
    for key in FINAL_KEPT_KEYS:
        stored = _stored(db, f'{base}/{COMBO_KEYS[key]}')
        if not final_kept(group, key, stored):
            continue
        if stored not in w.choices[key]:
            w.choices[key] = list(w.choices[key]) + [stored]
        w.disabled.setdefault(key, {})[stored] = FINAL_KEPT_REASON
        w.values[key] = stored
    return w


def _expand(kinds) -> tuple:
    out = []
    for k in kinds:
        out.extend(MATRIX_KINDS if k == 'mixed' else (k,))
    return tuple(out)


def _registered(table, name) -> str:
    got = [k for k in MATRIX_KINDS if name in table[k]]
    return ' and '.join(got) + ' matrices' if got else 'no matrix'


def _kinds_text(kinds) -> str:
    if 'mixed' in kinds:
        return 'symmetric and asymmetric equations under one entry'
    return ' or '.join(f'a {k} matrix' for k in kinds)


def final_refusals(group, values, kinds=None) -> list:
    """(key, text) for a kept final solver or final smoother (one the combo
    does not offer) that v13 reads and runs for no matrix of ``kinds``. A kept
    final preconditioner is refused by the pair rule (``pair_refusal``)."""
    if group in FINAL_HIDDEN_GROUPS:
        return []
    kinds = tuple(kinds) if kinds else group_matrix_kinds(group)
    if 'diagonal' in kinds:
        return []
    offer = choices(group)
    out = []
    solver = _text(values, 'final_solver')
    if solver and not _final_loadable(group, 'final_solver', solver) \
            and not any(_accepts(k, group, solver, None) for k in kinds):
        accepted = [n for n in offer['final_solver'] if n and any(_accepts(k, group, n, None) for k in kinds)]
        out.append(('final_solver', FINAL_REFUSED.format(
            group=group, role='solver', name=solver, registered=_registered(V13_SOLVERS, solver),
            kinds=_kinds_text(kinds), accepted=', '.join(accepted) or 'none')))
    smoother = _text(values, 'final_smoother')
    final_solver = _final_solver_of(values)
    if (smoother and not _final_loadable(group, 'final_smoother', smoother)
            and final_solver in ('GAMG', 'smoothSolver') and not is_coupled_solver(group, final_solver)):
        need = _expand(kinds)
        ok = (all if 'mixed' in kinds else any)(smoother in V13_SMOOTHERS[k] for k in need)
        if not ok:
            accepted = [n for n in offer['final_smoother']
                        if n and (all if 'mixed' in kinds else any)(n in V13_SMOOTHERS[k] for k in need)]
            out.append(('final_smoother', FINAL_REFUSED.format(
                group=group, role='smoother', name=smoother, registered=_registered(V13_SMOOTHERS, smoother),
                kinds=_kinds_text(kinds),
                accepted=', '.join(accepted) or 'none')))
    return out


_pair_refusal_before_finals = pair_refusal


def pair_refusal(group, values, kinds=None):  # noqa: F811 -- LS-4: the kept final names too
    got = _pair_refusal_before_finals(group, values, kinds)
    if got:
        return got
    more = final_refusals(group, values, kinds)
    return more[0] if more else None


pair_refusal.__wrapped__ = _pair_refusal_before_finals
__all__ += ['FINAL_KEPT_KEYS', 'V13_SMOOTHERS', 'final_kept', 'final_refusals']

_opened_before_kept_reasons = opened


def opened(db, group, defaults=None, state=None) -> _Group:  # noqa: F811 -- LS-3 / LS-4
    """``opened``; a kept stored name keeps its disabled reason after the
    case's offer (``_apply_offer`` re-derives the disabled names of the kind
    combos)."""
    w = _opened_before_kept_reasons(db, group, defaults, state)
    for key in KEPT_AS_STORED_KEYS + FINAL_KEPT_KEYS:
        name = w.values.get(key)
        if name and name not in choices(group)[key] and kept_as_stored(group, key, name):
            reason = FINAL_KEPT_REASON if key in FINAL_KEPT_KEYS else KEPT_NAME_REASON.format(name=name)
            w.disabled.setdefault(key, {}).setdefault(name, reason)
    return w


opened.__wrapped__ = _opened_before_kept_reasons


# ------------------------------------------------------------------ LS-5 (2026-11-19)
# (1) DILUGaussSeidel is offered as a smoother (base, GAMG preconditioner, final)
# wherever DILU is: OpenFOAM 13 registers it for asymmetric matrices only
# (src/OpenFOAM/matrices/lduMatrix/smoothers/DILUGaussSeidel/DILUGaussSeidelSmoother.C:34-36,
# addasymMatrixConstructorToTable). ``offered`` drops it from the groups solved
# as symmetric matrices only (pcorr, the fixed symmetric kinds) and from the
# mixed shock entry; on a group whose kind the case decides, the case's table
# (ALPHA_ASYMMETRIC_ONLY) disables it for a symmetric matrix.
STEPE_SMOOTHERS = STEPE_SMOOTHERS + ('DILUGaussSeidel',)

# (2) The base solver, preconditioner, smoother and GAMG preconditioner smoother:
# a stored name the group's combo cannot load (not offered, not the coupled
# smooth solver's label, no legacy name maps it) used to be dropped on load (the
# combo showed its default, which OK then wrote over it) while the writer wrote
# the stored name. It is now loaded as stored and shown; when OpenFOAM 13 does
# not run it for the group's matrix it is flagged and refused at OK,
# numerics.linear_solvers.set, Save, Save As and Run (the LS-2 mechanism) until
# it is changed by hand. The LS-3 names (a symmetric-only name on a convective
# group) keep their own reason and refusal.
BASE_KEPT_KEYS = ('solver', 'preconditioner', 'smoother', 'precondSmoother')
_BASE_LEGACY_KEYS = ('solver', 'smoother', 'precondSmoother')
BASE_KEPT_REASON = ('Not offered for this group; kept as stored from the project. '
                    'Change it to one of the offered names.')
BASE_REFUSED = ('{group}: the {role} {name} never runs in OpenFOAM 13: the lduMatrix tables register {name} '
                'for {registered}, and this group solves {kinds}. It is accepted with {accepted}.')


def _base_loadable(group, key, name) -> bool:
    offer = choices(group)[key]
    if name in offer:
        return True
    if key == 'solver' and group in COUPLED_GROUPS and name == COUPLED_SMOOTH_SOLVER:
        return True                                   # shown as the coupled smooth solver's label
    if key not in _BASE_LEGACY_KEYS:
        return False
    try:
        new = _legacy_replacement(group, COMBO_KEYS[key], name, None)
    except Exception:
        new = None
    return new is not None and new in offer


def base_kept(group, key, name) -> bool:
    """A stored base name the combo cannot load, kept as stored (the LS-3
    names excepted: ``kept_as_stored`` keeps those with their own reason)."""
    return (bool(name) and key in BASE_KEPT_KEYS and not _base_loadable(group, key, name)
            and not _kept_as_stored_before_finals(group, key, name))


def _smoothers_run(name, kinds) -> bool:
    need = _expand(kinds)
    return (all if 'mixed' in kinds else any)(name in V13_SMOOTHERS[k] for k in need)


def base_refusals(group, values, kinds=None) -> list:
    """(key, text) for a kept base solver, smoother or GAMG preconditioner
    smoother (one the combo does not offer) that v13 reads and runs for no
    matrix of ``kinds``. A kept preconditioner is refused by the pair rule."""
    kinds = tuple(kinds) if kinds else group_matrix_kinds(group)
    if 'diagonal' in kinds:
        return []                                     # lduMatrixSolver.C:52: any name builds diagonalSolver
    offer = choices(group)
    out = []
    solver = _text(values, 'solver')
    if solver and base_kept(group, 'solver', solver) \
            and not any(_accepts(k, group, solver, None) for k in kinds):
        accepted = [n for n in offer['solver'] if n and any(_accepts(k, group, n, None) for k in kinds)]
        out.append(('solver', BASE_REFUSED.format(
            group=group, role='solver', name=solver, registered=_registered(V13_SOLVERS, solver),
            kinds=_kinds_text(kinds), accepted=', '.join(accepted) or 'none')))
    for key, role in _SMOOTHER_ROLES.items():
        name = _text(values, key)
        if not name or not base_kept(group, key, name) or not _smoother_read(group, values, key):
            continue
        if _smoothers_run(name, kinds):
            continue
        accepted = [n for n in offer[key] if n and _smoothers_run(n, kinds)]
        out.append((key, BASE_REFUSED.format(
            group=group, role=role, name=name, registered=_registered(V13_SMOOTHERS, name),
            kinds=_kinds_text(kinds), accepted=', '.join(accepted) or 'none')))
    return out


_load_before_base_names = _load


def _load(db, group, defaults) -> _Group:  # noqa: F811 -- LS-5: a stored base name kept; FF-0379
    """``_load``; a stored base name the combo cannot load is kept as stored.
    FF-0379: opening is not a change (the legacy names shown as the writer
    emits them, the processor agglomeration set after the base load): an
    untouched OK stores nothing."""
    w = _load_before_base_names(db, group, defaults)
    base = xpath(group)
    for key in BASE_KEPT_KEYS:
        stored = _stored(db, f'{base}/{COMBO_KEYS[key]}')
        if not base_kept(group, key, stored):
            continue
        if stored not in w.choices[key]:
            w.choices[key] = list(w.choices[key]) + [stored]
        w.disabled.setdefault(key, {})[stored] = BASE_KEPT_REASON
        w.values[key] = stored
    w.dirty = False
    return w


_load.__wrapped__ = _load_before_base_names
_apply_offer_marking_changed = _apply_offer


def _apply_offer(db, w, table, reason):  # noqa: F811 -- FF-0379: a move on open is not a change
    """``_apply_offer``; the moved name is shown as the writer emits it (its
    reported conversion), so the move no longer marks the group changed."""
    was = w.dirty
    _apply_offer_marking_changed(db, w, table, reason)
    w.dirty = was


_apply_offer.__wrapped__ = _apply_offer_marking_changed
_pair_refusal_before_base = pair_refusal


def pair_refusal(group, values, kinds=None):  # noqa: F811 -- LS-5: the kept base names too
    """A kept base solver first (its key is the solver), then the pairs, the
    LS-3 smoothers and the final names, then the kept base smoothers."""
    more = base_refusals(group, values, kinds)
    if more and more[0][0] == 'solver':
        return more[0]
    got = _pair_refusal_before_base(group, values, kinds)
    if got:
        return got
    return more[0] if more else None


pair_refusal.__wrapped__ = _pair_refusal_before_base
_opened_before_base_reasons = opened


def opened(db, group, defaults=None, state=None) -> _Group:  # noqa: F811 -- LS-5
    """``opened``; a kept base name keeps its disabled reason after the case's
    offer, which re-derives the kind combos' disabled names."""
    w = _opened_before_base_reasons(db, group, defaults, state)
    for key in BASE_KEPT_KEYS:
        name = w.values.get(key)
        if name and base_kept(group, key, name):
            w.disabled.setdefault(key, {}).setdefault(name, BASE_KEPT_REASON)
    return w


opened.__wrapped__ = _opened_before_base_reasons
__all__ += ['BASE_KEPT_KEYS', 'base_kept', 'base_refusals', 'BASE_REFUSED']


# LS-6 (2026-11-19): a GAMG preconditioner reads nCellsInCoarsestLevel,
# agglomerator and mergeLevels from its own dictionary as the GAMG solver does
# (GAMGPreconditioner.C:42-56 -> GAMGSolver.C:78 -> GAMGAgglomeration::New):
# nCellsInCoarsestLevel GAMGAgglomeration.C:243-245 (lookupOrDefault, 10),
# agglomerator GAMGAgglomeration.C:302 (lookupOrDefault, faceAreaPair; another
# name is "Unknown GAMGAgglomeration type", so the combo offers the registered
# three), mergeLevels pairGAMGAgglomeration.C:46 (lookupOrDefault, 1). They were
# offered and written for the GAMG solver only; OK now stores them for a Krylov
# solver with a GAMG preconditioner too (the writer puts them in the
# preconditioner dictionary). An empty box is not written: v13's default holds.
# cacheAgglomeration stays the solver's (the preconditioner's own is
# preconditionerCacheAgglomeration).
PRECOND_AGGLOMERATION_KEYS = ('nCellsInCoarsestLevel', 'agglomerator', 'mergeLevels')
GAMG_AGGLOMERATION_DEFAULTS = {'nCellsInCoarsestLevel': '10', 'agglomerator': 'faceAreaPair', 'mergeLevels': '1'}
_PRECOND_LEAVES = ('preconditionerSmoother', 'preconditionerTolerance', 'preconditionerRelTol')
_base_element_before_precond_agglomeration = _base_element


def _base_element(group, values):  # noqa: F811 -- LS-6: the GAMG preconditioner's agglomeration
    """``_base_element``; under a Krylov solver with a GAMG preconditioner the
    stored nCellsInCoarsestLevel, agglomerator and mergeLevels follow the
    preconditioner leaves (the schema's order)."""
    from lxml import etree
    el = _base_element_before_precond_agglomeration(group, values)
    if not (values.get('solver', '') in KRYLOV and values.get('preconditioner') == 'GAMG'):
        return el
    anchor = None
    for child in el:
        if etree.QName(child).localname in _PRECOND_LEAVES:
            anchor = child
    for key in reversed(PRECOND_AGGLOMERATION_KEYS):
        if not _text(values, key):
            continue
        leaf = etree.Element(f'{{{NS}}}{key}')
        leaf.text = _text(values, key)
        if anchor is not None:
            anchor.addnext(leaf)
        else:
            el.append(leaf)
    return el


_base_element.__wrapped__ = _base_element_before_precond_agglomeration

# mergeLevels 0 never runs: the pair agglomeration takes nPairLevels % mergeLevels_
# (pairGAMGAgglomerate.C:95), an integer division by zero. Only the pair
# agglomerators read it (faceAreaPair, algebraicPair: pairGAMGAgglomeration.C:46);
# dummy does not. Any other integer runs (a negative one behaves as its magnitude).
MERGE_LEVELS_ZERO = ('{group}: mergeLevels 0 never runs in OpenFOAM 13: the pair agglomeration divides the level '
                     'count by it (pairGAMGAgglomerate.C:95, nPairLevels % mergeLevels). Enter 1 (no levels merged, '
                     'the default) or more.')


def agglomeration_refusal(group, values):
    """(key, text) for a GAMG agglomeration value v13 refuses, or None."""
    if not _is_gamg(values) or (_text(values, 'agglomerator') or 'faceAreaPair') == 'dummy':
        return None
    text = _text(values, 'mergeLevels')
    try:
        zero = text != '' and int(text) == 0
    except ValueError:
        zero = False
    return ('mergeLevels', MERGE_LEVELS_ZERO.format(group=group)) if zero else None


_pair_refusal_before_agglomeration = pair_refusal


def pair_refusal(group, values, kinds=None):  # noqa: F811 -- LS-6: mergeLevels 0 too
    """``pair_refusal``, then a GAMG agglomeration value v13 refuses."""
    return _pair_refusal_before_agglomeration(group, values, kinds) or agglomeration_refusal(group, values)


pair_refusal.__wrapped__ = _pair_refusal_before_agglomeration
__all__ += ['PRECOND_AGGLOMERATION_KEYS', 'GAMG_AGGLOMERATION_DEFAULTS', 'agglomeration_refusal',
            'MERGE_LEVELS_ZERO']


# T9-W1: a refused pair's text also carries the v13 support table's reason and
# citation (the table row of the pair for the first kind that refuses it).
_pair_refusal_before_table = pair_refusal


def _table_reason(group, values, key, kinds) -> str:
    comp = _text(values, key)
    if not comp:
        return ''
    final = key.startswith('final_')
    if 'moother' in key:
        category = 'smoother'
        solver = 'GAMG' if key.endswith('precondSmoother') else (_final_solver_of(values) if final
                                                                 else _text(values, 'solver'))
    else:
        category, solver = 'preconditioner', _final_solver_of(values) if final else _text(values, 'solver')
    for kind in _expand(tuple(kinds) if kinds else group_matrix_kinds(group)):
        if kind in MATRIX_KINDS:
            reason = _v13.refusal_reason(kind, solver, comp, category)
            if reason:
                return reason
    return ''


def pair_refusal(group, values, kinds=None):  # noqa: F811 -- T9-W1: the table's reason too
    """``pair_refusal``, its text followed by the v13 support table's reason."""
    got = _pair_refusal_before_table(group, values, kinds)
    if not got:
        return got
    reason = _table_reason(group, values, got[0], kinds)
    return (got[0], f'{got[1]} v13 support table: {reason}') if reason and reason not in got[1] else got


pair_refusal.__wrapped__ = _pair_refusal_before_table

# FF-0766 / FF-0803 / FF-0780 (2026-11-30, owner rule: v13 is the source of bounds). Every number box of a
# group with its dialog label, its kind and its bound. v13 reads each as a plain scalar or label with no bound
# of its own: tolerance, relTol, minIter, maxIter (lduMatrixSolver.C:160-163, also for the GAMG
# preconditioner's own tolerance / relTol through GAMGSolver::readControls), nSweeps (smoothSolver.C:73; a
# negative value smooths -nSweeps times with no residual check, :87-108), nPreSweeps / nPostSweeps
# (GAMGSolver.C:298,305, readIfPresent), nVcycles (GAMGPreconditioner.C:77), nCellsInCoarsestLevel /
# mergeLevels (LS-7), nAgglomeratingCells (Q2 12-02: any label, procFacesGAMGProcAgglomeration.C:211,226). The
# operation checks each value here, so a refusal names the box and its bound (never the schema's raw text).
LABEL_MIN, LABEL_MAX = -2147483648, 2147483647
_SCALAR, _LABEL = 'scalar', 'label'
#: key -> (the dialog's label, kind, lowest accepted value)
NUMBER_BOUNDS = {
    'tolerance': ('Tolerance', _SCALAR, None), 'relTol': ('Relative Tolerance', _SCALAR, None),
    'minIter': ('Min Iterations', _LABEL, LABEL_MIN), 'maxIter': ('Max Iterations', _LABEL, LABEL_MIN),
    'precondTolerance': ('Preconditioner Tolerance', _SCALAR, None),
    'precondRelTol': ('Preconditioner Relative Tolerance', _SCALAR, None),
    'nCellsInCoarsestLevel': ('nCells in Coarsest Level', _LABEL, LABEL_MIN),
    'mergeLevels': ('Merge Levels', _LABEL, LABEL_MIN),
    'nSweeps': ('nSweeps (smoothSolver)', _LABEL, LABEL_MIN), 'nPreSweeps': ('nPreSweeps (GAMG)', _LABEL, LABEL_MIN),
    'nPostSweeps': ('nPostSweeps (GAMG)', _LABEL, LABEL_MIN), 'nVcycles': ('nVcycles (GAMG)', _LABEL, LABEL_MIN),
    'final_tolerance': ('Final Tolerance', _SCALAR, None), 'final_relTol': ('Final Relative Tolerance', _SCALAR, None),
    'final_maxIter': ('Final Max Iterations', _LABEL, LABEL_MIN),
    'final_preconditionerTolerance': ('Final Preconditioner Tolerance', _SCALAR, None),
    'final_nPreSweeps': ('Final nPreSweeps', _LABEL, LABEL_MIN), 'final_nVcycles': ('Final nVcycles', _LABEL, LABEL_MIN),
    'nAgglomeratingCells': ('nAgglomeratingCells', _LABEL, LABEL_MIN),
}


def number_refusal(key, text) -> str:
    """Why ``text`` cannot be stored in the number box ``key`` (empty: it can). An empty text is not written
    (the v13 default applies)."""
    bound = NUMBER_BOUNDS.get(key)
    if bound is None or str(text).strip() == '':
        return ''
    label, kind, low = bound
    value = _parsed(kind, text)
    if value is None:
        if kind == _SCALAR:
            return f'{label} must be a finite number (e.g. 1e-6); leave it empty for the OpenFOAM 13 default.'
        return (f'{label} must be a whole number from {low} to {LABEL_MAX} (an OpenFOAM label); leave it empty '
                f'for the OpenFOAM 13 default.')
    if kind == _LABEL and not low <= value <= LABEL_MAX:
        return f'{label} must be a whole number from {low} to {LABEL_MAX} (an OpenFOAM label); {text} is outside it.'
    return ''


def _parsed(kind, text):
    from foamflow.coredb.coredb import _xsdDouble, _xsdInteger
    try:
        text = str(text).strip()  # the schema's whitespace facet collapses ' 1e-7 ' to '1e-7' (it is stored)
        return _xsdDouble(text) if kind == _SCALAR else _xsdInteger(text)
    except (ValueError, OverflowError):
        return None


def number_refusal_code(key, text) -> str:
    """The field code of ``number_refusal``: not_a_number / not_an_integer for a text that is not the box's
    kind, out_of_range for one outside its bound."""
    kind = NUMBER_BOUNDS[key][1]
    if _parsed(kind, text) is not None:
        return 'out_of_range'
    return 'not_a_number' if kind == _SCALAR or _parsed(_SCALAR, text) is None else 'not_an_integer'


__all__ += ['LABEL_MIN', 'LABEL_MAX', 'NUMBER_BOUNDS', 'number_refusal', 'number_refusal_code']


def _mp_true(db, leaf) -> bool:
    """MRMP lane Z: a multiphase numerics switch of the region the numerics page edits
    (RegionDB.multiphaseNumericsXPath(conditions_rules.mp_region(db)), system/<region>/fvSolution)."""
    from foamflow.coredb.region_db import RegionDB
    from .conditions_rules import mp_region
    return _db_true(db, RegionDB.multiphaseNumericsXPath(mp_region(db)) + '/' + leaf)


# GW.7 n1 (2026-12-10): the solvers a region states itself are judged too, for that region's matrices.
_stored_pair_refusals_of_the_case = stored_pair_refusals


def stored_pair_refusals(db, state=None) -> list:  # noqa: F811
    """... plus the groups the regions of a multi-region case state (the text names the region)."""
    from .region_linear_solver_rules import stored_pair_refusals as of_the_regions
    return _stored_pair_refusals_of_the_case(db, state) + of_the_regions(db)
