#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass

from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QApplication

from resources import resource


APP_VERSION = '1.1.4'


@dataclass
class AppProperties:
    name: str
    fullName: str
    iconResource: str
    logoResource: str
    version: str            = APP_VERSION
    projectSuffix: str      = None
    analyticsEnabled: bool  = True  # OEM variants can disable analytics entirely

    def icon(self):
        return QIcon(str(resource.file(self.iconResource)))

    def logo(self):
        return QPixmap(str(resource.file(self.logoResource)))


flowAppProperties = AppProperties(
    name='FoamFlow',
    fullName=QApplication.translate('AppProperties', 'FoamFlow'),
    iconResource='foam.png',
    logoResource='erevnaa_logo.png',
    projectSuffix='.foamflow'
)


