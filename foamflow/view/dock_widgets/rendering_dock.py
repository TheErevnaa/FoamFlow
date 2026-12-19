#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtCore import QCoreApplication, QEvent, QTimer

from PySide6QtAds import CDockWidget

from foamflow.view.results.workspace.graphics_viewport_host import GraphicsViewportHost


class RenderingDock(CDockWidget):
    def __init__(self, dockManager=None):
        super().__init__(*(() if dockManager is None else (dockManager,)), self._title())
        self.setObjectName('regionC.mesh')
        self._widget = GraphicsViewportHost(persistent=True)
        QTimer.singleShot(30, self._widget, self._widget.ensureView)  # R11.24 S: after this turn (below)
        self.setWidget(self._widget)

        # The canonical 3D tab cannot be closed, floated or auto-hidden.
        self.setFeatures(CDockWidget.DockWidgetFeature.DockWidgetFocusable)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.setWindowTitle(self._title())

        super().changeEvent(event)

    def _title(self):
        return QCoreApplication.translate('RenderingDock', 'Mesh')
