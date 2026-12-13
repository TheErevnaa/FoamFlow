# -*- coding: utf-8 -*-
"""VF3: OK of the initialization section dialog goes through the registered
operation (``initialization.section.create`` on the create page,
``initialization.section.edit`` on the edit page), so the session's events,
its run-time refusal and its transaction apply to the dialog's changes too.

The dialog's own checks run first, in its order and with its texts (they only
read): the volume fraction, user scalar and species boxes, the section's
values (``section_rules.head_steps`` as a check), the additional fields and
"at least one parameter". Then the operation is called with the dialog's
values as a plain dict; it is the only writer. A refusal of the operation is
shown as the dialog showed the same refusal before (a store refusal as an
Input Error, any other as a warning).

A value the dialog does not show (velocity and pressure on a solid region,
temperature without the energy model) is not sent, and the faceOnly box is
sent only where the dialog writes it (a new section, or one that stores the
leaf). The kept body of the old OK is ``SectionDialog._acceptLocal`` (not
connected); it is used only when no project is open, where no operation can
run.
"""
from __future__ import annotations

import qasync

from widgets.async_message_box import AsyncMessageBox

from foamflow.commands.initialization import section_rules

OP_CREATE = 'initialization.section.create'
OP_EDIT = 'initialization.section.edit'


def _shown(dlg) -> dict:
    """Which of velocity / pressure / temperature the dialog shows."""
    fluid = section_rules.fluid(dlg._rname)
    return {'velocity': fluid, 'pressure': fluid, 'temperature': section_rules.temperature_shown(dlg._rname)}


def _faceOnlyWritten(dlg, create: bool) -> bool:
    if create:
        return True
    from foamflow.coredb import coredb
    return bool(coredb.CoreDB().exists(section_rules.section_xpath(dlg._rname, dlg._sectionName) + '/faceOnly'))


def _scalarRows(widget) -> dict:
    """{scalar id: (ticked, text)} of the user scalar rows."""
    from foamflow.view.widgets.layout_items import layoutEntries   # no QLayoutItem wrapper (FF-H layout guard)
    L, grid = type(widget).Column, widget._layout
    cells = {tuple(grid.getItemPosition(i)[:2]): w
             for i, (w, _sub) in enumerate(layoutEntries(grid)) if w is not None}
    return {sid: (cells[(row, L.CHECK_BOX)].isChecked(), cells[(row, L.VALUE)].text())
            for sid, row in widget._scalars.items()}


def params(dlg) -> tuple:
    """``(operation id, params)`` of the dialog's OK, read from its boxes."""
    ui = dlg._ui
    create = dlg._pageType == type(dlg._pageType).CREATE
    shown = _shown(dlg)
    out = {'region': dlg._rname, 'name': dlg._sectionName}
    kind = dlg._TYPE_NAMES.get(dlg._sectionType)
    if create:
        out['type'] = kind
    out.update(dlg._geometryTexts())
    if kind == 'cellZone':
        czid = dlg._checkedCellZone()
        if czid is not None:
            out['cell_zone'] = dlg._cellZoneRadio[czid].text()
    out['override_boundary_value'] = ui.overrideBoundaryValue.isChecked()
    if _faceOnlyWritten(dlg, create):
        out['face_only'] = ui.faceOnly.isChecked()
    if shown['velocity']:
        out['velocity'] = {'enabled': ui.velocityGroup.isChecked(), 'value': [ui.ux.text(), ui.uy.text(), ui.uz.text()]}
    if shown['pressure']:
        out['pressure'] = {'enabled': ui.pressureCheckBox.isChecked(), 'value': ui.pressure.text()}
    if shown['temperature']:
        out['temperature'] = {'enabled': ui.temperatureCheckBox.isChecked(), 'value': ui.temperature.text()}
    if dlg._volumeFractionWidget is not None:
        vf = dlg._volumeFractionWidget
        out['volume_fractions'] = {'enabled': vf.isChecked(),
                                   'values': {str(m): row.value for m, row in vf._fractions.items()}}
    if dlg._scalarsWidget is not None:
        out['scalars'] = {str(sid): {'enabled': on, 'value': text}
                          for sid, (on, text) in _scalarRows(dlg._scalarsWidget).items()}
    if dlg._speciesWidget is not None:
        sp = dlg._speciesWidget
        out['species'] = {'enabled': sp.isChecked(), 'values': {str(m): row[1].text() for m, row in sp._species.items()}}
    if dlg._additionalFieldsWidget is not None:
        out['scalar_fields'] = dict(dlg._additionalFieldsWidget.scalarFields())
    return (OP_CREATE if create else OP_EDIT), out


async def _warning(dlg, text):
    await AsyncMessageBox().warning(dlg, dlg.tr('Warning'), text)


async def _checks(dlg) -> bool:
    """The dialog's checks of OK, in its order and with its texts (nothing is
    written). False: a refusal was shown."""
    ui = dlg._ui
    for widget, applies in ((dlg._volumeFractionWidget, lambda w: w.isChecked()),
                            (dlg._scalarsWidget, lambda w: True), (dlg._speciesWidget, lambda w: True)):
        if widget is not None and applies(widget):
            valid, msg = widget.validate()
            if not valid:
                await _warning(dlg, msg)
                return False

    create = dlg._pageType == type(dlg._pageType).CREATE
    shown = _shown(dlg)
    try:
        _steps, configured = section_rules.head_steps(
            dlg._rname, dlg._sectionName, create, dlg._TYPE_NAMES.get(dlg._sectionType), dlg._geometryTexts(),
            dlg._checkedCellZone(), ui.overrideBoundaryValue.isChecked(), ui.faceOnly.isChecked(),
            [ui.ux.text(), ui.uy.text(), ui.uz.text()] if shown['velocity'] and ui.velocityGroup.isChecked() else None,
            ui.pressure.text() if shown['pressure'] and ui.pressureCheckBox.isChecked() else None,
            ui.temperature.text() if shown['temperature'] and ui.temperatureCheckBox.isChecked() else None,
            dlg._speciesWidget.mid() if dlg._speciesWidget else None,
            list(dlg._speciesWidget.species()) if dlg._speciesWidget else ())
    except ValueError as e:
        await _warning(dlg, dlg.tr(str(e)))
        return False

    path = section_rules.section_xpath(dlg._rname, dlg._sectionName)
    if dlg._volumeFractionWidget is not None and dlg._volumeFractionWidget.isChecked():
        configured = True
    if dlg._scalarsWidget is not None:
        w = dlg._scalarsWidget
        ids = list(w.ids())
        _more, scalarConfigured = section_rules.scalar_steps(path, create, {i: w.value(i) for i in ids},
                                                             {i: w.fieldName(i) for i in ids})
        configured = configured or scalarConfigured
    if dlg._speciesWidget is not None:
        configured = configured or dlg._speciesWidget.isChecked()
    if dlg._additionalFieldsWidget is not None:
        valid, msg = dlg._additionalFieldsWidget.validate()
        if not valid:
            await _warning(dlg, msg)
            return False
        if dlg._additionalFieldsWidget.scalarFields():
            configured = True

    if not configured:
        await _warning(dlg, _nothingText(dlg))
        return False
    return True


def _nothingText(dlg) -> str:
    """GG-154: "at least one parameter", naming the groups and boxes shown and unticked."""
    from PySide6.QtWidgets import QGroupBox
    from foamflow.view.solution.initialization.section_dialog import unconfiguredParameterNames
    ui = dlg._ui
    groups = [g for g in (ui.velocityGroup, dlg._volumeFractionWidget, dlg._scalarsWidget, dlg._speciesWidget)
              if isinstance(g, QGroupBox) and g.isCheckable()]
    return dlg.tr(section_rules.nothing_text(
        unconfiguredParameterNames(dlg, groups, [ui.pressureCheckBox, ui.temperatureCheckBox])))


async def _refused(dlg, exc) -> None:
    """A refusal of the operation, as the dialog showed it."""
    errors = getattr(exc, 'errors', None) or []
    first = errors[0] if errors else None
    cause = getattr(first, 'cause', None) if first is not None else None
    if cause is not None:
        from foamflow.coredb.libdb import dbErrorToMessage
        await AsyncMessageBox().critical(dlg, dlg.tr('Input Error'), dbErrorToMessage(cause))
        return
    await _warning(dlg, dlg.tr(first['message'] if first is not None else exc.message))


@qasync.asyncSlot()
async def accept_routed(self) -> None:
    # not named ``accept``: the slot's name must not be QDialog.accept's (a Slot named accept
    # on a QDialog subclass crashes the connect of ``_accept``)
    from foamflow.commands import session
    await accept_with(self, lambda op, values: session().call(op, values))


async def accept_with(self, call) -> None:
    """OK of the dialog; ``call(op, values)`` runs the operation (the session's call)."""
    from foamflow.coredb import coredb
    if not coredb.loaded():          # no project: no operation can run
        await self._acceptLocal.__wrapped__(self)
        return
    self._ensureSectionName()
    if self._sectionType is None:    # OK before Next (the create page): nothing to create
        await _warning(self, _createPageText(self))   # FF-0806: names the missing step
        return
    if not await _checks(self):
        return
    from foamflow.commands.errors import CommandError
    op, values = params(self)
    try:
        call(op, values)
    except CommandError as exc:
        await _refused(self, exc)
        return
    self.accept()


def install(cls) -> None:
    """Rebind OK of ``cls`` (SectionDialog) to the routed one; the old body is
    kept as ``_acceptLocal``."""
    if getattr(cls._accept, '_vf3_routed', False):
        return
    cls._acceptLocal = cls._accept
    cls._accept = accept_routed
    accept_routed._vf3_routed = True


__all__ = ['params', 'accept_routed', 'accept_with', 'install', 'OP_CREATE', 'OP_EDIT']


# FF-0806 (tail): the create page names the missing step.
def _createPageText(dlg) -> str:
    """FF-0806: OK on the create page: choose a section type and press Next, then the
    "at least one parameter" text."""
    from PySide6.QtWidgets import QGroupBox
    from foamflow.view.solution.initialization.section_dialog import unconfiguredParameterNames
    ui = dlg._ui
    groups = [g for g in (ui.velocityGroup, dlg._volumeFractionWidget, dlg._scalarsWidget, dlg._speciesWidget)
              if isinstance(g, QGroupBox) and g.isCheckable()]
    return dlg.tr(section_rules.create_page_text(
        unconfiguredParameterNames(dlg, groups, [ui.pressureCheckBox, ui.temperatureCheckBox])))
