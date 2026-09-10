#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Structured per-phase combustion / chemistry editor (master plan §5 Fam-D/E).

Replaces the raw JSON ``_phaseCombustionField`` / ``_phaseChemistryField`` line
edits with TYPED tables: one row per phase, with a combustion model + Cmix, and a
chemistry solver + parameters. Persists to the SAME structured
``eulerEuler/phaseCombustion`` / ``phaseChemistry`` elements the writer reads, so
output is unchanged. The user never types a raw JSON blob.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QGroupBox, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

COMBUSTION_MODELS = ["PaSR", "laminar", "EDC", "infinitelyFastChemistry", "none"]


class PhaseReactingWidget(QGroupBox):
    """Typed per-phase combustion (Phase/Model/Cmix) + chemistry (full spec) tables."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTitle(self.tr("Per-Phase Combustion & Chemistry (Euler)"))
        self.setObjectName("phaseReactingWidget")
        layout = QVBoxLayout(self)
        self._combTable = QTableWidget(0, 3, self)
        self._combTable.setObjectName("phaseCombustionTable")
        self._combTable.setHorizontalHeaderLabels(("Phase", "Combustion model", "Cmix"))
        self._combTable.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self._combTable)
        self._chemTable = QTableWidget(0, 3, self)
        self._chemTable.setObjectName("phaseChemistryTable")
        self._chemTable.setHorizontalHeaderLabels(("Phase", "Chemistry solver", "Chemistry on"))
        self._chemTable.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self._chemTable)

    def addCombustion(self, phase: str, model: str = "PaSR", Cmix: str = "1.0"):
        r = self._combTable.rowCount()
        self._combTable.insertRow(r)
        self._combTable.setItem(r, 0, QTableWidgetItem(str(phase)))
        c = QComboBox(); c.addItems(COMBUSTION_MODELS)
        c.setObjectName('addCombustionC')
        if model not in COMBUSTION_MODELS:
            c.addItem(model)
        c.setCurrentText(model)
        self._combTable.setCellWidget(r, 1, c)
        self._combTable.setItem(r, 2, QTableWidgetItem(str(Cmix)))

    def addChemistry(self, phase: str, spec: dict):
        spec = dict(spec or {})
        r = self._chemTable.rowCount()
        self._chemTable.insertRow(r)
        pitem = QTableWidgetItem(str(phase))
        pitem.setData(Qt.UserRole, spec)   # full parameter set preserved
        self._chemTable.setItem(r, 0, pitem)
        self._chemTable.setItem(r, 1, QTableWidgetItem(str(spec.get("solver", "ode"))))
        self._chemTable.setItem(r, 2, QTableWidgetItem(str(spec.get("chemistry", "on"))))

    def getCombustion(self) -> list:
        out = []
        for r in range(self._combTable.rowCount()):
            p = self._combTable.item(r, 0)
            if not p or not p.text().strip():
                continue
            out.append({"phase": p.text().strip(),
                        "model": self._combTable.cellWidget(r, 1).currentText(),
                        "Cmix": (self._combTable.item(r, 2).text().strip()
                                 if self._combTable.item(r, 2) else "1.0")})
        return out

    def getChemistry(self) -> list:
        out = []
        for r in range(self._chemTable.rowCount()):
            p = self._chemTable.item(r, 0)
            if not p or not p.text().strip():
                continue
            spec = dict(p.data(Qt.UserRole) or {})
            spec["phase"] = p.text().strip()
            if self._chemTable.item(r, 1):
                spec["solver"] = self._chemTable.item(r, 1).text().strip()
            if self._chemTable.item(r, 2):
                spec["chemistry"] = self._chemTable.item(r, 2).text().strip()
            out.append(spec)
        return out

    def save(self, db):
        from xml.sax.saxutils import escape as _esc
        from foamflow.coredb.region_db import RegionDB
        rnames = db.getRegions() or ['']
        eb = RegionDB.getXPath(rnames[0]) + '/phaseInteractions/interactionModels/eulerEuler'
        if not db.exists(eb):
            return
        for spec in self.getCombustion():
            phase = spec["phase"]
            xp = eb + f'/phaseCombustion[@phase="{phase}"]'
            while db.exists(xp):
                db.removeElement(xp)
            db.addElementFromString(
                eb, f'<phaseCombustion xmlns="https://foamflow.org" phase="{_esc(phase)}">'
                    f'<model>{_esc(str(spec.get("model", "PaSR")))}</model>'
                    f'<Cmix>{_esc(str(spec.get("Cmix", "1.0")))}</Cmix></phaseCombustion>')
        for spec in self.getChemistry():
            phase = spec["phase"]
            xp = eb + f'/phaseChemistry[@phase="{phase}"]'
            while db.exists(xp):
                db.removeElement(xp)
            inner = ''.join(f'<{k}>{_esc(str(v))}</{k}>'
                            for k, v in spec.items() if k != 'phase')
            db.addElementFromString(
                eb, f'<phaseChemistry xmlns="https://foamflow.org" phase="{_esc(phase)}">'
                    f'{inner}</phaseChemistry>')
