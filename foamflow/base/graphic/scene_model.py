#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Persisted Results Workspace scenes and display states.

Stored under ``/reports/resultsWorkspace`` because ``/reports`` is an
extensible schema container while the dedicated Results Workspace schema is
still evolving.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID, uuid4

from foamflow.coredb import coredb
from foamflow.coredb.libdb import E, nsmap

WORKSPACE_XPATH = '/reports/resultsWorkspace'
SCENES_XPATH = WORKSPACE_XPATH + '/scenes'
SCENE_XPATH = SCENES_XPATH + '/scene'
DISPLAY_STATES_XPATH = WORKSPACE_XPATH + '/displayStates'
DISPLAY_STATE_XPATH = DISPLAY_STATES_XPATH + '/displayState'


def _sceneXPath(uid: UUID) -> str:
    return f'{SCENE_XPATH}[uuid="{uid}"]'


def _displayStateXPath(uid: UUID) -> str:
    return f'{DISPLAY_STATE_XPATH}[uuid="{uid}"]'


@dataclass
class SceneMember:
    graphicUuid: UUID
    visible: bool = True
    opacity: float = 1.0

    @staticmethod
    def fromElement(e):
        return SceneMember(
            graphicUuid=UUID(e.find('graphicUuid', namespaces=nsmap).text),
            visible=(e.findtext('visible', default='true', namespaces=nsmap) == 'true'),
            opacity=float(e.findtext('opacity', default='1.0', namespaces=nsmap)),
        )

    def toElement(self):
        return E('member',
                 E('graphicUuid', str(self.graphicUuid)),
                 E('visible', self.visible),
                 E('opacity', str(self.opacity)))


@dataclass
class Scene:
    uuid: UUID
    name: str
    members: list[SceneMember] = field(default_factory=list)
    cameraJson: str = ''

    @staticmethod
    def new(name: str, graphicUuids: list[UUID], cameraJson: str = ''):
        return Scene(uuid=uuid4(), name=name,
                     members=[SceneMember(uid) for uid in graphicUuids],
                     cameraJson=cameraJson)

    @staticmethod
    def fromElement(e):
        membersElement = e.find('members', namespaces=nsmap)
        members = [] if membersElement is None else [
            SceneMember.fromElement(member)
            for member in membersElement.findall('member', namespaces=nsmap)]
        return Scene(uuid=UUID(e.find('uuid', namespaces=nsmap).text),
                     name=e.find('name', namespaces=nsmap).text,
                     members=members,
                     cameraJson=e.findtext('cameraJson', default='',
                                           namespaces=nsmap) or '')

    def toElement(self):
        membersElement = E('members')
        for member in self.members:
            membersElement.append(member.toElement())
        return E('scene', E('uuid', str(self.uuid)), E('name', self.name),
                 membersElement, E('cameraJson', self.cameraJson))


@dataclass
class DisplayState:
    uuid: UUID
    name: str
    visibleGraphics: list[UUID] = field(default_factory=list)
    cameraJson: str = ''

    @staticmethod
    def new(name: str, visibleGraphics: list[UUID], cameraJson: str = ''):
        return DisplayState(uuid=uuid4(), name=name,
                            visibleGraphics=visibleGraphics,
                            cameraJson=cameraJson)

    @staticmethod
    def fromElement(e):
        graphicsText = e.findtext('visibleGraphics', default='', namespaces=nsmap) or ''
        return DisplayState(
            uuid=UUID(e.find('uuid', namespaces=nsmap).text),
            name=e.find('name', namespaces=nsmap).text,
            visibleGraphics=[UUID(item) for item in graphicsText.split() if item],
            cameraJson=e.findtext('cameraJson', default='', namespaces=nsmap) or '',
        )

    def toElement(self):
        return E('displayState',
                 E('uuid', str(self.uuid)),
                 E('name', self.name),
                 E('visibleGraphics', ' '.join(str(uid) for uid in self.visibleGraphics)),
                 E('cameraJson', self.cameraJson))


class ResultsWorkspaceStateManager:
    @staticmethod
    def ensureBranch():
        db = coredb.CoreDB()
        if not db.exists('/reports'):
            db.addElement('/configuration', E('reports'))
        if not db.exists(WORKSPACE_XPATH):
            db.addElement('/reports', E('resultsWorkspace', E('scenes'), E('displayStates')))
        if not db.exists(SCENES_XPATH):
            db.addElement(WORKSPACE_XPATH, E('scenes'))
        if not db.exists(DISPLAY_STATES_XPATH):
            db.addElement(WORKSPACE_XPATH, E('displayStates'))

    @staticmethod
    def scenes() -> list[Scene]:
        if not coredb.loaded() or not coredb.CoreDB().exists(SCENES_XPATH):
            return []
        return [Scene.fromElement(e) for e in coredb.CoreDB().getElements(SCENE_XPATH)]

    @staticmethod
    def displayStates() -> list[DisplayState]:
        if not coredb.loaded() or not coredb.CoreDB().exists(DISPLAY_STATES_XPATH):
            return []
        return [DisplayState.fromElement(e)
                for e in coredb.CoreDB().getElements(DISPLAY_STATE_XPATH)]

    @staticmethod
    def addScene(scene: Scene) -> None:
        with coredb.CoreDB():
            ResultsWorkspaceStateManager.ensureBranch()
            coredb.CoreDB().addElement(SCENES_XPATH, scene.toElement())

    @staticmethod
    def updateScene(scene: Scene) -> None:
        with coredb.CoreDB():
            ResultsWorkspaceStateManager.ensureBranch()
            if coredb.CoreDB().exists(_sceneXPath(scene.uuid)):
                coredb.CoreDB().removeElement(_sceneXPath(scene.uuid))
            coredb.CoreDB().addElement(SCENES_XPATH, scene.toElement())

    @staticmethod
    def pruneGraphic(uid: UUID) -> None:
        """FA-A49-3: a deleted graphic leaves every scene and display state that held it."""
        manager = ResultsWorkspaceStateManager
        for scene in manager.scenes():
            if any(m.graphicUuid == uid for m in scene.members):
                scene.members = [m for m in scene.members if m.graphicUuid != uid]
                manager.updateScene(scene)
        for state in manager.displayStates():
            if uid in state.visibleGraphics:
                state.visibleGraphics = [g for g in state.visibleGraphics if g != uid]
                manager.updateDisplayState(state)

    @staticmethod
    def addDisplayState(state: DisplayState) -> None:
        with coredb.CoreDB():
            ResultsWorkspaceStateManager.ensureBranch()
            coredb.CoreDB().addElement(DISPLAY_STATES_XPATH, state.toElement())

    @staticmethod
    def updateDisplayState(state: DisplayState) -> None:
        with coredb.CoreDB():
            ResultsWorkspaceStateManager.ensureBranch()
            if coredb.CoreDB().exists(_displayStateXPath(state.uuid)):
                coredb.CoreDB().removeElement(_displayStateXPath(state.uuid))
            coredb.CoreDB().addElement(DISPLAY_STATES_XPATH, state.toElement())

    @staticmethod
    def removeScene(uid: UUID) -> None:
        with coredb.CoreDB():
            if coredb.CoreDB().exists(_sceneXPath(uid)):
                coredb.CoreDB().removeElement(_sceneXPath(uid))

    @staticmethod
    def removeDisplayState(uid: UUID) -> None:
        with coredb.CoreDB():
            if coredb.CoreDB().exists(_displayStateXPath(uid)):
                coredb.CoreDB().removeElement(_displayStateXPath(uid))
