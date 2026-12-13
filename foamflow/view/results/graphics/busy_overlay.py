#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""A small "Computing..." label over the Results viewport (GH S11, H1).

Shown while a Results filter job (glyphs, streamlines, contour lines, the
exact section cut of a large mesh, a pipeline update) runs, and only once it
has run for ``SHOW_AFTER_MS``, so a short job does not flicker.  The label
is a child of the rendering widget the display controls draw into; its
colours come from the theme tokens and follow a theme change.

While a graphic is being created or edited (``graphic_build``, GH R3T T11)
the label names it and has a Cancel link that stops the build; only then
does it take mouse clicks.
"""
from __future__ import annotations

import logging
import weakref
from html import escape

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import QLabel, QWidget

from foamflow.view.results.graphics import graphic_build, offthread_jobs

logger = logging.getLogger(__name__)

SHOW_AFTER_MS = 300
MARGIN = 8

_overlays = weakref.WeakKeyDictionary()   # host widget -> BusyOverlay


class BusyOverlay(QLabel):
    """The busy label of one host widget; it follows ``offthread_jobs``."""

    def __init__(self, host: QWidget):
        super().__init__(host)
        self.setObjectName('results.busyOverlay')
        self.setText(self.tr('Computing…'))
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse)
        self.linkActivated.connect(self._onLink)
        self.hide()
        self._delay = QTimer(self)
        self._delay.setSingleShot(True)
        self._delay.setInterval(SHOW_AFTER_MS)
        self._delay.timeout.connect(self._showNow)
        self._listener = self._onBusy          # one bound method to unregister
        offthread_jobs.addBusyListener(self._listener)
        self._buildListener = self._onBuild    # GH R3T T11
        graphic_build.addListener(self._buildListener)
        self._jobsListener = self._onJobs      # AG A4 P3-3
        offthread_jobs.addJobsListener(self._jobsListener)
        self.destroyed.connect(lambda *_: offthread_jobs.removeJobsListener(self._jobsListener))
        host.installEventFilter(self)
        self.destroyed.connect(lambda *_: offthread_jobs.removeBusyListener(self._listener))
        self.destroyed.connect(lambda *_: graphic_build.removeListener(self._buildListener))
        self._applyTheme()
        from foamflow.view.theming import themeManager
        themeManager.themeChanged.connect(self._applyTheme)
        if offthread_jobs.isBusy():
            self._onBusy(True)

    def _applyTheme(self, *_args) -> None:
        from foamflow.view.theming.status_colors import token
        self.setStyleSheet(        # the label has no children: no selector needed
            f'background: {token("bg.elevated")}; color: {token("text.primary")};'
            f' border: 1px solid {token("border")}; border-radius: 4px; padding: 3px 8px;')
        self._updateText()

    def _updateText(self) -> None:
        """GH R3T T11: "Creating <graphic>... Cancel" while a graphic build
        runs, the plain "Computing..." otherwise."""
        label = graphic_build.currentLabel()
        if label:
            from foamflow.view.theming.status_colors import token
            self.setText(f'{escape(label)}…&nbsp;&nbsp;<a href="cancel" style="color: '
                         f'{token("accent")};">{escape(self.tr("Cancel"))}</a>')
            self.setToolTip(self.tr('Stop and leave the graphic as it was'))
        elif offthread_jobs.cancellableJobs():
            label = self._cancellableText()    # AG A4 P3-3
        else:
            self.setText(escape(self.tr('Computing…')))
            self.setToolTip('')
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, not label)
        self.adjustSize()
        if self.isVisible():
            self._place()

    def _onBuild(self, _label: str) -> None:
        self._updateText()

    def _onLink(self, link: str) -> None:
        if link == 'cancel':
            graphic_build.cancel()
            offthread_jobs.cancelJobs()        # AG A4 P3-3: every job that can stop

    def _onBusy(self, busy: bool) -> None:
        if busy:
            if not self.isVisible() and not self._delay.isActive():
                self._delay.start()
        else:
            self._delay.stop()
            self.hide()

    def _showNow(self) -> None:
        if not offthread_jobs.isBusy():
            return
        self.adjustSize()
        self._place()
        self.show()
        self.raise_()

    def _place(self) -> None:
        host = self.parentWidget()
        if host is not None:
            self.move(max(0, host.width() - self.width() - MARGIN), MARGIN)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Resize and self.isVisible():
            self._place()
        return False

    def _onJobs(self) -> None:
        """AG A4 P3-3: a tracked job started or ended: Cancel follows."""
        self._updateText()

    def _cancellableText(self) -> str:
        """AG A4 P3-3: "Computing... Cancel" while only off-thread jobs that can
        stop run (glyphs, streamlines, contour lines, the exact section cut, a
        particle load, a pathlines trace). Returns the (truthy) label."""
        from foamflow.view.theming.status_colors import token
        text = self.tr('Computing')
        self.setText(f'{escape(text)}…&nbsp;&nbsp;<a href="cancel" style="color: '
                     f'{token("accent")};">{escape(self.tr("Cancel"))}</a>')
        self.setToolTip(self.tr('Stop and keep the display as it was'))
        return text


def attach(host) -> BusyOverlay | None:
    """The busy overlay of ``host`` (created once); None if it is no widget."""
    if not isinstance(host, QWidget):
        return None
    overlay = _overlays.get(host)
    if overlay is None:
        overlay = BusyOverlay(host)
        _overlays[host] = overlay
    return overlay
