#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QDialog

from .mesh_translate_dialog_ui import Ui_MeshTranslateDialog


class MeshTranslateDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_MeshTranslateDialog()
        self._ui.setupUi(self)
        self.setWindowTitle(self.tr('Mesh Translate'))

    def data(self):
        return self._ui.offsetX.text(), self._ui.offsetY.text(), self._ui.offsetZ.text()

    def values(self):
        """The plain dict of ``mesh.transform.*`` (kind translate)."""
        return {'x': self._ui.offsetX.text(), 'y': self._ui.offsetY.text(), 'z': self._ui.offsetZ.text()}
