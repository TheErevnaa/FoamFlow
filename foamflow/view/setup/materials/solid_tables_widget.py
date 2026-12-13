#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Cv(T) and kappa(T) tables of a solid material on the Material dialog
(plan 06 section 6.3 / 6.4, ml-wsolid).

Shown for a solid with energy on. Each editor is visible only while its
specification combo (specific heat / transport) is set to Table; the
dialog's own polynomial "Edit" button and constant field are disabled or
hidden for Table, since the table is entered here. The format, the v13
rules and the storage are in foamflow/base/material/solid_tables.py.
"""

from __future__ import annotations

import weakref

from PySide6.QtWidgets import QFormLayout, QGroupBox, QPlainTextEdit

from foamflow.base.material import solid_tables
from foamflow.base.material.material import Phase, SpecificHeatSpecification, TransportSpecification


class SolidTablesWidget(QGroupBox):
    @classmethod
    def attach(cls, dialog, layout, phase, energyOn):
        widget = cls(dialog, phase == Phase.SOLID and energyOn)
        layout.addWidget(widget)
        return widget

    def __init__(self, dialog, enabled: bool):
        super().__init__(dialog)
        self._dialog = weakref.proxy(dialog)  # no Python cycle with the parentless dialog
        self._enabled = enabled
        self._connected = False
        self.setObjectName('solidTablesGroup')
        self.setTitle(self.tr('Temperature Tables'))
        self._form = QFormLayout(self)
        self._cv = self._editor('solidCvTable', self.tr(
            'One "temperature value" pair per line: T [K] and Cv [J/(kg·K)], temperatures '
            'increasing. Written as eIcoTabulated; the table must include 298.15 K, and the '
            'solver stops if the temperature leaves the table.'))
        self._kappa = self._editor('solidKappaTable', self.tr(
            'One "temperature value" pair per line: T [K] and κ [W/(m·K)], temperatures '
            'increasing. Written as tabulatedSolid; the solver stops if the temperature '
            'leaves the table.'))
        self._form.addRow(self.tr('Specific heat Cv(T)'), self._cv)
        self._form.addRow(self.tr('Thermal conductivity κ(T)'), self._kappa)
        self.setVisible(False)

    def _editor(self, name, tip):
        editor = QPlainTextEdit(self)
        editor.setObjectName(name)
        editor.setToolTip(tip)
        editor.setPlaceholderText('200 380\n300 400\n400 450')
        editor.setMaximumHeight(110)
        return editor

    # ------------------------------------------------------------ state

    def _specificHeatIsTable(self) -> bool:
        return self._enabled and self._dialog._ui.specificHeatSpec.currentData() == SpecificHeatSpecification.TABLE

    def _transportIsTable(self) -> bool:
        return self._enabled and self._dialog._ui.transportSpec.currentData() == TransportSpecification.TABLE

    def refresh(self, *_):
        """Show the editors of the specifications set to Table. Connected after
        the dialog's own slots, so it has the last word on their widgets."""
        cv, kappa = self._specificHeatIsTable(), self._transportIsTable()
        self._form.setRowVisible(self._cv, cv)
        self._form.setRowVisible(self._kappa, kappa)
        self.setVisible(cv or kappa)
        ui = self._dialog._ui
        if cv:
            ui.specificHeatEdit.setEnabled(False)
        if kappa:
            ui.thermalConductivityConstantGroup.hide()
            ui.thermalConductivityEditGroup.hide()

    def load(self, db, xpath):
        self._cv.setPlainText(solid_tables.formatRows(solid_tables.readRows(db, xpath + solid_tables.CV_TABLE)))
        self._kappa.setPlainText(solid_tables.formatRows(solid_tables.readRows(db, xpath + solid_tables.KAPPA_TABLE)))
        if self._enabled and not self._connected:
            # The dialog connected its own slots before _load; these run after them.
            self._dialog._ui.specificHeatSpec.currentIndexChanged.connect(self.refresh)
            self._dialog._ui.transportSpec.currentIndexChanged.connect(self.refresh)
            self._connected = True
        self.refresh()

    def problem(self) -> str | None:
        """Why the shown tables cannot be written, or None."""
        found = []
        for wanted, editor, label, span in (
                (self._specificHeatIsTable(), self._cv, self.tr('specific heat Cv'), True),
                (self._transportIsTable(), self._kappa, self.tr('thermal conductivity'), False)):
            if not wanted:
                continue
            try:
                rows = solid_tables.parseRows(editor.toPlainText())
            except solid_tables.SolidTableError as ex:
                found.append(f'{label}: {ex}')
                continue
            found += solid_tables.problems(rows, label, spanTstd=span)
        return ' '.join(found) or None

    def storeLocal(self, db, xpath):
        """Inside the dialog's transaction. A table set to Table that v13 would
        refuse raises ConfigurationException (the dialog shows it and rolls the
        save back); a table not in use is left as stored."""
        if not self._enabled:
            return
        if (problem := self.problem()) is not None:
            from foamflow.coredb.configurations import ConfigurationException
            raise ConfigurationException(problem)
        # S3-1: the Material dialog's OK sends the texts to materials.material.set; the write is the command's
        from foamflow.commands.materials.properties import write_solid_tables
        write_solid_tables(
            db, xpath,
            solid_tables.parseRows(self._cv.toPlainText()) if self._specificHeatIsTable() else None,
            solid_tables.parseRows(self._kappa.toPlainText()) if self._transportIsTable() else None)
# R-SOL (one code path, 2026-11-18): the group's store is storeLocal, an old write path: the
# Material dialog's OK sends this group with the whole dialog to 'materials.material.set' (the
# group's write depends on the dialog's specification choices, so it is not sent alone).
SolidTablesWidget.store = SolidTablesWidget.storeLocal
