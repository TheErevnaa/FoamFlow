#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Status-bar extras of the viewport-first shell (WP-18, region ST).

Adds "Output: ...", "View: ... (changed)" and a "Notifications (n)" button
after the environment label MainWindow already put in the status bar, and a
`showToast` helper. Colours come from the theming tokens (I-07).

Note for the integrator: `MainWindow._refreshSolverEnvStatus` removes every
QLabel child of the status bar and re-adds the environment label at the END.
The widgets here live in ONE container (not a QLabel), so they survive that
refresh, but the environment label then lands after them; call
`install(statusBar)` again after the refresh (it is idempotent) to restore
the order "environment label first".
"""
from __future__ import annotations

from typing import Any, List, Optional

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QStatusBar, QToolButton, QWidget

from foamflow.view.setup.models.themed_style import themedStyle
from foamflow.view.theming import status_colors


def outputText(state: Any) -> str:
    """The text after 'Output:' for a LayoutState-like object."""
    if not bool(getattr(state, 'con', True)) or getattr(state, 'outMode', '') == 'min':
        return 'minimised'
    mode = getattr(state, 'outMode', 'classic')
    if mode == 'classic':
        return 'tabs beside Mesh'
    return '%s · %s' % (mode, getattr(state, 'outPlace', 'bottom'))


#: mockup `.st`: the solver's state sits beside the environment, at the left
SOLVER_TEXT = {'NONE': 'Solver idle', 'WAITING': 'Solver waiting', 'RUNNING': 'Solver running',
               'ENDED': 'Solver finished', 'ERROR': 'Solver stopped with an error'}


def solverText(status: Any) -> str:
    return SOLVER_TEXT.get(getattr(status, 'name', str(status)), 'Solver idle')


_PRESET_NAMES = {'classic': 'Classic', 'setup': 'Setup', 'run': 'Run',
                 'results': 'Results', 'focus': 'Focus'}


#: V-03: the layout is the view arrangement, not the page, so it reads "View: Results"
VIEW_PREFIX = 'View: '

#: V-02: the "View:" item goes this many px before the bar would reach its minimum,
#: so a window being made narrower always gets past the point where it drops
FIT_SLACK = 40


def layoutText(state: Any) -> str:
    preset = getattr(state, 'preset', 'classic')
    name = _PRESET_NAMES.get(preset, str(preset))
    return name + (' (changed)' if getattr(state, 'mod', False) else '')


class StatusWidgets(QObject):
    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._bar: Optional[QStatusBar] = None
        self._strip: Optional[QWidget] = None
        self._notes: List[str] = []
        self._project = None

        # a container, not a QLabel: MainWindow's env refresh strips QLabels
        self._solverBox = QWidget()
        self._solverBox.setObjectName('shell.status.solverBox')
        sl = QHBoxLayout(self._solverBox)
        sl.setContentsMargins(0, 0, 0, 0)
        self._solver = QLabel(SOLVER_TEXT['NONE'])
        self._solver.setObjectName('shell.status.solver')
        sl.addWidget(self._solver)

        self._box = QWidget()
        self._box.setObjectName('shell.status.box')
        lay = QHBoxLayout(self._box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        self._output = QLabel('Output: ')
        self._output.setObjectName('shell.status.output')
        self._layout = QLabel(VIEW_PREFIX)
        self._layout.setObjectName('shell.status.layout')
        self._notif = QToolButton()
        self._notif.setObjectName('shell.status.notifications')
        self._notif.setAutoRaise(True)
        self._notif.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._menu = QMenu(self._notif)
        self._menu.setObjectName('shell.status.notifications.menu')
        self._notif.setMenu(self._menu)
        for w in (self._output, self._layout, self._notif):
            lay.addWidget(w)
        self._applyStyle()
        self._rebuildMenu()

    # ---- install -------------------------------------------------------
    def install(self, statusBar: QStatusBar) -> None:
        """Add the extras as permanent widgets AFTER whatever is there.
        Idempotent: calling again moves them to the end."""
        if self._bar is not None:
            self._bar.removeWidget(self._box)
            self._bar.removeWidget(self._solverBox)
        if self._bar is not statusBar:
            statusBar.installEventFilter(self)
        self._bar = statusBar
        statusBar.insertWidget(1, self._solverBox)
        statusBar.addPermanentWidget(self._box)
        self._seatStrip()
        self._solverBox.show()
        self._box.show()
        self._watchSolver()
        self._output.show()
        self._layout.show()
        self._notif.show()
        self.fit()

    def setStrip(self, widget: QWidget) -> None:
        """A page strip (the mesh strip) in the status bar, before the extras."""
        self._strip = widget
        self._seatStrip()

    def _seatStrip(self) -> None:
        strip, bar = self._strip, self._bar
        if strip is not None and bar is not None and strip.parentWidget() is not bar:
            # permanent, so a message keeps it, and before the extras (Qt takes no
            # index below the normal widgets', hence the box goes out and back)
            bar.removeWidget(self._box)
            bar.addPermanentWidget(strip, 1)
            bar.addPermanentWidget(self._box)
            self._box.show()

    def widget(self) -> QWidget:
        return self._box

    # ---- V-02: the bar never sets the window's minimum width ----------------
    def eventFilter(self, obj, event) -> bool:
        if obj is self._bar and event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            self.fit()
        return False

    def fit(self) -> None:
        """Drop "Output: ..." and then "View: ..." when the bar is too narrow for them;
        the mesh strip shortens itself (MeshStrip._compact). Every width used here is a
        size hint that does not depend on what is hidden, so the result is stable."""
        bar = self._bar
        if bar is None or bar.width() <= 0:
            return
        strip = self._strip if (self._strip is not None and self._strip.parentWidget() is bar
                                and not self._strip.isHidden()) else None
        spacing = max(0, self._box.layout().spacing())
        out = self._output.sizeHint().width() + spacing
        view = self._layout.sizeHint().width() + spacing
        notif = self._notif.sizeHint().width()
        stripFull = strip.sizeHint().width() if strip is not None else 0
        stripMin = strip.minimumSizeHint().width() if strip is not None else 0
        # the rest of the bar (environment, solver, grip, spacing) as it stands now
        boxHint = max(self._box.sizeHint().width(), self._box.minimumWidth())
        others = bar.sizeHint().width() - boxHint - stripFull
        width = bar.width()
        showOutput = width >= others + stripFull + out + view + notif
        showView = width >= others + stripMin + view + notif + FIT_SLACK
        if self._output.isHidden() == showOutput:
            self._output.setVisible(showOutput)
        if self._layout.isHidden() == showView:
            self._layout.setVisible(showView)
        # the box keeps what it shows: the strip is the one that gives way
        boxWidth = notif + (out if showOutput else 0) + (view if showView else 0)
        if self._box.minimumWidth() != boxWidth:
            self._box.setMinimumWidth(boxWidth)

    # ---- state ---------------------------------------------------------
    def update(self, state: Any) -> None:  # noqa: A003 - Qt-style name from the card
        self._output.setText('Output: ' + outputText(state))
        self._layout.setText(VIEW_PREFIX + layoutText(state))
        self.fit()

    def setSolverStatus(self, status: Any, *_) -> None:
        self._solver.setText(solverText(status))

    def _watchSolver(self) -> None:
        try:
            from foamflow.coredb.project import Project
            project = Project.instance()
        except Exception:
            project = None
        if project is None or project is self._project:
            return
        try:
            project.solverStatusChanged.connect(self.setSolverStatus)
        except Exception:
            return
        self._project = project
        self.setSolverStatus('NONE')

    # ---- notifications -------------------------------------------------
    def notify(self, text: str) -> None:
        self._notes.append(str(text))
        self._rebuildMenu()

    def clear(self) -> None:
        self._notes.clear()
        self._rebuildMenu()

    def count(self) -> int:
        return len(self._notes)

    def notifications(self) -> List[str]:
        return list(self._notes)

    def showToast(self, text: str, msec: int = 4000) -> None:
        if self._bar is not None:
            self._bar.showMessage(str(text), msec)

    # ---- internals -----------------------------------------------------
    def _rebuildMenu(self) -> None:
        self._notif.setText('Notifications (%d)' % len(self._notes))
        self._menu.clear()
        if not self._notes:
            a = self._menu.addAction('No notifications')
            a.setEnabled(False)
            return
        for t in reversed(self._notes):
            a = QAction(t, self._menu)
            a.setEnabled(False)
            self._menu.addAction(a)
        self._menu.addSeparator()
        clr = self._menu.addAction('Clear all')
        clr.setObjectName('shell.status.notifications.clear')
        clr.triggered.connect(self.clear)

    def _applyStyle(self) -> None:
        def css() -> str:
            return 'color: %s; padding: 0 6px;' % status_colors.muted()
        for w in (self._output, self._solver, self._layout):
            themedStyle(w, lambda: 'QLabel { %s }' % css())
        themedStyle(self._notif, lambda: 'QToolButton { %s border: none; }' % css())
