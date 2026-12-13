#!/usr/bin/env python
# -*- coding: utf-8 -*-
import asyncio

from PySide6 import QtGui, QtCore
from PySide6.QtWidgets import QDialog, QApplication

from widgets.async_message_box import AsyncMessageBox

from foamflow.app import app
from foamflow.mesh.mesh_model import MeshModel
from .mesh_info_dialog_ui import Ui_MeshInfoDialog


class MeshInfoDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)

        self._proc = None
        self._task = None

        self._ui = Ui_MeshInfoDialog()
        self._ui.setupUi(self)

        self._task = asyncio.create_task(self._updateValues())

    async def _updateValues(self):
        QApplication.setOverrideCursor(QtGui.QCursor(QtCore.Qt.CursorShape.WaitCursor))

        try:
            if not app.meshModelLoaded():
                # Mesh > Info is offered with no display mesh (none yet, or its load was
                # cancelled or failed). There is nothing to measure: say so and close,
                # instead of leaving an app-modal dialog with OK disabled.
                self._ui.buttonOk.setEnabled(True)
                await AsyncMessageBox().information(
                    self, self.tr('Mesh Info'), self.tr('No mesh loaded. Open or load a mesh first.'))
                self.reject()
                return

            mesh: MeshModel = app.meshModel()
            if hasattr(mesh, 'clearCheckMeshFailure'):
                mesh.clearCheckMeshFailure()   # AJ MT P1-04: a reopened dialog measures again

            xMin, xMax, yMin, yMax, zMin, zMax = await mesh.getBounds()

            xLen = xMax - xMin
            yLen = yMax - yMin
            zLen = zMax - zMin

            numCell = await mesh.getNumberOfCells()
            largestVolume = await mesh.getLargestCellVolume()
            smallestVolume = await mesh.getSmallestCellVolume()

            self._ui.xMin.setText(f'{xMin:.6g}')
            self._ui.xMax.setText(f'{xMax:.6g}')
            self._ui.xLen.setText(f'{xLen:.6g}')
            self._ui.yMin.setText(f'{yMin:.6g}')
            self._ui.yMax.setText(f'{yMax:.6g}')
            self._ui.yLen.setText(f'{yLen:.6g}')
            self._ui.zMin.setText(f'{zMin:.6g}')
            self._ui.zMax.setText(f'{zMax:.6g}')
            self._ui.zLen.setText(f'{zLen:.6g}')

            # AJ MT P1-04: a failed or unparsed checkMesh gives None: say so, never a number.
            unavailable = self.tr('unavailable')
            self._ui.numCells.setText(unavailable if numCell is None else f'{numCell:,}')
            self._ui.largestVolume.setText(unavailable if largestVolume is None else f'{largestVolume:.6g}')
            self._ui.smallestVolume.setText(unavailable if smallestVolume is None else f'{smallestVolume:.6g}')
            failure = mesh.checkMeshFailure() if hasattr(mesh, 'checkMeshFailure') else None
            if failure:
                self._showFailure(self.tr('Some measurements are unavailable: %s') % failure)

            self._ui.buttonOk.setEnabled(True)

        except asyncio.CancelledError:
            raise asyncio.CancelledError

        finally:
            QApplication.restoreOverrideCursor()

    def closeEvent(self, event):
        self._task.cancel()
        super().closeEvent(event)

    def _showFailure(self, text):
        from PySide6.QtWidgets import QLabel
        label = QLabel(text, self)
        label.setObjectName('meshInfoFailure')
        label.setWordWrap(True)
        layout = self._ui.verticalLayout
        layout.insertWidget(max(layout.count() - 1, 0), label)
        self._failureLabel = label
