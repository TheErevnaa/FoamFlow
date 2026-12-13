# -*- coding: utf-8 -*-
"""The local API's status-bar light.

A tool button with a coloured dot and the words "Local API":

| State | Dot | When |
|---|---|---|
| ``off`` | grey | no API object, or the API is not listening (the light hides itself) |
| ``listening`` | amber | listening on 127.0.0.1, no trusted client |
| ``connected`` | green | at least one trusted session or open event socket |
| ``problem`` | red | the API was asked for and could not start (``problem`` says why) |

The tooltip names the endpoint and the number of trusted sessions and event
sockets. A click opens a menu with "Disconnect clients" (ends every session
and closes every event socket; the API keeps listening and a client must do
the handshake again).

It reads ``foamflow.local_api.launch.current()`` (the window's ``LocalApi``),
follows it through ``subscribe``, and polls the client counts once a second
(sessions are won and lost on the server thread). It is a ``QToolButton``,
not a ``QLabel``: the main window's environment refresh removes every QLabel
from the status bar. Imports no web library.
"""
from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QToolButton, QWidget

OFF, LISTENING, CONNECTED, PROBLEM = 'off', 'listening', 'connected', 'problem'
COLOURS = {OFF: '#9e9e9e', LISTENING: '#e0a020', CONNECTED: '#2e9d4f', PROBLEM: '#d64545'}
WORDS = {OFF: 'Local API off', LISTENING: 'Local API listening', CONNECTED: 'Local API connected',
         PROBLEM: 'Local API problem'}
POLL_MS = 1000


def _default_current():
    from foamflow.local_api import launch
    return launch.current()


def state_of(api) -> tuple:
    """``(state, counts)`` for a ``LocalApi`` (or None)."""
    if api is None:
        return OFF, {'sessions': 0, 'sockets': 0}
    if not getattr(api, 'active', False):
        return (PROBLEM if getattr(api, 'problem', '') else OFF), {'sessions': 0, 'sockets': 0}
    counts = api.client_counts() if hasattr(api, 'client_counts') else {'sessions': 0, 'sockets': 0}
    if counts.get('sessions') or counts.get('sockets'):
        return CONNECTED, counts
    return LISTENING, counts


def _dot(colour: str, size: int = 10) -> QIcon:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(colour))
    painter.drawEllipse(0, 0, size, size)
    painter.end()
    return QIcon(pixmap)


class LocalApiLight(QToolButton):
    """Add with ``statusBar.addPermanentWidget(LocalApiLight(statusBar))``."""

    stateChanged = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None, *, current: Callable = _default_current,
                 poll_ms: int = POLL_MS, hide_when_off: bool = True):
        super().__init__(parent)
        self.setObjectName('localApi.statusLight')
        self.setAutoRaise(True)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setIconSize(QSize(10, 10))
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._current = current
        self._hide_when_off = hide_when_off
        self._api = None
        self._unsubscribe = None
        self.state = None
        self.counts = {'sessions': 0, 'sockets': 0}
        self._menu = QMenu(self)
        self._menu.setObjectName('localApi.statusLight.menu')
        self.disconnectAction = self._menu.addAction('Disconnect clients')
        self.disconnectAction.setObjectName('localApi.statusLight.disconnect')
        self.disconnectAction.triggered.connect(self.disconnectClients)
        self.setMenu(self._menu)
        self._timer = QTimer(self)
        self._timer.setInterval(max(50, int(poll_ms)))
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self.refresh()

    # ------------------------------------------------------------------ state
    def _follow(self, api) -> None:
        if api is self._api:
            return
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        self._api = api
        if api is not None and hasattr(api, 'subscribe'):
            self._unsubscribe = api.subscribe(self.refresh)

    def refresh(self) -> None:
        try:
            api = self._current()
        except Exception:                                    # noqa: BLE001 - a light never raises
            api = None
        self._follow(api)
        state, counts = state_of(api)
        self.counts = counts
        changed = state != self.state
        self.state = state
        self.setIcon(_dot(COLOURS[state]))
        self.setText('Local API')
        self.setToolTip(self._tooltip(api, state, counts))
        self.setAccessibleName(WORDS[state])
        self.disconnectAction.setEnabled(state == CONNECTED)
        self.setVisible(not (self._hide_when_off and state == OFF))
        if changed:
            self.stateChanged.emit(state)

    @staticmethod
    def _tooltip(api, state: str, counts: dict) -> str:
        lines = [WORDS[state]]
        if state in (LISTENING, CONNECTED):
            lines.append(f'Endpoint: {api.endpoint} (this PC only)')
            lines.append(f"Trusted sessions: {counts.get('sessions', 0)}; "
                         f"event sockets: {counts.get('sockets', 0)}")
            if getattr(api, 'pipe_mode', False):
                lines.append('Started by a launching program (per-launch key)')
        elif state == PROBLEM:
            lines.append(str(api.problem))
        return '\n'.join(lines)

    # ------------------------------------------------------------------ the action
    def disconnectClients(self) -> int:
        api = self._api
        ended = api.disconnect_clients() if api is not None and hasattr(api, 'disconnect_clients') else 0
        self.refresh()
        return ended

    def stop(self) -> None:
        """Stop polling and stop following the API (before the window goes)."""
        self._timer.stop()
        self._follow(None)


__all__ = ['LocalApiLight', 'state_of', 'OFF', 'LISTENING', 'CONNECTED', 'PROBLEM']
