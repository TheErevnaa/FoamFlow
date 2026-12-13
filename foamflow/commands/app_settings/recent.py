# -*- coding: utf-8 -*-
"""File > Open Recent's list (S5-6 part B3), moved from
``foamflow/view/main_window/recent_projects.py``, which keeps the menu.

The list lives in AppSettings (``recent_project_paths_v1``), newest first, at
most ``MAX_RECENT_PROJECTS`` folders, one entry per folder. A folder that no
longer exists stays in the list (the menu shows it disabled).
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import List, Union

from foamflow.coredb.app_settings import AppSettings

logger = logging.getLogger(__name__)

MAX_RECENT_PROJECTS = 10


def _key(path: Union[str, Path]) -> str:
    """Comparison key: absolute, normalised, case-insensitive where the file
    system is (Windows)."""
    return os.path.normcase(os.path.normpath(os.path.abspath(str(path))))


def recentProjects() -> List[Path]:
    """The stored folders, newest first, de-duplicated and capped."""
    result: List[Path] = []
    seen = set()
    for item in AppSettings.getRecentProjectPaths():
        key = _key(item)
        if key in seen:
            continue
        seen.add(key)
        result.append(Path(item))
        if len(result) >= MAX_RECENT_PROJECTS:
            break
    return result


def recordOpenedProject(path: Union[str, Path, None]) -> None:
    """Put ``path`` at the top of the list (moving it if already there)."""
    if path is None or not str(path).strip():
        return
    text = os.path.normpath(os.path.abspath(str(path)))
    key = _key(text)
    paths = [text] + [str(p) for p in recentProjects() if _key(p) != key]
    try:
        AppSettings.setRecentProjectPaths(paths[:MAX_RECENT_PROJECTS])
    except Exception:
        logger.warning('Could not record %s as a recent project', text, exc_info=True)


def clearRecentProjects() -> None:
    AppSettings.setRecentProjectPaths([])


def listing() -> dict:
    """The menu's rows: path and whether the folder exists (a missing one is disabled)."""
    return {'projects': [{'path': str(p), 'exists': p.is_dir()} for p in recentProjects()]}
