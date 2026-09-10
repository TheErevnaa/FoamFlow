#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Host for the one persistent Results canvas.

Production owns one Graphic-independent canvas for the host lifetime. Graphic
selection rebinds layers inside that canvas; it never swaps the render window.
The injectable factory and non-persistent mode are retained only as a
lightweight legacy-migration test seam.
"""
from __future__ import annotations

import logging
from typing import Callable, Optional
from uuid import UUID

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

logger = logging.getLogger(__name__)


def _defaultViewFactory(parent, graphic):
    from foamflow.view.results.canvas.results_canvas import ResultsCanvas
    return ResultsCanvas(parent)


class GraphicsViewportHost(QWidget):
    def __init__(self, parent=None, viewFactory: Optional[Callable] = None,
                 *, persistent: bool | None = None):
        super().__init__(parent)
        self._persistent = (viewFactory is None if persistent is None
                            else bool(persistent))
        self._viewFactory = viewFactory or _defaultViewFactory
        self._view: Optional[QWidget] = None
        self._graphicUid: Optional[UUID] = None
        self._displayList: list[UUID] = []

        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)

        self._placeholder = QWidget()
        placeholderLayout = QVBoxLayout(self._placeholder)
        placeholderLayout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._placeholderLabel = QLabel(self.tr(
            'Double-click a graphics object to display it here.'))
        self._placeholderLabel.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._placeholderLabel.setWordWrap(True)
        self._placeholderLabel.setEnabled(False)
        placeholderLayout.addWidget(self._placeholderLabel)
        self._actions = QHBoxLayout()
        self._actions.setAlignment(Qt.AlignmentFlag.AlignCenter)
        placeholderLayout.addLayout(self._actions)
        self._layout.addWidget(self._placeholder)
        if self._persistent:
            self._placeholder.setMaximumHeight(110)

    def _ensurePersistentView(self):
        if not self._persistent or self._view is not None:
            return self._view
        self._view = self._viewFactory(self, None)
        self._layout.addWidget(self._view, stretch=1)
        return self._view

    def ensureView(self):
        """Create and return the permanent canvas owned by the Mesh tab."""
        return self._ensurePersistentView()

    def showEvent(self, event):
        if self._persistent:
            self._ensurePersistentView()
        super().showEvent(event)

    def setState(self, state: str, detail: str = '', actions=None) -> None:
        """Show a user-facing empty/error state when no graphic is displayed."""
        if self._graphicUid is not None:
            return
        messages = {
            'no-mesh': self.tr('No mesh loaded. Open or load a mesh first.'),
            'no-results': self.tr('No result time folders found. Initialize or start a calculation, then refresh.'),
            'no-surfaces': self.tr('Create a surface to sample and visualize results.'),
            'no-graphics': self.tr('Create a graphic to visualize the available surfaces.'),
            'loading': self.tr('Loading results...'),
            'error': self.tr('This graphic could not be displayed.'),
            'empty': self.tr('Double-click a graphics object to display it here.'),
        }
        text = messages.get(state, messages['empty'])
        if detail:
            text = f'{text}\n\n{detail}'
        self._placeholderLabel.setText(text)
        self._setActions(actions or [])
        self._placeholder.show()

    def _setActions(self, actions) -> None:
        while self._actions.count():
            item = self._actions.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        for label, callback in actions:
            button = QPushButton(label)
            button.setObjectName(f'viewportAction_{label}')
            if callback is not None:
                button.clicked.connect(callback)
            self._actions.addWidget(button)

    @property
    def currentGraphicUid(self) -> Optional[UUID]:
        return self._graphicUid

    def currentView(self):
        """The embedded graphics view (VisualReportView) or None. Used by the
        workspace Scene/Animations actions, which operate on the shown graphic."""
        return self._view

    def activeGraphicUids(self) -> list[UUID]:
        return list(self._displayList)

    def serializeCamera(self):
        if self._view is None or not hasattr(self._view, 'serializeCamera'):
            return None
        return self._view.serializeCamera()

    def restoreCamera(self, data) -> bool:
        if self._view is None or not hasattr(self._view, 'restoreCamera'):
            return False
        self._view.restoreCamera(data)
        return True

    def applyGraphicDisplayProperties(self, graphicUid: UUID, *, visible=True,
                                      opacity=1.0) -> bool:
        if self._view is None or not hasattr(self._view, 'applyGraphicDisplayProperties'):
            return False
        return bool(self._view.applyGraphicDisplayProperties(
            graphicUid, visible=visible, opacity=opacity))

    def showGraphic(self, graphic) -> bool:
        """Display ``graphic`` in the shared viewport, replacing any current
        view. Returns False (and shows an error placeholder) if the view could
        not be built. No-op if the same graphic is already shown."""
        uid = getattr(graphic, 'uuid', None)
        if self._persistent:
            self._ensurePersistentView()
        if self._view is not None and uid is not None and uid == self._graphicUid:
            if hasattr(self._view, 'clearOverlays'):
                self._view.clearOverlays()
            self._displayList = [uid]
            return True
        if self._persistent and self._view is not None:
            try:
                from foamflow.services.results.viewport_service import ResultsViewportService
                ok = ResultsViewportService().bindGraphic(graphic)
            except Exception:
                logger.exception('failed to bind persistent graphics viewport')
                self._placeholderLabel.setText(self.tr(
                    'This graphic could not be displayed (see log).'))
                self._setActions([])
                self._placeholder.show()
                return False
            if ok:
                self._graphicUid = uid
                self._displayList = [uid] if uid is not None else []
                self._placeholder.hide()
            return bool(ok)
        self._teardown()
        try:
            view = self._viewFactory(self, graphic)
        except Exception:
            logger.exception('failed to build graphics viewport')
            self._placeholderLabel.setText(self.tr(
                'This graphic could not be displayed (see log).'))
            self._setActions([])
            self._placeholder.show()
            return False
        self._placeholder.hide()
        self._view = view
        self._graphicUid = uid
        self._displayList = [uid] if uid is not None else []
        self._layout.addWidget(view)
        return True

    def addGraphic(self, graphic) -> bool:
        """Overlay a graphic into the active window, preserving the current view."""
        uid = getattr(graphic, 'uuid', None)
        if self._view is None:
            return self.showGraphic(graphic)
        if uid is None:
            return False
        if uid == self._graphicUid:
            return True
        if hasattr(self._view, 'addOverlayGraphic'):
            try:
                ok = bool(self._view.addOverlayGraphic(graphic))
            except Exception:
                logger.exception('failed to overlay graphics object')
                return False
        else:
            ok = self.showGraphic(graphic)
        if ok and uid is not None:
            self._displayList = [item for item in self._displayList if item != uid]
            self._displayList.append(uid)
        return ok

    def clear(self):
        if self._persistent:
            from foamflow.services.results.viewport_service import ResultsViewportService
            ResultsViewportService().unbindGraphic()
            self._graphicUid = None
            self._displayList = []
        else:
            self._teardown()
        self.setState('empty')

    def _teardown(self):
        if self._view is None:
            return
        if self._persistent:
            self._graphicUid = None
            self._displayList = []
            return
        self._layout.removeWidget(self._view)
        try:
            self._view.close()
        except Exception:
            logger.debug('viewport close failed', exc_info=True)
        self._view.deleteLater()
        self._view = None
        self._graphicUid = None
        self._displayList = []

    def closeEvent(self, event):
        self.dispose()
        super().closeEvent(event)

    def dispose(self):
        """Deterministic teardown for parent deletion without a close event."""
        if self._persistent and self._view is not None:
            view = self._view
            self._view = None
            try:
                view.close()
            finally:
                view.deleteLater()
        else:
            self._teardown()
