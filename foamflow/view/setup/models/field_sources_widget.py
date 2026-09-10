#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Structured per-field fvModel field-source editor (master plan §5 Fam-D).

Replaces the raw JSON/YAML ``_fieldSourcesField`` line edit for Euler PBE /
wall-boiling field sources with a TYPED table: one row per field pattern
(``f2.air1`` / ``f*.air*`` / ``U.air1``), a source-kind combo (``massSource`` …),
a value-type combo, and a value field. The widget owns the structure; the user
never types a raw ``sources { ... }`` dictionary.

Persists to the SAME ``eulerEuler/rawFieldSources`` elements the Euler writer
already consumes (`boundary_condition._apply_field_sources`), so output is
unchanged — only the authoring surface becomes structured. Full nested source
dicts are stashed on the row (Qt.UserRole) so complex sources survive intact.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QGroupBox, QHBoxLayout, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

SOURCE_KINDS = ["massSource", "momentumSource", "energySource", "semiImplicitSource"]
VALUE_TYPES = ["uniformFixedValue", "constant", "scale", "table"]
_COLS = ("Field pattern", "Source kind", "Value type", "Value")

logger = logging.getLogger(__name__)


class FieldSourcesWidget(QGroupBox):
    """Typed table of per-field fvModel sources (Euler PBE / wall boiling)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTitle(self.tr("Field Sources (Euler PBE / wall boiling)"))
        self.setObjectName("fieldSourcesWidget")
        layout = QVBoxLayout(self)
        self._table = QTableWidget(0, len(_COLS), self)
        self._table.setObjectName("fieldSourcesTable")
        self._table.setHorizontalHeaderLabels(_COLS)
        self._table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self._table)
        row = QHBoxLayout()
        add = QPushButton(self.tr("Add Source"))
        add.setObjectName("fieldSourceAddRow")
        add.clicked.connect(lambda: self.addSource("", {"massSource": {"type": "uniformFixedValue", "uniformValue": "0"}}))
        rm = QPushButton(self.tr("Remove Selected"))
        rm.setObjectName("fieldSourceRemoveRow")
        rm.clicked.connect(self._removeSelected)
        row.addWidget(add)
        row.addWidget(rm)
        row.addStretch()
        layout.addLayout(row)

    def addSource(self, field: str, source: dict):
        """source: {kind: {type, <valueKey>: value, ...}} (full dict preserved)."""
        source = dict(source or {})
        kind = next(iter(source), "massSource")
        inner = source.get(kind, {}) if isinstance(source.get(kind), dict) else {}
        vtype = inner.get("type", "uniformFixedValue")
        # The scalar value under whichever key the value-type uses.
        vkey = next((k for k in ("uniformValue", "value", "constant") if k in inner), "uniformValue")
        value = inner.get(vkey, "")
        r = self._table.rowCount()
        self._table.insertRow(r)
        fitem = QTableWidgetItem(str(field))
        fitem.setData(Qt.UserRole, source)   # full nested source, survives intact
        self._table.setItem(r, 0, fitem)
        kc = QComboBox(); kc.addItems(SOURCE_KINDS)
        kc.setObjectName('addSourceKc')
        if kind not in SOURCE_KINDS:
            kc.addItem(kind)
        kc.setCurrentText(kind)
        self._table.setCellWidget(r, 1, kc)
        vc = QComboBox(); vc.addItems(VALUE_TYPES)
        vc.setObjectName('addSourceVc')
        if vtype not in VALUE_TYPES:
            vc.addItem(vtype)
        vc.setCurrentText(vtype)
        self._table.setCellWidget(r, 2, vc)
        self._table.setItem(r, 3, QTableWidgetItem(str(value) if not isinstance(value, dict) else ""))
        return r

    def _removeSelected(self):
        for r in sorted({i.row() for i in self._table.selectedIndexes()}, reverse=True):
            self._table.removeRow(r)

    def getSources(self) -> list:
        """Return [{field, source: {kind: {...}}}] for every non-empty row."""
        out = []
        for r in range(self._table.rowCount()):
            fitem = self._table.item(r, 0)
            field = fitem.text().strip() if fitem else ""
            if not field:
                continue
            stored = fitem.data(Qt.UserRole) if fitem else None
            kind = self._table.cellWidget(r, 1).currentText()
            vtype = self._table.cellWidget(r, 2).currentText()
            vitem = self._table.item(r, 3)
            value = vitem.text().strip() if vitem else ""
            if isinstance(stored, dict) and stored:
                # Start from the intact nested source, overlay the editable scalars.
                source = {k: dict(v) if isinstance(v, dict) else v for k, v in stored.items()}
                inner = source.get(kind)
                if not isinstance(inner, dict):
                    inner = {}
                    source = {kind: inner}
                inner["type"] = vtype
                if value:
                    vkey = next((k for k in ("uniformValue", "value", "constant") if k in inner), "uniformValue")
                    inner[vkey] = value
            else:
                inner = {"type": vtype}
                if value:
                    inner["uniformValue"] = value
                source = {kind: inner}
            out.append({"field": field, "source": source})
        return out

    def setSources(self, entries: list):
        self._table.setRowCount(0)
        for e in entries or []:
            self.addSource(e.get("field", ""), e.get("source", {}))

    # --- persistence (SAME eulerEuler/rawFieldSources the Euler writer reads) -
    def load(self, db, rname):
        import yaml
        from foamflow.coredb.region_db import RegionDB
        base = RegionDB.getXPath(rname) + '/phaseInteractions/interactionModels/eulerEuler'
        entries = []
        try:
            if db.exists(base + '/rawFieldSources'):
                for el in db.getElements(base + '/rawFieldSources'):
                    try:
                        entries.append({"field": el.get("field", ""),
                                        "source": yaml.safe_load(el.text or "") or {}})
                    except Exception:
                        logger.debug('Ignoring malformed field source for %s',
                                     el.get("field", ""), exc_info=True)
        except Exception:
            logger.debug('Unable to load field sources for region %s',
                         rname, exc_info=True)
        self.setSources(entries)

    def save(self, db, rname):
        import yaml
        from xml.sax.saxutils import escape as _esc
        from foamflow.coredb.region_db import RegionDB
        root = RegionDB.getXPath(rname) + '/phaseInteractions'
        base = root + '/interactionModels/eulerEuler'
        if not db.exists(base):
            # Field sources are family-agnostic (multicomponentFluid/filter uses
            # them), but this container is only pre-built for Euler cases, so
            # save() used to silently drop everything on every other family.
            # interactionModels is xs:any/processContents=skip, so the nodes can
            # simply be created. Kept at the existing path so the already
            # certified Euler cases read back unchanged.
            try:
                if not db.exists(root + '/interactionModels'):
                    db.addElementFromString(
                        root, '<interactionModels xmlns="https://foamflow.org"/>')
                if not db.exists(base):
                    db.addElementFromString(
                        root + '/interactionModels',
                        '<eulerEuler xmlns="https://foamflow.org"/>')
            except Exception:
                logger.debug('Could not create the field-source container for '
                             'region %s', rname, exc_info=True)
                return
        if not db.exists(base):
            return
        # Clear existing then rewrite.
        while db.exists(base + '/rawFieldSources'):
            db.removeElement(base + '/rawFieldSources')
        for e in self.getSources():
            body = yaml.safe_dump(e["source"], sort_keys=False)
            db.addElementFromString(
                base, f'<rawFieldSources xmlns="https://foamflow.org" '
                      f'field="{_esc(str(e["field"]))}">{_esc(body)}</rawFieldSources>')
