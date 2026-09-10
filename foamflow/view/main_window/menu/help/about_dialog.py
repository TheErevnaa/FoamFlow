#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QDialog

from app_properties import flowAppProperties

from foamflow.view.widgets.dialog_helper import DialogManagerMixin
from .about_dialog_ui import Ui_AboutDialog
from .license_dialog import LicenseDialog


class AboutDialog(QDialog, DialogManagerMixin):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_AboutDialog()
        self._ui.setupUi(self)

        self._ui.logo.setPixmap(flowAppProperties.logo())
        self._ui.description.setText(self.tr(
            '<p><b><font size="4">{name} {version}</font></b></p>'
            '<p>Open-source CFD workflow GUI developed by Erevnaa.</p>'
            '<p><small>Credits: Portions derived from BARAM by NEXTFOAM Inc. (GPL-3.0)</small></p>'
            '<p><small>OpenFOAM&reg; is a registered trademark of OpenCFD Ltd.</small></p>').format(
                name=flowAppProperties.fullName,
                version=flowAppProperties.version))

        self._dialog = None
        self._connectSignalsSlots()

    def _connectSignalsSlots(self):
        self._ui.close.clicked.connect(self.close)
        self._ui.thirdPartySoftwares.clicked.connect(self._showLicenses)

    def _showLicenses(self):
        self._dialog = LicenseDialog(self)
        self._dialog.show()
