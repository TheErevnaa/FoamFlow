#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P4 SCN-04: rename and duplicate a saved scene.

Pure helpers over ``ResultsWorkspaceStateManager`` (the same store the
Scenes page and the results tree read), plus the two card buttons the Scenes
page adds to every saved-scene card.
"""
import logging

from foamflow.commands.results_graphics import client as _gclient   # results.scenes.*

from PySide6.QtWidgets import QInputDialog, QMessageBox, QPushButton

from foamflow.base.graphic.scene_model import ResultsWorkspaceStateManager, Scene

logger = logging.getLogger(__name__)


def sceneNames(manager=ResultsWorkspaceStateManager) -> set:
    try:
        return {s.name for s in manager.scenes()}
    except Exception:
        return set()


def uniqueName(base: str, taken: set) -> str:
    """``base`` if free, else ``base (2)``, ``base (3)`` ..."""
    base = base.strip()
    if base not in taken:
        return base
    n = 2
    while f'{base} ({n})' in taken:
        n += 1
    return f'{base} ({n})'


def renameScene(scene: Scene, newName: str, manager=ResultsWorkspaceStateManager) -> str:
    """Rename in place and persist; refuses an empty name or one another
    scene already has (``ValueError``)."""
    newName = (newName or '').strip()
    if not newName:
        raise ValueError('A scene needs a name.')
    if newName == scene.name:
        return newName
    others = {s.name for s in manager.scenes() if s.uuid != scene.uuid}
    if newName in others:
        raise ValueError(f'A scene called "{newName}" already exists.')
    # results.scenes.rename: the stored scene renamed, then this one
    _gclient.scene_rename(scene, newName)
    return newName


def duplicateScene(scene: Scene, manager=ResultsWorkspaceStateManager) -> Scene:
    """A new scene with a new uuid, the same members, camera and look, and the
    name ``<name> copy`` (made unique)."""
    # results.scenes.duplicate: a new uuid, the same members, camera and look,
    # the name made unique with the rule of uniqueName below
    out = _gclient.scene_duplicate(scene)
    for twin in manager.scenes():
        if str(twin.uuid) == out['scene']:
            return twin


# ---------------------------------------------------------------------- #
# Scenes page wiring
def addSceneCardButtons(page, row, name: str, scene: Scene) -> None:
    """Rename… and Duplicate on a saved-scene card."""
    for suffix, text, slot in (
            ('rename', page.tr('Rename…'), lambda: promptRename(page, scene)),
            ('duplicate', page.tr('Duplicate'), lambda: duplicateFromPage(page, scene))):
        button = QPushButton(text)
        button.setObjectName(f'{name}.{suffix}')
        button.clicked.connect(slot)
        row.addWidget(button)


def _afterChange(page):
    populate = getattr(page._workspace, '_populate', None)
    if callable(populate):
        try:
            populate()          # the results tree lists scenes by name
        except Exception:
            logger.debug('scene_manage: tree not repopulated', exc_info=True)
    page.refresh()


def promptRename(page, scene: Scene) -> bool:
    name, ok = QInputDialog.getText(page, page.tr('Rename Scene'),
                                    page.tr('Scene name:'), text=scene.name)
    if not ok:
        return False
    try:
        renameScene(scene, name)
    except ValueError as exc:
        QMessageBox.warning(page, page.tr('Rename Scene'), str(exc))
        return False
    _afterChange(page)
    return True


def duplicateFromPage(page, scene: Scene):
    try:
        twin = duplicateScene(scene)
    except Exception as exc:
        logger.exception('scene_manage: duplicate failed')
        QMessageBox.warning(page, page.tr('Duplicate Scene'), str(exc))
        return None
    _afterChange(page)
    return twin
