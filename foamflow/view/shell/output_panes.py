# -*- coding: utf-8 -*-
"""Pane headers of the output area (mockup `ph()` / `paneSelect()` / `renderOutput`).

`OutputStrip` gives the area that holds the Console one header row. This
companion arranges the rest the way the mockup draws it:

- Tabs: the Residuals tools ride in that same row while Residuals is the
  current tab (mockup `headerHTML`: the tab strip carries the active tab's
  tools).
- Split: no tab strips. Each pane is headed by a picker ("Console", one
  select per pane) and that pane's own tools; the window buttons (`ctl()`)
  sit at the right end of pane B.
- Tiles: the Console pane carries its tools; the chart cards' header holds
  only the window buttons, at the right end of the band (user, 2026-10-21:
  mid-row they read as the Console's).

The Residuals pane takes the mockup's form while any of this is on
(`ChartView.setShellLayout`).
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QSizePolicy, QWidget

logger = logging.getLogger(__name__)

RES_TOOLS = 'shell.residuals.tools'


def _name(dock: Any) -> str:
    try:
        return dock.objectName()
    except RuntimeError:
        return ''


class PaneHeaders(QObject):
    def __init__(self, strip: Any):
        super().__init__(strip)
        self._s = strip
        self._resTools: Optional[QWidget] = None
        self._resHome = None            # (layout, index) in the ChartView
        self._resIn = None              # the header slot (a QHBoxLayout) holding it
        self._pickerA: Optional[QComboBox] = None
        self._headB: Optional[QWidget] = None
        self._areaB = None
        self._hiddenB: list = []        # (button, maximumWidth) squeezed in pane B
        self._barHidden: list = []      # title bars / tab bars hidden here
        self._watched: list = []        # areas whose currentChanged we follow
        self._chart = None

    # -- context ------------------------------------------------------------
    def _host(self):
        try:
            return self._s._shell.outputHost()
        except Exception:  # noqa: BLE001
            return None

    def _mode(self) -> str:
        host = self._host()
        try:
            return host.arrangement() if host is not None else 'tabs'
        except Exception:  # noqa: BLE001
            return 'tabs'

    def _place(self) -> str:
        host = self._host()
        try:
            return host.placement() if host is not None else 'bottom'
        except Exception:  # noqa: BLE001
            return 'bottom'

    def _resDock(self):
        return getattr(self._s._window, '_chartDock', None)

    def _outputDocks(self) -> list:
        host = self._host()
        try:
            docks = list(host.docks()) if host is not None else []
        except Exception:  # noqa: BLE001
            docks = []
        return [d for d in docks if _name(d) != 'regionC.cards']

    # -- public -------------------------------------------------------------
    def sync(self) -> None:
        """Called by OutputStrip after every install (and on current changes)."""
        try:
            self._sync()
        except Exception:  # noqa: BLE001
            logger.exception('output pane headers not arranged')

    def clear(self) -> None:
        try:
            self._clear()
        except Exception:  # noqa: BLE001
            logger.exception('output pane headers not cleared')

    # -- work -----------------------------------------------------------------
    def _sync(self) -> None:
        areaA = self._s._area
        if areaA is None:
            self._clear()
            return
        mode = self._mode()
        res = self._resDock()
        areaR = res.dockAreaWidget() if res is not None and not res.isClosed() else None
        areaB = None
        if mode == 'split':
            other = [d.dockAreaWidget() for d in self._outputDocks() if not d.isClosed()]
            areaB = next((a for a in other if a is not None and a is not areaA), None)
        cards = None
        if mode == 'tiles':
            host = self._host()
            cd = host.cardsDock() if host is not None else None
            cards = cd.dockAreaWidget() if cd is not None else None
        # rebuild when the arrangement or the areas changed
        key = (mode, id(areaA), id(areaB), id(areaR), id(cards))
        if getattr(self, '_key', None) != key:
            self._clear()
            self._key = key
            self._build(mode, areaA, areaB, areaR, cards)
            # the headers changed the row's width once the layout settles
            QTimer.singleShot(0, self._s._fitTools)
        self._syncVisible()

    def _build(self, mode, areaA, areaB, areaR, cards) -> None:
        s = self._s
        tabsA = areaA.titleBar().tabBar()
        # the Residuals pane in the mockup's form
        res = self._resDock()
        view = res.widget() if res is not None else None
        if view is not None and hasattr(view, 'setShellLayout'):
            view.setShellLayout(True)
            view.setNarrow(self._place() == 'right')
            self._chart = view
            try:
                view.viewerButton().clicked.connect(s._openViewer)
            except Exception:  # noqa: BLE001
                logger.debug('viewer button not wired', exc_info=True)
        if mode in ('split', 'tiles'):
            self._hide(tabsA)
            tabsA.setMinimumWidth(0)
        if mode == 'split':
            self._pickerA = self._picker('A', areaA)
            s._strip.layout().insertWidget(0, self._pickerA)
            s._ctl.hide()                       # the window buttons go to pane B
            if areaB is not None:
                self._buildB(areaB)
        if mode == 'tiles' and cards is not None:
            # the window buttons at the right end of the band (beside the
            # viewport's pin), not mid-row at the end of the Console pane
            s._ctl.hide()
            self._buildB(cards, picker=False)
        # the Residuals tools: in the header of the pane that holds Residuals
        if areaR is not None and view is not None:
            slot = None
            if areaR is areaA:
                slot = s._slot
            elif areaR is self._areaB and self._headB is not None:
                slot = self._headB._slot
            tools = view.findChild(QWidget, RES_TOOLS)
            if slot is not None and tools is not None:
                lay = tools.parentWidget().layout() if tools.parentWidget() is not None else None
                self._resHome = (lay, lay.indexOf(tools)) if lay is not None else None
                if lay is not None:
                    lay.removeWidget(tools)
                slot.addWidget(tools)
                self._resTools, self._resIn = tools, slot
        for a in (areaA, self._areaB):
            if a is not None and a not in self._watched:
                a.currentChanged.connect(self._onCurrent)
                self._watched.append(a)

    def _buildB(self, areaB, picker: bool = True) -> None:
        """Pane B's header (split), or the tile cards' (no picker): its tools,
        then the window buttons at the right edge."""
        s = self._s
        head = QWidget()
        head.setObjectName('shell.output.stripB')
        head.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        lay = QHBoxLayout(head)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        head._picker = self._picker('B', areaB) if picker else None
        if head._picker is not None:
            lay.addWidget(head._picker)
        head._slot = QHBoxLayout()
        head._slot.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(head._slot)
        lay.addStretch(1)
        lay.addWidget(s._makeCtl(head))
        from foamflow.view.shell.output_strip import _style
        head.setStyleSheet(_style().replace('shell\\.output\\.strip', 'shell\\.output\\.stripB'))
        bar = areaB.titleBar()
        tabs = bar.tabBar()
        self._hide(tabs)
        bar.insertWidget(bar.indexOf(tabs) + 1, head)
        head.show()
        import PySide6QtAds as ads
        T = ads.ads.TitleBarButton
        for which in (T.TitleBarButtonTabsMenu, T.TitleBarButtonUndock, T.TitleBarButtonClose,
                      T.TitleBarButtonAutoHide, T.TitleBarButtonMinimize):
            try:
                b = bar.button(which)
            except Exception:  # noqa: BLE001
                b = None
            if b is not None:
                self._hiddenB.append((b, b.maximumWidth()))
                b.setMaximumWidth(0)
        for sp in bar.findChildren(ads.ads.CSpacerWidget):   # ctl at the right edge
            self._hiddenB.append((sp, sp.maximumWidth()))
            sp.setMaximumWidth(0)
        self._headB, self._areaB = head, areaB

    def _picker(self, pane: str, area) -> QComboBox:
        """Mockup `paneSelect`: every output view; choosing one shows it in
        this pane (and swaps the panes when it was the other one's)."""
        box = QComboBox()
        box.setObjectName('shell.output.pane.' + pane)
        box.setToolTip(self.tr('What this pane shows'))
        for d in self._outputDocks():
            box.addItem(d.windowTitle(), _name(d))
        cur = area.currentDockWidget()
        i = box.findData(_name(cur)) if cur is not None else -1
        if i >= 0:
            box.setCurrentIndex(i)
        box.activated.connect(lambda _i, p=pane, b=box: self._choose(p, b.currentData()))
        self._s.chevron(box)
        return box

    def _choose(self, pane: str, name: str) -> None:
        shell = self._s._shell
        state = getattr(shell, 'state', None)
        st = state() if callable(state) else None
        a = getattr(st, 'paneA', None)
        b = getattr(st, 'paneB', None)
        if pane == 'A':
            newA, newB = name, (b if b != name else a)
        else:
            newA, newB = (a if a != name else b), name
        if (newA, newB) == (a, b):
            return
        try:
            shell._edit(paneA=newA, paneB=newB)
            host = self._host()
            if host is not None:
                host.setPanes(newA, newB)
        except Exception:  # noqa: BLE001
            logger.exception('output panes not swapped')
        # the docks moved between areas: arrange the headers again
        QTimer.singleShot(0, lambda: self._s.setActive(True))

    def _hide(self, w) -> None:
        if w is not None and not w.isHidden():
            w.hide()
            self._barHidden.append(w)

    def _onCurrent(self, *_):
        self._syncVisible()

    def _syncVisible(self) -> None:
        res = self._resDock()
        tools = self._resTools
        if tools is not None and res is not None:
            area = res.dockAreaWidget()
            try:
                tools.setVisible(area is not None and area.currentDockWidget() is res)
            except RuntimeError:
                pass
        for box, area in ((self._pickerA, self._s._area),
                          (getattr(self._headB, '_picker', None), self._areaB)):
            if box is None or area is None:
                continue
            try:
                cur = area.currentDockWidget()
                i = box.findData(_name(cur)) if cur is not None else -1
                if i >= 0 and i != box.currentIndex():
                    box.setCurrentIndex(i)
            except RuntimeError:
                pass

    def _clear(self) -> None:
        self._key = None
        for a in self._watched:
            try:
                a.currentChanged.disconnect(self._onCurrent)
            except Exception:  # noqa: BLE001
                logger.debug('dock-area signal not disconnected', exc_info=True)
        self._watched = []
        tools = self._resTools
        if tools is not None:
            try:
                if self._resIn is not None:
                    self._resIn.removeWidget(tools)
                lay, index = self._resHome if self._resHome else (None, -1)
                if lay is not None:
                    lay.insertWidget(max(index, 0), tools)
                tools.show()
            except RuntimeError:
                pass
        self._resTools = self._resHome = self._resIn = None
        if self._chart is not None:
            try:
                self._chart.setShellLayout(False)
                self._chart.viewerButton().clicked.disconnect(self._s._openViewer)
            except Exception:  # noqa: BLE001
                logger.debug('chart shell layout not restored', exc_info=True)
            self._chart = None
        if self._pickerA is not None:
            try:
                self._pickerA.hide()
                self._pickerA.setParent(None)
                self._pickerA.deleteLater()
            except RuntimeError:
                pass
            self._pickerA = None
        try:
            if self._s._ctl is not None:
                self._s._ctl.show()
        except RuntimeError:
            pass
        for b, w in self._hiddenB:
            try:
                b.setMaximumWidth(w if w > 0 else (1 << 24) - 1)
            except RuntimeError:
                pass
        self._hiddenB = []
        if self._headB is not None:
            try:
                self._headB.hide()
                self._headB.setParent(None)
                self._headB.deleteLater()
            except RuntimeError:
                pass
            self._headB = self._areaB = None
        for w in self._barHidden:
            try:
                w.show()
            except RuntimeError:
                pass
        self._barHidden = []


# --------------------------------------------------------------------------- command layer
# App API (S6-8): a pane picker's choice is the docks operation
# docks.output.pane.set (provider: output_strip.OutputCommandHost.setPane,
# which runs ``_chooseLocal``, the body this slot had).

def _choose(self, pane: str, name: str) -> None:
    from foamflow.view.shell.output_strip import viaOutput
    viaOutput(self, 'docks.output.pane.set', {'pane': pane, 'view': name},
              lambda: self._chooseLocal(pane, name))


PaneHeaders._chooseLocal = PaneHeaders._choose
_choose.__qualname__ = 'PaneHeaders._choose'
PaneHeaders._choose = _choose
