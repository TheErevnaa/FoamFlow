# -*- coding: utf-8 -*-
"""The output area's one strip (mockup `headerHTML`: "one header row only").

In a free layout the dock area that holds the Console carries, in its QtAds
title bar: the tabs, a rule, the Console's own tools (filter, Find, Fold,
Follow, Wrap, the warning count; the same widgets, re-housed), and at the
right end the mockup's window buttons (`ctl()`): arrange, chart viewer,
minimise. The QtAds title-bar buttons step aside meanwhile. Classic gets the
tool row back above the text, exactly where it was.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLineEdit, QMenu, QSizePolicy, QToolButton,
                               QWidget)

logger = logging.getLogger(__name__)

QWIDGETSIZE_MAX = (1 << 24) - 1
#: the console tools the mockup's strip does not show (Enter still finds next)
HIDDEN_TOOLS = ('shell.console.findPrev', 'shell.console.findNext')
FIND_WIDTH = 180
FIND_MIN_WIDTH = 100
#: what a narrow area gives up first (Find shrinks to FIND_MIN_WIDTH before any of these)
SQUEEZE_ORDER = ('shell.console.wrap', 'shell.console.fold', 'shell.console.filter',
                 'shell.console.follow', 'shell.console.search')


def _style() -> str:
    from foamflow.view.shell.viewport_chrome import _tokenHex, mixHex
    bd = _tokenHex('border', 'palette(mid)')
    tx = _tokenHex('text.primary', 'palette(window-text)')
    mu = _tokenHex('text.muted', 'palette(mid)')
    ac = _tokenHex('accent', 'palette(highlight)')
    el = _tokenHex('output.bg', 'palette(base)')
    hv = _tokenHex('bg.hover', 'palette(midlight)')
    inp = _tokenHex('bg.input', 'palette(base)')
    on = mixHex(el, ac, 0.18)
    return (
        # .tgl: 2 px 8 px, 6 px radius, hairline; on: accent rim, 18 % fill
        f'QWidget#shell\\.output\\.strip QToolButton {{ background: transparent; color: {mu};'
        f' border: 1px solid {bd}; border-radius: 6px; padding: 1px 8px; font-size: 12px; }}'
        f'QWidget#shell\\.output\\.strip QToolButton:hover {{ color: {tx}; }}'
        f'QWidget#shell\\.output\\.strip QToolButton:checked {{ color: {tx}; border-color: {ac};'
        f' background: {on}; }}'
        # .ph select / input: 23 px, 12 px text, 6 px radius
        f'QWidget#shell\\.output\\.strip QComboBox, QWidget#shell\\.output\\.strip QLineEdit {{'
        f' background: {inp}; color: {tx}; border: 1px solid {bd}; border-radius: 6px;'
        f' min-height: 21px; max-height: 21px; padding: 0 6px; font-size: 12px; }}'
        # .ctl: the window buttons, a hairline on their left
        f'QFrame#shell\\.output\\.ctl {{ border: none; border-left: 1px solid {bd}; }}'
        f'QFrame#shell\\.output\\.ctl QToolButton {{ border: none; color: {mu}; padding: 0;'
        f' min-width: 26px; max-width: 26px; min-height: 26px; max-height: 26px; font-size: 13px; }}'
        f'QFrame#shell\\.output\\.ctl QToolButton:hover {{ background: {hv}; color: {tx}; }}'
        f'QFrame#shell\\.output\\.ctl QToolButton::menu-indicator {{ image: none; width: 0; }}'
        # the Residuals pane's chart-viewer button is a plain icon, like ctl's
        f'QWidget#shell\\.output\\.strip QToolButton#shell\\.residuals\\.viewer {{ border: none; background: transparent; color: {mu};'
        f' padding: 0; min-width: 22px; max-width: 22px; font-size: 13px; }}'
        f'QWidget#shell\\.output\\.strip QToolButton#shell\\.residuals\\.viewer:hover {{ background: {hv}; color: {tx}; }}'
        f'QFrame#shell\\.output\\.rule {{ background: {bd}; border: none; }}'
        # the select's chevron is painted (`chevron`), as the browser draws it
        f'QWidget#shell\\.output\\.strip QComboBox {{ padding-right: 20px; }}'
        f'QWidget#shell\\.output\\.strip QComboBox::drop-down {{ border: none; width: 20px; }}'
        f'QWidget#shell\\.output\\.strip QComboBox::down-arrow {{ image: none; width: 0; height: 0; }}'
        # .seg (Whole run | Last 50): an input-coloured well, the chosen one in accent
        f'QWidget#shell\\.output\\.strip QFrame#shell\\.residuals\\.span {{ background: {inp};'
        f' border: 1px solid {bd}; border-radius: 8px; }}'
        f'QWidget#shell\\.output\\.strip QFrame#shell\\.residuals\\.span QToolButton {{ border: none;'
        f' border-radius: 6px; padding: 1px 6px; color: {mu}; background: transparent; }}'
        f'QWidget#shell\\.output\\.strip QFrame#shell\\.residuals\\.span QToolButton:checked {{'
        f' background: {ac}; color: #ffffff; }}'
    )


class OutputStrip(QObject):
    def __init__(self, window: Any, shell: Any, object_name: str = 'shell.output'):
        super().__init__(shell)
        self._name = object_name          # stem of every child's objectName
        self._window = window
        self._shell = shell
        self._area = None
        self._strip: Optional[QWidget] = None
        self._tools: Optional[QWidget] = None
        self._home = None          # (layout, index) of the tool row in the ConsoleView
        self._hidden: list = []    # (button, maximumWidth) of QtAds buttons we squeezed
        self._want = False
        self._tries = 0
        self._squeezed: list = []  # console tools a narrow area hid
        self._ctl: Optional[QWidget] = None
        self._fitWidth = -1         # the bar width the tools were last fitted to
        from foamflow.view.shell.output_panes import PaneHeaders
        self._panes = PaneHeaders(self)

    # -- public -------------------------------------------------------------
    def setActive(self, on: bool) -> None:
        self._want = bool(on)
        self._tries = 0
        try:
            if on:
                self._install()
            else:
                self._uninstall()
        except Exception:
            logger.exception('output strip not %s', 'installed' if on else 'removed')

    def strip(self) -> Optional[QWidget]:
        return self._strip

    # -- parts --------------------------------------------------------------
    def _console(self):
        dock = getattr(self._window, '_consoleDock', None)
        view = dock.widget() if dock is not None else None
        return dock, view

    def _build(self) -> QWidget:
        strip = QWidget()
        strip.setObjectName(f'{self._name}.strip')
        strip.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        lay = QHBoxLayout(strip)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        rule = QFrame(strip)
        rule.setObjectName(f'{self._name}.rule')
        rule.setFixedSize(1, 18)
        lay.addSpacing(2)
        lay.addWidget(rule)
        lay.addSpacing(2)
        self._slot = QHBoxLayout()
        self._slot.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(self._slot)
        lay.addStretch(1)
        self._ctl = self._makeCtl(strip)
        lay.addWidget(self._ctl)
        strip.setStyleSheet(_style())
        # the colours are baked into the sheet: rebuild it on a theme switch
        # (in Light the filter and Find kept the Dark input colour)
        try:
            from foamflow.view.theming import themeManager
            themeManager.themeChanged.connect(self._restyle)
        except Exception:  # noqa: BLE001
            logger.debug('output strip: no theme signal', exc_info=True)
        return strip

    def chevron(self, box) -> None:
        """Paint the mockup's select chevron on `box` (the style sheet hides
        the native arrow, as in the viewport chrome)."""
        if getattr(self, '_chevron', None) is None:
            from foamflow.view.shell.viewport_chrome import _ButtonPainter
            self._chevron = _ButtonPainter(self)
        box.setProperty('shellPaint', 'combo')
        box.removeEventFilter(self._chevron)
        box.installEventFilter(self._chevron)
        box.update()

    def _makeCtl(self, parent: QWidget) -> QWidget:
        """Mockup `ctl()`: arrange, chart viewer, minimise (pane B has its own)."""
        ctl = QFrame(parent)
        ctl.setObjectName(f'{self._name}.ctl')
        cl = QHBoxLayout(ctl)
        cl.setContentsMargins(4, 0, 0, 0)
        cl.setSpacing(1)
        arrange = QToolButton(ctl)
        arrange.setObjectName(f'{self._name}.arrange')
        arrange.setText('⊞')
        arrange.setToolTip(self.tr('Arrange (tabs, split, tiles) and place (bottom, right, floating)'))
        arrange.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        arrange.setMenu(QMenu(arrange))
        arrange.menu().aboutToShow.connect(lambda m=arrange.menu(): self._fillArrange(m))
        viewer = QToolButton(ctl)
        viewer.setObjectName(f'{self._name}.viewer')
        viewer.setText('⤢')
        viewer.setToolTip(self.tr('Chart viewer'))
        viewer.clicked.connect(self._openViewer)
        minimise = QToolButton(ctl)
        minimise.setObjectName(f'{self._name}.minimise')
        minimise.setText('—')
        minimise.setToolTip(self.tr('Minimise (Ctrl+`)'))
        minimise.clicked.connect(self._minimise)
        for b in (arrange, viewer, minimise):
            cl.addWidget(b)
        return ctl

    def _restyle(self, *_):
        if self._strip is not None:
            try:
                self._strip.setStyleSheet(_style())
            except RuntimeError:   # the strip is gone
                pass

    def _fitTabs(self, *_):
        """The tabs keep their whole titles: with the strip beside them the
        tab bar was squeezed to "Co…" / "Re…"."""
        area = self._area
        if area is None:
            return
        try:
            tabs = area.titleBar().tabBar()
            need = sum(tabs.tab(i).sizeHint().width()
                       for i in range(tabs.count()) if not tabs.tab(i).isHidden())
            tabs.setMinimumWidth(need + 2)
        except Exception:  # noqa: BLE001
            logger.debug('output strip: tabs not fitted', exc_info=True)
        self._fitTools()   # the tabs' width is the tools' room

    def _fillArrange(self, menu: QMenu) -> None:
        menu.clear()
        actions = getattr(self._shell, '_actions', None)
        sub = actions.submenu('Output area') if actions is not None else None
        if sub is None:
            return
        for a in sub.actions():
            menu.addAction(a)

    def _openViewer(self) -> None:
        tools = self._shell.viewportTools() if hasattr(self._shell, 'viewportTools') else None
        if tools is not None:
            tools.openChartViewer()

    def _minimise(self) -> None:
        host = self._shell.outputHost()
        if host is not None:
            host.minimise()

    # -- install / uninstall -------------------------------------------------
    def _install(self) -> None:
        dock, view = self._console()
        tools = view.findChild(QWidget, 'shell.console.tools') if view is not None else None
        if tools is None and self._tools is not None:
            tools = self._tools    # already in the strip, outside the console view
        area = dock.dockAreaWidget() if dock is not None else None
        if tools is None or area is None:
            self._uninstall()
            # coming back from Classic the console is re-docked a moment
            # later: try again until it has a dock area (about 2 s at most)
            if self._want and self._tries < 20:
                self._tries += 1
                QTimer.singleShot(100, self._retry)
            return
        host = self._shell.outputHost() if hasattr(self._shell, 'outputHost') else None
        if host is not None and hasattr(host, 'addBuildHook'):
            host.addBuildHook(self._beforeBuild)
        if area is self._area and self._strip is not None:
            self._syncCurrent()
            self._panes.sync()
            self._fitTools()   # a pane picker may have joined the row
            return
        self._uninstall()
        if self._strip is None:
            self._strip = self._build()
        lay = tools.parentWidget().layout() if tools.parentWidget() is not None else None
        self._home = (lay, lay.indexOf(tools)) if lay is not None else None
        if lay is not None:
            lay.removeWidget(tools)
        self._tools = tools
        self._slot.addWidget(tools)
        tools.layout().setContentsMargins(0, 0, 0, 0)
        for name in HIDDEN_TOOLS:
            b = tools.findChild(QWidget, name)
            if b is not None:
                b.hide()
        find = tools.findChild(QLineEdit, 'shell.console.search')
        if find is not None:
            find.setFixedWidth(FIND_WIDTH)
            find.setPlaceholderText(self.tr('Find (Ctrl+F)'))
        for box in tools.findChildren(QComboBox):
            self.chevron(box)
            # a narrow pane squeezes the layout: the select keeps its words
            box.setMinimumWidth(box.fontMetrics().horizontalAdvance(box.currentText()) + 40)
        bar = area.titleBar()
        tabs = bar.tabBar()
        tabs.setSizePolicy(QSizePolicy.Policy.Maximum, tabs.sizePolicy().verticalPolicy())
        bar.insertWidget(bar.indexOf(tabs) + 1, self._strip)
        self._strip.show()
        import PySide6QtAds as ads
        T = ads.ads.TitleBarButton
        for which in (T.TitleBarButtonTabsMenu, T.TitleBarButtonUndock, T.TitleBarButtonClose,
                      T.TitleBarButtonAutoHide, T.TitleBarButtonMinimize):
            try:
                b = bar.button(which)
            except Exception:
                b = None
            if b is not None:
                self._hidden.append((b, b.maximumWidth()))
                b.setMaximumWidth(0)
        # ADS's expanding spacer split the free room with the strip, so the
        # window buttons sat mid-row; the mockup has them at the right edge
        for sp in bar.findChildren(ads.ads.CSpacerWidget):
            self._hidden.append((sp, sp.maximumWidth()))
            sp.setMaximumWidth(0)
        self._area = area
        area.currentChanged.connect(self._syncCurrent)
        for sig in (tabs.tabOpened, tabs.tabClosed, tabs.tabInserted, tabs.tabMoved):
            sig.connect(self._fitTabs)
        self._fitTabs()
        bar.installEventFilter(self)
        self._strip.installEventFilter(self)
        self._fitWidth = -1
        self._syncCurrent()
        self._panes.sync()
        self._fitTools()

    def _retry(self) -> None:
        if self._want:
            try:
                self._install()
            except Exception:
                logger.exception('output strip not installed')

    def _syncCurrent(self, *_):
        dock, _view = self._console()
        if self._tools is not None and self._area is not None:
            self._tools.setVisible(self._area.currentDockWidget() is dock)
        self._fitTools()

    def eventFilter(self, obj, event) -> bool:
        try:
            if event.type() == QEvent.Type.Resize and self._area is not None \
                    and (obj is self._area.titleBar() or obj is self._strip):
                # the strip follows its bar even when ADS swaps the bar's
                # resize past us (tiles); refit only on a new width, as a
                # fit resizes the strip itself
                if self._area.titleBar().width() != self._fitWidth:
                    QTimer.singleShot(0, self._fitTools)
        except Exception:  # noqa: BLE001  a Qt virtual must not raise
            logger.debug('output strip: resize not handled', exc_info=True)
        return False

    def _overflowButton(self) -> QToolButton:
        """The '...' button that holds the console tools a narrow bar hid."""
        btn = getattr(self, '_overflow', None)
        if btn is None:
            btn = QToolButton(self._strip)
            btn.setObjectName(f'{self._name}.overflow')
            btn.setText('…')
            btn.setToolTip(self.tr('More console tools'))
            btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            menu = QMenu(btn)
            menu.aboutToShow.connect(lambda m=menu: self._fillOverflow(m))
            btn.setMenu(menu)
            self._slot.addWidget(btn)
            btn.hide()
            self._overflow = btn
        return btn

    def _fillOverflow(self, menu: QMenu) -> None:
        from PySide6.QtGui import QAction
        from PySide6.QtWidgets import QAbstractButton, QWidgetAction
        menu.clear()
        for w in self._squeezed:
            try:
                if isinstance(w, QLineEdit):
                    box = QLineEdit(menu)
                    box.setPlaceholderText(w.placeholderText())
                    box.setText(w.text())
                    box.textChanged.connect(w.setText)
                    box.returnPressed.connect(w.returnPressed.emit)
                    act = QWidgetAction(menu)
                    act.setDefaultWidget(box)
                    menu.addAction(act)
                elif isinstance(w, QAbstractButton):
                    act = QAction(w.toolTip() or w.text(), menu)
                    act.setCheckable(w.isCheckable())
                    act.setChecked(w.isChecked())
                    act.triggered.connect(lambda _c=False, b=w: b.click())
                    menu.addAction(act)
                elif isinstance(w, QComboBox):
                    sub = menu.addMenu(w.toolTip() or w.currentText())
                    for i in range(w.count()):
                        a = sub.addAction(w.itemText(i))
                        a.setCheckable(True)
                        a.setChecked(i == w.currentIndex())
                        a.triggered.connect(lambda _c=False, c=w, i=i: c.setCurrentIndex(i))
            except RuntimeError:
                pass

    def _fitTools(self, *_):
        """A narrow area (a split Output) cannot hold the tabs and every
        console tool: they were crushed on top of each other. Find narrows
        first, then Wrap, Fold, the filter, Follow and Find step aside, and
        come back when there is room."""
        tools, area, strip = self._tools, self._area, self._strip
        if tools is None or area is None or strip is None:
            return
        try:
            bar = area.titleBar()
            tabs = bar.tabBar()
            self._fitWidth = bar.width()
            for w in self._squeezed:
                w.show()
            self._squeezed = []
            self._overflowButton().hide()
            find = tools.findChild(QLineEdit, 'shell.console.search')
            if find is not None:
                find.setFixedWidth(FIND_WIDTH)

            def need():
                # the tools sit in a sub-layout: its cached hint must go too,
                # or a hidden tool never shrinks the sum (everything was hidden)
                tools.layout().invalidate()
                tools.updateGeometry()
                self._slot.invalidate()
                strip.layout().invalidate()
                return strip.sizeHint().width()

            room = bar.width() - (0 if tabs.isHidden() else tabs.minimumWidth()) - 12
            if need() <= room or not tools.isVisibleTo(strip):
                return
            if find is not None:
                find.setFixedWidth(max(FIND_MIN_WIDTH, FIND_WIDTH - (need() - room)))
            for name in SQUEEZE_ORDER:
                if need() <= room:
                    break
                w = tools.findChild(QWidget, name)
                if w is not None and w.isVisibleTo(tools):
                    w.hide()
                    self._squeezed.append(w)
                    self._overflowButton().show()   # UI-F-019: nothing is lost, it moves here
        except Exception:  # noqa: BLE001
            logger.debug('output strip: tools not fitted', exc_info=True)

    def _beforeBuild(self) -> None:
        """The host is about to move the docks: take the strip, the console
        tools and the pane headers out of the title bars ADS may delete."""
        try:
            self._uninstall()
        except Exception:  # noqa: BLE001
            logger.exception('output strip not lifted before a rebuild')
        # and back in once the docks are placed (minimise / restore and the
        # menu's arrangements rebuild without going through the controller)
        QTimer.singleShot(0, lambda: self.setActive(True) if self._want else None)

    def _uninstall(self) -> None:
        self._panes.clear()
        if self._area is not None:
            try:
                self._area.currentChanged.disconnect(self._syncCurrent)
            except Exception:
                logger.debug('_uninstall: ignored', exc_info=True)
            try:
                tabs = self._area.titleBar().tabBar()
                for sig in (tabs.tabOpened, tabs.tabClosed, tabs.tabInserted, tabs.tabMoved):
                    try:
                        sig.disconnect(self._fitTabs)
                    except Exception:  # noqa: BLE001  never connected
                        logger.debug('tab-bar signal not disconnected (never connected)', exc_info=True)
                tabs.setMinimumWidth(0)
                tabs.setSizePolicy(QSizePolicy.Policy.Expanding, tabs.sizePolicy().verticalPolicy())
            except Exception:
                logger.debug('_uninstall: ignored', exc_info=True)
        for b, w in self._hidden:
            try:
                b.setMaximumWidth(w if w > 0 else QWIDGETSIZE_MAX)
            except RuntimeError:
                pass
        self._hidden = []
        for w in self._squeezed:
            try:
                w.show()
            except RuntimeError:
                pass
        self._squeezed = []
        if getattr(self, '_overflow', None) is not None:
            self._overflow.hide()
        if self._area is not None:
            try:
                self._area.titleBar().removeEventFilter(self)
            except Exception:  # noqa: BLE001
                logger.debug('title-bar event filter not removed', exc_info=True)
        if self._strip is not None:
            try:
                self._strip.hide()
                self._strip.setParent(None)
            except RuntimeError:     # deleted with its area: build it afresh
                self._strip = None
        tools = self._tools
        if tools is not None:
            self._slot.removeWidget(tools)
            lay, index = self._home if self._home else (None, -1)
            if lay is not None:
                lay.insertWidget(max(index, 0), tools)
                tools.layout().setContentsMargins(4, 2, 4, 2)
            for name in HIDDEN_TOOLS:
                b = tools.findChild(QWidget, name)
                if b is not None:
                    b.show()
            find = tools.findChild(QLineEdit, 'shell.console.search')
            if find is not None:
                find.setMinimumWidth(0)
                find.setMaximumWidth(QWIDGETSIZE_MAX)
            tools.show()
        self._tools = None
        self._home = None
        self._area = None


# --------------------------------------------------------------------------- command layer
# App API (S6-8): the output strip's window buttons, the pane pickers
# (output_panes.py), the chart cards (chart_card.py) and the chart viewer
# (chart_viewer.py) run as operations of the docks family
# (foamflow/commands/docks: docks.output.*, docks.charts.*, docks.viewer.*).
# The provider below is what those operations call; the ``...Local`` methods
# hold the bodies the slots had.

def _outputProblem(reason, message):
    from foamflow.commands import PreconditionFailed
    return PreconditionFailed(message, reason=reason)


def _bad(field, code, message):
    from foamflow.commands.shell import kit
    return kit.bad(field, code, message)


def _finite(values) -> list:
    import math
    return [float(v) if math.isfinite(float(v)) else None for v in values]


def writeChartCsv(chart: Any, path: str) -> dict:
    """What the chart's Export Data writes once a file is chosen
    (``ChartWidget._onExportData``): the data, its first column the x axis."""
    data = getattr(chart, '_data', None)
    if data is None or data.empty:
        raise _outputProblem('no_data', 'the chart has no data yet')
    frame = chart._exportFrame()
    frame.to_csv(path, index=False)
    return {'path': str(path), 'rows': int(len(frame)), 'columns': [str(c) for c in frame.columns]}


def askChartCsvPath(chart: Any) -> Optional[str]:
    """The Export Chart Data file dialog of the chart (None: no data, or cancelled)."""
    data = getattr(chart, '_data', None)
    if data is None or data.empty:
        return None
    from PySide6.QtWidgets import QFileDialog
    path, _ = QFileDialog.getSaveFileName(chart, chart.tr('Export Chart Data'), 'chart_data.csv',
                                          chart.tr('CSV (*.csv)'))
    return path or None


class OutputCommandHost:
    """The output area of one window (strip, panes, chart cards, chart
    viewer), for the docks operations. Plain values in and out; refusals are
    command errors."""

    def __init__(self, strip: 'OutputStrip'):
        self._strip = strip

    # -- bookkeeping ----------------------------------------------------------
    def alive(self) -> bool:
        try:
            import shiboken6
            return shiboken6.isValid(self._strip)
        except Exception:  # noqa: BLE001 - not a Qt object: alive while referenced
            return True

    def owns(self, obj) -> bool:
        if obj is None:
            return False
        if obj is self._strip or obj is self._strip._panes:
            return True
        tools = self._tools()
        if tools is not None and obj is tools.chartViewer():
            return True
        grid = self._gridOrNone()
        return grid is not None and any(obj is c for c in grid.cards())

    def _shell(self):
        return self._strip._shell

    def _host(self):
        sh = self._shell()
        host = sh.outputHost() if hasattr(sh, 'outputHost') else None
        if host is None:
            raise _outputProblem('no_output_area', 'this layout has no output area')
        return host

    def _tools(self):
        sh = self._shell()
        return sh.viewportTools() if hasattr(sh, 'viewportTools') else None

    def _gridOrNone(self):
        try:
            host = self._shell().outputHost()
            return host.cardGrid() if host is not None else None
        except Exception:  # noqa: BLE001
            return None

    # -- output area ----------------------------------------------------------
    def _views(self) -> list:
        return [{'name': d.objectName(), 'title': d.windowTitle()} for d in self._strip._panes._outputDocks()]

    def _arrangeActions(self) -> list:
        actions = getattr(self._shell(), '_actions', None)
        sub = actions.submenu('Output area') if actions is not None else None
        return [a for a in (sub.actions() if sub is not None else []) if not a.isSeparator()]

    def state(self) -> dict:
        host = self._host()
        st = self._shell().state()
        strip = self._strip.strip()
        return {'arrangement': host.arrangement(), 'placement': host.placement(),
                'minimised': host.isMinimised(), 'pane_a': getattr(st, 'paneA', None),
                'pane_b': getattr(st, 'paneB', None), 'views': self._views(),
                'strip': strip is not None and not strip.isHidden(),
                'arrange': [{'item': a.text(), 'checkable': a.isCheckable(), 'checked': a.isChecked(),
                             'enabled': a.isEnabled()} for a in self._arrangeActions()]}

    def minimise(self) -> dict:
        self._host()
        self._strip._minimiseLocal()
        return self.state()

    def restore(self) -> dict:
        self._host().restore()
        return self.state()

    def setPane(self, pane, view) -> dict:
        self._host()
        names = [v['name'] for v in self._views()]
        if view not in names:
            raise _bad('view', 'not_a_choice', f'{view!r} is not one of {names}')
        self._strip._panes._chooseLocal(pane, view)
        return self.state()

    def arrange(self, item) -> dict:
        self._host()
        for a in self._arrangeActions():
            if a.text() == item:
                if not a.isEnabled():
                    raise _outputProblem('disabled', f'{item!r} is not available now')
                a.trigger()
                return self.state()
        from foamflow.commands import NotFound
        raise NotFound(f'the Arrange menu has no item {item!r}', item=item,
                       items=[a.text() for a in self._arrangeActions()])

    # -- chart cards ----------------------------------------------------------
    def _grid(self):
        grid = self._gridOrNone()
        if grid is None:
            raise _outputProblem('no_cards', 'the chart cards are not built (the Tiles arrangement builds them)')
        return grid

    def _source(self, index):
        sources = self._grid().sources()
        if not 0 <= index < len(sources):
            raise _bad('index', 'out_of_range', f'0 to {len(sources) - 1}')
        return sources[index]

    @staticmethod
    def _describe(index, src, hidden) -> dict:
        series = src.series()
        latest = {}
        for s in series:
            ys = [y for y in _finite(s.ys) if y is not None]
            latest[s.name] = ys[-1] if ys else None
        return {'index': index, 'title': src.title, 'x_label': src.xLabel(), 'log_y': bool(src.logY),
                'hidden': hidden, 'series': [s.name for s in series], 'latest': latest,
                'points': max((len(s.xs) for s in series), default=0)}

    def charts(self) -> list:
        grid = self._grid()
        hidden = grid.hiddenSources()
        return [self._describe(i, s, any(s is h for h in hidden)) for i, s in enumerate(grid.sources())]

    def chartData(self, index) -> dict:
        src = self._source(index)
        return {'title': src.title, 'x_label': src.xLabel(),
                'series': [{'name': s.name, 'x': _finite(s.xs), 'y': _finite(s.ys)} for s in src.series()]}

    def setCardVisible(self, index, visible) -> dict:
        grid = self._grid()
        src = self._source(index)
        if visible:
            grid.showCard(src)
        else:
            card = grid.cardFor(src)
            if card is not None:
                card.hideRequested.emit(src)          # the card's x: the grid hides it
        return self._describe(index, src, any(src is h for h in grid.hiddenSources()))

    def activate(self, index) -> dict:
        grid = self._grid()
        src = self._source(index)
        card = grid.cardFor(src)
        if card is not None:
            card.activated.emit(src)                  # a click on the card: the viewer opens on it
        return self.viewerState()

    def popOutChart(self, index) -> dict:
        self._source(index).popOut()
        return {'index': index}

    def exportChart(self, index, path) -> dict:
        src = self._source(index)
        return writeChartCsv(getattr(src, '_chart', None), path)

    # -- chart viewer ---------------------------------------------------------
    def _viewer(self):
        tools = self._tools()
        v = tools.chartViewer() if tools is not None else None
        if v is None:
            raise _outputProblem('no_viewer', 'this layout has no chart viewer')
        return v

    def viewerState(self) -> dict:
        v = self._viewer()
        srcs = v.sources()
        idx = {id(s): i for i, s in enumerate(srcs)}
        return {'open': v.isOpen(), 'index': v.currentIndex(), 'charts': [s.title for s in srcs],
                'compare': [idx.get(id(s)) for s in v.compareSources()], 'overlay': v.isOverlay(),
                'can_overlay': v.canOverlay(), 'stage': [idx.get(id(s)) for s in v.stageSources()]}

    def _viewerIndex(self, v, index, field='index', srcs=None):
        srcs = v.sources() if srcs is None else srcs       # what the viewer shows (no reload)
        if not srcs:
            raise _outputProblem('no_charts', 'there is no chart yet')
        if index is None:
            return v.currentIndex()
        if not 0 <= index < len(srcs):
            raise _bad(field, 'out_of_range', f'0 to {len(srcs) - 1}')
        return index

    def openViewer(self, index=None) -> dict:
        v = self._viewer()
        if index is None:
            self._strip._openViewerLocal()
        else:
            self._viewerIndex(v, index, srcs=list(self._tools()._chartSources()))   # open() reloads them
            v.open(index)
        return self.viewerState()

    def closeViewer(self) -> dict:
        was = self._viewer().closeLocal()
        return dict(self.viewerState(), was_open=bool(was))

    def step(self, delta) -> dict:
        v = self._viewer()
        self._viewerIndex(v, None)
        v.stepLocal(delta)
        return self.viewerState()

    def jump(self, n) -> dict:
        v = self._viewer()
        self._viewerIndex(v, n - 1, 'n')
        v.jumpLocal(n)
        return self.viewerState()

    def select(self, index) -> dict:
        v = self._viewer()
        self._viewerIndex(v, index)
        v._idx = index                    # a click on a filmstrip or stage card
        v._render()
        return self.viewerState()

    def toggleCompare(self, index=None) -> dict:
        from foamflow.view.shell.chart_viewer import MAX_COMPARE
        v = self._viewer()
        i = self._viewerIndex(v, index)
        src = v.sources()[i]
        full = not any(src is s for s in v.compareSources()) and len(v.compareSources()) >= MAX_COMPARE
        if index is None:
            v.toggleCompareLocal()
        else:
            v._toggleCompareOf(src)
        if full:                          # the window said so in its notice
            raise _outputProblem('compare_full', f'up to {MAX_COMPARE} charts side by side')
        return self.viewerState()

    def clearCompare(self) -> dict:
        self._viewer().clearCompareLocal()
        return self.viewerState()

    def toggleOverlay(self) -> dict:
        v = self._viewer()
        can = v.canOverlay()
        v.toggleOverlayLocal()
        if not can:                       # the window said so in its notice
            raise _outputProblem('cannot_overlay', 'overlay needs two or more compared charts with the same x axis')
        return self.viewerState()

    def popOutViewer(self) -> dict:
        v = self._viewer()
        self._viewerIndex(v, None)
        v.popOutLocal()
        return self.viewerState()

    def exportViewer(self, path) -> dict:
        v = self._viewer()
        self._viewerIndex(v, None)
        return writeChartCsv(getattr(v.currentSource(), '_chart', None), path)


def viaOutput(owner, op, params, local):
    """A control of the output area as the docks operation ``op`` (see
    ``foamflow.commands.shell.host.via``)."""
    from foamflow.commands.shell import host
    return host.via('output', op, params, local, owner=owner, log=logger)


def _initStrip(self, *args, **kwargs):
    _stripInit(self, *args, **kwargs)
    from foamflow.commands.shell import host
    self._commandHost = OutputCommandHost(self)
    host.attach('output', self._commandHost)


def _openViewer(self) -> None:
    viaOutput(self, 'docks.viewer.open', {}, self._openViewerLocal)


def _minimise(self) -> None:
    viaOutput(self, 'docks.output.minimise', {}, self._minimiseLocal)


_stripInit = OutputStrip.__init__
for _slot, _new in (('_openViewer', _openViewer), ('_minimise', _minimise)):
    setattr(OutputStrip, _slot + 'Local', getattr(OutputStrip, _slot))
    _new.__name__ = _slot
    _new.__qualname__ = 'OutputStrip.' + _slot
    setattr(OutputStrip, _slot, _new)
_initStrip.__name__ = '__init__'
_initStrip.__qualname__ = 'OutputStrip.__init__'
_initStrip.__wrapped__ = _stripInit
OutputStrip.__init__ = _initStrip
del _slot, _new


# FF-0257: the chart operations reach every chart of the output area. Without the card grid (it is built
# by the Tiles arrangement) docks.charts.list / data / export / pop_out read the output host's own chart
# sources (the same ChartSources the grid shows); the card operations (card.set, activate) still need the
# cards. Each listed chart names its widget id (``chart``: the id of widgets.chart.*). Appended so no
# register-cited line moves.
def _chartSourcesFF0257(self):
    grid = self._gridOrNone()
    if grid is not None:
        return list(grid.sources()), grid
    host = self._host()
    return [src for _dock, src in getattr(host, '_sources', [])], None


def _sourceFF0257(self, index):
    sources, _grid = _chartSourcesFF0257(self)
    if not 0 <= index < len(sources):
        raise _bad('index', 'out_of_range', f'0 to {len(sources) - 1}' if sources else 'the output area has no '
                   'chart')
    return sources[index]


def _chartsFF0257(self) -> list:
    sources, grid = _chartSourcesFF0257(self)
    hidden = grid.hiddenSources() if grid is not None else []
    return [self._describe(i, s, any(s is h for h in hidden)) for i, s in enumerate(sources)]


_describeLocalFF0257 = OutputCommandHost._describe


def _describeFF0257(index, src, hidden) -> dict:
    out = _describeLocalFF0257(index, src, hidden)
    out['chart'] = getattr(getattr(src, '_chart', None), '_commandChartId', None)
    return out


for _name, _fn in (('_source', _sourceFF0257), ('charts', _chartsFF0257)):
    _fn.__name__ = _name
    _fn.__qualname__ = 'OutputCommandHost.' + _name
    _fn.__wrapped__ = getattr(OutputCommandHost, _name)
    setattr(OutputCommandHost, _name, _fn)
del _name, _fn
_describeFF0257.__wrapped__ = _describeLocalFF0257
OutputCommandHost._describe = staticmethod(_describeFF0257)


# FF-0259: a listed chart names its stable id (``chart``, the id its properties show and
# widgets.chart.* takes); ``serial`` keeps the serial number of this window.
_describeSerialFF0259 = OutputCommandHost._describe


def _describeFF0259(index, src, hidden) -> dict:
    out = _describeSerialFF0259(index, src, hidden)
    chart = getattr(src, '_chart', None)
    chart_id = getattr(chart, 'chartId', None)
    if callable(chart_id):
        out['serial'] = out.get('chart')
        out['chart'] = chart_id()
    return out


_describeFF0259.__wrapped__ = _describeSerialFF0259
OutputCommandHost._describe = staticmethod(_describeFF0259)
