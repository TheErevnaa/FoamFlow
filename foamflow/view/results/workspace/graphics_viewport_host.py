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

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt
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
        self._displayList: list[UUID] = []; self.shownListeners: list = []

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
        self._layout.addWidget(self._view, stretch=1); _followCanvas(self)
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
            # 'no-surfaces' card removed (GUI register 590, owner yes 2026-12-10)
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
        self._applyEmptyHint()

    def setEmptyHintSuppressed(self, suppressed: bool) -> None:
        """Outside Classic the canvas fills the viewport (mockup): no idle hint
        above the model, and any other state floats over the canvas as a card."""
        self._emptyHintSuppressed = bool(suppressed)
        self._applyEmptyHint()
        _floatPlaceholder(self, bool(suppressed))

    def _isEmptyHint(self) -> bool:
        return (self._graphicUid is None and self._actions.count() == 0
                and self._placeholderLabel.text() == self.tr(
                    'Double-click a graphics object to display it here.'))

    def _applyEmptyHint(self) -> None:
        if not self._isEmptyHint():
            return
        self._placeholder.setVisible(not (self._persistent or getattr(self, '_emptyHintSuppressed', False)))

    def _setActions(self, actions) -> None:
        while self._actions.count():
            item = self._actions.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._actionCallbacks = {}   # App API: viewport.host.action runs these by label
        for label, callback in actions:
            button = QPushButton(label)
            button.setObjectName(f'viewportAction_{label}')
            if callback is not None:
                self._actionCallbacks[label] = callback
                button.clicked.connect(lambda _c=False, l=label: self.triggerAction(l))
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

    def setGraphicShown(self, graphicUid: UUID, shown: bool) -> bool:
        """The one switch of a graphic in the view (see ``VisualReportView.setGraphicShown``)."""
        change = getattr(self._view, 'setGraphicShown', None)
        return bool(change is not None and change(graphicUid, shown))

    def graphicShown(self, graphicUid: UUID) -> bool:
        shown = getattr(self._view, 'graphicShown', None)
        return bool(shown is not None and shown(graphicUid))

    def showGraphic(self, graphic, force: bool = False) -> bool:
        """Display ``graphic`` in the shared viewport, replacing any current
        view. Returns False (and shows an error placeholder) if the view could
        not be built. No-op if the same graphic is already shown, unless
        ``force`` (W1-B: rebind after a results invalidation, same uuid)."""
        uid = getattr(graphic, 'uuid', None)
        if self._persistent:
            self._ensurePersistentView()
        if not force and self._view is not None and uid is not None and uid == self._graphicUid:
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
                self._releaseCanvas()
                self._placeholderLabel.setText(self.tr(
                    'This graphic could not be displayed (see log).'))
                self._setActions([])
                self._placeholder.show()
                return False
            if ok:
                self._graphicUid = uid
                self._displayList = [uid] if uid is not None else []
                self._placeholder.hide()
            else:
                # W2-E E-14: a refused bind is an error state, not a silent
                # no-op over whatever the canvas showed before.
                logger.warning('graphics viewport refused graphic %s', uid)
                self._releaseCanvas()
                self._placeholderLabel.setText(self.tr(
                    'This graphic could not be displayed (see log).'))
                self._setActions([])
                self._placeholder.show()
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
        if self._view is None or self._graphicUid is None:   # A5A-P1: nothing bound -> bind, never overlay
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

    def removeOverlay(self, uid) -> bool:
        """Drop overlay ``uid`` from the view and the active list.  False for
        the shown graphic and for a graphic that is not active."""
        if uid is None or uid == self._graphicUid or uid not in self._displayList:
            return False
        remove = getattr(self._view, 'removeOverlayGraphic', None)
        if remove is not None:
            try:
                remove(uid)
            except Exception:
                logger.exception('failed to remove overlay %s', uid)
                from foamflow.view.results.graphics import results_notice
                results_notice.tell('An overlay could not be removed from the view.')
        self._displayList = [item for item in self._displayList if item != uid]
        return True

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

    def _releaseCanvas(self) -> None:
        """W2-H item 6: a failed or refused bind leaves NOTHING bound.

        The persistent canvas sits below the error placeholder, so whatever it
        held (the previous graphic, or a half-built one from a bind that raised)
        stayed on screen behind the error text; and a stale ``_graphicUid``
        turned the next ``showGraphic`` of that graphic into a silent no-op."""
        self._graphicUid = None
        self._displayList = []
        try:
            from foamflow.services.results.viewport_service import ResultsViewportService
            ResultsViewportService().unbindGraphic()
        except Exception:
            logger.exception('failed to clear the graphics viewport after a failed bind')


class _HintCardPlacer(QObject):
    """Keeps the floated placeholder centred over its host's canvas. The card
    stays the host's child (the shell's routes and inventory find its label in
    the Mesh dock), out of the layout and raised over the canvas."""

    def __init__(self, host: GraphicsViewportHost):
        super().__init__(host)
        self._host = host

    def eventFilter(self, obj, event):
        try:
            if event.type() in (QEvent.Type.Resize, QEvent.Type.Show,
                                QEvent.Type.ShowToParent, QEvent.Type.LayoutRequest):
                self.place()
        except Exception:  # noqa: BLE001  a Qt virtual must not raise
            logger.debug('hint card not placed', exc_info=True)
        return False

    def place(self) -> None:
        host, card = self._host, self._host._placeholder
        if host.width() <= 0 or host.height() <= 0:
            return
        if host.testAttribute(Qt.WidgetAttribute.WA_NativeWindow):
            # the VTK canvas is a native child: an alien card would sit under it
            card.winId()
        area = self._freeRect()
        width = max(120, min(460, area.width() - 48))
        height = min(card.heightForWidth(width) if card.hasHeightForWidth()
                     else card.sizeHint().height(), max(40, host.height() - 48))
        x = area.x() + (area.width() - width) // 2
        y = area.y() + (area.height() - height) // 2
        card.setGeometry(x, y, width, height)
        card.raise_()

    def _freeRect(self) -> QRect:
        """The part of the host beside the floating panels, where the model is
        centred (`viewport_framing`); all of the host without a shell."""
        from foamflow.view.results.graphics import viewport_framing
        clear = viewport_framing.clearInViewport()
        whole = self._host.rect()
        if clear is None:
            return whole
        free = QRect(clear.x, clear.y, clear.w, clear.h).intersected(whole)
        return free if free.width() >= 120 else whole


def _floatPlaceholder(host: GraphicsViewportHost, on: bool) -> None:
    """Free layouts: the persistent canvas's state text (no surfaces, loading,
    error) is a card centred over the model instead of a strip that pushes the
    canvas down. Classic keeps the strip."""
    if not host._persistent:
        return
    from foamflow.view.results.graphics import viewport_framing
    card = host._placeholder
    placer = getattr(host, '_hintPlacer', None)
    if on == (placer is not None):
        return
    shown = not card.isHidden()
    if on:
        host._layout.removeWidget(card)
        card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        card.setMaximumHeight(16777215)
        # `.QWidget` is the card alone, never its label
        card.setStyleSheet('.QWidget { background: palette(window);'
                           ' border: 1px solid palette(mid); border-radius: 8px; }')
        placer = _HintCardPlacer(host)
        host._hintPlacer = placer
        viewport_framing.addClearListener(placer.place)
        host.installEventFilter(placer)
        card.installEventFilter(placer)
        card.setVisible(shown)
        placer.place()
        return
    viewport_framing.removeClearListener(placer.place)
    host.removeEventFilter(placer)
    card.removeEventFilter(placer)
    host._hintPlacer = None
    placer.deleteLater()
    card.setStyleSheet('')
    card.setMaximumHeight(110)
    host._layout.insertWidget(0, card)
    card.setVisible(shown)


# --------------------------------------------------------------------------- App API (S6-6)
def _stateInfo(self) -> dict:
    """The state card as plain values: shown, its text and its action labels."""
    return {'graphic': None if self._graphicUid is None else str(self._graphicUid),
            'card_shown': not self._placeholder.isHidden(), 'text': self._placeholderLabel.text(),
            'actions': list(getattr(self, '_actionCallbacks', {}))}


def _runAction(self, label: str) -> bool:
    """Run the card's action ``label``; False when the card has none."""
    callback = getattr(self, '_actionCallbacks', {}).get(label)
    if callback is None:
        return False
    callback()
    return True


def _triggerAction(self, label: str) -> None:
    """A card button: the operation viewport.host.action when this host is the
    live window's Results viewport, else the callback directly."""
    from foamflow.commands.shell import host
    prov = host.attached('viewport')
    if prov is None or not prov.owns(self):
        self.runAction(label)
        return
    from foamflow.commands import execute
    res = execute('viewport.host.action', {'label': label})
    if not res['ok']:
        _tellRefused('viewport.host.action', res['error'], logger)


GraphicsViewportHost.stateInfo = _stateInfo
GraphicsViewportHost.runAction = _runAction
GraphicsViewportHost.triggerAction = _triggerAction


# FF-0511 (2026-11-21; module tail): a refusal of the routed slots above that call ``execute`` (or
# ``call_async``) themselves is told through the main window's one refusal notice
# (commands.shell.host.refused, FF-0468), which also logs it; it reached only the debug log.
# Appended so no cited line moves (FF-H712).
def _tellRefused(op, error, log=None):
    from foamflow.commands.shell import host as _refusalHost
    return _refusalHost.refused(op, error, log)


# R11.26 (live check 2026-12-20; module tail, FF-H712): ``results.graphics.render`` binds the shared canvas
# through ResultsViewportService, past ``showGraphic``. The host kept an empty display list, so the status read
# "Active: - | Scene objects: 0" and Save Scene refused although the graphic was on screen. The host now follows
# the service's one ``graphicChanged`` for its own canvas, whoever bound it.
def _followCanvas(host):
    from foamflow.services.results.viewport_service import ResultsViewportService
    ResultsViewportService().graphicChanged.connect(host._canvasGraphicChanged)


def _canvasGraphicChanged(self, uid):
    from foamflow.services.results.viewport_service import ResultsViewportService
    if self._view is None or ResultsViewportService().canvas is not self._view:
        return                                   # another window's canvas
    if uid is not None:
        self._graphicUid = uid
        self._displayList = [uid]                # a bind drops the overlays
        self._placeholder.hide()
    elif self._graphicUid is not None:
        self._graphicUid = None
        self._displayList = []
        self.setState('empty')


GraphicsViewportHost._canvasGraphicChanged = _canvasGraphicChanged


# R11.26 (owner 2026-12-21; module tail, FF-H712): whoever changes what the canvas draws, the eyes follow.
def _tellingShown(method):
    import functools

    @functools.wraps(method)
    def call(self, *args, **kwargs):
        before = (self._graphicUid, tuple(self._displayList))
        try:
            return method(self, *args, **kwargs)
        finally:
            if before != (self._graphicUid, tuple(self._displayList)):
                for listener in tuple(getattr(self, 'shownListeners', ())):
                    listener()
    return call


for _name in ('showGraphic', 'addGraphic', 'removeOverlay', 'clear', '_releaseCanvas', '_canvasGraphicChanged'):
    setattr(GraphicsViewportHost, _name, _tellingShown(getattr(GraphicsViewportHost, _name)))
