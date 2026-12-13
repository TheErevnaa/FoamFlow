# -*- coding: utf-8 -*-
"""LOOK-16: File > Open Recent.

The list lives in AppSettings (``recent_project_paths_v1``), newest first,
at most ``MAX_RECENT_PROJECTS`` folders, one entry per folder. A folder that
no longer exists stays in the list but is shown disabled, so a project on an
unplugged drive comes back when the drive does.

Two entry points for the main window:
- ``recordOpenedProject(path)`` after a saved (non-temporary) project opened
  or was saved under a new name;
- ``installRecentMenu(fileMenu, beforeAction, openProject)`` once, which adds
  the "Open Recent" submenu and refreshes it every time it is about to show.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu

# S5-6 part B3: the list itself is the rule of the family app_settings
# (app_settings.recent_projects.list / .clear); this module keeps the menu.
from foamflow.commands.app_settings.recent import (  # noqa: F401 - the names the window and tests use
    MAX_RECENT_PROJECTS, _key, clearRecentProjects, recentProjects, recordOpenedProject)

logger = logging.getLogger(__name__)

MENU_OBJECT_NAME = 'menuOpenRecent'


def _tr(text: str) -> str:
    return QCoreApplication.translate('RecentProjects', text)


def refreshRecentMenu(menu: QMenu, openProject: Callable[[Path], None]) -> None:
    """Rebuild ``menu`` from the stored list."""
    menu.clear()
    projects = recentProjects()
    if not projects:
        empty = menu.addAction(_tr('No recent projects'))
        empty.setEnabled(False)
        return

    for index, path in enumerate(projects, start=1):
        exists = path.is_dir()
        label = '&{0}  {1}'.format(index % 10, str(path).replace('&', '&&'))
        if not exists:
            label += '  ' + _tr('(not found)')
        action = QAction(label, menu)
        action.setData(str(path))
        action.setEnabled(exists)
        action.setToolTip(str(path) if exists else _tr('This folder no longer exists.'))
        action.triggered.connect(lambda _checked=False, p=path: openProject(p))
        menu.addAction(action)

    menu.addSeparator()
    clear = menu.addAction(_tr('Clear list'))
    clear.setObjectName('actionClearRecentProjects')
    clear.triggered.connect(clearRecentProjects)


def installRecentMenu(fileMenu: QMenu, beforeAction: Optional[QAction],
                      openProject: Callable[[Path], None]) -> QMenu:
    """Add "Open Recent" to ``fileMenu`` before ``beforeAction`` (or at the
    end) and keep it current. Returns the submenu."""
    menu = QMenu(_tr('Open &Recent'), fileMenu)
    menu.setObjectName(MENU_OBJECT_NAME)
    if beforeAction is not None:
        fileMenu.insertMenu(beforeAction, menu)
    else:
        fileMenu.addMenu(menu)
    menu.aboutToShow.connect(lambda: refreshRecentMenu(menu, openProject))
    refreshRecentMenu(menu, openProject)
    return menu
