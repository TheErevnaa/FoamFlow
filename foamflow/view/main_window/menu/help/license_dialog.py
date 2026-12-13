#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QDialog, QLabel

from foamflow.commands.help import rules as helpRules

from .license_dialog_ui import Ui_LicenseDialog


softwares = helpRules.SOFTWARES   # S5-6 part B: the list of help.licenses

class LicenseDialog(QDialog):
    def __init__(self, widget):
        super().__init__(widget)
        self._ui = Ui_LicenseDialog()
        self._ui.setupUi(self)

        layout = self._ui.licenses.layout()
        row = 1
        for software, version, url, licence, licneceUrl in softwares:
            softwareLink = QLabel(f'<a href="{url}">{software}</a>')
            softwareLink.setOpenExternalLinks(True)
            layout.addWidget(softwareLink, row, 0)
            licenceLink = QLabel(f'<a href="{licneceUrl}">{licence}</a>')
            licenceLink.setOpenExternalLinks(True)
            layout.addWidget(licenceLink, row, 1)
            row += 1

        self._connectSignalsSlots()

    def _connectSignalsSlots(self):
        self._ui.close.clicked.connect(self.close)
