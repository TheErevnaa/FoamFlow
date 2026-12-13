#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtWidgets import QDialog, QFileDialog, QDialogButtonBox

from widgets.async_message_box import AsyncMessageBox

from foamflow.commands.run import batch as _batch
from .batch_cases_import_dialog_ui import Ui_BatchCasesImportDialog


class BatchCasesImportDialog(QDialog):
    def __init__(self, parent, parameters):
        super().__init__(parent)
        self._ui = Ui_BatchCasesImportDialog()
        self._ui.setupUi(self)

        self._dialog = None
        self._cases = None
        self._parameters = parameters

        self._ui.buttonBox.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)

        self._connectSignalsSlots()

    def isClearChecked(self):
        return self._ui.clearOldCases.isChecked()

    def cases(self):
        return self._cases

    @qasync.asyncSlot()
    async def accept(self):
        # S4-6: the OK check of run.batch.file.import (rules.import_accept_refusal): a file
        # chosen, cases unless Clear is checked (AJ BA P2-01), the list's parameters
        # unless Clear is checked
        refusal = _batch.import_accept_refusal(self._cases, self._parameters, self._ui.clearOldCases.isChecked())
        if refusal is not None:
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr(refusal))
            return

        super().accept()

    def _connectSignalsSlots(self):
        self._ui.select.clicked.connect(self._openFileSelectorDialog)

    def _openFileSelectorDialog(self):
        self._dialog = QFileDialog(self, self.tr('Import Batch Parameters'), '', self.tr('Excel (*.xlsx);; CSV (*.csv)'))
        self._dialog.fileSelected.connect(self._fileSelected)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _fileSelected(self, file):
        self._ui.buttonBox.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)

        # S4-6: the file is read and checked by the rule of run.batch.file.read
        # (rules.read_cases_file); a refusal is shown with its own title
        try:
            df = _batch.read_cases_file(file)
        except _batch.BatchFileError as e:
            await AsyncMessageBox().information(self, self.tr(e.title), self.tr(str(e)))
            return

        self._cases = df
        self._ui.file.setText(file)
        self._ui.buttonBox.button(QDialogButtonBox.StandardButton.Ok).setEnabled(True)
