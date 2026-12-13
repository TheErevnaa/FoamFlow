#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QDialog, QPushButton

from app_properties import flowAppProperties

from foamflow import build_info as buildInfo
from foamflow.view.theming import themeManager
from foamflow.view.theming.live import onThemeChanged
from foamflow.view.widgets.dialog_helper import DialogManagerMixin
from .about_dialog_ui import Ui_AboutDialog
from .license_dialog import LicenseDialog
from .material_library_attribution_dialog import MaterialLibraryAttributionDialog

LOGO_SIZE = 180   # px, the longer side of the About logo (GW.6 menus/12_help_about)


def _scaledLogo(pixmap):
    """The logo scaled so its longer side is LOGO_SIZE px (aspect kept); a smaller one is kept as is."""
    if pixmap.isNull() or max(pixmap.width(), pixmap.height()) <= LOGO_SIZE:
        return pixmap
    from PySide6.QtCore import Qt
    return pixmap.scaled(LOGO_SIZE, LOGO_SIZE, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)


class AboutDialog(QDialog, DialogManagerMixin):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_AboutDialog()
        self._ui.setupUi(self)

        # The logo art is white on transparent: tint it with the theme's text colour
        # so it reads on the light theme and stays calm on the dark one.
        # GW.6 widget decision menus/12_help_about: the logo is scaled to about 180 px (its native size
        # made the dialog about 1500 x 1415 px) and the dialog sizes to its content.
        self._logoSource = _scaledLogo(flowAppProperties.logo())
        self._ui.logo.setScaledContents(False)
        self._ui.logo.setFixedSize(self._logoSource.size())
        onThemeChanged(self, self._tintLogo)
        self._ui.description.setText(self.tr(
            '<p><b><font size="4">{name} {version} (build {build})</font></b></p>'
            '<p>Open-source CFD workflow GUI developed by Erevnaa.</p>'
            '<p><small>Credits: Portions derived from BARAM by NEXTFOAM Inc. (GPL-3.0)</small></p>'
            '<p><small>OpenFOAM&reg; is a registered trademark of OpenCFD Ltd.</small></p>').format(
                name=flowAppProperties.fullName,
                version=buildInfo.version,
                build=buildInfo.build))

        self._dialog = None
        self._addMaterialLibraryButton()
        self._connectSignalsSlots()
        self._ui.description.setMinimumWidth(320)
        self.adjustSize()

    def _tintLogo(self):
        pixmap = self._logoSource.copy()
        painter = QPainter(pixmap)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.fillRect(pixmap.rect(), themeManager.color('text.primary'))
        painter.end()
        self._ui.logo.setPixmap(pixmap)

    def _connectSignalsSlots(self):
        self._ui.close.clicked.connect(self.close)
        self._ui.thirdPartySoftwares.clicked.connect(self._showLicenses)

    def _showLicenses(self):
        self._dialog = LicenseDialog(self)
        self._dialog.show()

    def _addMaterialLibraryButton(self):
        # next to "Third-party software": the material library's ATTRIBUTION.md + licences/ (CoolProp, ht,
        # NIST, NASA CEA Apache-2.0 NOTICE) must be readable from the app
        self.materialLibraryAttribution = QPushButton(self.tr('Material Library Data'), self)
        self.materialLibraryAttribution.setObjectName('materialLibraryAttribution')
        layout = self._ui.thirdPartySoftwares.parentWidget().layout()
        layout.insertWidget(layout.indexOf(self._ui.thirdPartySoftwares) + 1, self.materialLibraryAttribution)
        self.materialLibraryAttribution.clicked.connect(self._showMaterialLibraryAttribution)

    def _showMaterialLibraryAttribution(self):
        self._dialog = MaterialLibraryAttributionDialog(self)
        self._dialog.show()
