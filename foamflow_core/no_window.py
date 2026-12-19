#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""No console window for background child processes.

FoamFlow.exe is a windowed (GUI) build with no console of its own.  When it
starts a console program (wsl.exe, bash, docker, gmsh, cmd, powershell, git,
ffmpeg ...) without CREATE_NO_WINDOW, Windows gives the child a new console,
and on Windows 11 that console is a visible Windows Terminal window that takes
the keyboard.  Every background launch in foamflow/ and foamflow_core/ passes
these kwargs; tests/test_no_console_window.py keeps it that way.

The only launches that do NOT use this helper are the ones that open a
terminal because the person asked for one (foamflow_core.run.openTerminal).

This module lives in foamflow_core so both packages can import it
(foamflow imports foamflow_core; this module imports nothing from foamflow).
"""

import subprocess
import sys

_IS_WINDOWS = sys.platform == 'win32'

# subprocess.CREATE_NO_WINDOW exists only on Windows builds of Python.
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)


def no_window_flags(flags: int = 0) -> int:
    """``flags`` with CREATE_NO_WINDOW added on Windows; ``flags`` unchanged elsewhere.

    Use it where a call already sets its own creationflags, e.g.
    ``creationflags=no_window_flags(subprocess.CREATE_NEW_PROCESS_GROUP)``.
    """
    flags = int(flags or 0)
    if _IS_WINDOWS:
        return flags | CREATE_NO_WINDOW
    return flags


def no_window_kwargs(creationflags: int = 0) -> dict:
    """Keyword arguments that keep a child console program hidden.

    Windows: ``{'creationflags': creationflags | CREATE_NO_WINDOW}``.
    Elsewhere: ``{'creationflags': creationflags}`` when non-zero, else ``{}``
    (POSIX refuses a non-zero creationflags, so a caller passes 0 there).

    Works for subprocess.run/Popen/check_output/check_call/call and for
    asyncio.create_subprocess_exec/_shell:  ``subprocess.run(cmd, **no_window_kwargs())``.
    """
    flags = no_window_flags(creationflags)
    if flags:
        return {'creationflags': flags}
    return {}
