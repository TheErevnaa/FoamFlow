#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging
from pathlib import Path

from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QDialogButtonBox

from foamflow.openfoam.boundary_conditions.custom_bc_model import CustomBCModel
from foamflow.view.setup.boundary_conditions.field_bc_override_widget import FieldBCOverrideWidget

logger = logging.getLogger(__name__)


class CustomBCDialog(QDialog):
    """Per-patch custom Field BC editor for one boundary.

    Hosts the *same* :class:`FieldBCOverrideWidget` embedded inside the physical
    type dialogs, so there is **one consistent per-field surface** everywhere
    (D13). This standalone entry point remains available for boundary types that
    have no type dialog of their own (symmetry/empty/outflow/…). Per-field state
    is backed by :class:`CustomBCModel`; editing a field of a preset-linked patch
    detaches it into a local copy (fork-on-edit, D9.B).
    """

    def __init__(self, parent, bcid, case_root: Path):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Edit Custom Boundary Conditions'))
        self.resize(560, 480)
        self.setMinimumSize(440, 340)

        self._bcid = bcid
        self._model = CustomBCModel(case_root, include_library=True) if case_root is not None else None

        layout = QVBoxLayout(self)

        # Instance summary (preset link / detached state), if any.
        self._summary = QLabel('')
        self._summary.setWordWrap(True)
        self._summary.setStyleSheet('color: #555; font-size: 11px;')
        layout.addWidget(self._summary)
        self._refreshSummary()

        # The shared per-field override widget (Standard / saved Field BC /
        # New Custom…). It owns its own model + save path.
        self._override = FieldBCOverrideWidget(bcid, case_root, self)
        layout.addWidget(self._override, 1)

        # Structured per-phase-field overrides (Euler): YAML {field: {type,...}}
        # persisted as phaseFieldBC elements consumed by the Euler BC writer
        # (kept separate from raw dicts, which bypass phase-BC integration).
        from PySide6.QtWidgets import QGroupBox, QVBoxLayout as _QVBox, QPlainTextEdit
        self._phaseFieldGroup = QGroupBox(self.tr('Structured Phase-Field Overrides (Euler)'), self)
        _pf_lay = _QVBox(self._phaseFieldGroup)
        self._phaseFieldEditor = QPlainTextEdit(self._phaseFieldGroup)
        self._phaseFieldEditor.setObjectName('phaseFieldOverrides')
        self._phaseFieldEditor.setPlaceholderText(
            'YAML: one field per key, e.g.\n'
            'U.water:\n  type: fixedValue\n  value: uniform (0 0.5 0)')
        self._phaseFieldEditor.setMaximumHeight(120)
        _pf_lay.addWidget(self._phaseFieldEditor)
        layout.addWidget(self._phaseFieldGroup)
        self._loadPhaseFieldOverrides()

        # Structured (typed table) per-phase field BC editor — the compliant
        # replacement for the raw YAML editor above. When it has rows they take
        # precedence on save; the YAML editor remains for advanced/long-tail use.
        from foamflow.view.setup.boundary_conditions.per_phase_field_bc_widget import PerPhaseFieldBCWidget
        self._perPhaseWidget = PerPhaseFieldBCWidget(self)
        layout.addWidget(self._perPhaseWidget)
        try:
            from foamflow.coredb import coredb as _coredb
            self._perPhaseWidget.load(_coredb.CoreDB(), self._bcid)
        except Exception:
            logger.debug('Unable to load per-phase boundary overrides for %s',
                         self._bcid, exc_info=True)

        self._buttonBox = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        self._buttonBox.accepted.connect(self._onAccept)
        self._buttonBox.rejected.connect(self.reject)
        layout.addWidget(self._buttonBox)

    def _refreshSummary(self):
        if self._model is None:
            self._summary.setText('')
            return
        info = self._model.instance_summary(self._bcid)
        preset = info.get('preset')
        if preset and info.get('detached'):
            self._summary.setText(self.tr(f'Custom (detached from preset "{preset}")'))
        elif preset:
            self._summary.setText(self.tr(f'Using preset "{preset}" — editing a field detaches a local copy'))
        elif info.get('custom_fields'):
            self._summary.setText(self.tr('Custom fields: ') + ', '.join(info['custom_fields']))
        else:
            self._summary.setText(self.tr('No custom fields set — all fields use standard BCs'))

    def _loadPhaseFieldOverrides(self):
        import yaml
        from foamflow.coredb import coredb
        from foamflow.coredb.boundary_db import BoundaryDB
        try:
            db = coredb.CoreDB()
            bc_xpath = BoundaryDB.getXPath(self._bcid)
            data = {}
            for el in db.getElements(bc_xpath):
                if el.tag.endswith('phaseFieldBC'):
                    try:
                        data[el.get('field')] = yaml.safe_load(el.text or '')
                    except Exception:
                        data[el.get('field')] = el.text
            self._phaseFieldEditor.setPlainText(
                yaml.safe_dump(data, sort_keys=False) if data else '')
        except Exception:
            self._phaseFieldEditor.setPlainText('')

    def _savePhaseFieldOverrides(self):
        import yaml
        from xml.sax.saxutils import escape as _esc
        from foamflow.coredb import coredb
        from foamflow.coredb.boundary_db import BoundaryDB
        text = self._phaseFieldEditor.toPlainText().strip()
        try:
            data = yaml.safe_load(text) if text else {}
        except Exception:
            return  # malformed YAML: keep existing elements untouched
        if not isinstance(data, dict) or not data:
            # Nothing to persist — do not open a transaction (the dialog is
            # also used in model-only contexts without an active CoreDB).
            return
        with coredb.CoreDB() as db:
            bc_xpath = BoundaryDB.getXPath(self._bcid)
            for field_name, bc in data.items():
                xp = bc_xpath + f'/phaseFieldBC[@field="{field_name}"]'
                while db.exists(xp):
                    db.removeElement(xp)
                body = yaml.safe_dump(bc, sort_keys=False)
                db.addElementFromString(
                    bc_xpath, f'<phaseFieldBC xmlns="https://foamflow.org" '
                              f'field="{_esc(str(field_name))}">{_esc(body)}</phaseFieldBC>')

    def _onAccept(self):
        # The override widget persists the model and resets the generator's
        # cached store so the next case generation reflects these edits.
        self._override.save()
        # Structured phase-field table takes precedence; fall back to the raw
        # YAML editor only when the table is empty.
        if getattr(self, '_perPhaseWidget', None) is not None and self._perPhaseWidget.getOverrides():
            from foamflow.coredb import coredb as _coredb
            with _coredb.CoreDB() as _db:
                self._perPhaseWidget.save(_db, self._bcid)
        else:
            self._savePhaseFieldOverrides()
        self.accept()
