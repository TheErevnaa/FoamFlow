#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Structured wall-boiling / phase-change fvModels editor (master plan §5 Fam-D).

Replaces the raw YAML ``_wallBoilingModels`` text field with a TYPED table: one
row per phase-change fvModel (``heatTransferLimitedPhaseChange`` / ``wallBoiling``
/ ``phaseSurfaceBoiling`` / ``boilingBed`` …), showing its kind, name, and phase
pair. The full nested model config (saturation Function1 tables, CSV file
references, nested physics sub-models) is preserved on the row (Qt.UserRole); the
common identity fields are typed columns. The user never types the raw fvModel
dictionary.

Persists to the SAME ``/models/fvModels/wallBoilingModels`` element the fv_models
writer already consumes, so output is unchanged — only the surface is structured.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QGroupBox, QHBoxLayout, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

_COLS = ("Model kind", "Name", "Phases")

logger = logging.getLogger(__name__)


class WallBoilingModelsWidget(QGroupBox):
    """Typed table of wall-boiling / phase-change fvModels for the region."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTitle(self.tr("Wall Boiling / Phase-Change Models (Euler)"))
        self.setObjectName("wallBoilingModelsWidget")
        layout = QVBoxLayout(self)
        self._table = QTableWidget(0, len(_COLS), self)
        self._table.setObjectName("wallBoilingModelsTable")
        self._table.setHorizontalHeaderLabels(_COLS)
        self._table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self._table)
        row = QHBoxLayout()
        rm = QPushButton(self.tr("Remove Selected"))
        rm.setObjectName("wallBoilingRemoveRow")
        rm.clicked.connect(self._removeSelected)
        row.addWidget(rm)
        row.addStretch()
        layout.addLayout(row)

    def addModel(self, model: dict):
        model = dict(model or {})
        r = self._table.rowCount()
        self._table.insertRow(r)
        kitem = QTableWidgetItem(str(model.get("kind", "")))
        kitem.setData(Qt.UserRole, model)   # full nested config preserved intact
        self._table.setItem(r, 0, kitem)
        self._table.setItem(r, 1, QTableWidgetItem(str(model.get("name", model.get("kind", "")))))
        self._table.setItem(r, 2, QTableWidgetItem(str(model.get("phases", ""))))
        return r

    def _removeSelected(self):
        for r in sorted({i.row() for i in self._table.selectedIndexes()}, reverse=True):
            self._table.removeRow(r)

    def getModels(self) -> list:
        models = []
        for r in range(self._table.rowCount()):
            kitem = self._table.item(r, 0)
            stored = kitem.data(Qt.UserRole) if kitem else None
            if isinstance(stored, dict) and stored:
                m = dict(stored)
                # Reflect any edits to the identity columns back into the model.
                nitem = self._table.item(r, 1)
                pitem = self._table.item(r, 2)
                if nitem and nitem.text().strip():
                    m["name"] = nitem.text().strip()
                if pitem and pitem.text().strip():
                    m["phases"] = pitem.text().strip()
                models.append(m)
        return models

    def setModels(self, models: list):
        self._table.setRowCount(0)
        for m in models or []:
            if isinstance(m, dict):
                self.addModel(m)

    def load(self, db):
        import yaml
        from foamflow.coredb.models_db import ModelsDB
        xp = ModelsDB.MODELS_XPATH + '/fvModels/wallBoilingModels'
        try:
            if db.exists(xp):
                data = yaml.safe_load(db.getValue(xp) or "") or []
                self.setModels(data if isinstance(data, list) else [])
        except Exception:
            logger.debug('Unable to load wall-boiling model definitions', exc_info=True)

    def save(self, db):
        import yaml
        from foamflow.coredb.models_db import ModelsDB
        fv = ModelsDB.MODELS_XPATH + '/fvModels'
        if not db.exists(fv + '/wallBoilingModels'):
            db.addElementFromString(fv, '<wallBoilingModels xmlns="https://foamflow.org"/>')
        db.setValue(fv + '/wallBoilingModels', yaml.safe_dump(self.getModels(), sort_keys=False))
