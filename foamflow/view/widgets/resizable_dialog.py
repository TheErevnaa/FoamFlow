#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtCore import QByteArray, QEvent, QRect, QSettings, QSize, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QLayout

from foamflow_core.utils import getFit


class ResizableDialog(QDialog):
    """Content-fitting dialog with versioned, screen-safe geometry restore.

    Subclasses with dense layouts can declare a preferred size and a
    content-safe minimum without imposing a fixed minimum on compact screens.
    User resizing is respected after the first show.
    """

    LAYOUT_VERSION = 1
    MAX_SCREEN_FRACTION = 0.92

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizeGripEnabled(True)

        self._auto_fit_enabled = True
        self._fit_scheduled = False
        self._auto_fitting = False
        self._initial_show_done = False
        self._user_resized = False
        self._force_fit_scheduled = False

    # ------------------------------------------------------------------
    # Qt event overrides
    # ------------------------------------------------------------------

    def showEvent(self, event):
        self._allowCompactTopLevelResize()
        super().showEvent(event)
        if not self._initial_show_done:
            self._initial_show_done = True
            self._user_resized = False
            skipRestore = bool(getattr(
                self, '_skipGeometryRestoreOnce', False))
            self._skipGeometryRestoreOnce = False
            if skipRestore:
                self._applyScreenBoundedSize(self.size())
                self._user_resized = True
            elif not self._tryRestoreGeometry():
                self.scheduleFitToContents(force=True)
            # Qt may re-apply a child layout's implicit minimum immediately
            # after showEvent, especially when a geometry saved by a larger
            # screen is restored. Re-clamp once the show/layout event batch
            # settles so no persisted dialog can extend beyond this screen.
            QTimer.singleShot(0, self, self._enforceCurrentScreenBounds)

    def resizeEvent(self, event):
        if self.isVisible() and self._initial_show_done and not self._auto_fitting:
            self._user_resized = True
        super().resizeEvent(event)

    def event(self, ev):
        if ev.type() == QEvent.LayoutRequest:
            self._allowCompactTopLevelResize()
            # Initial show owns the automatic fit.  Re-fitting after every
            # visible layout request creates a feedback loop for responsive
            # children: adjust/reflow requests another fit indefinitely.
            if not self._initial_show_done:
                self.scheduleFitToContents()
        return super().event(ev)

    def _allowCompactTopLevelResize(self):
        """Keep child size hints from defeating the screen-size clamp.

        Dense dialogs place their wide content in scroll/reflow containers.
        Qt's default top-level layout constraint nevertheless promotes those
        child size hints to an implicit window minimum, so ``resize()`` and
        ``setGeometry()`` can silently grow past the available viewport.  The
        dialog base owns the screen policy; child layouts still retain their
        own minimums and scroll behavior.
        """
        # Only dialogs that opt into the new content-safe sizing contract use
        # the compact fallback.  Legacy subclasses may still rely on an
        # explicit Qt minimum and must retain it.
        opted_in = (
            type(self).contentSafeMinimumSize
            is not ResizableDialog.contentSafeMinimumSize
        )
        if not opted_in:
            return
        layout = self.layout()
        if layout is not None:
            layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        # SetDefaultConstraint may already have materialised the layout's
        # minimumSizeHint as a window minimum before showEvent.  The declared
        # contentSafeMinimumSize remains the normal-screen floor; zero here is
        # what permits the documented compact-screen fallback.
        self.setMinimumSize(QSize(0, 0))

    # ------------------------------------------------------------------
    # Public sizing API
    # ------------------------------------------------------------------

    def scheduleFitToContents(self, force=False):
        if not force and (self._user_resized or not self._auto_fit_enabled):
            return
        self._force_fit_scheduled = self._force_fit_scheduled or force
        if self._fit_scheduled:
            return
        self._fit_scheduled = True
        QTimer.singleShot(0, self, self._fitToContentsNow)

    def fitToContentsOnce(self):
        self._user_resized = False
        self.scheduleFitToContents(force=True)

    def preferredSize(self) -> QSize:
        """Preferred client size; empty retains content-driven fitting."""
        return QSize()

    def contentSafeMinimumSize(self) -> QSize:
        """Smallest size for the standard, non-compact layout."""
        return self.minimumSizeHint().expandedTo(self.minimumSize())

    # ------------------------------------------------------------------
    # Fitting and geometry persistence
    # ------------------------------------------------------------------

    def _fitToContentsNow(self):
        force = self._force_fit_scheduled
        self._fit_scheduled = False
        self._force_fit_scheduled = False
        if self._user_resized and not force:
            return
        self._auto_fitting = True
        try:
            # Compute from the layout hint without first resizing the visible
            # top-level window.  adjustSize() produced a small intermediate
            # frame followed by the bounded frame, causing black repaint bands
            # and visible jitter on dense responsive dialogs.
            hinted = self.sizeHint()
            target = hinted if hinted.isValid() and not hinted.isEmpty() else self.size()
            preferred = self.preferredSize()
            if preferred.isValid() and not preferred.isEmpty():
                target = target.expandedTo(preferred)
            target = target.expandedTo(self.contentSafeMinimumSize())
            self._applyScreenBoundedSize(target)
        finally:
            self._auto_fitting = False

    def _geometryKey(self) -> str:
        return f'dialog_geometry/{type(self).__name__}/v{self.LAYOUT_VERSION}'

    def closeEvent(self, event):
        settings = QSettings('FOAMFlow', 'FOAMFlow')
        settings.setValue(self._geometryKey(), self.saveGeometry())
        super().closeEvent(event)

    def _tryRestoreGeometry(self):
        """Restore, floor, cap, and clamp saved geometry to a real screen."""
        settings = QSettings('FOAMFlow', 'FOAMFlow')
        geometry = settings.value(self._geometryKey())
        if not (geometry and isinstance(geometry, QByteArray)):
            return False
        if not self.restoreGeometry(geometry):
            return False

        rect = self.geometry()
        screen = self._screenIntersecting(rect)
        if screen is None:
            return False

        available = screen.availableGeometry()
        safe_min = self.contentSafeMinimumSize()
        maximum = self._maximumDialogSize(available.size())
        # A display below the normal-layout budget uses the compact fallback
        # rather than restoring an impossible geometry.
        if safe_min.width() > maximum.width() or safe_min.height() > maximum.height():
            return False

        target = rect.size().expandedTo(safe_min)
        target.setWidth(min(target.width(), maximum.width()))
        target.setHeight(min(target.height(), maximum.height()))
        self.setGeometry(getFit(QRect(rect.topLeft(), target), available))
        self._user_resized = True
        return True

    def _screenIntersecting(self, rect: QRect):
        best_screen = None
        best_area = 0
        for screen in QApplication.screens():
            intersection = screen.availableGeometry().intersected(rect)
            area = max(0, intersection.width()) * max(0, intersection.height())
            if area > best_area:
                best_area = area
                best_screen = screen
        return best_screen

    def _maximumDialogSize(self, available: QSize) -> QSize:
        fraction = max(0.5, min(1.0, float(self.MAX_SCREEN_FRACTION)))
        return QSize(
            max(1, int(available.width() * fraction)),
            max(1, int(available.height() * fraction)),
        )

    def _applyScreenBoundedSize(self, requested: QSize):
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            self.resize(requested)
            return
        available = screen.availableGeometry()
        maximum = self._maximumDialogSize(available.size())
        target = QSize(
            min(max(1, requested.width()), maximum.width()),
            min(max(1, requested.height()), maximum.height()),
        )
        self.setGeometry(getFit(QRect(self.pos(), target), available))

    def _enforceCurrentScreenBounds(self):
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        maximum = self._maximumDialogSize(available.size())
        target = QSize(
            min(max(1, self.width()), maximum.width()),
            min(max(1, self.height()), maximum.height()),
        )
        if target != self.size():
            self._auto_fitting = True
            try:
                self.setGeometry(getFit(QRect(self.pos(), target), available))
            finally:
                self._auto_fitting = False
