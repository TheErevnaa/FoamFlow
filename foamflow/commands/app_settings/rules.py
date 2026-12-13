# -*- coding: utf-8 -*-
"""Rules of the family ``app_settings``: the application's own settings (the
settings file, not the project store), as plain dicts.

* Solver Environment (Settings > Solver Environment): the solver backend and the
  OpenFOAM v13 execution environment. ``exec_environment`` is the dialog's
  reading of its form (Managed WSL fixes the distribution and the user; the
  placeholder entries of the distribution list mean none); ``apply_solver_environment``
  is its OK: write, reload the environment, warm it again.
* 3D view quality (Settings > 3D view quality...): anti-aliasing, better
  transparency, the graphics processor preference.
* OpenFOAM v13 Readiness (Settings > OpenFOAM v13 Readiness...): the eight checks.

No widget here: the dialogs call these functions with the values of their widgets.
"""
from __future__ import annotations

import platform
import shutil
from pathlib import Path

BACKENDS = ('openfoam_v13',)
EXEC_MODES = ('wsl', 'native', 'container')
WSL_MODES = ('managed', 'existing')
ENGINES = ('docker', 'apptainer')
MANAGED_DISTRO = 'OpenFOAM13Runtime'
MANAGED_USER = 'foamuser'
# the entries the distribution list shows when there is nothing to choose: they mean no distribution
NO_WSL_DISTROS_LABEL = '(No WSL distributions installed)'
WSL_DISCOVERY_FAILED_LABEL = '(WSL distro auto-discovery failed)'

ENV_KEYS = ('backend', 'exec_mode', 'wsl_mode', 'wsl_distro', 'wsl_user', 'bashrc', 'install_path',
            'container_image', 'container_engine')
_TEXT_KEYS = ('wsl_distro', 'wsl_user', 'bashrc', 'install_path', 'container_image')
_CHOICES = {'backend': BACKENDS, 'exec_mode': EXEC_MODES, 'wsl_mode': WSL_MODES, 'container_engine': ENGINES}


def _settings():
    from foamflow.coredb.app_settings import AppSettings
    return AppSettings


# --------------------------------------------------------------------------- Solver Environment

def stored_wsl_mode(distro: str, user: str) -> str:
    """The WSL mode the dialog shows for a stored distribution and user."""
    if (distro == MANAGED_DISTRO and user == MANAGED_USER) or not distro:
        return 'managed'
    return 'existing'


def solver_environment() -> dict:
    """The stored Solver Environment, as the dialog shows it when it opens."""
    s = _settings()
    distro, user = s.getV13WslDistro(), s.getV13WslUser()
    return {'backend': s.getSolverBackend(), 'exec_mode': s.getV13ExecMode(),
            'wsl_mode': stored_wsl_mode(distro, user), 'wsl_distro': distro, 'wsl_user': user,
            'bashrc': s.getV13Bashrc(), 'install_path': s.getV13InstallPath(),
            'container_image': s.getV13ContainerImage(), 'container_engine': s.getV13ContainerEngine()}


def environment_problems(values: dict) -> list:
    """``[(key, code, text)]`` for values the dialog could not hold."""
    out = []
    for key in values:
        if key not in ENV_KEYS:
            out.append((key, 'unknown_field', f'{key} is not a Solver Environment setting'))
    for key, choices in _CHOICES.items():
        if key in values and values[key] not in choices:
            out.append((key, 'not_a_choice', f'{key} must be one of {", ".join(choices)}'))
    for key in _TEXT_KEYS:
        if key in values and not isinstance(values[key], str):
            out.append((key, 'wrong_type', f'{key} must be text'))
    return out


def merged_environment(values: dict) -> dict:
    """The stored Solver Environment with ``values`` over it (keys not given are kept)."""
    out = solver_environment()
    out.update({k: v for k, v in values.items() if k in ENV_KEYS})
    return out


def exec_environment(values: dict) -> dict:
    """What OK stores for the execution environment (the dialog's form reading):
    distribution and user only in WSL mode; Managed WSL fixes both; the list's
    placeholder entries mean no distribution."""
    mode = values['exec_mode']
    wsl_mode = values.get('wsl_mode') if mode == 'wsl' else ''
    if wsl_mode == 'managed':
        distro, user = MANAGED_DISTRO, MANAGED_USER
    else:
        distro = values.get('wsl_distro', '') if mode == 'wsl' else ''
        if distro in (NO_WSL_DISTROS_LABEL, WSL_DISCOVERY_FAILED_LABEL):
            distro = ''
        user = values.get('wsl_user', '') if mode == 'wsl' else ''
    return {'exec_mode': mode, 'wsl_distro': distro, 'wsl_user': user, 'bashrc': values.get('bashrc', ''),
            'install_path': values.get('install_path', ''), 'container_image': values.get('container_image', ''),
            'container_engine': values.get('container_engine', 'docker')}


def apply_solver_environment(values: dict) -> dict:
    """The dialog's OK: store the backend and the environment, reload the
    environment manager and warm the (possibly changed) environment again."""
    s = _settings()
    s.setSolverBackend(values['backend'])
    env = exec_environment(values)
    s.setV13Environment(exec_mode=env['exec_mode'], wsl_distro=env['wsl_distro'], bashrc=env['bashrc'],
                        install_path=env['install_path'], container_image=env['container_image'],
                        container_engine=env['container_engine'], wsl_user=env['wsl_user'])
    from foamflow_core.environment_manager import EnvironmentManager
    EnvironmentManager.instance().reload()
    try:
        from foamflow.services.environment_warmup import EnvironmentWarmup
        EnvironmentWarmup.instance().reload()
    except Exception as error:  # noqa: BLE001 - FF-H1216: the saved settings stand; the failed re-warm is reported
        from foamflow.core_utils import diagnostics
        diagnostics.report_exception(error, context='environment warm-up after the solver environment was saved')
    return env


def executor_for(env: dict):
    """The executor the Validate button checks (WSL, native or container)."""
    from foamflow_core.environment_manager import ContainerExecutor, ExecConfig, NativeExecutor, WSLExecutor
    config = ExecConfig(**env)
    if config.exec_mode == 'wsl':
        return WSLExecutor(config)
    if config.exec_mode == 'native':
        return NativeExecutor(config)
    return ContainerExecutor(config)


# --------------------------------------------------------------------------- 3D view quality

def viewport_quality() -> dict:
    from foamflow.base.render import quality
    from foamflow.tools import gpu_preference
    mode, transparency = None, None
    try:
        mode, transparency = _settings().getViewportQuality()
    except Exception:          # before the settings file exists: the defaults
        pass
    if mode is None:
        mode = quality.DEFAULT_ANTI_ALIASING
    if transparency is None:
        transparency = quality.DEFAULT_BETTER_TRANSPARENCY
    return {'anti_aliasing': quality.normaliseMode(mode), 'better_transparency': bool(transparency),
            'gpu': gpu_preference.preference()}


def quality_choices() -> dict:
    from foamflow.base.render import gpu_select, quality
    return {'anti_aliasing': list(quality.AA_MODES), 'gpu': list(gpu_select.PREFERENCES)}


def quality_problems(values: dict) -> list:
    choices = quality_choices()
    out = []
    for key in values:
        if key not in ('anti_aliasing', 'better_transparency', 'gpu'):
            out.append((key, 'unknown_field', f'{key} is not a 3D view quality setting'))
    for key in ('anti_aliasing', 'gpu'):
        if key in values and values[key] not in choices[key]:
            out.append((key, 'not_a_choice', f'{key} must be one of {", ".join(choices[key])}'))
    if 'better_transparency' in values and not isinstance(values['better_transparency'], bool):
        out.append(('better_transparency', 'wrong_type', 'better_transparency must be true or false'))
    return out


def apply_viewport_quality(values: dict, stored_gpu: str) -> dict:
    """The dialog's OK: store anti-aliasing and transparency, apply them to the open
    views at once; the graphics processor is stored only when it changed (it
    applies at the next start)."""
    from foamflow.base.render import quality
    from foamflow.tools import gpu_preference
    mode, transparency = values['anti_aliasing'], values['better_transparency']
    _settings().setViewportQuality(mode, transparency)
    views = quality.applyToAll(mode, transparency)
    gpu_changed = values['gpu'] != stored_gpu
    if gpu_changed:
        gpu_preference.setPreference(values['gpu'])
    return {'views_updated': views if isinstance(views, int) else 0, 'gpu_changed': gpu_changed}


# --------------------------------------------------------------------------- v13 Readiness

CHECKS = (
    ('install_path', 'OpenFOAM v13 path found'),
    ('foamRun', 'foamRun available'),
    ('foamMultiRun', 'foamMultiRun available'),
    ('checkMesh', 'checkMesh available'),
    ('decomposePar', 'decomposePar available'),
    ('reconstructPar', 'reconstructPar available'),
    ('exec_mode', 'Execution mode valid (WSL/Native/Container)'),
    ('writable_case', 'Writable case directory'),
)


def _pass(detail):
    return '✅', detail, 'pass'


def _fail(detail):
    return '❌', detail, 'fail'


def _warn(detail):
    return '⚠️', detail, 'warn'


def check_install_path():
    s = _settings()
    try:
        path = s.getV13InstallPath()
        if path:
            p = Path(path)
            # On Windows+WSL, we can't stat the WSL path directly
            if platform.system() == 'Windows':
                if s.getV13ExecMode() == 'wsl':
                    return _pass(f'WSL path configured: {path}')
            if p.exists():
                return _pass(str(p))
            return _warn(f'Path set but not accessible: {path}')
        return _fail('No install path configured')
    except Exception as e:
        return _fail(str(e))


def check_solver_binary(name):
    """Best-effort check for an OpenFOAM binary."""
    s = _settings()
    try:
        if shutil.which(name):          # the system PATH first (native Linux)
            return _pass('Found in PATH')
        install = s.getV13InstallPath()
        if install:
            for c in (Path(install) / 'bin' / name,
                      Path(install) / 'platforms' / 'linux64GccDPInt32Opt' / 'bin' / name):
                if c.exists():
                    return _pass(str(c))
        mode = s.getV13ExecMode()
        if mode in ('wsl', 'container'):
            return _warn(f'Cannot verify in {mode} mode — assumes available')
        return _fail(f'{name} not found')
    except Exception as e:
        return _fail(str(e))


def check_exec_mode():
    s = _settings()
    try:
        mode = s.getV13ExecMode()
        if mode in EXEC_MODES:
            detail = f'{mode}'
            if mode == 'wsl':
                distro = s.getV13WslDistro()
                detail += f' (distro: {distro})' if distro else ' (no distro set)'
            elif mode == 'container':
                engine = s.getV13ContainerEngine()
                image = s.getV13ContainerImage()
                detail += f' ({engine}: {image})' if image else f' ({engine}: no image set)'
            return _pass(detail)
        return _fail(f'Invalid mode: {mode}')
    except Exception as e:
        return _fail(str(e))


def check_writable_case():
    try:
        from foamflow.coredb.project import Project
        project = Project.instance()
        if project is None:
            return _warn('No project open')
        case_dir = project.path
        if not case_dir or not Path(case_dir).exists():
            return _warn('Case directory does not exist')
        tmp = Path(case_dir) / '.v13_readiness_test'      # try writing a temp file
        try:
            tmp.write_text('test', encoding='utf-8')
            tmp.unlink()
            return _pass(str(case_dir))
        except OSError as e:
            return _fail(f'Not writable: {e}')
    except ImportError:
        return _warn('Project module not available')
    except Exception as e:
        return _warn(f'N/A — {e}')


def run_check(key: str):
    """``(icon, detail, status)`` of one readiness check (status pass / fail / warn)."""
    if key == 'install_path':
        return check_install_path()
    if key == 'exec_mode':
        return check_exec_mode()
    if key == 'writable_case':
        return check_writable_case()
    return check_solver_binary(key)


# --------------------------------------------------------------------------- #
# Host environment (foamflow/coredb/host_environment.py): what the program that started FoamFlow set
# for this session, and the WSL machine another program looks after. The dialogs and the operations
# use the same functions, so a fixed value is refused with the same reason in both.
#
# * run limits: max_cores, run_location, staging_root join the Solver Environment's keys;
# * a fixed key given with the value in use passes (the dialog hands its whole form back), another
#   value is refused ``read_only`` with "Set by <host>";
# * while a session value holds, OK stores only what the person changed, so no session value and
#   nothing derived from one reaches the settings file.
# Tail overrides: the lines above keep their numbers.
# --------------------------------------------------------------------------- #
RUN_LOCATIONS = ('in_place', 'staged')
RUN_KEYS = ('max_cores', 'run_location', 'staging_root')
EXEC_KEYS = ENV_KEYS
ENV_KEYS = EXEC_KEYS + RUN_KEYS
_CHOICES = dict(_CHOICES, run_location=RUN_LOCATIONS)
MAX_CORES_HINT = 'max_cores must be a whole number from 1 to 4096, or null for no limit'


def _host():
    from foamflow.coredb import host_environment
    return host_environment


_storedSolverEnvironment = solver_environment
_storedEnvironmentProblems = environment_problems
_execEnvironmentOfValues = exec_environment
_applyWholeEnvironment = apply_solver_environment


def solver_environment() -> dict:
    """The Solver Environment in use, as the dialog shows it when it opens: the stored one, with the
    values of this session over it."""
    out = _storedSolverEnvironment()
    sessionMode = _host().value('wsl_mode')
    if sessionMode:
        out['wsl_mode'] = sessionMode
    s = _settings()
    out.update(max_cores=s.getMaxCores(), run_location=s.getRunLocation(), staging_root=s.getStagingRoot())
    return out


def environment_sources() -> dict:
    """Where the values come from: the whole (``source``), each key (``sources``), the keys that cannot be
    changed here with what the dialog shows beside them (``fixed``), the program that set or looks after
    the environment (``host``, ``managed_by_host``), its note, and the values it set that were ignored."""
    h = _host()
    note = ''
    if h.lookedAfter():
        note = (f'{h.reason()}. {h.host()} looks after this environment; FoamFlow changes nothing in it.'
                if h.current().managedBy else marker_note())
    elif h.current().active:
        note = f'{h.reason()} for this session. The stored settings are not changed.'
    return {'source': h.source(), 'sources': {key: h.source(key) for key in ENV_KEYS},
            'fixed': {key: h.reason(key) for key in ENV_KEYS if h.isFixed(key)},
            'host': h.host(), 'managed_by_host': h.lookedAfter(), 'note': note,
            'problems': [dict(p) for p in h.current().problems]}


def marker_note() -> str:
    h = _host()
    return f'Using the OpenFOAM machine {h.host()} looks after.' if h.source() == h.MARKER else ''


def stored_environment() -> dict:
    """What the settings file holds for the execution environment, whatever this session uses."""
    stored = _settings().storedV13Environment()
    return {key: stored[key] for key in ('exec_mode', 'wsl_distro', 'wsl_user', 'bashrc', 'install_path',
                                         'container_image', 'container_engine')}


def _fixed_problems(values: dict) -> list:
    h = _host()
    fixed = [key for key in ENV_KEYS if key in values and h.isFixed(key)]
    if not fixed:
        return []
    inUse = solver_environment()
    return [(key, 'read_only', h.refusal(key)) for key in fixed if values[key] != inUse[key]]


def _run_problems(values: dict) -> list:
    """The run limits: their types, and a staged run's folder (with the stored values for what is not given)."""
    h, out = _host(), []
    if 'max_cores' in values and h.coresProblem(values['max_cores']):
        number = isinstance(values['max_cores'], int) and not isinstance(values['max_cores'], bool)
        out.append(('max_cores', 'out_of_range' if number else 'wrong_type', MAX_CORES_HINT))
    root = values.get('staging_root')
    if root is not None and not isinstance(root, str):
        out.append(('staging_root', 'wrong_type', 'staging_root must be text'))
        return out
    if root and h.stagingRootProblem(root):
        out.append(('staging_root', 'schema_refused', f'staging_root {h.stagingRootProblem(root)}'))
        return out
    if any(key in values for key in ('run_location', 'staging_root', 'exec_mode')):
        inUse = solver_environment()
        merged = {key: values.get(key, inUse[key]) for key in ('run_location', 'staging_root', 'exec_mode')}
        if merged['run_location'] == 'staged':
            if not merged['staging_root']:
                out.append(('staging_root', 'missing', 'a staged run needs staging_root: a folder inside the '
                            'OpenFOAM machine (for example /home/foamuser/runs)'))
            elif merged['exec_mode'] == 'container':
                out.append(('run_location', 'not_applicable', 'staged runs work in WSL and native mode; a '
                            'container mounts the case folder itself, so run_location must be in_place'))
    return out


def environment_problems(values: dict) -> list:
    problems = _storedEnvironmentProblems(values)
    return problems or _fixed_problems(values) or _run_problems(values)


environment_problems.__doc__ = _storedEnvironmentProblems.__doc__


def exec_environment(values: dict) -> dict:
    out = _execEnvironmentOfValues(values)
    h = _host()
    if h.current().active and out['exec_mode'] == 'wsl':        # a fixed machine or user, whatever the mode
        for key in ('wsl_distro', 'wsl_user'):
            fixed = h.value(key)
            if fixed is not None:
                out[key] = fixed
    return out


exec_environment.__doc__ = _execEnvironmentOfValues.__doc__


def _store_changes(values: dict) -> dict:
    """Store what ``values`` changes in the environment in use; the keys of the session stay as stored."""
    h, inUse = _host(), solver_environment()
    changed = {key for key in EXEC_KEYS if values[key] != inUse[key]}
    derived = exec_environment(values)
    if h.source() == h.MARKER and values['wsl_mode'] == 'existing' and changed & {
            'exec_mode', 'wsl_distro', 'wsl_user', 'bashrc', 'install_path'}:
        # the person made the marked machine (or another one) their own choice: keep all of it
        changed = set(EXEC_KEYS)
    if 'wsl_mode' in changed:
        changed |= {'wsl_distro', 'wsl_user'}
    store = {key: values['backend'] if key == 'backend' else derived[key]
             for key in changed if key != 'wsl_mode'}
    return _settings().updateV13Environment(store)


def _reload_environment() -> None:
    from foamflow_core.environment_manager import EnvironmentManager
    EnvironmentManager.instance().reload()
    try:
        from foamflow.services.environment_warmup import EnvironmentWarmup
        EnvironmentWarmup.instance().reload()
    except Exception as error:  # noqa: BLE001 - FF-H1216: the saved settings stand; the failed re-warm is reported
        from foamflow.core_utils import diagnostics
        diagnostics.report_exception(error, context='environment warm-up after the solver environment was saved')


def apply_solver_environment(values: dict) -> dict:
    h = _host()
    runs = {key: values[key] for key in RUN_KEYS if key in values}
    inUse = solver_environment()
    changedRuns = {key: v for key, v in runs.items() if v != inUse[key]}
    if changedRuns:
        _settings().setRunLimits(changedRuns)
    if not h.isActive():
        return _applyWholeEnvironment(values)
    _store_changes(values)
    if h.source() == h.MARKER and stored_wsl_mode(*_storedMachine()) != 'managed':
        h.useMarker(None)            # the person chose a machine of their own
    _reload_environment()
    return stored_environment()


apply_solver_environment.__doc__ = _applyWholeEnvironment.__doc__


def _storedMachine() -> tuple:
    stored = _settings().storedV13Environment()
    return (stored['wsl_distro'], stored['wsl_user']) if stored['exec_mode'] == 'wsl' else ('own', '')


# --------------------------------------------------------------------------- Readiness of a looked-after environment

# an environment another program looks after is checked for real: FoamFlow cannot assume what it did not set up
HOST_CHECKS = (('mpirun', 'mpirun available'),)
PROBED_TOOLS = ('foamRun', 'foamMultiRun', 'checkMesh', 'decomposePar', 'reconstructPar', 'mpirun')


def readiness_checks() -> tuple:
    """The checks of Run All Checks: the eight, and mpirun when another program looks after the environment."""
    return CHECKS + HOST_CHECKS if _host().lookedAfter() else CHECKS


async def probe_environment():
    """``(validation, {tool: found})`` of the environment in use when another program looks after it; else None."""
    if not _host().lookedAfter():
        return None
    import tempfile
    from foamflow.services.local_parallel_service import LocalParallelService
    from foamflow_core.environment_manager import EnvironmentManager
    executor = EnvironmentManager.instance().get_executor()
    validation = await executor.validate()
    if not validation.valid:
        return validation, {}
    _code, output = await LocalParallelService._run_target_probe(
        executor, Path(tempfile.gettempdir()), PROBED_TOOLS)
    return validation, LocalParallelService._parse_probe(output)[1]


def run_check_probed(key: str, probe):
    """``run_check`` with the answer of ``probe_environment`` (None: as without it)."""
    if probe is None or key == 'writable_case':
        return run_check(key)
    validation, tools = probe
    if key in ('install_path', 'exec_mode'):
        if key == 'install_path' and not validation.valid:
            return _fail(validation.error_message or _host().repairText())
        return run_check(key)
    if not validation.valid:
        return _warn('Not checked: the environment itself did not answer')
    if tools.get(key):
        return _pass(f'Found in the environment {_host().host()} looks after')
    return _fail(f'{key} is missing. {_host().repairText()}')
