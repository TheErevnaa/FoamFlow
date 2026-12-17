# -*- coding: utf-8 -*-
"""FF-0769: the stress-analysis numerics of one structural region (Numerical Conditions, region selector).

solidDisplacement reads its controls from the region's own system/<region>/fvSolution PIMPLE dict
(solidDisplacement.C:58-61): nCorrectors (default 1), D (the corrector tolerance, default 0), compactNormalStress
(lookup, no default) and accelerationFactor (default 1). foamMultiRun gates the region's steps with the frozen-stage
switches of fluidSolutionControl (default true): D is solved only under pimple.flow() (foamMultiRun.C:204-206), the
energy equation only under thermophysics() (:195-197), fvModels only under models() (:148). solidDisplacement runs
its energy equation only with thermal stress on (solidDisplacement.C:169-175), so thermophysics is offered only then.

``numerics.structural_region.get``  {region, values, offered}
``numerics.structural_region.set``  {region, written}; nothing is written on a refusal.
"""
from __future__ import annotations

from ..errors import FieldError, ValidationFailed

NUMBER_KEYS = ('correctors', 'correctorTolerance', 'accelerationFactor')
SWITCH_KEYS = ('flow', 'models', 'thermophysics')
CASE_KEYS = ('d2dt2Scheme', 'linearSolverD')    # absent / None = the case value (A1 e5548614)
# FF-1114c: the region's run stop, PIMPLE residualControl D (pimpleMultiRegionControl.C:248-262); '' = none
RUN_STOP_KEYS = ('residualControlD',)
KEYS = ('compactNormalStress',) + NUMBER_KEYS + SWITCH_KEYS + CASE_KEYS + RUN_STOP_KEYS
D2DT2_SCHEMES = ('Euler', 'steadyState')
TRISTATE = ('default', 'yes', 'no')
LABELS = {'compactNormalStress': 'Compact Normal Stress', 'correctors': 'Correctors',
          'correctorTolerance': 'Corrector Tolerance (D)', 'accelerationFactor': 'Acceleration Factor',
          'flow': 'Flow', 'models': 'Models', 'thermophysics': 'Thermophysics', 'd2dt2Scheme': 'd2dt2 Scheme',
          'linearSolverD': 'D Linear Solver', 'residualControlD': 'Run-Stop Residual (D)'}
SWITCH_GATES = ('D is solved only under pimple.flow() (foamMultiRun.C:204-206), energy only under thermophysics() '
                '(:195-197), fvModels only under models() (:148)')
THERMOPHYSICS_TEXT = ('Thermophysics is read only when thermal stress is on: solidDisplacement solves its energy '
                      'equation only then (solidDisplacement.C:169-175).')


def not_structural_text(rname, module) -> str:
    return f'Region "{rname}" runs {module}, which does not read the stress-analysis controls.'


def _refuse(field, message, code='not_applicable', reason='region_refused'):
    raise ValidationFailed(message, errors=[FieldError(field, code, message, reason=reason)])


def _require_structural(db, rname):
    from foamflow.coredb.region_solver_rule import region_solver_module
    from foamflow.coredb.structural_db import StructuralDB
    from ..models.structural_region import SINGLE_REGION_TEXT, unknown_region_text
    if len(db.getRegions()) < 2:
        _refuse('region', SINGLE_REGION_TEXT, reason='single_region')
    if rname not in db.getRegions():
        _refuse('region', unknown_region_text(rname), code='not_a_choice', reason='unknown_region')
    if not StructuralDB.isStructuralRegion(rname, db):
        _refuse('region', not_structural_text(rname, region_solver_module(rname, db)), reason='not_structural')


def _values(db, rname) -> dict:
    from foamflow.coredb.structural_db import StructuralDB
    n = StructuralDB.regionNumerics(rname, db)
    out = {'compactNormalStress': str(n['compactNormalStress']).strip().lower() in ('true', 'yes')}
    for k in NUMBER_KEYS:
        out[k] = str(n[k])
    for k in SWITCH_KEYS:
        out[k] = n[k] if n[k] in ('yes', 'no') else 'default'
    out['d2dt2Scheme'] = n.get('d2dt2Scheme')
    out['linearSolverD'] = n.get('linearSolverD')
    out['residualControlD'] = n.get('residualControlD') or ''
    return out


def _case_values(db) -> dict:
    """What a region without its own d2dt2Scheme / linearSolverD writes: the case d2dt2Schemes default (Euler when
    transient, else steadyState; fv_schemes.py) and the case D group (/numericalConditions/linearSolvers/D, None =
    the writer's default entry)."""
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.coredb.structural_db import _children
    return {'d2dt2Scheme': 'Euler' if GeneralDB.isTimeTransient() else 'steadyState',
            'linearSolverD': _children(db, '/numericalConditions/linearSolvers/D') or None}


def _offered(db, rname) -> dict:
    from foamflow.coredb.structural_db import StructuralDB
    out = {k: True for k in KEYS}
    out['thermophysics'] = bool(StructuralDB.isThermalStressEnabled(rname, db))
    return out


def get(region: str) -> dict:
    from ..transaction import require_case
    db = require_case()
    _require_structural(db, region)
    return {'region': region, 'values': _values(db, region), 'offered': _offered(db, region),
            'case': _case_values(db)}


def _number(key, value):
    """The stored text of a number row, or a FieldError. Bounds are v13's own reads: nCorrectors is an int (the
    loop runs at least once, so 1 or more), D a residual tolerance (0 or more), accelerationFactor a scalar."""
    label = LABELS[key]
    if isinstance(value, bool):
        return FieldError(key, 'wrong_type', f'{label} must be a number.')
    text = str(value).strip()
    if key == 'correctors':
        try:
            n = int(text)
        except ValueError:
            return FieldError(key, 'not_a_number', f'{label} must be a whole number.')
        if n < 1:
            return FieldError(key, 'out_of_range', f'{label} must be 1 or more.')
        return str(n)
    try:
        x = float(text)
    except ValueError:
        return FieldError(key, 'not_a_number', f'{label} must be a number.')
    if key == 'correctorTolerance' and x < 0:
        return FieldError(key, 'out_of_range', f'{label} must be 0 or more.')
    return text


def run_stop_residual_error(key, value):
    """FF-1114c: the stored text of the run-stop D residual ('' = none), or a FieldError. v13 reads it as an
    absolute residual (singleRegionConvergenceControl.C:62-75); 0 can never be met, so 0 or empty writes none."""
    import math
    label = LABELS.get(key, key)
    if value is None:
        return ''
    if isinstance(value, bool):
        return FieldError(key, 'wrong_type', f'{label} must be a number, or empty for no run stop on D.')
    text = str(value).strip()
    if not text:
        return ''
    try:
        x = float(text)
    except ValueError:
        return FieldError(key, 'not_a_number', f'{label} must be a number, or empty for no run stop on D.')
    if not math.isfinite(x) or x < 0:
        return FieldError(key, 'out_of_range', f'{label} must be 0 or more (0 or empty: no run stop on D).')
    return text


def set_values(region: str, values: dict) -> dict:
    from foamflow.coredb import coredb
    from foamflow.coredb.structural_db import StructuralDB
    db = coredb.CoreDB()
    _require_structural(db, region)
    values = dict(values or {})
    errors, out = [], {}
    for key, value in values.items():
        if key not in KEYS:
            errors.append(FieldError(key, 'unknown_field', f'{key} is not a stress-analysis control '
                                                           f'(one of {", ".join(KEYS)})'))
        elif key == 'compactNormalStress':
            if isinstance(value, bool):
                out[key] = value
            elif str(value).strip().lower() in ('true', 'false', 'yes', 'no'):
                out[key] = str(value).strip().lower() in ('true', 'yes')
            else:
                errors.append(FieldError(key, 'wrong_type', 'Compact Normal Stress is true or false.'))
        elif key == 'd2dt2Scheme':
            if value in (None, '', 'default'):
                out[key] = None
            elif value in D2DT2_SCHEMES:
                out[key] = value
            else:
                errors.append(FieldError(key, 'not_a_choice', f'd2dt2 Scheme is one of {", ".join(D2DT2_SCHEMES)} '
                                         '(the d2dt2Schemes default solidDisplacement reads), or default for the '
                                         'case value.', choices=list(D2DT2_SCHEMES)))
        elif key == 'linearSolverD':
            got = linear_solver_d_errors(value)
            if got:
                errors.extend(got)
            else:
                out[key] = _clean_solver(value)
        elif key == 'residualControlD':
            got = run_stop_residual_error(key, value)
            if isinstance(got, FieldError):
                errors.append(got)
            else:
                out[key] = got
        elif key in NUMBER_KEYS:
            got = _number(key, value)
            if isinstance(got, FieldError):
                errors.append(got)
            else:
                out[key] = got
        else:
            if isinstance(value, bool):
                value = 'yes' if value else 'no'
            value = 'default' if value is None else str(value)
            if value not in TRISTATE:
                errors.append(FieldError(key, 'not_a_choice', f'{LABELS[key]} is one of {", ".join(TRISTATE)}'))
            elif key == 'thermophysics' and value != 'default' and not StructuralDB.isThermalStressEnabled(region, db):
                errors.append(FieldError(key, 'not_applicable', THERMOPHYSICS_TEXT, reason='thermal_stress_off'))
            else:
                out[key] = value
    if errors:
        raise ValidationFailed('; '.join(e['message'] for e in errors), errors=errors)
    before = _values(db, region)
    if out:
        try:
            StructuralDB.setRegionNumerics(db, region, **out)
        except (KeyError, ValueError, LookupError) as e:   # the accessor's own check: worded, never raw
            msg = f'The stress-analysis controls of region "{region}" were not written: {e}'
            raise ValidationFailed(msg, errors=[FieldError('values', 'schema_refused', msg, reason='store_refused')])
    after = _values(db, region)
    return {'region': region, 'written': [k for k in KEYS if before[k] != after[k]]}


# ----------------------------------------------------------------------------- the region's D linear solver
# The D matrix of solidDisplacement is symmetric (fv_solution.py group kinds: 'D': 'symmetric'); the names v13
# registers for it come from the v13 support table (linear_solver_support.registered / accepts).
_REAL_FIELDS = ('tolerance', 'relTol', 'preconditionerTolerance', 'preconditionerRelTol')
_LABEL_FIELDS = ('minIter', 'maxIter', 'nCellsInCoarsestLevel', 'mergeLevels', 'nSweeps', 'nPreSweeps',
                 'nPostSweeps', 'nVcycles', 'nAgglomeratingCells')
_SWITCH_FIELDS = ('cacheAgglomeration', 'preconditionerCacheAgglomeration', 'directSolveCoarsest',
                  'interpolateCorrection', 'scaleCorrection')
_SWITCH_WORDS = ('yes', 'no', 'true', 'false', 'on', 'off')
D_KIND = 'symmetric'


def _clean_solver(value):
    """None for 'use the case solver' (None or {}), else the dict without blank fields."""
    if not value:
        return None
    out = {}
    for k, v in value.items():
        if k == 'final':
            inner = {fk: str(fv).strip() for fk, fv in (v or {}).items() if fv not in (None, '')}
            if inner:
                out[k] = inner
        elif v not in (None, ''):
            out[k] = str(v).strip()
    return out


def _solver_field_errors(field, values: dict, allowed, prefix) -> list:
    from foamflow.commands.numerics import linear_solver_support as v13
    from foamflow.commands.numerics.linear_solver_rules import GAMG_AGGLOMERATORS, GAMG_PROC_AGGLOMERATORS
    errors = []
    for k, v in values.items():
        name = f'{prefix}.{k}'
        if k not in allowed:
            errors.append(FieldError(name, 'unknown_field', f'{name} is not a field of the D linear solver (one of '
                                     f'{", ".join(allowed)}).'))
            continue
        if k == 'final' or v in (None, ''):
            continue
        text = str(v).strip()
        if k == 'solver':
            names = sorted(v13.registered('solver', D_KIND))
            if text not in names:
                errors.append(FieldError(name, 'not_a_choice', f'{text!r} is not a solver OpenFOAM 13 builds for '
                                         f'the symmetric D matrix (one of {", ".join(names)}).', choices=names))
        elif k in ('preconditioner', 'smoother', 'preconditionerSmoother'):
            role = 'preconditioner' if k == 'preconditioner' else 'smoother'
            names = sorted(v13.registered(role, D_KIND))
            if text not in names:
                errors.append(FieldError(name, 'not_a_choice', f'{text!r} is not a {role} OpenFOAM 13 builds for '
                                         f'the symmetric D matrix (one of {", ".join(names)}).', choices=names))
        elif k in _REAL_FIELDS:
            try:
                ok = float(text) >= 0
            except ValueError:
                ok = False
            if not ok:
                errors.append(FieldError(name, 'out_of_range', f'{name} must be a number, 0 or more.'))
        elif k in _LABEL_FIELDS:
            try:
                ok = int(text) >= 0
            except ValueError:
                ok = False
            if not ok:
                errors.append(FieldError(name, 'out_of_range', f'{name} must be a whole number, 0 or more.'))
        elif k in _SWITCH_FIELDS:
            if text.lower() not in _SWITCH_WORDS:
                errors.append(FieldError(name, 'not_a_choice', f'{name} is yes or no.', choices=['yes', 'no']))
        elif k == 'agglomerator' and text not in GAMG_AGGLOMERATORS:
            errors.append(FieldError(name, 'not_a_choice', f'{name} is one of {", ".join(GAMG_AGGLOMERATORS)}.',
                                     choices=list(GAMG_AGGLOMERATORS)))
        elif k == 'processorAgglomerator' and text not in GAMG_PROC_AGGLOMERATORS:
            errors.append(FieldError(name, 'not_a_choice', f'{name} is one of '
                                     f'{", ".join(p for p in GAMG_PROC_AGGLOMERATORS if p)}.',
                                     choices=[p for p in GAMG_PROC_AGGLOMERATORS if p]))
    return errors


def linear_solver_d_errors(value) -> list:
    """The refusals of a region D solver: None / {} (the case solver) is accepted; otherwise an object of the case
    D group's fields (StructuralDB.LINEAR_SOLVER_D_FIELDS, 'final' an object of LINEAR_SOLVER_D_FINAL_FIELDS) with a
    solver, each name one v13 builds for a symmetric matrix and each number in range."""
    from foamflow.coredb.structural_db import LINEAR_SOLVER_D_FIELDS, LINEAR_SOLVER_D_FINAL_FIELDS
    from foamflow.commands.numerics import linear_solver_support as v13
    if value in (None, {}):
        return []
    if not isinstance(value, dict):
        return [FieldError('linearSolverD', 'wrong_type', 'D Linear Solver is an object of solver fields, or null '
                                                          'for the case solver.')]
    errors = _solver_field_errors('linearSolverD', value, LINEAR_SOLVER_D_FIELDS, 'linearSolverD')
    final = value.get('final')
    if final not in (None, {}):
        if not isinstance(final, dict):
            errors.append(FieldError('linearSolverD.final', 'wrong_type', 'linearSolverD.final is an object of the '
                                     'final-corrector fields.'))
        else:
            errors += _solver_field_errors('linearSolverD', final, LINEAR_SOLVER_D_FINAL_FIELDS,
                                           'linearSolverD.final')
    if not str(value.get('solver') or '').strip():
        errors.append(FieldError('linearSolverD.solver', 'missing', 'D Linear Solver needs a solver; leave the whole '
                                 'entry empty (null) to use the case D solver.', reason='required'))
    if errors:
        return errors
    solver, precond = str(value['solver']).strip(), str(value.get('preconditioner') or '').strip()
    if precond and not v13.accepts(D_KIND, solver, precond):
        reason = v13.refusal_reason(D_KIND, solver, precond) or 'the pair is not built for a symmetric matrix'
        errors.append(FieldError('linearSolverD.preconditioner', 'cross_field',
                                 f'{solver} does not take the {precond} preconditioner on the D matrix: {reason}.'))
    return errors


def operations() -> list:
    from ..operations import Operation, Param
    src = 'foamflow/view/solution/numerical_conditions/numerical_conditions_page.py (structural region rows)'
    region = Param('region', 'string', description='a structural region of a multi-region case')
    return [
        Operation('numerics.structural_region.get', 'numerics', get, (region,), result='object',
                  errors=('validation_failed', 'no_case'), reads=True,
                  description='{region, values {compactNormalStress, correctors, correctorTolerance, '
                              'accelerationFactor, flow, models, thermophysics, d2dt2Scheme, linearSolverD, '
                              "residualControlD}, "
                              'offered {name: bool}, case {d2dt2Scheme, linearSolverD}}: d2dt2Scheme / '
                              'linearSolverD null = the case value (case gives it); the '
                              "region's solidDisplacement PIMPLE controls (solidDisplacement.C:58-61); "
                              + SWITCH_GATES + '; thermophysics offered only with thermal stress on',
                  source=src),
        Operation('numerics.structural_region.set', 'numerics', set_values,
                  (region, Param('values', 'object', description='{name: value} of the rows to write; a switch '
                                                                 "'default' (or null) removes the stored value")),
                  result='object', errors=('validation_failed', 'no_case', 'persistence_failed'),
                  description="{region, written}: the region's stress-analysis controls in one transaction; "
                              'correctors a whole number 1 or more, correctorTolerance 0 or more (the per-step '
                              'corrector tolerance, PIMPLE D); residualControlD the run stop (PIMPLE residualControl '
                              "D), a number 0 or more, '' or null for none; d2dt2Scheme "
                              'Euler|steadyState|default; linearSolverD an object of the case D group fields '
                              "(solver required, names v13 builds for the symmetric D matrix, 'final' an object) or "
                              'null for the case solver; '
                              + SWITCH_GATES,
                  writes=True, transaction='command', source=src),
    ]


__all__ = ['CASE_KEYS', 'RUN_STOP_KEYS', 'run_stop_residual_error', 'D2DT2_SCHEMES', 'linear_solver_d_errors', 'KEYS', 'NUMBER_KEYS', 'SWITCH_KEYS', 'SWITCH_GATES', 'THERMOPHYSICS_TEXT', 'not_structural_text', 'get',
           'set_values', 'operations']
