#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""AttachedFilesPanel — master plan F3: file picker/copy/provenance for external data.

A visible ModelsPage panel where the user attaches external data files that the
case reads at run time but the GUI cannot (and should not) author: measurement
tables (CSV), temperature profiles, PBE size-distribution tables, per-phase
reaction/thermo mechanism files, and system/-prefixed utility dicts.

Each attachment is a (role, source, target) triple registered in the CoreDB
externalDataFiles registry (SpeciesCombustionModelDB.setExternalDataFile — the
same registry the Species & Combustion mechanism picker uses). At case
generation every registered file is copied verbatim into the case by
RawDataFile: targets are constant/<target> by default, while a 'system/' or
'validation/' prefixed target roots at the case directory (e.g. pipeBend's
system/populationBalanceSetPhaseSizeDistribution, titaniaSynthesis'
validation/exptData/wallTemperature).
"""
import logging
from pathlib import Path

from PySide6.QtWidgets import (QFileDialog, QGroupBox, QGridLayout, QHBoxLayout,
                                QHeaderView, QLabel, QLineEdit, QMessageBox,
                                QPushButton, QTableWidget, QTableWidgetItem,
                                QVBoxLayout)

from foamflow.commands import CommandError, session

logger = logging.getLogger(__name__)


class AttachedFilesPanel(QGroupBox):
    """Attach external data files (role / source / target) with provenance."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTitle(self.tr('Attached Data Files (External)'))

        layout = QVBoxLayout(self)

        self._table = QTableWidget(0, 3, self)
        self._table.setHorizontalHeaderLabels(
            [self.tr('Role'), self.tr('Source'), self.tr('Target')])
        self._table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch)
        self._table.verticalHeader().setVisible(False)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self._table)

        form = QGridLayout()
        form.addWidget(QLabel(self.tr('Role')), 0, 0)
        self._roleEdit = QLineEdit(self)
        self._roleEdit.setObjectName('roleEdit')
        self._roleEdit.setPlaceholderText(self.tr('e.g. saturation_table'))
        form.addWidget(self._roleEdit, 0, 1)

        form.addWidget(QLabel(self.tr('Source')), 1, 0)
        self._srcEdit = QLineEdit(self)
        self._srcEdit.setObjectName('srcEdit')
        self._srcEdit.setPlaceholderText(self.tr('Browse… to the data file'))
        form.addWidget(self._srcEdit, 1, 1)
        self._browseButton = QPushButton(self.tr('Browse…'), self)
        self._browseButton.setObjectName('browseButton')
        form.addWidget(self._browseButton, 1, 2)

        form.addWidget(QLabel(self.tr('Target')), 2, 0)
        self._targetEdit = QLineEdit(self)
        self._targetEdit.setObjectName('targetEdit')
        self._targetEdit.setPlaceholderText(
            self.tr('case path — constant/<name> unless prefixed system/ or validation/'))
        form.addWidget(self._targetEdit, 2, 1)
        layout.addLayout(form)

        buttons = QHBoxLayout()
        self._attachButton = QPushButton(self.tr('Attach'), self)
        self._attachButton.setObjectName('attachButton')
        self._removeButton = QPushButton(self.tr('Remove'), self)
        self._removeButton.setObjectName('removeButton')
        self._removeButton.setEnabled(False)
        buttons.addWidget(self._attachButton)
        buttons.addWidget(self._removeButton)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self._browseButton.clicked.connect(self._browse)
        self._attachButton.clicked.connect(self._attach)
        self._removeButton.clicked.connect(self._removeSelected)
        self._table.itemSelectionChanged.connect(
            lambda: self._removeButton.setEnabled(bool(self._table.selectedItems())))

        self.load()

    # ── Actions ────────────────────────────────────────────────────────────

    def _browse(self):
        path, _ = QFileDialog.getOpenFileName(self, self.tr('Select Data File'))
        if path:
            self._srcEdit.setText(path)
            # Sensible defaults the user can override: role from the stem,
            # target from the file name (→ constant/<name>).
            if not self._roleEdit.text().strip():
                self._roleEdit.setText(Path(path).stem.replace(' ', '_'))
            if not self._targetEdit.text().strip():
                self._targetEdit.setText(Path(path).name)

    def _attach(self):
        role = self._roleEdit.text().strip()
        src = self._srcEdit.text().strip()
        target = self._targetEdit.text().strip()
        try:   # S1-5: models.attached_files.attach checks and writes in one transaction
            session().call('models.attached_files.attach', {'role': role, 'source': src, 'target': target})
        except CommandError as err:
            if err.code != 'validation_failed' or err.cause is not None:
                raise
            # the panel's sentences: Role and Source are required / the target must
            # be a relative path inside the case folder / the source does not exist
            QMessageBox.warning(self, self.tr('Attach Data File'), err.message)
            return False
        logger.info('Attached external data file role=%s src=%s target=%s',
                    role, src, target or '(role default)')
        self._roleEdit.clear()
        self._srcEdit.clear()
        self._targetEdit.clear()
        self.load()
        return True

    def _removeSelected(self):
        row = self._table.currentRow()
        if row < 0:
            return
        role = self._table.item(row, 0).text()
        session().call('models.attached_files.remove', {'role': role})   # S1-5
        self.load()

    # ── State ──────────────────────────────────────────────────────────────

    def load(self):
        """Populate the table from the externalDataFiles registry."""
        try:
            files = session().call('models.attached_files.list', {})['files']   # S1-5
        except Exception:
            logger.debug('externalDataFiles registry unavailable', exc_info=True)
            files = []
        self._table.setRowCount(0)
        for info in files:
            row = self._table.rowCount()
            self._table.insertRow(row)
            self._table.setItem(row, 0, QTableWidgetItem(info['role']))
            self._table.setItem(row, 1, QTableWidgetItem(info.get('src', '')))
            self._table.setItem(row, 2, QTableWidgetItem(info.get('target', '')))


# ---- FF-0481: an unreadable registry is shown with its reason, not as an empty table ---------------
# models.attached_files.list refuses it (precondition_failed, reason registry_unreadable). The panel
# empties the table, says why on the table and on Attach (disabled: it would write into the same
# unreadable registry), and logs the reason. Any other failure keeps the old load.
def _AttachedFilesPanel_load_refusal_shown(self):
    self._table.setToolTip('')
    self._attachButton.setEnabled(True)
    self._attachButton.setToolTip('')
    try:
        session().call('models.attached_files.list', {})
    except CommandError as err:
        if err.code == 'precondition_failed' and (err.details or {}).get('reason') == 'registry_unreadable':
            logger.warning('externalDataFiles registry unreadable: %s', err.message)
            self._table.setRowCount(0)
            self._table.setToolTip(err.message)
            self._attachButton.setEnabled(False)
            self._attachButton.setToolTip(err.message)
            return
    except Exception:  # noqa: BLE001 - the old load decides (it logs and lists nothing)
        pass
    _AttachedFilesPanel_load_refusal_shown.__wrapped__(self)


_AttachedFilesPanel_load_refusal_shown.__wrapped__ = AttachedFilesPanel.load
AttachedFilesPanel.load = _AttachedFilesPanel_load_refusal_shown
