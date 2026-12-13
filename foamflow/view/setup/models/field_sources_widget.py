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

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QGroupBox, QHBoxLayout, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

# The key under ``sources`` is the fvModel's NAME in constant/fvModels; the
# combo is editable so any name can be typed. GG-556..559 (t177): phaseChange.
SOURCE_KINDS = ["massSource", "momentumSource", "energySource", "semiImplicitSource",
                "phaseChange", "heatTransferLimitedPhaseChange", "wallBoiling"]
# FA-RL1-4: constant / scale / table are Function1 types, not fvFieldSources
# (fvFieldSource.C:113-131 falls back to generic, genericFvFieldSource.C:73-81 aborts).
VALUE_TYPES = ["uniformFixedValue",
               "uniformInletOutlet", "internal",
               # BFS-019/020 (wallBoilingIATE 0/kappai.gas): keyless fvScalarFieldSources
               "interfacialGrowthInterfacialCurvature", "nucleationInterfacialCurvature"]
# KPBE (BFS-016/017/018): population-balance fvFieldSources
# (applications/modules/multiphaseEuler/populationBalance/derivedFvFieldSources
# and fvModels/derivedFvFieldSources). Offered as extra choices; the default
# list above is unchanged.
#   interfacialGrowthSizeGroup   - reads no entry
#   nucleationSizeGroup          - reads no entry; the tutorial adds
#                                  libs ("libmultiphaseEulerFvModels.so")
#   uniformFixedValueSurfaceAreaVolumeRatio - Function1 "uniformValue"
#   distributionSizeGroup        - subDict "distribution" (value = fixedValue)
VALUE_TYPES += ["interfacialGrowthSizeGroup", "nucleationSizeGroup",
                "uniformFixedValueSurfaceAreaVolumeRatio", "distributionSizeGroup"]
SOURCE_NAMES_PBE = ["reactionDrivenPhaseChange", "surfaceReactionDrivenPhaseChange",
                    "heatTransferLimitedPhaseChange", "wallBoiling"]
_NUCLEATION_LIBS = ["libmultiphaseEulerFvModels.so"]
# GG-556..559: the value key each v13 fvFieldSource reads
# (src/finiteVolume/fields/fvFieldSources/derived/: uniformFixedValue reads
# "uniformValue", uniformInletOutlet "uniformInletValue"; internal reads none).
_VALUE_KEYS = {"uniformFixedValue": "uniformValue",
               "uniformInletOutlet": "uniformInletValue",
               "internal": None,
               "interfacialGrowthInterfacialCurvature": None,
               "nucleationInterfacialCurvature": None,
               "interfacialGrowthSizeGroup": None,
               "nucleationSizeGroup": None,
               "uniformFixedValueSurfaceAreaVolumeRatio": "uniformValue",
               "distributionSizeGroup": None}
# nucleationInterfacialCurvature lives in libmultiphaseEulerFvModels.so, which the kappai
# read does not load by itself (the tutorial lists it beside the type).
_TYPE_LIBS = {"nucleationInterfacialCurvature": ["libmultiphaseEulerFvModels.so"]}
# GAP-V05-6/30/31/32/33 (step E): the remaining v13 population-balance
# fvScalarFieldSources, added the way the KPBE ones above are.
#   ParkRogakSurfaceAreaVolumeRatio, hardSphereSurfaceAreaVolumeRatio,
#   interfacialGrowthSurfaceAreaVolumeRatio - read no entry (libpopulationBalance,
#       populationBalance/Make/files:58-60; .H:37 usage blocks)
#   nucleationSurfaceAreaVolumeRatio - reads no entry; built into
#       libmultiphaseEulerFvModels (fvModels/Make/files:25), so libs is written
#       as for nucleationSizeGroup
#   singleSizeGroup - label "index", required (singleSizeGroupFvScalarFieldSource.C:62);
#       the Value column holds it
VALUE_TYPES += ["ParkRogakSurfaceAreaVolumeRatio", "hardSphereSurfaceAreaVolumeRatio",
                "interfacialGrowthSurfaceAreaVolumeRatio",
                "nucleationSurfaceAreaVolumeRatio", "singleSizeGroup"]
_VALUE_KEYS.update({"ParkRogakSurfaceAreaVolumeRatio": None,
                    "hardSphereSurfaceAreaVolumeRatio": None,
                    "interfacialGrowthSurfaceAreaVolumeRatio": None,
                    "nucleationSurfaceAreaVolumeRatio": None,
                    "singleSizeGroup": "index"})
_TYPE_LIBS["nucleationSurfaceAreaVolumeRatio"] = ["libmultiphaseEulerFvModels.so"]
_ALL_VALUE_KEYS = ("uniformValue", "uniformInletValue", "value", "constant")
_FUNCTION1_TYPES = ("constant", "scale", "table")  # FA-RL1-4: stored by older versions
_COLS = ("Field pattern", "Source kind", "Value type", "Value")

logger = logging.getLogger(__name__)


class FieldSourcesWidget(QGroupBox):
    """Typed table of per-field fvModel sources (Euler PBE / wall boiling)."""

    changed = Signal()   # KPBE: the expert JSON field mirrors the table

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
        self._table.itemChanged.connect(lambda *_: self.changed.emit())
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
        if vtype in _FUNCTION1_TYPES:  # FA-RL1-4: an old row opens as uniformFixedValue
            vtype = "uniformFixedValue"
        # The scalar value under whichever key the value-type uses.
        vkey = next((k for k in _ALL_VALUE_KEYS if k in inner),
                    _VALUE_KEYS.get(vtype) or "uniformValue")
        value = inner.get(vkey, "")
        if vtype == "distributionSizeGroup":
            dist = inner.get("distribution")
            value = dist.get("value", "") if isinstance(dist, dict) else ""
        r = self._table.rowCount()
        self._table.insertRow(r)
        fitem = QTableWidgetItem(str(field))
        fitem.setData(Qt.UserRole, source)   # full nested source, survives intact
        self._table.setItem(r, 0, fitem)
        kc = QComboBox(); kc.addItems(SOURCE_KINDS)
        kc.setObjectName('addSourceKc')
        kc.setEditable(True)  # the fvModel name, GG-556..559
        for _n in SOURCE_NAMES_PBE:
            if kc.findText(_n) < 0:
                kc.addItem(_n)
        if kind not in SOURCE_KINDS:
            kc.addItem(kind)
        kc.setCurrentText(kind)
        kc.currentTextChanged.connect(lambda *_: self.changed.emit())
        self._table.setCellWidget(r, 1, kc)
        vc = QComboBox(); vc.addItems(VALUE_TYPES)
        vc.setObjectName('addSourceVc')
        if vtype not in VALUE_TYPES:
            vc.addItem(vtype)
        vc.setCurrentText(vtype)
        vc.currentIndexChanged.connect(lambda *_: self.changed.emit())
        self._table.setCellWidget(r, 2, vc)
        self._table.setItem(r, 3, QTableWidgetItem(str(value) if not isinstance(value, dict) else ""))
        return r

    def _removeSelected(self):
        for r in sorted({i.row() for i in self._table.selectedIndexes()}, reverse=True):
            self._table.removeRow(r)
        self.changed.emit()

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
                self._pbeExtras(inner, vtype, value)
                if vtype in _VALUE_KEYS:
                    # GG-556..559: the key the chosen type reads, not the
                    # one the row was loaded with.
                    for k in ("uniformValue", "uniformInletValue", "constant"):  # FA-RL1-4
                        inner.pop(k, None)
                    vkey = _VALUE_KEYS[vtype]
                    if vkey and value:
                        inner[vkey] = value
                elif value:
                    vkey = next((k for k in _ALL_VALUE_KEYS if k in inner), "uniformValue")
                    inner[vkey] = value
            else:
                inner = {"type": vtype}
                self._pbeExtras(inner, vtype, value)
                vkey = _VALUE_KEYS.get(vtype, "uniformValue")
                if vkey and value:
                    inner[vkey] = value
                source = {kind: inner}
            inner_out = source.get(kind)
            if isinstance(inner_out, dict) and vtype in _TYPE_LIBS:
                inner_out.setdefault("libs", list(_TYPE_LIBS[vtype]))
            out.append({"field": field, "source": source})
        return out

    @staticmethod
    def _pbeExtras(inner: dict, vtype: str, value: str):
        """Keys only the population-balance sources read (KPBE)."""
        if vtype != "distributionSizeGroup":
            inner.pop("distribution", None)
        elif value:
            inner["distribution"] = {"type": "fixedValue", "value": value}
        elif not isinstance(inner.get("distribution"), dict):
            inner["distribution"] = {"type": "fixedValue", "value": "0"}
        if vtype != "singleSizeGroup":
            inner.pop("index", None)   # GAP-V05-33: only singleSizeGroup reads it
        if vtype == "nucleationSizeGroup":
            inner.setdefault("libs", list(_NUCLEATION_LIBS))
        elif vtype in ("interfacialGrowthSizeGroup", "distributionSizeGroup",
                       "uniformFixedValueSurfaceAreaVolumeRatio"):
            if inner.get("libs") == _NUCLEATION_LIBS:
                inner.pop("libs")
        if vtype in ("ParkRogakSurfaceAreaVolumeRatio", "hardSphereSurfaceAreaVolumeRatio",
                     "interfacialGrowthSurfaceAreaVolumeRatio", "singleSizeGroup"):
            if inner.get("libs") == _NUCLEATION_LIBS:   # GAP-V05-30/31/32/33
                inner.pop("libs")

    def toSpecs(self) -> list:
        """[{field, body}] -- one per field, the body a YAML ``sources`` dict
        (the shape the expert JSON field and rawFieldSources elements use)."""
        import yaml
        merged = {}
        for e in self.getSources():
            merged.setdefault(e["field"], {}).update(e["source"])
        return [{"field": f, "body": yaml.safe_dump(src, sort_keys=False)}
                for f, src in merged.items()]

    def setSpecs(self, specs: list):
        """Inverse of toSpecs (rows that are not a YAML mapping are skipped)."""
        import yaml
        entries = []
        for spec in specs or []:
            try:
                body = yaml.safe_load(spec.get("body", "")) or {}
            except Exception:
                continue
            for key, val in (body.items() if isinstance(body, dict) else ()):
                entries.append({"field": spec.get("field", ""), "source": {key: val}})
        self.setSources(entries)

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
                        body = yaml.safe_load(el.text or "") or {}
                        # One row per source: save() merges a field's rows
                        # into one element (GG-556..559).
                        for key, val in (body.items() if isinstance(body, dict) else ()):
                            entries.append({"field": el.get("field", ""),
                                            "source": {key: val}})
                    except Exception:
                        logger.debug('Ignoring malformed field source for %s',
                                     el.get("field", ""), exc_info=True)
        except Exception:
            logger.debug('Unable to load field sources for region %s',
                         rname, exc_info=True)
        self.setSources(entries)

    def save(self, db, rname):
        # S1-5: models.fvmodels.field_sources.save. Field sources are
        # family-agnostic; the eulerEuler container is created when missing and
        # a failure is raised (FA-A56-13); one rawFieldSources element per field
        # (GG-556..559). ``db`` is the host's open store (the command runs in it).
        from foamflow.view.setup.models.fvmodel_editor import _call_or_cause
        _call_or_cause('models.fvmodels.field_sources.save', {'region': rname, 'sources': self.getSources()})
