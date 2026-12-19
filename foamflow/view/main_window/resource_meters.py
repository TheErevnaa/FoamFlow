# -*- coding: utf-8 -*-
"""The CPU and RAM meters at the right end of the title bar (ported from
FoamMesh's ``view/main_window/resource_meters.py``, 2026-12-19).

One small widget draws both. What they measure is
:mod:`foamflow_core.resource_meter`'s: WSL or this computer, whichever the
solver runs in (Settings > Solver Environment), never both. They read every
two seconds on a worker thread, and not at all while they are hidden or the
window is minimised.

RAM turns amber when less than 10 % of the RAM is free (owner rule
2026-12-19: FoamFlow has no load-refusal budget), and red at 95 %. The local
API reads them through ``window.resource_usage``.
"""
from __future__ import annotations

import logging
import threading

from PySide6.QtCore import Property, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFontMetrics, QPainter
from PySide6.QtWidgets import QSizePolicy, QWidget

from foamflow_core.resource_meter import FREE_SHORT_PERCENT, Reading, ResourceMeter

logger = logging.getLogger(__name__)

REFRESH_MS = 2000
#: How often a reading under way is asked for.
COLLECT_MS = 50
#: RAM at this share is drawn red.
RED_PERCENT = 95.0
BAR_WIDTH = 36
BAR_HEIGHT = 6
HEIGHT = 24
#: Between a meter's name, bar and figure; between the two meters.
GAP = 6
GAP_SECTION = 12
_WIDEST = '100 %'


def _gib(value: int) -> str:
    return '{0:.1f} GiB'.format(max(0, int(value)) / (1024 ** 3))


def _share(value: float | None) -> str:
    return '–' if value is None else '{0:.0f} %'.format(value)


class ResourceMeters(QWidget):
    """``meter`` is the seam for tests; ``running`` answers whether the case
    manager runs a case now (read on the window's thread)."""

    #: The levels a narrow window steps through.
    LEVELS = (0, 1, 2)

    def __init__(self, parent: QWidget | None = None, *, meter=None, running=None):
        super().__init__(parent)
        self.setObjectName('resourceMeters')
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._meter = meter or ResourceMeter()
        self._runningOf = running
        #: 0: figures and bars, 1: figures, 2: nothing (a narrow window).
        self._level = 0
        self._running = False
        self._reading: Reading | None = None
        self._box: list | None = None
        self.refreshes = 0
        self._track = QColor('#c9ced6')
        self._fill = QColor('#3b7dff')
        self._amber = QColor('#916100')
        self._red = QColor('#cf222e')
        self._text = QColor('#1b1f27')
        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_MS)
        self._timer.timeout.connect(self.refresh)
        self._collector = QTimer(self)
        self._collector.setInterval(COLLECT_MS)
        self._collector.timeout.connect(self._collect)
        self._describe()

    # -- colours the style sheet sets (qproperty-...) ------------------------ #

    def _colour(name):                                      # noqa: N805
        def get(self):
            return getattr(self, name)

        def put(self, colour):
            setattr(self, name, QColor(colour))
            self.update()
        return Property(QColor, get, put)

    trackColor = _colour('_track')
    fillColor = _colour('_fill')
    amberColor = _colour('_amber')
    redColor = _colour('_red')
    textColor = _colour('_text')
    del _colour

    # -- what it shows -------------------------------------------------------- #

    def reading(self) -> Reading | None:
        return self._reading

    def state(self) -> str:
        """The RAM meter's state: ``normal``, ``amber`` or ``red``."""
        held = self._reading
        if held is None:
            return 'normal'
        if held.ram is not None and held.ram >= RED_PERCENT:
            return 'red'
        return 'amber' if held.short else 'normal'

    def text(self) -> str:
        """The meters in words, as they read on the bar."""
        held = self._reading
        if held is not None and held.source == 'wsl_off':
            return self.tr('WSL off')
        cpu = held.cpu if held is not None else None
        ram = held.ram if held is not None else None
        return self.tr('CPU {0}  RAM {1}').format(_share(cpu), _share(ram))

    def setLevel(self, level: int) -> None:
        """0: figures and bars. 1: the figures alone. 2: no room at all."""
        if level not in self.LEVELS:
            raise ValueError(f'unknown level: {level!r}')
        if level != self._level:
            self._level = level
            self.updateGeometry()
            self.update()

    def shownLevel(self) -> int:
        return self._level

    def setRunning(self, running: bool) -> None:
        """A FoamFlow run goes: WSL is then read from inside."""
        if bool(running) != self._running:
            self._running = bool(running)
            if self._timer.isActive():
                self.refresh()

    def readout(self) -> dict:
        held = self._reading
        return {'text': self.text(), 'level': self.state(),
                'bars': self._level == 0, 'fits': self._level < 2,
                'tooltip': self.toolTip(),
                'reading': held.to_dict() if held is not None else None}

    def _describe(self) -> None:
        self.setAccessibleName(self.text())
        self.setToolTip(self._tooltip())

    def _tooltip(self) -> str:
        held = self._reading
        if held is None:
            return self.tr('Reading the processor and memory load…')
        if held.source == 'wsl_off':
            lines = [self.tr('WSL is not running. It starts with the next '
                             'solver run.')]
        else:
            if held.source == 'computer':
                lines = [self.tr('This computer, where the solver runs')]
            elif held.inside:
                lines = [self.tr('WSL ({0}), where the solver runs, read inside '
                                 'it while a run goes').format(held.distribution)]
            else:
                lines = [self.tr('WSL ({0}), where the solver runs, read from '
                                 'Windows. Memory WSL has freed but not given '
                                 'back is counted.').format(held.distribution)]
            lines.append(self.tr('CPU: {0} of {1} cores').format(
                _share(held.cpu), held.cores))
            lines.append(self.tr('RAM: {0} of {1}').format(
                _gib(held.ram_used), _gib(held.ram_total)))
        lines.append(self.tr('FoamFlow itself: {0}').format(_gib(held.process)))
        lines.append(self.tr('Free on this computer: {0}').format(_gib(held.free)))
        if held.short:
            lines.append(self.tr('Less than {0:.0f} % of the RAM is free.')
                         .format(FREE_SHORT_PERCENT))
        return '\n'.join(lines)

    # -- reading --------------------------------------------------------------- #

    def _askRunning(self) -> bool:
        if self._runningOf is None:
            return self._running
        try:
            return bool(self._runningOf()) or self._running
        except Exception:                                   # noqa: BLE001
            logger.debug('run state not read', exc_info=True)
            return self._running

    def refresh(self) -> None:
        """Start one reading; it is shown when it is there."""
        window = self.window()
        if window is not None and window.isMinimized():
            self._meter.close()
            return
        if self._box is not None:                           # still under way
            return
        box: list = []
        self._box = box
        meter, running = self._meter, self._askRunning()

        def work():
            try:
                box.append(meter.read(running))
            except Exception:                               # noqa: BLE001
                logger.debug('Resource reading failed', exc_info=True)
                box.append(None)
        threading.Thread(target=work, name='foamflow-resource-meter',
                         daemon=True).start()
        self._collector.start()

    def _collect(self) -> None:
        box = self._box
        if box is not None and not box:
            return
        self._collector.stop()
        self._box = None
        if box and box[0] is not None:
            self.show_reading(box[0])

    def show_reading(self, reading: Reading) -> None:
        self.refreshes += 1
        self._reading = reading
        self._describe()
        self.update()

    def timerActive(self) -> bool:
        return self._timer.isActive()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._timer.start()
        self.refresh()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._timer.stop()
        self._collector.stop()
        self._box = None
        self._meter.close()

    # -- size and drawing ------------------------------------------------------- #

    def _cell(self, bars: bool) -> tuple[int, int]:
        """``(label width, whole width)`` of one meter."""
        metrics = QFontMetrics(self.font())
        label = max(metrics.horizontalAdvance(name) for name in ('CPU', 'RAM'))
        bar = BAR_WIDTH + GAP if bars else 0
        return label, label + GAP + bar + metrics.horizontalAdvance(_WIDEST)

    def widthAt(self, level: int) -> int:
        if level == 2:
            return 0
        return 2 * self._cell(level == 0)[1] + GAP_SECTION

    def sizeHint(self) -> QSize:
        return QSize(self.widthAt(self._level), HEIGHT)

    minimumSizeHint = sizeHint

    def paintEvent(self, event) -> None:
        if self._level == 2:
            return
        painter = QPainter(self)
        painter.setFont(self.font())
        painter.setPen(self._text)
        middle = Qt.AlignmentFlag.AlignVCenter
        held = self._reading
        if held is not None and held.source == 'wsl_off':
            painter.drawText(self.rect(), middle | Qt.AlignmentFlag.AlignRight,
                             self.text())
            return
        label, cell = self._cell(self._level == 0)
        height = self.height()
        ram = {'normal': None, 'amber': self._amber,
               'red': self._red}[self.state()]
        for left, name, value, colour in (
                (0, 'CPU', held.cpu if held else None, None),
                (cell + GAP_SECTION, 'RAM', held.ram if held else None, ram)):
            painter.setPen(self._text)
            painter.drawText(QRect(left, 0, label, height), middle, name)
            x = left + label + GAP
            if self._level == 0:
                track = QRect(x, (height - BAR_HEIGHT) // 2, BAR_WIDTH,
                              BAR_HEIGHT)
                painter.fillRect(track, self._track)
                if value:
                    track.setWidth(max(1, round(BAR_WIDTH * value / 100.0)))
                    painter.fillRect(track, colour or self._fill)
                x += BAR_WIDTH + GAP
            painter.setPen(colour or self._text)
            painter.drawText(QRect(x, 0, left + cell - x, height),
                             middle | Qt.AlignmentFlag.AlignRight,
                             _share(value))


# -- the main window's part: placing the meters, View > Show resource usage -- #

def install(window, *, meter=None) -> 'ResourceMeters | None':
    """Build the meters for *window* (a ``MainWindow``), place them, and add
    View > Show resource usage. Called once from ``MainWindow.__init__``;
    the title row places them again when it is built (``place``)."""
    from foamflow.coredb.app_settings import AppSettings

    def running():
        manager = getattr(window, '_caseManager', None)
        try:
            return bool(manager is not None and manager.currentCaseName() is not None
                        and manager.isActive())
        except Exception:                                   # noqa: BLE001
            return False

    meters = ResourceMeters(window, meter=meter, running=running)
    meters.setVisible(AppSettings.getResourceMeters())
    window._resourceMeters = meters
    _installAction(window, meters)
    if getattr(window, '_titleRowTried', True):
        # already shown; else the title row places them just before the
        # first show, once it knows whether the row or the native caption is used
        place(window)
    return meters


def _installAction(window, meters) -> None:
    menu = window._ui.menuView
    action = menu.addAction(window.tr('Show resource &usage'))
    action.setObjectName('actionShowResourceUsage')
    action.setCheckable(True)
    action.setToolTip(window.tr('Show the processor and memory load of the '
                                'place the solver runs in, in the title bar'))
    action.setChecked(not meters.isHidden())

    def toggled(checked):
        _showChosen(window, bool(checked))
    action.toggled.connect(toggled)
    window._resourceAction = action


def place(window) -> None:
    """The meters into the title bar row, or, under the native caption, the
    menu bar's right-hand corner. Called again when the row changes."""
    from foamflow.view.main_window.title_bar import MenuRowCorner
    meters = getattr(window, '_resourceMeters', None)
    if meters is None:
        return
    getter = getattr(window, 'titleBar', None)
    bar = getter() if callable(getter) else None
    menubar = window.menuBar()
    corner = window.__dict__.pop('_menuRowCorner', None)
    if bar is not None:
        if corner is not None:
            corner.release()
            menubar.setCornerWidget(corner.previous(), Qt.Corner.TopRightCorner)
            corner.deleteLater()
        bar.setMeters(meters)
        return
    if corner is None:
        previous = menubar.cornerWidget(Qt.Corner.TopRightCorner)
        corner = MenuRowCorner(window, previous, meters)
        menubar.setCornerWidget(corner, Qt.Corner.TopRightCorner)
        corner.show()
    window._menuRowCorner = corner


def unplace(window) -> None:
    """Take the meters out of the title row before the row is deleted (the
    native caption comes back)."""
    meters = getattr(window, '_resourceMeters', None)
    if meters is None:
        return
    hidden = meters.isHidden()
    meters.setParent(window)
    meters.setHidden(hidden)


class ResourceMetersMixin:
    """``window.resource_usage`` lives in the command layer
    (:func:`foamflow.commands.window.resource_meters.resource_usage`)."""

    from foamflow.commands.window.resource_meters import resource_usage  # noqa: E402



def _showChosen(window, shown: bool) -> None:
    """The View menu choice: through ``window.resource_usage`` when this is the attached project window
    (as the theme menu does), else straight to the command layer's keeper."""
    try:
        from foamflow.commands import execute, session
        from foamflow.commands.shell import host
        from foamflow.coredb import coredb
        provider = host.attached('project_window')
        routed = bool(coredb.loaded()) and not session().depth and provider is not None and provider.owns(window)
    except Exception:       # noqa: BLE001 - no command layer yet (start-up, tests)
        routed = False
    if routed:
        res = execute('window.resource_usage', {'shown': shown})
        if res.get('ok'):
            return
        logger.info('window.resource_usage refused (%s); applied directly', res.get('error'))
    _showChosenLocal(window, shown)


def _showChosenLocal(window, shown: bool) -> None:
    """The window body of View > Show resource usage, when no operation runs it."""
    from foamflow.commands.window.resource_meters import show
    show(window, shown)
