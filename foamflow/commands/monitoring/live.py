# -*- coding: utf-8 -*-
"""Settings that can be changed while the solver runs, and the write that
changes them.

``monitoring.live.options`` lists, for the open case, the Run Conditions and
Numerical Conditions settings a running solve re-reads, and for each whether
it takes effect at the next time step (transient) / iteration (steady) or
needs a stop and continue. ``monitoring.live.set`` stores the values through
the pages' own rules (``run_conditions.settings.set``'s and
``numerics.page.save``'s functions, so the project stays the source of truth)
and then patches only the entries of the case files those values change.

How the entries are found. The case writers (``ControlDict``, ``FvSolution``,
``FvSchemes`` of ``foamflow/openfoam/system/``) build each dictionary from
the store before and after the store write, inside the same transaction; the
leaf entries whose value differs are the entries the setting moves. Each is
replaced in the case file's text by the writer's own text for the new value
(PyFoam's ``FoamFileGenerator``, which writes the case), every other byte of
the file is kept, and the file is replaced atomically (a temporary file in
the same folder, then ``os.replace``). An entry that the change adds or
removes, a sub-dictionary that changes shape, or an entry a running solve
does not re-read, is not patched: that setting is reported ``needs_restart``
(stop, ``workflow.generate``, ``run.continue``).

What OpenFOAM 13 re-reads (reference clone of OpenFOAM-13, tag 20260212;
``EVIDENCE`` names the lines). With ``runTimeModifiable`` on, ``Time::run``
calls ``readModifiedObjects`` at the start of every time step
(``src/OpenFOAM/db/Time/Time.C:908-913``, ``TimeIO.C:200-218``): a modified
``controlDict`` is read again by ``Time::readDict`` (``TimeIO.C:32-197``), a
modified ``fvSolution`` / ``fvSchemes`` by ``solution::read`` /
``fvSchemes::read``, and every object depending on them (the solver module,
the PIMPLE / SIMPLE controls) is read again (``objectRegistry.C:511-570``).
The generated ``controlDict`` always says ``runTimeModifiable yes``
(``foamflow/openfoam/system/control_dict.py:196``); a case whose file says
otherwise is refused (reason ``run_time_modifiable_off``).

Not proven without a solver run: that each patched entry is picked up by a
real serial, parallel (``mpirun``, processor cases read the root's
``system/``) and multi-region solve; the timing on a WSL-mounted case.
"""
from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path
from typing import Optional

from ..errors import ExecutionFailed, FieldError, PreconditionFailed, ValidationFailed
from ..operations import Operation, Param
from . import _dict_text as dt

FAMILY = 'monitoring'
NEXT_STEP = 'next_time_step'
NEXT_ITERATION = 'next_iteration'
RESTART = 'restart_required'
STATUSES = ('applied_live', 'needs_restart', 'unchanged')
TRUE_WORDS = ('yes', 'on', 'true', 'y', 't')
REPLACE_TRIES = 6

_REF = 'OpenFOAM-13 '
EVIDENCE = {
    'endTime': _REF + 'src/OpenFOAM/db/Time/TimeIO.C:114-131 (Time::readDict)',
    'deltaT': _REF + 'src/OpenFOAM/db/Time/TimeIO.C:41-44 (read only while no adjustable step has set it: '
                     'Time.C:1063-1067, applications/solvers/foamRun/setDeltaT.C:30-46)',
    'writeControl': _REF + 'src/OpenFOAM/db/Time/TimeIO.C:46-52',
    'writeInterval': _REF + 'src/OpenFOAM/db/Time/TimeIO.C:54-73',
    'purgeWrite': _REF + 'src/OpenFOAM/db/Time/TimeIO.C:75-86',
    'timePrecision': _REF + 'src/OpenFOAM/db/Time/TimeIO.C:111-112',
    'writePrecision': _REF + 'src/OpenFOAM/db/Time/TimeIO.C:153-174',
    'maxCo': _REF + 'applications/modules/fluidSolver/fluidSolver.C:45-56 (read again when controlDict changes)',
    'maxDeltaT': _REF + 'applications/modules/fluidSolver/fluidSolver.C:58-61',
    'maxAlphaCo': _REF + 'applications/modules/VoFSolver/VoFSolver.C:185-186 (looked up at every step)',
    'fvSolution': _REF + 'src/OpenFOAM/matrices/solution/solution.C:45-115 (solution::read: relaxationFactors, '
                         'solvers); pisoControl.C:38-47 / pimpleLoop.C:38 (PIMPLE, SIMPLE, PISO controls re-read '
                         'as dependents, objectRegistry.C:511-570)',
    'fvSchemes': _REF + 'src/finiteVolume/finiteVolume/fvSchemes/fvSchemes.C:61, :369 (fvSchemes::read); the '
                        'scheme is selected by name at each operator call',
    'runTimeModifiable': _REF + 'src/OpenFOAM/db/Time/Time.C:908-913, TimeIO.C:194, :200-218',
}

# controlDict entries a running solve re-reads (anything else there: restart)
LIVE_CONTROL = ('endTime', 'deltaT', 'writeControl', 'writeInterval', 'purgeWrite', 'timePrecision',
                'writePrecision', 'maxCo', 'maxDeltaT', 'maxAlphaCo')
LIVE_SOLUTION_TOP = ('solvers', 'relaxationFactors', 'PIMPLE', 'SIMPLE', 'PISO')
NOT_LIVE_SOLUTION_KEYS = ('pRefCell', 'pRefValue', 'pRefPoint')     # read once by the pressure reference
LIVE_SCHEMES_TOP = ('divSchemes', 'laplacianSchemes', 'gradSchemes', 'interpolationSchemes', 'snGradSchemes')

RC = 'run_conditions'
NUM = 'numerics'
_CD = 'controlDict'
_SOL = 'fvSolution'
_SCH = 'fvSchemes'

# key -> [(file kind, entry path pattern)]: the entries a setting writes ('*' = any one key)
RC_PATTERNS = {
    'end_time': [(_CD, ('endTime',))],
    'number_of_iterations': [(_CD, ('endTime',))],
    'time_step_size': [(_CD, ('deltaT',))],
    'report_interval_seconds': [(_CD, ('writeInterval',))],
    'report_interval_steps': [(_CD, ('writeInterval',))],
    'write_interval': [(_CD, ('writeInterval',))],
    'write_control': [(_CD, ('writeControl',)), (_CD, ('writeInterval',))],
    'max_courant_number': [(_CD, ('maxCo',))],
    'max_courant_number_vof': [(_CD, ('maxAlphaCo',))],
    'max_delta_t': [(_CD, ('maxDeltaT',))],
    'retain_only_most_recent_files': [(_CD, ('purgeWrite',))],
    'maximum_number_of_data_files': [(_CD, ('purgeWrite',))],
    'data_write_precision': [(_CD, ('writePrecision',))],
    'time_precision': [(_CD, ('timePrecision',))],
}
RC_RESTART_NOTES = {
    'time_stepping_method': 'switches the adjustable time step and the write control together',
    'start_from': 'read once when the solve starts', 'start_time': 'read once when the solve starts',
    'stop_at': 'the stop actions (run.stop) write stopAt; a stored value reaches the case at the next generation',
    'time_format': 'renames the time folders of a running solve', 'user_time_type': 'not evidenced',
    'engine_omega': 'not evidenced', 'data_write_format': 'written into controlDict at the next Run, just before the solver starts',
    'lts_smoothing_coeff': 'not evidenced', 'lts_damping_coeff': 'not evidenced', 'lts_alpha_temp': 'not evidenced',
    'lts_alpha_y': 'not evidenced', 'yref': 'not evidenced',
}
_RESIDUALS = [(_SOL, ('*', 'residualControl', '*')), (_SOL, ('*', 'residualControl', '*', '*')),
              (_SOL, ('*', 'outerCorrectorResidualControl', '*', '*'))]
_DIV = [(_SCH, ('divSchemes', '*'))]


def _num_patterns() -> dict:
    from ..numerics import conditions_rules as nr
    out = {c: [(_SOL, ('relaxationFactors', '*', '*')), (_SOL, ('relaxationFactors', '*'))] for c, _l, _t in nr.URF}
    out['numberOfCorrectors'] = [(_SOL, ('*', 'nCorrectors'))]
    out['numberOfNonOrthogonalCorrectors'] = [(_SOL, ('*', 'nNonOrthogonalCorrectors'))]
    out['maxIterationsPerTimeStep'] = [(_SOL, ('*', 'nOuterCorrectors'))]
    for variable, _label in nr.CONVERGENCE:
        for kind in ('absolute', 'relative'):
            out[f'{kind}{variable[0].upper()}{variable[1:]}'] = list(_RESIDUALS)
    for control, _leaf, _label in nr.SCHEMES:
        out[control] = list(_DIV)
    return out


def _num_labels() -> dict:
    from ..numerics import conditions_rules as nr
    out = {c: label for c, _l, label in nr.URF}
    out.update({c: label for c, label in nr.LOOP})
    out.update({c: label for c, _l, label in nr.SCHEMES})
    for variable, label in nr.CONVERGENCE:
        out[f'absolute{variable[0].upper()}{variable[1:]}'] = f'Convergence criteria: {label} (absolute)'
        out[f'relative{variable[0].upper()}{variable[1:]}'] = f'Convergence criteria: {label} (relative)'
    out['discretizationSchemeTime'] = 'Time Discretization Scheme'
    out['pressureVelocityCouplingScheme'] = 'Pressure-Velocity Coupling Scheme'
    return out


NUM_RESTART_NOTES = {'discretizationSchemeTime': 'a different time scheme needs other old-time fields',
                     'pressureVelocityCouplingScheme': 'changes the solution algorithm'}


# --------------------------------------------------------------------------- the case files
def _root() -> Path:
    from .log import case_root
    return case_root()


def _db():
    from ..transaction import require_case
    return require_case()


def file_builders(db) -> list:
    """``[(case-relative path, kind, build())]`` of the dictionaries a live
    setting can touch, as the case generator lists them (case_generator.py)."""
    from foamflow.openfoam.system.control_dict import ControlDict
    from foamflow.openfoam.system.fv_schemes import FvSchemes
    from foamflow.openfoam.system.fv_solution import FvSolution
    regions = list(db.getRegions())
    out = [('system/controlDict', _CD, lambda: ControlDict().build().asDict())]
    for r in regions:
        sub = f'system/{r}/' if r else 'system/'
        out.append((sub + 'fvSolution', _SOL, lambda r=r: FvSolution(r).build().asDict()))
        out.append((sub + 'fvSchemes', _SCH, lambda r=r: FvSchemes(r).build().asDict()))
    if len(regions) > 1:
        out.append(('system/fvSolution', _SOL, lambda: FvSolution(None).build().asDict()))
    return out


def build_all(builders) -> dict:
    out = {}
    for rel, kind, build in builders:
        try:
            out[rel] = (kind, build() or {})
        except Exception as e:                       # noqa: BLE001 - a writer that cannot build: no patch there
            out[rel] = (kind, e)
    return out


def leaf_text(value) -> Optional[str]:
    """The writer's text of a scalar leaf (None for lists and dictionaries)."""
    if isinstance(value, (dict, list)):
        return None
    if not isinstance(value, (str, int, float, bool, tuple)):
        return None
    from PyFoam.Basics.FoamFileGenerator import FoamFileGenerator
    text = str(FoamFileGenerator({'k': value}))
    if '\n' in text.rstrip('\n'):
        return None
    return text.rstrip('\n').rstrip()[1:].rstrip(';').strip()


def diff(old, new, prefix=()) -> list:
    """``[(path, change, old text, new text)]``; change is ``changed`` (a leaf
    with a new value), ``added``, ``removed`` or ``structural``."""
    out = []
    if isinstance(old, dict) and isinstance(new, dict):
        for key in list(old) + [k for k in new if k not in old]:
            path = prefix + (str(key),)
            if key not in new:
                out.append((path, 'removed', None, None))
            elif key not in old:
                out.append((path, 'added', None, leaf_text(new[key])))
            else:
                out.extend(diff(old[key], new[key], path))
        return out
    a, b = leaf_text(old), leaf_text(new)
    if a is None or b is None:
        if old != new and str(old) != str(new):       # code blocks are objects without ==
            out.append((prefix, 'structural', a, b))
        return out
    if a != b:
        out.append((prefix, 'changed', a, b))
    return out


def _matches(pattern: tuple, path: tuple) -> bool:
    return len(pattern) == len(path) and all(p == '*' or p == q for p, q in zip(pattern, path))


def entry_live(kind: str, path: tuple, case_text: str) -> tuple:
    """``(live, evidence or reason)`` of one entry of a case file."""
    if kind == _CD:
        if len(path) != 1 or path[0] not in LIVE_CONTROL:
            return False, 'not re-read by a running solve'
        if path[0] == 'deltaT':
            adjust = (dt.value_of(case_text, ('adjustTimeStep',)) or 'no').strip().lower()
            if adjust in TRUE_WORDS:
                return False, 'the adjustable time step sets deltaT itself (deltaT in controlDict is then ignored)'
        return True, EVIDENCE[path[0]]
    if kind == _SOL:
        if path and path[0] in LIVE_SOLUTION_TOP and path[-1] not in NOT_LIVE_SOLUTION_KEYS:
            return True, EVIDENCE['fvSolution']
        return False, 'not re-read by a running solve'
    if kind == _SCH:
        if path and path[0] in LIVE_SCHEMES_TOP:
            return True, EVIDENCE['fvSchemes']
        return False, 'not evidenced as re-read (ddtSchemes, wallDist, fluxRequired are read once)'
    return False, 'not a live file'


def _effect() -> str:
    try:
        from foamflow.coredb.general_db import GeneralDB
        return NEXT_STEP if GeneralDB.isTimeTransient() else NEXT_ITERATION
    except Exception:                                 # noqa: BLE001
        return NEXT_STEP


def run_time_modifiable(root: Path) -> Optional[bool]:
    """True / False from the case controlDict; None when there is no controlDict."""
    try:
        text = dt.decode((root / 'system' / 'controlDict').read_bytes())
    except OSError:
        return None
    value = dt.value_of(text, ('runTimeModifiable',))
    return value is not None and value.strip().strip('"').lower() in TRUE_WORDS


def _require_live_case(root: Path) -> None:
    rtm = run_time_modifiable(root)
    if rtm is None:
        raise PreconditionFailed('the case has no system/controlDict yet: generate the case first '
                                 '(workflow.generate)', reason='no_case_files')
    if not rtm:
        raise PreconditionFailed('runTimeModifiable is off in system/controlDict: a running solve does not read '
                                 'changed files; stop, generate and continue instead', reason='run_time_modifiable_off')


def atomic_replace(path: Path, data: bytes) -> None:
    """Write ``data`` to a temporary file beside ``path`` and replace ``path``
    with it (retried a few times: a reader may hold the file for a moment)."""
    fd, tmp = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(REPLACE_TRIES):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == REPLACE_TRIES - 1:
                    raise
                time.sleep(0.05 * (attempt + 1))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# --------------------------------------------------------------------------- keys
def _split_key(key) -> tuple:
    if not isinstance(key, str) or '.' not in key:
        return None, None
    family, name = key.split('.', 1)
    return family, name


def _check_keys(values) -> tuple:
    from ..numerics import conditions_rules as nr
    from ..run_conditions import rules as rr
    if not isinstance(values, dict) or not values:
        raise ValidationFailed(errors=[FieldError('values', 'empty', 'give at least one setting')])
    rc, num, errors = {}, {}, []
    for key, value in values.items():
        family, name = _split_key(key)
        if family == RC and name in rr.KEYS:
            rc[name] = value
        elif family == NUM and name in nr.KEYS:
            num[name] = value
        else:
            errors.append(FieldError(f'values.{key}', 'unknown_field',
                                     f'{key!r} is not a setting: run_conditions.<key of run_conditions.settings.get> '
                                     f'or numerics.<control of numerics.page.get>'))
    if errors:
        raise ValidationFailed(errors=errors)
    return rc, num


def _stored(rc_keys, num_keys) -> dict:
    out = {}
    if rc_keys:
        from ..run_conditions import ops as rc_ops
        got = rc_ops.get()
        out.update({f'{RC}.{k}': got.get(k) for k in rc_keys})
    if num_keys:
        from ..numerics import conditions_ops
        got = conditions_ops.page_get()['values']
        out.update({f'{NUM}.{k}': got.get(k) for k in num_keys})
    return out


def _patterns(key: str) -> list:
    family, name = _split_key(key)
    if family == RC:
        return RC_PATTERNS.get(name, [])
    return _num_patterns().get(name, [])


# --------------------------------------------------------------------------- bookkeeping
def _clean_before(root: Path, rels) -> dict:
    """What the workflow metadata says before the patch: which of ``rels``
    match the manual-edit baseline, and whether the case and store hashes
    match the generated ones."""
    try:
        from foamflow.services.manual_edit_tracker import ManualEditTracker
        from foamflow.services.workflow_state_service import WorkflowStateService as W
        md = W.load_metadata()
        baseline = md.get('manual_edit_baseline_files') or {}
        changed = set(ManualEditTracker._changed_paths(root, baseline)) if baseline else set(rels)
        return {'files': [r for r in rels if r in baseline and r not in changed],
                'base': bool(md.get('base_config_hash')) and md.get('base_config_hash') == W.compute_base_config_hash(root),
                'approved': bool(md.get('approved_config_hash'))
                and md.get('approved_config_hash') == md.get('base_config_hash'),
                'gui': bool(md.get('gui_state_hash')) and md.get('gui_state_hash') == W.compute_gui_state_hash()}
    except Exception:                                 # noqa: BLE001
        return {}


def _rebaseline(root: Path, clean: dict) -> bool:
    """After the patch: a file that matched the generated baseline is the
    service's own write, not a manual edit; hashes that matched are moved on."""
    if not clean:
        return False
    try:
        from foamflow.services.manual_edit_tracker import ManualEditTracker
        from foamflow.services.workflow_state_service import WorkflowStateService as W
        md = W.load_metadata()
        baseline = dict(md.get('manual_edit_baseline_files') or {})
        now = time.time_ns()
        for rel in clean.get('files', ()):
            path = root / rel
            baseline[rel] = ManualEditTracker._entry(rel, path, path.stat(), now)
        if clean.get('files'):
            ManualEditTracker.store_baseline(md, baseline)
        if clean.get('base'):
            md['base_config_hash'] = W.compute_base_config_hash(root)
            if clean.get('approved'):
                md['approved_config_hash'] = md['base_config_hash']
        if clean.get('gui'):
            md['gui_state_hash'] = W.compute_gui_state_hash()
        W.save_metadata(md)
        return True
    except Exception:                                 # noqa: BLE001
        return False


# --------------------------------------------------------------------------- set
def _as_mine(family: str, fn, **kwargs):
    """Run a page's store write; its refused fields are named as this
    operation's (``values.<family>.<key>``)."""
    try:
        return fn(**kwargs)
    except ValidationFailed as e:
        def rename(field):
            name = (field or '').split('.', 1)[-1]
            return f'values.{family}.{name}' if name else 'values'
        raise ValidationFailed(errors=[FieldError(rename(x['field']), x['code'], x['message'], x.cause)
                                       for x in e.errors]) from e


def live_set(values: dict) -> dict:
    rc_vals, num_vals = _check_keys(values)
    root = _root()
    _require_live_case(root)
    db = _db()
    effect = _effect()
    builders = file_builders(db)
    keys = [f'{RC}.{k}' for k in rc_vals] + [f'{NUM}.{k}' for k in num_vals]
    before = _stored(rc_vals, num_vals)
    old = build_all(builders)
    clean_names = [rel for rel, _k, _b in builders]
    gui_clean = _clean_before(root, clean_names)

    if rc_vals:                                       # the pages' own rules (validation_failed, nothing kept)
        from ..run_conditions import ops as rc_ops
        _as_mine(RC, rc_ops.set_, settings=dict(rc_vals))
    if num_vals:
        from ..numerics import conditions_ops
        _as_mine(NUM, conditions_ops.page_save, values=dict(num_vals))
    after = _stored(rc_vals, num_vals)
    new = build_all(builders)

    # what changed, file by file
    texts, changes, unbuilt = {}, [], []
    for rel, kind, _b in builders:
        o, n = old[rel][1], new[rel][1]
        if isinstance(o, Exception) or isinstance(n, Exception):
            unbuilt.append(rel)
            continue
        for path, change, a, b in diff(o, n):
            changes.append({'file': rel, 'kind': kind, 'entry': '/'.join(path), 'path': path, 'change': change,
                            'old': a, 'new': b})
    for c in changes:
        if c['file'] not in texts:
            try:
                texts[c['file']] = dt.decode((root / c['file']).read_bytes())
            except OSError:
                texts[c['file']] = None

    # who caused it, and whether it can be patched
    owners = {k: _patterns(k) for k in keys}
    for c in changes:
        c['keys'] = [k for k, pats in owners.items()
                     if any(fk == c['kind'] and _matches(p, c['path']) for fk, p in pats)]
        text = texts.get(c['file'])
        live, why = entry_live(c['kind'], c['path'], text or '')
        c['live'], c['evidence' if live else 'reason'] = live, why
        span = dt.find_entry(text, c['path']) if text is not None else None
        c['case_value_before'] = text[span[0]:span[1]] if span else None
        c['patch'] = bool(c['keys']) and live and c['change'] == 'changed' and span is not None
        if not c['patch'] and live and c['change'] == 'changed' and c['keys'] and span is None:
            c['reason'] = 'the entry is not in the case file as generated'
        elif not c['patch'] and c['change'] != 'changed':
            c['reason'] = f'the setting {c["change"]} an entry: the case must be generated again'

    # patch: every file computed first, then each written; a failure restores the ones written
    plan = {}
    for c in changes:
        if c['patch']:
            plan.setdefault(c['file'], {})[c['path']] = c['new']
    originals, written = {}, []
    try:
        for rel, edits in plan.items():
            text = texts[rel]
            patched, found = dt.replace_values(text, edits)
            originals[rel] = dt.encode(text)
            atomic_replace(root / rel, dt.encode(patched))
            written.append(rel)
    except OSError as e:
        for rel in written:
            try:
                atomic_replace(root / rel, originals[rel])
            except OSError:
                pass
        raise ExecutionFailed(f'{rel} could not be written: {e}', reason='os_error', path=str(root / rel)) from e
    baseline = _rebaseline(root, dict(gui_clean, files=[f for f in gui_clean.get('files', []) if f in written]))\
        if written else False

    settings = []
    for key in keys:
        mine = [c for c in changes if key in c['keys']]
        if before.get(key) == after.get(key) and not mine:
            status = 'unchanged'
        elif not owners[key]:
            status = 'needs_restart'
        elif any(not c['patch'] for c in mine) or unbuilt:
            status = 'needs_restart'
        elif not mine:
            status = 'unchanged'
        else:
            status = 'applied_live'
        settings.append({'key': key, 'value': after.get(key), 'previous': before.get(key), 'status': status,
                         'takes_effect': effect if status == 'applied_live' else (RESTART if status == 'needs_restart'
                                                                                  else None),
                         'entries': [_public(c) for c in mine]})
    stray = [_public(c) for c in changes if not c['keys']]
    return {'settings': settings, 'files_patched': written, 'other_changes': stray,
            'files_not_built': unbuilt, 'baseline_updated': baseline,
            'note': ('settings marked needs_restart are stored in the project; they reach the case when it is '
                     'generated again (stop, workflow.generate, run.continue)')}


def _public(c: dict) -> dict:
    out = {k: c[k] for k in ('file', 'entry', 'change', 'old', 'new', 'case_value_before') if k in c}
    out['patched'] = bool(c.get('patch'))
    if c.get('evidence'):
        out['evidence'] = c['evidence']
    if c.get('reason'):
        out['reason'] = c['reason']
    return out


# --------------------------------------------------------------------------- options
def _concrete(pattern: tuple) -> bool:
    return '*' not in pattern


def options() -> dict:
    from ..numerics import conditions_ops
    from ..run_conditions import ops as rc_ops
    from ..run_conditions import rules as rr
    root = _root()
    db = _db()
    rtm = run_time_modifiable(root)
    effect = _effect()
    texts = {}

    def case_text(rel):
        if rel not in texts:
            try:
                texts[rel] = dt.decode((root / rel).read_bytes())
            except OSError:
                texts[rel] = None
        return texts[rel]

    files = {kind: [rel for rel, k, _b in file_builders(db) if k == kind] for kind in (_CD, _SOL, _SCH)}
    rc_now = rc_ops.get()
    transient = bool(rc_now.get('transient'))
    out = []

    def judge(pats) -> tuple:
        """(takes_effect, why, entries) from the patterns and the case files now."""
        entries, why = [], ''
        if not pats:
            return RESTART, '', entries
        for kind, pat in pats:
            for rel in files[kind]:
                entries.append({'file': rel, 'entry': '/'.join(pat)})
                if not _concrete(pat):
                    continue
                text = case_text(rel)
                if text is None:
                    return RESTART, f'{rel} does not exist yet', entries
                if dt.find_entry(text, pat) is None:
                    return RESTART, (f'{"/".join(pat)} is not in {rel}: adding it needs the case generated '
                                     f'again'), entries
                live, reason = entry_live(kind, pat, text)
                if not live:
                    return RESTART, reason, entries
                why = EVIDENCE.get(pat[0], why)
        if not why:
            why = EVIDENCE[pats[0][0]]
        return effect, why, entries

    for key, (_leaf, label, kind) in rr.KEYS.items():
        if key in ('end_time', 'time_step_size', 'report_interval_seconds', 'time_stepping_method') and not transient:
            continue
        if key in ('number_of_iterations', 'report_interval_steps') and transient:
            continue
        pats = RC_PATTERNS.get(key, [])
        takes, why, entries = judge(pats)
        item = {'key': f'{RC}.{key}', 'label': label, 'store_op': 'run_conditions.settings.set',
                'current': rc_now.get(key), 'takes_effect': takes, 'entries': entries}
        item['evidence' if takes != RESTART else 'reason'] = why or RC_RESTART_NOTES.get(key, 'not evidenced')
        out.append(item)

    page = conditions_ops.page_get()
    labels = _num_labels()
    patterns = _num_patterns()
    for key, label in labels.items():
        shown, enabled = page['offered'].get(key, (True, True))
        if not shown:
            continue
        takes, why, entries = judge(patterns.get(key, []))
        item = {'key': f'{NUM}.{key}', 'label': label, 'store_op': 'numerics.page.save',
                'current': page['values'].get(key), 'enabled': bool(enabled), 'takes_effect': takes,
                'entries': entries}
        item['evidence' if takes != RESTART else 'reason'] = why or NUM_RESTART_NOTES.get(key, 'not evidenced')
        out.append(item)
    return {'run_time_modifiable': rtm, 'case_files': rtm is not None, 'transient': transient,
            'set_op': 'monitoring.live.set', 'options': out,
            'not_proven': 'that a real serial, parallel and multi-region solve picks up each patched entry '
                          '(only the OpenFOAM 13 source is evidence); a needs-restart setting reaches the case at '
                          'the next workflow.generate'}


# --------------------------------------------------------------------------- run.continue.plan
def store_case_difference() -> dict:
    """Stored settings that differ from the case files: the coarse flag (the
    store changed since the last generation) and, for the live-settable
    entries of controlDict / fvSolution / fvSchemes, each entry whose case
    value is not what generating now would write."""
    out = {'store_differs_from_case': False, 'store_changed_since_generation': None, 'differing_entries': [],
           'continue_regenerates': False}
    try:
        from foamflow.services.workflow_state_service import SetupState, WorkflowStateService
        dirty = WorkflowStateService.get_setup_state() == SetupState.GUI_DIRTY
        out['store_changed_since_generation'] = dirty
    except Exception:                                 # noqa: BLE001
        dirty = False
    differing = []
    try:
        root = _root()
        for rel, kind, data in ((r, k, b()) for r, k, b in file_builders(_db())):
            try:
                text = dt.decode((root / rel).read_bytes())
            except OSError:
                continue
            for path, value in _leaves(data):
                if not entry_live(kind, path, text)[0]:
                    continue
                now = dt.value_of(text, path)
                if now is not None and now.strip() != value:
                    differing.append({'file': rel, 'entry': '/'.join(path), 'stored': value, 'case': now.strip()})
    except Exception as e:                            # noqa: BLE001 - the plan still answers
        out['compare_error'] = f'{type(e).__name__}: {e}'
    out['differing_entries'] = differing
    out['store_differs_from_case'] = bool(dirty or differing)
    if out['store_differs_from_case']:
        out['hint'] = ('run.continue uses the case files as they are: call workflow.generate first (it is refused '
                       'while the solver runs) or, during a run, monitoring.live.set for the live settings')
    return out


def _leaves(data, prefix=()):
    if isinstance(data, dict):
        for k, v in data.items():
            yield from _leaves(v, prefix + (str(k),))
        return
    text = leaf_text(data)
    if text is not None and prefix:
        yield prefix, text


# --------------------------------------------------------------------------- operations
_ENTRY = {'type': 'object', 'properties': {
    'file': {'type': 'string'}, 'entry': {'type': 'string', 'description': 'path of keys, "/"-joined'},
    'change': {'type': 'string', 'enum': ['changed', 'added', 'removed', 'structural']},
    'old': {'type': ['string', 'null']}, 'new': {'type': ['string', 'null']},
    'case_value_before': {'type': ['string', 'null']}, 'patched': {'type': 'boolean'},
    'evidence': {'type': 'string'}, 'reason': {'type': 'string'}}}
SET_SCHEMA = {
    'type': 'object', 'required': ['settings', 'files_patched', 'other_changes', 'files_not_built', 'baseline_updated'],
    'properties': {
        'settings': {'type': 'array', 'items': {'type': 'object', 'properties': {
            'key': {'type': 'string'}, 'value': {}, 'previous': {},
            'status': {'type': 'string', 'enum': list(STATUSES)},
            'takes_effect': {'type': ['string', 'null'], 'enum': [NEXT_STEP, NEXT_ITERATION, RESTART, None]},
            'entries': {'type': 'array', 'items': _ENTRY}}}},
        'files_patched': {'type': 'array', 'items': {'type': 'string'}},
        'other_changes': {'type': 'array', 'items': _ENTRY,
                          'description': 'entries the store write moved that no given setting explains (not patched)'},
        'files_not_built': {'type': 'array', 'items': {'type': 'string'}},
        'baseline_updated': {'type': 'boolean', 'description': 'the patched files are recorded as generated, '
                                                               'not as manual edits'},
        'note': {'type': 'string'}}}
OPTIONS_SCHEMA = {
    'type': 'object', 'required': ['run_time_modifiable', 'case_files', 'transient', 'options'],
    'properties': {
        'run_time_modifiable': {'type': ['boolean', 'null']}, 'case_files': {'type': 'boolean'},
        'transient': {'type': 'boolean'}, 'set_op': {'type': 'string'}, 'not_proven': {'type': 'string'},
        'options': {'type': 'array', 'items': {'type': 'object', 'properties': {
            'key': {'type': 'string', 'description': 'the key monitoring.live.set takes'},
            'label': {'type': 'string'}, 'store_op': {'type': 'string'}, 'current': {}, 'enabled': {'type': 'boolean'},
            'takes_effect': {'type': 'string', 'enum': [NEXT_STEP, NEXT_ITERATION, RESTART]},
            'entries': {'type': 'array', 'items': {'type': 'object', 'properties': {
                'file': {'type': 'string'}, 'entry': {'type': 'string'}}}},
            'evidence': {'type': 'string'}, 'reason': {'type': 'string'}}}}}}


def operations() -> list:
    return [
        Operation('monitoring.live.options', FAMILY, options, (), result='object', result_schema=OPTIONS_SCHEMA,
                  errors=('precondition_failed', 'no_case'),
                  description='The settings of the open case that a running solve can take: for each Run '
                              'Conditions and Numerical Conditions setting, the case-file entries it writes and '
                              'whether it takes effect at the next time step / iteration or needs a stop and '
                              'continue (restart_required), with the OpenFOAM 13 evidence; and whether the case '
                              'controlDict has runTimeModifiable on.'),
        Operation('monitoring.live.set', FAMILY, live_set, (
            Param('values', 'object', description='{key: value}: run_conditions.<key> (as '
                  'run_conditions.settings.get names them) or numerics.<control> (as numerics.page.get names '
                  'them); each value as those operations take it',
                  schema={'type': 'object', 'minProperties': 1,
                          'additionalProperties': {'type': ['string', 'number', 'boolean', 'null']}}),),
                  result='object', result_schema=SET_SCHEMA, writes=True, transaction='command',
                  errors=('validation_failed', 'not_applicable', 'precondition_failed', 'execution_failed',
                          'persistence_failed', 'no_case'),
                  description='Store settings through the pages\' own rules and patch only the entries they '
                              'change in the case files (controlDict, fvSolution, fvSchemes; atomic replace, every '
                              'other byte kept), so a running solve picks them up. Per setting: applied_live '
                              '(takes_effect next_time_step / next_iteration), needs_restart (stored only: stop, '
                              'generate, continue) or unchanged. Refused (precondition_failed) when the case '
                              'controlDict has runTimeModifiable off (run_time_modifiable_off) or no case files '
                              'exist (no_case_files); a store refusal writes nothing.'),
    ]


__all__ = ['options', 'live_set', 'store_case_difference', 'diff', 'leaf_text', 'entry_live', 'atomic_replace',
           'file_builders', 'run_time_modifiable', 'operations', 'EVIDENCE']
