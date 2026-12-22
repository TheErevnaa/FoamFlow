#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P4 VIEW-17: several simultaneous sections.

Every plane surface the viewed graphic draws is a section.  The section
tool's panel lists them in a "Sections" group:

* the check box shows or hides that section (the display items' own
  ``visibility``, persisted through ``markUpdated`` like the tree eye);
* "Edit" moves the live gizmo and panel to that section, so any of them can
  be dragged while the others stay drawn;
* "Copy plane here" now also draws the copy in the graphic, so a copy is a
  second live section instead of a plane surface left behind unseen.
"""
from __future__ import annotations

import asyncio
import logging

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QGridLayout, QGroupBox,
                               QLabel, QRadioButton)
from foamflow.core_utils import tasks

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# model
def _isPlane(uuid) -> tuple[bool, str]:
    from foamflow.base.scaffold.plane_scaffold import PlaneScaffold
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    scaffold = ScaffoldsDB().findScaffold(uuid)
    return isinstance(scaffold, PlaneScaffold), getattr(scaffold, 'name', str(uuid)[:8])


def sectionItems(view) -> dict:
    """{plane uuid: (name, [display items])} for every plane the view draws,
    in the order the controls were made."""
    out = {}
    for control in list(getattr(view, '_controls', {}).values()):
        item = getattr(control, 'displayItem', None)
        if item is None or getattr(control, '_closed', False):
            continue
        uuid = getattr(item, 'scaffoldUuid', None)
        if uuid in out:
            out[uuid][1].append(item)
            continue
        plane, name = _isPlane(uuid)
        if plane:
            out[uuid] = (name, [item])
    return out


def _persist(item) -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return              # no loop (tests): the field is still set
    tasks.spawn(_gclient.item_apply(item), owner=tasks.PROJECT, name='section display item update')


def setSectionShown(view, uuid, on: bool) -> int:
    """Show or hide every display item drawing ``uuid``; returns the count."""
    entry = sectionItems(view).get(uuid)
    if entry is None:
        return 0
    for item in entry[1]:
        if bool(item.visibility) != bool(on):
            item.visibility = bool(on)
            _persist(item)
    return len(entry[1])


def _graphicOf(view):
    graphic = getattr(view, '_graphic', None)
    if graphic is not None:
        return graphic
    for control in getattr(view, '_controls', {}).values():
        graphic = getattr(control, '_graphic', None)
        if graphic is not None:
            return graphic
    return None


async def addSectionToGraphic(graphic, planeUuid) -> bool:
    """Draw the plane in the graphic (the GraphicDialog / custom-surface path)."""
    from foamflow.base.graphic.display_item import DisplayItem
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    if graphic is None or graphic.hasScaffold(planeUuid):
        return False
    polyMesh = getattr(graphic, 'polyMesh', None)
    scaffold = ScaffoldsDB().findScaffold(planeUuid)
    if scaffold is None or polyMesh is None:
        return False
    dataSet = await scaffold.getDataSet(polyMesh)
    await _gclient.item_add(graphic, DisplayItem(scaffoldUuid=planeUuid, dataSet=dataSet))
    return True


# ---------------------------------------------------------------------- #
# panel group
class SectionsGroup(QGroupBox):
    shownToggled = Signal(object, bool)
    editRequested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(self.tr('Sections'), parent)
        self.setObjectName('sectionPanel.SectionsGroup')
        self.setToolTip(self.tr('Every plane this graphic draws. Tick to show it; '
                                'Edit moves the live plane to it.'))
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(6, 4, 6, 4)
        self._edit = QButtonGroup(self)
        self._edit.setExclusive(True)
        self._rows = {}

    def setSections(self, sections: dict, live) -> None:
        while self._grid.count():
            w = self._grid.takeAt(0).widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        for b in self._edit.buttons():
            self._edit.removeButton(b)
        self._rows = {}
        for r, (uuid, (name, items)) in enumerate(sections.items()):
            shown = QCheckBox()
            shown.setObjectName(f'sectionPanel.Section.{uuid}.shown')
            shown.setToolTip(self.tr('Show this section'))
            shown.setChecked(any(bool(i.visibility) for i in items))
            shown.toggled.connect(lambda on, u=uuid: self.shownToggled.emit(u, on))
            label = QLabel(name)
            label.setObjectName(f'sectionPanel.Section.{uuid}.name')
            edit = QRadioButton(self.tr('Edit'))
            edit.setObjectName(f'sectionPanel.Section.{uuid}.edit')
            edit.setChecked(uuid == live)
            edit.toggled.connect(lambda on, u=uuid: on and u != live and self.editRequested.emit(u))
            self._edit.addButton(edit)
            self._grid.addWidget(shown, r, 0)
            self._grid.addWidget(label, r, 1)
            self._grid.addWidget(edit, r, 2)
            self._rows[uuid] = (shown, label, edit)

    def rows(self) -> dict:
        return dict(self._rows)


# ---------------------------------------------------------------------- #
# controller wiring
def attach(controller) -> None:
    """Add the Sections group to the controller's open panel."""
    panel = controller.panel()
    if panel is None:
        return
    group = SectionsGroup(panel)
    layout = panel.layout()
    layout.insertWidget(max(0, layout.count() - 1), group)
    panel._sectionsGroup = group
    group.shownToggled.connect(lambda uuid, on: _shown(controller, uuid, on))
    group.editRequested.connect(lambda uuid: switchTo(controller, uuid))
    refresh(controller)


def refresh(controller) -> None:
    panel = controller.panel()
    group = getattr(panel, '_sectionsGroup', None) if panel is not None else None
    view = controller._view()
    if group is None or view is None:
        return
    group.setSections(sectionItems(view), controller.planeUuid())
    group.setVisible(bool(group.rows()) and panel._more.isChecked()); panel.setPlaneName(controller._planeName())


def _shown(controller, uuid, on) -> None:
    view = controller._view()
    if view is not None:
        setSectionShown(view, uuid, on)
        rendering = controller._rendering()
        if rendering is not None:
            rendering.refresh()


def switchTo(controller, uuid) -> bool:
    """Move the live gizmo and panel to another section (the pending save of
    the current one is flushed by ``deactivate``)."""
    if uuid == controller.planeUuid():
        return True
    controller.deactivate()
    controller._pendingUuid = uuid
    ok = controller.activate()
    controller._pendingUuid = None
    return ok


async def afterCopy(controller, newUuid) -> None:
    """Draw a copied plane in the graphic, so it is a second live section."""
    view = controller._view()
    try:
        added = await addSectionToGraphic(_graphicOf(view), newUuid)
    except Exception:                                   # noqa: BLE001
        logger.exception('section copy: not drawn in the graphic')
        added = False
    if added:
        refresh(controller)


# S6-4 part 4c: the display item writes above go through results.graphic_edit
from foamflow.commands.results_graphics import client as _gclient  # noqa: E402
