#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Structured per-phase field boundary-condition editor (master plan §5 Fam-D / F3).

Replaces the raw YAML ``_phaseFieldEditor`` QPlainTextEdit for Euler per-phase
BC overrides with a TYPED table: one row per phase-qualified field
(``U.gas`` / ``alpha.liquid`` / ``T.water`` / ``omega.gas`` …), each with a BC-type
combo, a value field, and a labelled key=value options field for the type's extra
parameters (``inletValue``, ``interpolationScheme``, ``average`` …). The widget owns
the structure (§1.3): the user picks a field and type and fills labelled values —
never a raw patchField dictionary.

Persists to the SAME ``phaseFieldBC`` elements the Euler BC writer already
consumes (`boundary_condition._applyPhaseFieldOverrides`), so the writer and
solver output are unchanged — only the authoring surface becomes structured.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QGroupBox, QHBoxLayout, QLineEdit,
                               QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

# BC types that appear on Euler per-phase fields (the reusable family registry).
PER_PHASE_BC_TYPES = [
    "fixedValue", "inletOutlet", "zeroGradient", "calculated", "slip", "noSlip",
    "mappedInternalValue", "pressureInletOutletVelocity", "prghPressure",
    "prghTotalPressure", "symmetry", "empty",
    "turbulentIntensityKineticEnergyInlet", "turbulentMixingLengthDissipationRateInlet",
    "JohnsonJacksonParticleSlip", "JohnsonJacksonParticleTheta",
    "nutkWallFunction", "compressible::alphatJayatillekeWallFunction",
    "movingWallSlipVelocity", "MRFslip", "rotatingWallVelocity", "flowRateInletVelocity",
    "mappedValue", "interstitialInletVelocity", "fixedFluxPressure",
]

_COLS = ("Field", "BC Type", "Value", "Options (key=value; …)")

logger = logging.getLogger(__name__)


def _parse_options(text: str) -> dict:
    """Parse `key=value; key2=value2` into an ordered dict (labelled entries)."""
    out = {}
    for part in (text or "").split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        k, v = part.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def _format_options(params: dict) -> str:
    return "; ".join(f"{k}={v}" for k, v in params.items())


class PerPhaseFieldBCWidget(QGroupBox):
    """Typed table of per-phase field BC overrides for one boundary."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTitle(self.tr("Structured Phase-Field Overrides (Euler)"))
        self.setObjectName("perPhaseFieldBCWidget")

        layout = QVBoxLayout(self)
        self._table = QTableWidget(0, len(_COLS), self)
        self._table.setObjectName("perPhaseFieldBCTable")
        self._table.setHorizontalHeaderLabels(_COLS)
        self._table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self._table)

        btn_row = QHBoxLayout()
        self._addBtn = QPushButton(self.tr("Add Field"))
        self._addBtn.setObjectName("perPhaseAddRow")
        self._addBtn.clicked.connect(lambda: self.addOverride("", "fixedValue", {}))
        self._removeBtn = QPushButton(self.tr("Remove Selected"))
        self._removeBtn.setObjectName("perPhaseRemoveRow")
        self._removeBtn.clicked.connect(self._removeSelected)
        btn_row.addWidget(self._addBtn)
        btn_row.addWidget(self._removeBtn)
        btn_row.addStretch()
        layout.addLayout(btn_row)

    # --- structured API (used by the widget and the harness driver) ----------
    def addOverride(self, field: str, bc_type: str, params: dict | None = None):
        params = dict(params or {})
        value = params.pop("value", "")
        row = self._table.rowCount()
        self._table.insertRow(row)
        fitem = QTableWidgetItem(str(field))
        # Stash the FULL extra params (including nested Function1 dicts, e.g. a
        # scaled linearRamp flow rate/heat flux) on the row so they survive intact;
        # the Options cell only shows a flat, human-editable summary of scalar keys.
        fitem.setData(Qt.UserRole, params)
        self._table.setItem(row, 0, fitem)
        combo = QComboBox()
        combo.setObjectName('addOverrideCombo')
        combo.addItems(PER_PHASE_BC_TYPES)
        if bc_type and bc_type not in PER_PHASE_BC_TYPES:
            combo.addItem(bc_type)
        combo.setCurrentText(bc_type or "fixedValue")
        self._table.setCellWidget(row, 1, combo)
        self._table.setItem(row, 2, QTableWidgetItem(str(value)))
        _scalar = {k: v for k, v in params.items() if not isinstance(v, dict)}
        self._table.setItem(row, 3, QTableWidgetItem(_format_options(_scalar)))
        return row

    def _removeSelected(self):
        rows = sorted({i.row() for i in self._table.selectedIndexes()}, reverse=True)
        for r in rows:
            self._table.removeRow(r)

    def getOverrides(self) -> dict:
        """Return {field: {type, [value], **options}} for every non-empty row."""
        data = {}
        for row in range(self._table.rowCount()):
            fitem = self._table.item(row, 0)
            field = fitem.text().strip() if fitem else ""
            if not field:
                continue
            combo = self._table.cellWidget(row, 1)
            bc_type = combo.currentText() if combo else "fixedValue"
            vitem = self._table.item(row, 2)
            value = vitem.text().strip() if vitem else ""
            oitem = self._table.item(row, 3)
            entry = {"type": bc_type}
            # Start from the full stashed params (nested Function1 dicts intact),
            # then overlay the human-editable scalar summary from the Options cell.
            stored = fitem.data(Qt.UserRole) if fitem else None
            if isinstance(stored, dict):
                entry.update(stored)
            entry.update(_parse_options(oitem.text() if oitem else ""))
            if value:
                entry["value"] = value
            data[field] = entry
        return data

    def setOverrides(self, data: dict):
        self._table.setRowCount(0)
        for field, entry in (data or {}).items():
            if not isinstance(entry, dict):
                continue
            params = {k: v for k, v in entry.items() if k != "type"}
            self.addOverride(field, entry.get("type", "fixedValue"), params)

    # --- persistence (SAME phaseFieldBC elements the Euler writer reads) ------
    def load(self, db, bcid):
        import yaml
        from foamflow.coredb.boundary_db import BoundaryDB
        bc_xpath = BoundaryDB.getXPath(bcid)
        data = {}
        try:
            for el in db.getElements(bc_xpath):
                if el.tag.endswith("phaseFieldBC"):
                    try:
                        data[el.get("field")] = yaml.safe_load(el.text or "") or {}
                    except Exception:
                        logger.debug('Ignoring malformed phase-field BC for %s',
                                     el.get("field"), exc_info=True)
        except Exception:
            logger.debug('Unable to load phase-field BC elements for %s',
                         bcid, exc_info=True)
        self.setOverrides(data)

    def save(self, db, bcid):
        import yaml
        from xml.sax.saxutils import escape as _esc
        from foamflow.coredb.boundary_db import BoundaryDB
        bc_xpath = BoundaryDB.getXPath(bcid)
        data = self.getOverrides()
        for field_name, bc in data.items():
            xp = bc_xpath + f'/phaseFieldBC[@field="{field_name}"]'
            while db.exists(xp):
                db.removeElement(xp)
            body = yaml.safe_dump(bc, sort_keys=False)
            db.addElementFromString(
                bc_xpath, f'<phaseFieldBC xmlns="https://foamflow.org" '
                          f'field="{_esc(str(field_name))}">{_esc(body)}</phaseFieldBC>')
