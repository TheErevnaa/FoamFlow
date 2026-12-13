# -*- coding: utf-8 -*-
"""The WSL machine another program looks after, when FoamFlow is started on its own.

Erevnaa.AI keeps its OpenFOAM machine (``ErevnaaRuntime``) with the file ``/etc/erevnaa-runtime.json``::

    { "owner": "Erevnaa.AI", "version": 1, "name": "ErevnaaRuntime", "user": "foamuser",
      "bashrc": "/opt/openfoam13/etc/bashrc" }

In *managed* WSL mode, when FoamFlow's own machine (``OpenFOAM13Runtime``) is not registered, FoamFlow
looks for that file before it asks for a machine to be set up, and uses the marked machine as an
existing one for the session (``host_environment.useMarker``). It never writes in it, and a part that
is missing is reported, not installed. With no marker everything is as without this module.

What the search costs and starts:

* nothing at all outside managed WSL mode, when the managed machine is registered, or when the
  program that started FoamFlow set the environment;
* otherwise one ``wsl.exe --list`` (it starts no machine), then the file test in a machine. At start-up
  (``ensure()``) only in a running machine and in one named ``ErevnaaRuntime``; a machine that is
  stopped is started for the test only when the person or an API client asks for a check or a run
  (``ensure(full=True)``).

The file is another program's text: it is size-limited, parsed as JSON, and every field is checked
before it is used; it must name the machine it was found in (a copy of a marked machine is not it).
"""
from __future__ import annotations

import json
import logging
import platform

from foamflow.coredb import host_environment

logger = logging.getLogger(__name__)

MARKER_PATH = '/etc/erevnaa-runtime.json'
MARKER_VERSION = 1
KNOWN_NAME = 'ErevnaaRuntime'
MAX_MARKER_BYTES = 4096
LIST_TIMEOUT = 10
TEST_TIMEOUT = 30
# machines of other products that hold no OpenFOAM and are not to be started
_NEVER = ('docker-desktop', 'docker-desktop-data', 'rancher-desktop', 'rancher-desktop-data', 'podman-machine-default')

_state = {'light': False, 'full': False, 'said': False}


def reset() -> None:
    """Forget what was searched and said (tests)."""
    _state.update(light=False, full=False, said=False)


def parseMarker(text, distro: str):
    """``(MarkedMachine, '')`` or ``(None, why it is not used)``."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError) as error:
        return None, f'it is not JSON ({error})'
    if not isinstance(data, dict):
        return None, 'it is not a JSON object'
    if type(data.get('version')) is not int or data['version'] != MARKER_VERSION:
        return None, f'its version {data.get("version")!r} is not {MARKER_VERSION}'
    for key, check in (('owner', host_environment.hostNameProblem), ('name', host_environment.distroProblem),
                       ('user', host_environment.userProblem), ('bashrc', host_environment.pathProblem)):
        why = check(data.get(key))
        if why:
            return None, f'its {key} {why}'
    if data['name'].lower() != distro.lower():
        return None, f'it names the machine {data["name"]}, not {distro}'
    if data['user'] == 'root':
        return None, 'its user is root, which OpenFOAM refuses'
    return host_environment.MarkedMachine(distro, data['user'], data['bashrc'], data['owner']), ''


def applies() -> bool:
    """Is FoamFlow on its own, in WSL mode, and set to its own managed machine?"""
    if platform.system() != 'Windows' or host_environment.current().active:
        return False
    from foamflow.commands.app_settings import rules
    from foamflow.coredb.app_settings import AppSettings
    stored = AppSettings.storedV13Environment()
    return stored['exec_mode'] == 'wsl' and \
        rules.stored_wsl_mode(stored['wsl_distro'], stored['wsl_user']) == 'managed'


async def _run(cmd, timeout):
    from foamflow_core.environment_manager import trackedCommunicate
    kwargs = {}
    if platform.system() == 'Windows':
        import subprocess
        kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW
    code, out, _err = await trackedCommunicate(cmd, timeout, **kwargs)
    return code, out


async def _machines(*flags) -> list:
    from foamflow_core.environment_manager import WSLExecutor, _decode_process_output
    code, out = await _run(['wsl.exe', '--list', *flags, '--quiet'], LIST_TIMEOUT)
    return WSLExecutor._parse_wsl_distro_list(_decode_process_output(out)) if code == 0 else []


async def _markerIn(distro: str):
    """The marked machine ``distro`` is, or None. Reads one file; the command is constant text."""
    try:
        code, out = await _run(['wsl.exe', '-d', distro, '-e', 'sh', '-c',
                                f'test -f {MARKER_PATH} && head -c {MAX_MARKER_BYTES + 1} {MARKER_PATH}'],
                               TEST_TIMEOUT)
    except Exception as error:  # noqa: BLE001 - a machine that does not answer is not the one
        logger.info('The WSL machine %s did not answer the marker test: %s', distro, error)
        return None
    if code != 0:
        return None
    if len(out) > MAX_MARKER_BYTES:
        logger.warning('%s in %s is not used: it is larger than %d bytes', MARKER_PATH, distro, MAX_MARKER_BYTES)
        return None
    machine, why = parseMarker(out.decode('utf-8', errors='replace'), distro)
    if machine is None:
        logger.warning('%s in %s is not used: %s', MARKER_PATH, distro, why)
    return machine


async def find(full: bool):
    """The marked machine, or None (also when FoamFlow's own machine is registered)."""
    from foamflow.commands.app_settings.rules import MANAGED_DISTRO
    registered = await _machines()
    if MANAGED_DISTRO in registered:
        return None
    candidates = [name for name in registered if name.lower() not in _NEVER]
    if not candidates:
        return None
    if not full:
        running = set(await _machines('--running'))
        candidates = [name for name in candidates if name in running or name == KNOWN_NAME]
    candidates.sort(key=lambda name: name != KNOWN_NAME)        # the known name first
    for name in candidates:
        machine = await _markerIn(name)
        if machine is not None:
            return machine
    return None


async def ensure(full: bool = False, again: bool = True, say: bool = True):
    """Use the marked machine when there is one and FoamFlow has none of its own. Returns it or None.

    ``full``: also look in stopped machines (a check or a run was asked for). ``again=False``: not a
    second time when this session has looked as widely before. ``say=False``: the sentence is said by the
    next call (before the window exists there is nowhere to show it)."""
    if host_environment.marker() is not None:
        if applies():
            if say:
                _sayOnce()
            return host_environment.marker()
        host_environment.useMarker(None)                        # the stored settings no longer ask for it
        _reloadExecutor()
        return None
    if not applies() or (not again and _state['full' if full else 'light']):
        return None
    try:
        machine = await find(full)
    except Exception as error:  # noqa: BLE001 - no wsl.exe, a hung list: as without a marker
        logger.info('The search for a marked WSL machine did not finish: %s', error)
        return None
    _state['light'] = True
    _state['full'] = _state['full'] or full
    if machine is None:
        return None
    host_environment.useMarker(machine)
    _reloadExecutor()
    if say:
        _sayOnce()
    return machine


def _reloadExecutor() -> None:
    from foamflow_core.environment_manager import EnvironmentManager
    EnvironmentManager.instance().reload()


def _sayOnce() -> None:
    if _state['said']:
        return
    _state['said'] = True
    from foamflow.commands.app_settings.rules import marker_note
    logger.info(marker_note())
    try:
        from foamflow.services.environment_warmup import EnvironmentWarmup
        EnvironmentWarmup.instance().banner.emit(marker_note())
    except RuntimeError:        # the window is gone
        logger.debug('the marker note could not be shown', exc_info=True)
