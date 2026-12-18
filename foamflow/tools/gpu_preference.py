# -*- coding: utf-8 -*-
"""Run the 3D view on the dedicated graphics processor (GH S12-GPU).  No Qt.

On a laptop or workstation with two graphics processors, Windows starts an
OpenGL program on the integrated one unless the program is listed under
``HKCU\\Software\\Microsoft\\DirectX\\UserGpuPreferences`` (the list behind
Windows Settings > Display > Graphics).  Windows reads it when a process
starts, so it must be written before FoamFlow's first OpenGL context:

* at install time:  ``python -m foamflow.tools.gpu_preference --apply``
  (run with the interpreter FoamFlow will start with);
* or, as a safety net, by :func:`earlyCheck` at the very start of
  ``foamflow.main.main()``, before QApplication.  The normal path reads one
  small JSON marker and returns.  The first time on a PC it lists the
  adapters (DXGI, about 50 ms); if a dedicated processor exists and the value
  is not set, it writes it and starts the same command again once, then this
  process exits.

Guards: at most one relaunch per executable (marker saved before the spawn,
and the child gets ``FOAMFLOW_GPU_CHILD=1`` so it never relaunches); if the
spawn fails, this process carries on; nothing happens under the offscreen Qt
platform, under pytest, off Windows, or with software OpenGL; a value FoamFlow
did not write is never changed; the choice "System default" removes the one
value FoamFlow wrote.

A shared ``python.exe`` (one outside the FoamFlow folder, such as Anaconda's)
is written too while :data:`SHARED_PYTHON_ALLOWED` is True (the owner approved
this on 2026-11-10: FoamFlow is started from a shared Anaconda Python).  The
value then applies to every program started with that ``python.exe``.  With
the flag False a shared interpreter is only logged.

The marker is re-evaluated when the user picks another "Graphics processor"
setting, or when :func:`lateCheck` (run off the GUI thread after the first 3D
view opens) finds that the adapter list changed, e.g. a docked eGPU.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Callable, List, Optional

from foamflow.base.render import gpu_select as G

logger = logging.getLogger(__name__)

CHILD_ENV = 'FOAMFLOW_GPU_CHILD'
MARKER_NAME = 'gpu_preference.json'

# Owner decision 2026-11-10: also write the preference for a shared python.exe.
SHARED_PYTHON_ALLOWED = True


def exeAllowed(exe: str) -> bool:
    """May FoamFlow write the graphics preference of ``exe``?"""
    return SHARED_PYTHON_ALLOWED or G.isExeOwned(exe)


# ---------------------------------------------------------------------- #
# marker / setting file (%LOCALAPPDATA%/FoamFlow/gpu_preference.json)
# ---------------------------------------------------------------------- #
def markerPath() -> Path:
    base = os.environ.get('LOCALAPPDATA') or str(Path.home())
    return Path(base) / 'FoamFlow' / MARKER_NAME


def loadState(path: Optional[Path] = None) -> dict:
    path = path or markerPath()
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        logger.warning('GPU preference marker unreadable: %s', path, exc_info=True)
        return {}


def saveState(state: dict, path: Optional[Path] = None) -> bool:
    path = path or markerPath()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f'.{os.getpid()}.tmp')
        tmp.write_text(json.dumps(state, indent=1, sort_keys=True), encoding='utf-8')
        os.replace(tmp, path)
        return True
    except OSError:
        logger.warning('GPU preference marker could not be saved: %s', path, exc_info=True)
        return False


def preference(state: Optional[dict] = None) -> str:
    """The "Graphics processor" setting: auto / integrated / system."""
    value = (state if state is not None else loadState()).get('preference')
    return value if value in G.PREFERENCES else G.DEFAULT_PREFERENCE


def setPreference(value: str, exe: Optional[str] = None, path: Optional[Path] = None,
                  apply: Callable[[str, str], bool] = G.applyDecision,
                  read: Callable[[str], Optional[str]] = G.readPreference) -> None:
    """Store the setting.  "System default" removes FoamFlow's value now; the
    other choices are applied by :func:`earlyCheck` at the next start."""
    value = value if value in G.PREFERENCES else G.DEFAULT_PREFERENCE
    exe = exe or G.runningExecutable()
    state = loadState(path)
    state['preference'] = value
    entry = state.setdefault('exes', {}).get(exe)
    if value == G.PREF_SYSTEM and entry and entry.get('wrote'):
        if read(exe) == entry['wrote'] and apply(G.ACTION_REMOVE, exe):
            entry['wrote'] = None
    saveState(state, path)


# ---------------------------------------------------------------------- #
# evaluation
# ---------------------------------------------------------------------- #
def _skipReason(environ) -> Optional[str]:
    if sys.platform != 'win32':
        return 'not Windows'
    if environ.get(CHILD_ENV):
        return 'relaunched child'
    if environ.get('QT_QPA_PLATFORM', '').lower() in ('offscreen', 'minimal'):
        return 'offscreen'
    if environ.get('FOAMFLOW_SOFTWARE_OPENGL', '').strip().lower() in ('1', 'true', 'yes', 'on'):
        return 'software OpenGL'
    if 'PYTEST_CURRENT_TEST' in environ or 'pytest' in sys.modules:
        return 'test run'
    return None


def evaluate(exe: str, state: dict, adapters: List[G.Adapter], exeOwned: bool,
             apply: Callable[[str, str], bool] = G.applyDecision,
             read: Callable[[str], Optional[str]] = G.readPreference) -> str:
    """Decide and apply for ``exe``; updates ``state`` (not saved).  Returns the action."""
    pref = preference(state)
    entry = state.setdefault('exes', {}).setdefault(exe, {})
    action = G.decide(pref, adapters, exeOwned, read(exe), entry.get('wrote'))
    if action in (G.ACTION_WRITE_HIGH, G.ACTION_WRITE_LOW):
        if apply(action, exe):
            entry['wrote'] = G.VALUE_HIGH if action == G.ACTION_WRITE_HIGH else G.VALUE_LOW
        else:
            action = G.ACTION_NONE
    elif action == G.ACTION_REMOVE:
        if apply(action, exe):
            entry['wrote'] = None
    elif action == G.ACTION_LOG_ONLY:
        logger.info('A %s graphics processor is available, but %s is a shared Python, so '
                    'FoamFlow does not change its graphics preference. Set it in Windows '
                    'Settings > Display > Graphics, or start FoamFlow from its own environment.',
                    'dedicated' if pref == G.PREF_AUTO else 'integrated', exe)
    entry['preference'] = pref
    entry['action'] = action          # log-only is re-evaluated at the next start
    entry['signature'] = G.adapterSignature(adapters)
    entry.pop('stale', None)
    logger.info('Graphics adapters: %s; preference %s; action %s for %s',
                '; '.join(f'{a.name} ({a.kind})' for a in adapters) or 'none found', pref, action, exe)
    return action


def earlyCheck(argv: Optional[List[str]] = None, environ=None, *,
               exe: Optional[str] = None, markerFile: Optional[Path] = None,
               enumerate_: Callable[[], Optional[List[G.Adapter]]] = G.enumerateAdaptersBounded,
               spawn: Callable = subprocess.Popen, exit_: Callable[[int], None] = sys.exit,
               exeOwned: Optional[bool] = None,
               apply: Callable[[str, str], bool] = G.applyDecision,
               read: Callable[[str], Optional[str]] = G.readPreference) -> Optional[str]:
    """Call first in ``main()``, before QApplication.  Never raises.

    Returns the action taken (or None when nothing was evaluated).  After a
    write it relaunches the same command once and exits this process.
    """
    try:
        environ = os.environ if environ is None else environ
        if _skipReason(environ):
            return None
        exe = exe or G.runningExecutable()
        state = loadState(markerFile)
        entry = state.get('exes', {}).get(exe)
        if entry and entry.get('preference') == preference(state) and not entry.get('stale')                 and entry.get('action') != G.ACTION_LOG_ONLY:
            return None                                     # normal path: one file read
        adapters = enumerate_()
        if adapters is None:
            return None                                     # timed out: try again next start
        owned = exeAllowed(exe) if exeOwned is None else exeOwned
        action = evaluate(exe, state, adapters, owned, apply=apply, read=read)
        entry = state['exes'][exe]
        relaunch = action in (G.ACTION_WRITE_HIGH, G.ACTION_WRITE_LOW) and not entry.get('relaunched')
        if relaunch:
            entry['relaunched'] = True
        if not saveState(state, markerFile):
            relaunch = False                                # no marker, no relaunch: loop guard
        if relaunch and str(environ.get('FOAMFLOW_HOST_WINDOW_FILE', '')).strip():
            relaunch = False    # hosted: the host knows this process; the preference holds from the next start
            logger.info('Hosted window: no relaunch for the graphics preference; it applies from the next start')
        if not relaunch:
            return action
        argv = list(argv if argv is not None else getattr(sys, 'orig_argv', sys.argv))
        command = [exe] + argv[1:]
        childEnv = dict(environ)
        childEnv[CHILD_ENV] = '1'
        try:
            spawn(command, env=childEnv, cwd=os.getcwd())
        except OSError:
            logger.warning('Relaunch on the new graphics processor failed; continuing here',
                           exc_info=True)
            return action
        logger.info('Restarted on the preferred graphics processor: %s', command)
        exit_(0)
        return action
    except SystemExit:
        raise
    except Exception:
        logger.warning('Graphics processor check failed; continuing', exc_info=True)
        return None


def lateCheck(glRenderer: str = '', exe: Optional[str] = None, markerFile: Optional[Path] = None,
              enumerate_: Callable[[], Optional[List[G.Adapter]]] = G.enumerateAdaptersBounded) -> None:
    """Off the GUI thread, after the first 3D view: log the adapters and the one the
    context runs on, and mark the executable for re-evaluation if the adapters changed."""
    try:
        exe = exe or G.runningExecutable()
        adapters = enumerate_() or []
        kinds = {a.kind for a in adapters}
        context = G.classifyAdapter(glRenderer)
        logger.info('Graphics adapters: %s; the 3D view runs on %s (%s)',
                    '; '.join(f'{a.name} ({a.kind})' for a in adapters) or 'none found',
                    glRenderer or 'unknown', context)
        if G.KIND_DEDICATED in kinds and context == G.KIND_INTEGRATED \
                and preference() == G.PREF_AUTO:
            logger.warning('A dedicated graphics processor is present but the 3D view runs on '
                           'the integrated one (%s).', exe)
        state = loadState(markerFile)
        entry = state.get('exes', {}).get(exe)
        if entry is not None and adapters and entry.get('signature') != G.adapterSignature(adapters):
            entry['stale'] = True          # 'relaunched' stays: at most one relaunch per exe
            saveState(state, markerFile)
            logger.info('Graphics adapters changed; the preference is checked at the next start')
    except Exception:
        logger.warning('Graphics adapter late check failed', exc_info=True)


# ---------------------------------------------------------------------- #
# install-time command line
# ---------------------------------------------------------------------- #
def main(args: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog='python -m foamflow.tools.gpu_preference',
                                     description='Run the FoamFlow 3D view on the dedicated graphics processor.')
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--apply', action='store_true', help='write the preference if a dedicated GPU exists')
    group.add_argument('--remove', action='store_true', help='remove the value FoamFlow wrote')
    group.add_argument('--status', action='store_true', help='show adapters and the current value')
    parser.add_argument('--exe', help='executable FoamFlow starts with (default: this Python)')
    opts = parser.parse_args(args)
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    exe = os.path.abspath(opts.exe) if opts.exe else G.runningExecutable()
    adapters = G.enumerateAdapters()
    if opts.status:
        for a in adapters:
            print(f'{a.kind:10s} {a.name}')
        print(f'{exe}: {G.readPreference(exe) or "(not set)"}')
        return 0
    if opts.remove:
        setPreference(G.PREF_SYSTEM, exe=exe)
        return 0
    state = loadState()
    # an explicit --exe is the installer naming FoamFlow's own interpreter
    action = evaluate(exe, state, adapters, exeAllowed(exe) or bool(opts.exe))
    state['exes'][exe]['relaunched'] = True     # installed: the first start needs no relaunch
    saveState(state)
    print(f'{exe}: {action}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
