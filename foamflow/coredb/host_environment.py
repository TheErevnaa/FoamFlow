# -*- coding: utf-8 -*-
"""The execution environment the program that started FoamFlow set for this session.

A host program (Erevnaa.AI, a launcher, a test rig) starts FoamFlow with variables; FoamFlow reads
them once, at start, before its first look at the OpenFOAM environment:

=================================  ==========================================================
``FOAMFLOW_EXEC_MODE``             exec_mode (wsl, native, container)
``FOAMFLOW_WSL_DISTRO``            wsl_distro; also exec_mode wsl and wsl_mode existing
``FOAMFLOW_WSL_USER``              wsl_user
``FOAMFLOW_OPENFOAM_BASHRC``       bashrc (and install_path, when that is not given)
``FOAMFLOW_OPENFOAM_INSTALL_PATH`` install_path (and bashrc, when that is not given)
``FOAMFLOW_ENVIRONMENT_MANAGED_BY`` the program that looks after the environment
``FOAMFLOW_MAX_CORES``             max_cores
``FOAMFLOW_RUN_LOCATION``          run_location (in_place, staged)
``FOAMFLOW_STAGING_ROOT``          staging_root
=================================  ==========================================================

Rules, for the person and for an API client alike:

* a session value wins over the stored one (``AppSettings`` asks ``value`` first, so every reader
  of the settings sees it) and is never written to the settings file;
* a key a variable set is *fixed*: it is shown with ``reason(key)`` ("Set by Erevnaa.AI") and a
  different value is refused with that reason;
* under ``FOAMFLOW_ENVIRONMENT_MANAGED_BY`` every environment key is fixed, the managed WSL machine is
  not available, and a missing part is reported with ``repairText`` -- FoamFlow changes nothing;
* a value that cannot be used (not one of the choices, an unsafe path) is ignored, logged and
  listed in ``problems``.

A second session source is the marker file of a WSL machine another program looks after
(``foamflow.services.host_marker``): its values win over the stored *managed* environment but fix
nothing, so the person may still choose a machine of their own.

No Qt and no settings access here: this module is read by ``AppSettings`` itself.
"""
from __future__ import annotations

import logging
import os
import platform
import re
import threading
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

VAR_EXEC_MODE = 'FOAMFLOW_EXEC_MODE'
VAR_WSL_DISTRO = 'FOAMFLOW_WSL_DISTRO'
VAR_WSL_USER = 'FOAMFLOW_WSL_USER'
VAR_BASHRC = 'FOAMFLOW_OPENFOAM_BASHRC'
VAR_INSTALL_PATH = 'FOAMFLOW_OPENFOAM_INSTALL_PATH'
VAR_MANAGED_BY = 'FOAMFLOW_ENVIRONMENT_MANAGED_BY'
VAR_MAX_CORES = 'FOAMFLOW_MAX_CORES'
VAR_RUN_LOCATION = 'FOAMFLOW_RUN_LOCATION'
VAR_STAGING_ROOT = 'FOAMFLOW_STAGING_ROOT'
VARIABLES = (VAR_EXEC_MODE, VAR_WSL_DISTRO, VAR_WSL_USER, VAR_BASHRC, VAR_INSTALL_PATH, VAR_MANAGED_BY,
             VAR_MAX_CORES, VAR_RUN_LOCATION, VAR_STAGING_ROOT)

STORED, ENVIRONMENT, MARKER = 'stored', 'environment', 'marker'
EXEC_MODES = ('wsl', 'native', 'container')
RUN_LOCATIONS = ('in_place', 'staged')
DEFAULT_USER = 'foamuser'
# the keys of the execution environment; the run limits are fixed one by one, by their own variable
ENVIRONMENT_KEYS = ('backend', 'exec_mode', 'wsl_mode', 'wsl_distro', 'wsl_user', 'bashrc', 'install_path',
                    'container_image', 'container_engine')
RUN_KEYS = ('max_cores', 'run_location', 'staging_root')
UNNAMED_HOST = 'the program that started FoamFlow'
MAX_CORES_LIMIT = 4096

_POSIX_PATH = re.compile(r'^/[A-Za-z0-9._+@-]+(?:/[A-Za-z0-9._+@-]+)*$')
_DISTRO = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._ -]{0,62}$')
_USER = re.compile(r'^[a-z_][a-z0-9_-]{0,31}$')
_HOST = re.compile(r"^[^\W_][\w .,&()'+-]{0,63}$")
# folders of the machine itself, and folders a machine empties on its own
_NOT_FOR_RUNS = ('bin', 'boot', 'dev', 'etc', 'lib', 'lib32', 'lib64', 'libx32', 'proc', 'root', 'run', 'sbin',
                 'snap', 'sys', 'tmp', 'usr')


# ------------------------------------------------------------------ what a value may be

def pathProblem(text) -> str:
    """Why ``text`` cannot name a file or folder inside the machine, or ''."""
    if not isinstance(text, str) or not _POSIX_PATH.fullmatch(text):
        return ('must be an absolute Linux path made of letters, digits and . _ + @ - '
                '(for example /opt/openfoam13/etc/bashrc)')
    if any(part in ('.', '..') for part in text.split('/')):
        return 'must not contain "." or ".." as a folder'
    return ''


def distroProblem(text) -> str:
    return '' if isinstance(text, str) and _DISTRO.fullmatch(text) else \
        'must be the name of a WSL distribution (letters, digits, space and . _ -)'


def userProblem(text) -> str:
    return '' if isinstance(text, str) and _USER.fullmatch(text) else \
        'must be a Linux user name (lower case letters, digits, _ and -)'


def hostNameProblem(text) -> str:
    return '' if isinstance(text, str) and _HOST.fullmatch(text) else \
        'must be a program name of at most 64 letters, digits, spaces and common punctuation'


def coresProblem(value) -> str:
    """Why ``value`` is not a core limit (None means no limit), or ''."""
    if value is None:
        return ''
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_CORES_LIMIT:
        return f'must be a whole number from 1 to {MAX_CORES_LIMIT}, or empty for no limit'
    return ''


def stagingRootProblem(text) -> str:
    """Why ``text`` is not a folder inside the machine that may hold staged runs, or ''."""
    problem = pathProblem(text)
    if problem:
        return problem.replace('/opt/openfoam13/etc/bashrc', '/home/foamuser/runs')
    parts = text.strip('/').split('/')
    if len(parts) < 2:
        return 'must be a folder of its own, at least two levels deep (for example /home/foamuser/runs)'
    if parts[0] == 'mnt' and len(parts[1]) == 1:
        return ('must be inside the machine, not on a Windows drive (/mnt/...): a staged run exists to keep '
                'the solver off the mounted drive (for example /home/foamuser/runs)')
    if parts[0] in _NOT_FOR_RUNS:
        return f'must not be under /{parts[0]} (for example /home/foamuser/runs)'
    if parts[0] == 'home' and len(parts) < 3:
        return 'must be a folder of its own below the home folder (for example /home/foamuser/runs)'
    return ''


def installOfBashrc(bashrc: str) -> str:
    """The install folder a bashrc belongs to (<install>/etc/bashrc), or ''."""
    tail = '/etc/bashrc'
    return bashrc[:-len(tail)] if bashrc.endswith(tail) and len(bashrc) > len(tail) else ''


# ------------------------------------------------------------------ the session

@dataclass(frozen=True)
class HostEnvironment:
    """What the variables of this process say."""
    values: dict = field(default_factory=dict)
    managedBy: str = ''
    problems: tuple = ()             # ({'variable', 'value', 'problem'}, ...)

    @property
    def active(self) -> bool:
        return bool(self.values) or bool(self.managedBy)


@dataclass(frozen=True)
class MarkedMachine:
    """A WSL machine another program looks after (its marker file, checked)."""
    distro: str
    user: str
    bashrc: str
    owner: str

    @property
    def values(self) -> dict:
        return {'exec_mode': 'wsl', 'wsl_mode': 'existing', 'wsl_distro': self.distro, 'wsl_user': self.user,
                'bashrc': self.bashrc, 'install_path': installOfBashrc(self.bashrc) or '/opt/openfoam13'}


def parse(environ) -> HostEnvironment:
    """The host environment ``environ`` describes. Bad values are left out and reported."""
    problems, values = [], {}

    def read(name):
        text = environ.get(name)
        return text.strip() if isinstance(text, str) and text.strip() else None

    def reject(name, text, why):
        problems.append({'variable': name, 'value': str(text)[:200], 'problem': why})

    def take(name, key, check):
        text = read(name)
        if text is None:
            return
        why = check(text)
        if why:
            reject(name, text, why)
        else:
            values[key] = text

    def choice(choices):
        return lambda text: '' if text in choices else f'must be one of {", ".join(choices)}'

    take(VAR_EXEC_MODE, 'exec_mode', choice(EXEC_MODES))
    take(VAR_WSL_DISTRO, 'wsl_distro', distroProblem)
    take(VAR_WSL_USER, 'wsl_user', userProblem)
    take(VAR_BASHRC, 'bashrc', pathProblem)
    take(VAR_INSTALL_PATH, 'install_path', pathProblem)
    take(VAR_RUN_LOCATION, 'run_location', choice(RUN_LOCATIONS))
    take(VAR_STAGING_ROOT, 'staging_root', stagingRootProblem)

    if 'wsl_distro' in values:
        if 'exec_mode' not in values and platform.system() == 'Windows':
            values['exec_mode'] = 'wsl'
        values['wsl_mode'] = 'existing'
        values.setdefault('wsl_user', DEFAULT_USER)
    if 'bashrc' in values and 'install_path' not in values and installOfBashrc(values['bashrc']):
        values['install_path'] = installOfBashrc(values['bashrc'])
    elif 'install_path' in values and 'bashrc' not in values and read(VAR_BASHRC) is None:
        values['bashrc'] = values['install_path'] + '/etc/bashrc'

    cores = read(VAR_MAX_CORES)
    if cores is not None:
        number = int(cores) if re.fullmatch(r'[0-9]{1,6}', cores) else 0
        why = coresProblem(number)
        if why:
            reject(VAR_MAX_CORES, cores, why)
        else:
            values['max_cores'] = number

    managedBy = read(VAR_MANAGED_BY) or ''
    if managedBy and hostNameProblem(managedBy):
        # still looked after by someone: the rules of a looked-after environment hold, without the name
        reject(VAR_MANAGED_BY, managedBy, hostNameProblem(managedBy))
        managedBy = UNNAMED_HOST
    if managedBy:
        values['wsl_mode'] = 'existing'
    return HostEnvironment(values, managedBy, tuple(problems))


_lock = threading.RLock()
_host = None                         # HostEnvironment: read once
_marker = None                       # MarkedMachine in use this session


def load(environ=None) -> HostEnvironment:
    """Read the variables now (``main`` calls this first; the first reader does otherwise)."""
    global _host
    with _lock:
        _host = parse(os.environ if environ is None else environ)
        for problem in _host.problems:
            logger.warning('%s=%r is ignored: it %s', problem['variable'], problem['value'], problem['problem'])
        if _host.active:
            logger.info('Execution environment set by %s for this session: %s', host() or UNNAMED_HOST,
                        ', '.join(f'{k}={v}' for k, v in _host.values.items()))
        return _host


def current() -> HostEnvironment:
    return _host if _host is not None else load()


def reset() -> None:
    """Forget the variables and the marker (tests)."""
    global _host, _marker
    with _lock:
        _host, _marker = None, None


def useMarker(machine) -> None:
    """Use ``machine`` (a MarkedMachine) this session, or None for the stored environment."""
    global _marker
    with _lock:
        _marker = machine


def marker():
    return _marker


# ------------------------------------------------------------------ what readers ask

def value(key: str, default=None):
    """The session value of ``key``, or ``default`` when the stored one holds."""
    values = current().values
    if key in values:
        return values[key]
    if _marker is not None and not current().active:
        return _marker.values.get(key, default)
    return default


def isFixed(key: str) -> bool:
    """May ``key`` not be changed in this session?"""
    environment = current()
    return key in environment.values or (bool(environment.managedBy) and key in ENVIRONMENT_KEYS)


def isActive() -> bool:
    """Does anything but the stored settings decide the environment now?"""
    return current().active or _marker is not None


def environmentFixed() -> bool:
    """Do the variables decide any part of the execution environment (not only the run limits)?"""
    return any(isFixed(key) for key in ENVIRONMENT_KEYS)


def source(key: str = '') -> str:
    """Where the value of ``key`` comes from; without a key, where the environment as a whole does."""
    if key:
        if isFixed(key):
            return ENVIRONMENT
        return MARKER if _marker is not None and not current().active and key in _marker.values else STORED
    if current().active:
        return ENVIRONMENT
    return MARKER if _marker is not None else STORED


def host() -> str:
    """The program that set or looks after the environment, or ''."""
    environment = current()
    if environment.managedBy:
        return environment.managedBy
    if environment.active:
        return UNNAMED_HOST
    return _marker.owner if _marker is not None else ''


def lookedAfter() -> bool:
    """Does another program look after the environment? Then FoamFlow never offers to change it."""
    return bool(current().managedBy) or (_marker is not None and not current().active)


def reason(key: str = '') -> str:
    """What the dialog shows beside a fixed value."""
    return f'Set by {host()}' if host() else ''


def refusal(key: str) -> str:
    """Why another value for a fixed ``key`` is refused, and what is accepted."""
    if key == 'wsl_mode' and current().managedBy:
        return (f'{reason()}: FoamFlow cannot set up or use a managed WSL machine while {host()} looks after '
                'the environment. wsl_mode stays existing.')
    return (f'{reason()} for this session: {key} cannot be changed here. Change it in {host()}, or start '
            'FoamFlow on its own to use the stored value.')


def repairText() -> str:
    """What to do about a missing part of an environment another program looks after."""
    name = host()
    if not lookedAfter():
        return ''
    if name == UNNAMED_HOST:
        return f'Missing in the environment {name} looks after. Repair it there.'
    return (f'Missing in the environment {name} looks after. Open {name} › Settings › Apps › '
            'Engineering environment and choose Repair.')


def variables() -> dict:
    """The session as variables, for a FoamFlow process this one starts (it inherits the variables; a
    marker machine it would otherwise have to find again)."""
    if _marker is None or current().active:
        return {}
    return {VAR_EXEC_MODE: 'wsl', VAR_WSL_DISTRO: _marker.distro, VAR_WSL_USER: _marker.user,
            VAR_BASHRC: _marker.bashrc, VAR_MANAGED_BY: _marker.owner}
