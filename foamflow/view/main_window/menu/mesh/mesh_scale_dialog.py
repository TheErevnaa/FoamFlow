#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QDialog

from .mesh_scale_dialog_ui import Ui_MeshScaleDialog


class MeshScaleDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_MeshScaleDialog()
        self._ui.setupUi(self)
        self.setWindowTitle(self.tr('Mesh Scale'))

    def data(self):
        return self._ui.factorX.text(), self._ui.factorY.text(), self._ui.factorZ.text()

    def values(self):
        """The plain dict of ``mesh.transform.*`` (kind scale)."""
        return {'x': self._ui.factorX.text(), 'y': self._ui.factorY.text(), 'z': self._ui.factorZ.text()}
