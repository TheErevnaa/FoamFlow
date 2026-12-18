# -*- coding: utf-8 -*-
"""The project folder this window was opened for (``--project-folder DIR``), and whether a host runs it.

A program that hosts FoamFlow in a tab of its own project (Erevnaa.AI) starts it with
``--project-folder <project>``. For this run only, never stored:

* new projects, File > Open and Save As start in that folder (``AppSettings.getRecentLocation``);
* the local API may touch paths inside it (an extra allowed root);
* ``/v1/health`` and the discovery file report it as ``project_folder``.

A folder that does not exist or cannot be written is ignored with a warning: the window starts as without the
option.

``hosted()``: ``FOAMFLOW_HOST_WINDOW_FILE`` is set, so a host keeps a record of the pid of the window it shows;
the discovery file then says ``"hosted": true`` beside this window's ``"pid"``.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

HOST_WINDOW_VARIABLE = 'FOAMFLOW_HOST_WINDOW_FILE'

_folder: Optional[Path] = None


def problem(path) -> str:
    """Why ``path`` cannot be the project folder, or ''."""
    folder = Path(path)
    try:
        if not folder.is_absolute():
            return f'the project folder {path} is not an absolute path'
        if not folder.is_dir():
            return f'the project folder {path} does not exist'
    except OSError as error:
        return f'the project folder {path} cannot be read ({type(error).__name__})'
    from foamflow.core_utils.project_path_check import writeProbeError
    return writeProbeError(folder) or ''


def take(path) -> Optional[Path]:
    """Take ``path`` as this run's project folder; what was taken (None: refused, or ``path`` is None)."""
    global _folder
    if path is None:
        _folder = None
        return None
    why = problem(path)
    if why:
        logger.warning('--project-folder ignored: %s', why)
        _folder = None
        return None
    _folder = Path(os.path.abspath(Path(path)))
    logger.info('Project folder of this run: %s', _folder)
    return _folder


def get() -> Optional[Path]:
    return _folder


def text() -> Optional[str]:
    return None if _folder is None else str(_folder)


def roots() -> tuple:
    """The project folder as an extra allowed root of the local API (empty without one)."""
    return () if _folder is None else (_folder,)


def hosted() -> bool:
    return bool(os.environ.get(HOST_WINDOW_VARIABLE, '').strip())


__all__ = ['take', 'get', 'text', 'roots', 'hosted', 'problem', 'HOST_WINDOW_VARIABLE']
