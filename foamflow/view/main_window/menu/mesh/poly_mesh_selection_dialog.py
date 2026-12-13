#!/usr/bin/env python
# -*- coding: utf-8 -*-

from pathlib import Path

import qasync
from PySide6.QtWidgets import QDialog, QFileDialog, QDialogButtonBox

from foamflow_core.openfoam.polymesh import isPolyMesh
from widgets.async_message_box import AsyncMessageBox

from foamflow.view.widgets.dialog_helper import DialogManagerMixin
from foamflow.coredb.app_settings import AppSettings
from .poly_mesh_selection_dialog_ui import Ui_PolyMeshSelectionDialog


class PolyMesheSelectionDialog(QDialog, DialogManagerMixin):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_PolyMeshSelectionDialog()
        self._ui.setupUi(self)

        self._dialog = None; self._takenNames = set(); self._ui.regionName.setValidator(_regionNameValidator(self))  # noqa: E702 FA-A14-10

        self._ui.buttonBox.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)

        self._connectSignalsSlots()

    def data(self):
        return self._ui.regionName.text(), self._ui.polyMesh.text()

    def _connectSignalsSlots(self):
        self._ui.regionName.textChanged.connect(self._updateAcceptablility)
        self._ui.select.clicked.connect(self._openFileDialog)

    def _openFileDialog(self):
        self._dialog = QFileDialog(self, self.tr('Select Mesh Directory'), AppSettings.getRecentMeshDirectory())
        self._dialog.setFileMode(QFileDialog.FileMode.Directory)
        self._dialog.fileSelected.connect(self._polyMeshSelected)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _polyMeshSelected(self, directory):
        if isPolyMesh(Path(directory)):
            self._ui.polyMesh.setText(directory)
            self._ui.buttonBox.button(QDialogButtonBox.StandardButton.Ok).setEnabled(
                self._regionNameOk())   # FA-A14-10
            _recentMeshDirectorySet(str(directory))  # FF-0462: app_settings.recent_mesh_directory.set
        else:
            self._ui.polyMesh.clear()
            self._ui.buttonBox.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)
            await AsyncMessageBox().information(self, self.tr('PolyMesh Folder Selection'),
                                                self.tr(directory + ' is not a polyMesh directory.'))

    def _updateAcceptablility(self):
        self._ui.buttonBox.button(QDialogButtonBox.StandardButton.Ok).setEnabled(
            self._regionNameOk() and bool(self._ui.polyMesh.text()))   # FA-A14-10


    # ---- FA-A14-10: the region name is an OpenFOAM word and new in the list -------------
    def setTakenNames(self, names):
        """Names already in the import list; a duplicate would land in the same constant/<region>."""
        self._takenNames = {str(n) for n in names}
        self._updateAcceptablility()

    def _regionNameOk(self) -> bool:
        name = self._ui.regionName.text().strip()
        ok = importing.poly_mesh_name_ok(name, self._takenNames)   # the mesh family's rule
        self._ui.regionName.setToolTip(
            self.tr('This region is already in the list.') if name in self._takenNames else '')
        return ok


# A letter, then letters, digits, '_' or '.': inside OpenFOAM 13 word::valid (wordI.H:115) and safe as
# the constant/<region> folder name (the rule IdentifierEdit uses).
from foamflow.commands.mesh import importing  # noqa: E402  FA-A14-10 (mesh.import.run checks the same)
_REGION_NAME = importing.REGION_NAME


def _regionNameValidator(parent):
    from PySide6.QtCore import QRegularExpression
    from PySide6.QtGui import QRegularExpressionValidator
    return QRegularExpressionValidator(QRegularExpression(_REGION_NAME.pattern), parent)


# FF-0462 (one code path, 2026-11-20): the chosen polyMesh folder is stored as the folder the next
# File > Load Mesh dialog starts in through app_settings.recent_mesh_directory.set, the operation an
# API client calls. The call line above changed in place (FF-H712: no cited line moves).
def _recentMeshDirectorySet(path):
    import logging
    from foamflow.commands import CommandError, session
    try:
        return session().call('app_settings.recent_mesh_directory.set', {'path': str(path)})
    except CommandError as err:
        logging.getLogger(__name__).warning('Recent mesh folder not stored: %s', err.message)
        return None
