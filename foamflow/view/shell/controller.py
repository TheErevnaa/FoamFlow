#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""ShellController: the WP-19 wiring of the viewport-first shell into the
main window.

`MainWindow` builds one controller. It
- puts a `ShellFrame` where today's splitter sat in the central widget, so in
  Classic the splitter, its three columns and the central widget's margins are
  exactly today's (R3);
- builds the hosts (outline, sheet, chrome, output, overlay) the first time a
  non-Classic layout is applied, hands them the SAME widget instances (I-02),
  and gives every instance back to the splitter on the way back to Classic;
- is the `shell` the View menu and the Customise dialog drive: `state()`,
  `apply(state)`, `regions()`, `overlayHost()` (ShellFrameLike);
- writes host interactions (a drag, a pin, a minimise) back into the layout
  state, and persists it.
"""
from __future__ import annotations

import dataclasses
import logging
from typing import Any, Optional

from PySide6.QtCore import QObject, QTimer, Signal

from foamflow.view.shell import interfaces as I
from foamflow.view.shell import layout_state as LS
from foamflow.view.shell.frame import ShellFrame

logger = logging.getLogger(__name__)

SAVE_DELAY_MS = 800


def _captureCaret():
    """S-03: re-parenting a page drops its line edit's focus and caret, so a
    half-typed value would lose its insertion point across a layout switch."""
    from PySide6.QtWidgets import QApplication, QLineEdit
    w = QApplication.focusWidget()
    if not isinstance(w, QLineEdit):
        return None
    return (w, w.cursorPosition(), w.selectionStart(), len(w.selectedText()))


def _restoreCaret(caret, activate: bool = False) -> None:
    if caret is None:
        return
    import shiboken6
    w, pos, selStart, selLen = caret
    if not shiboken6.isValid(w) or not w.isVisible():
        return
    if activate:
        from PySide6.QtWidgets import QApplication
        now = QApplication.focusWidget()
        if now is w or (now is not None and now.window() is w.window()):
            return   # still there, or moved on inside the main window: leave it
        w.activateWindow()
    w.setFocus()
    if selStart >= 0 and selLen:
        w.setSelection(selStart, selLen)
    else:
        w.setCursorPosition(pos)


#: how long after a layout switch a window that takes the caret gives it back
CARET_GUARD_MS = 500


def _guardCaret(caret) -> None:
    """GW.6 2026-12-07 (live, Windows): a bottom band is now the console card,
    a tool window, and its activation arrives through the event loop after the
    switch and took the caret (S-03). For a short while after the switch, a
    move of the focus into another window puts the caret back."""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is None:
        return
    w = caret[0]

    def onFocus(_old, new):
        try:
            if new is not None and new.window() is not w.window():
                _restoreCaret(caret, activate=True)
        except RuntimeError:   # the field is gone
            pass

    def stop():
        try:
            app.focusChanged.disconnect(onFocus)
        except (RuntimeError, TypeError):
            pass
    app.focusChanged.connect(onFocus)
    QTimer.singleShot(CARET_GUARD_MS, stop)


def _set(state, **kv):
    new = state.copy()
    for key, value in kv.items():
        setattr(new, key, value)
    new.mod = True
    return new


class ShellController(QObject):
    """See the module docstring."""

    stateChanged = Signal(object)
    #: the navigator page (a MenuItem) after each page change
    pageChanged = Signal(object)

    def lastPage(self):
        return self._lastPage

    def __init__(self, window, ui, navigatorView, dockView, renderingDock,
                 statusWidgets=None, renderingViewGetter=None):
        super().__init__(window)
        self._window = window
        self._ui = ui
        self._navigatorView = navigatorView
        self._dockView = dockView
        self._renderingDock = renderingDock
        self._statusWidgets = statusWidgets
        self._renderingViewGetter = renderingViewGetter
        self._actions = None
        self._hostsBuilt = False
        self._free = False
        self._outline = self._sheet = self._chrome = None
        self._overlay = self._output = None
        self._lastPage = None
        self._syncing = False
        self._hostsBuiltHooks = []

        splitter = ui.splitter
        central = splitter.parentWidget()
        layout = central.layout() if central is not None else None
        index = layout.indexOf(splitter) if layout is not None else -1
        self._container = splitter.widget(0)
        self._frame = ShellFrame(central, self._container, ui.formView, dockView,
                                 window.statusBar(), splitter=splitter)
        if layout is not None:
            layout.insertWidget(max(0, index), self._frame)
            # edge to edge under the menu bar (mockup): no 9 px window gutter
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(0)
        self._state = LS.load(max(window.width(), 1))
        self._frame.apply(self._state)
        splitter.splitterMoved.connect(self._onSplitterMoved)
        self._frame.regionsChanged.connect(self._onRegionsChanged)
        from foamflow.view.shell.viewport_tools import ViewportTools
        self._tools = ViewportTools(window, self)

        self._saveTimer = QTimer(self)
        self._saveTimer.setSingleShot(True)
        self._saveTimer.setInterval(SAVE_DELAY_MS)
        self._saveTimer.timeout.connect(self.save)

        try:
            from foamflow.view.results.graphics import viewport_framing
            viewport_framing.setClearProvider(self._clearRects, self._legendRects)
        except Exception:
            logger.debug('viewport framing not installed', exc_info=True)

    # ---- ShellFrameLike / facade ---------------------------------------

    def frame(self) -> ShellFrame:
        return self._frame

    def shellFrame(self) -> ShellFrame:
        return self._frame

    def state(self):
        return self._state

    def regions(self) -> I.Regions:
        return self._frame.regions()

    def overlayHost(self):
        # GW.6 live check 2026-12-07: the hosts-built hooks run inside _enterFree
        # before the frame is given the real host, so a tool that attached then
        # (the Display list) went to the frame's fallback host, was never
        # parented, and showed as its own shadowed top-level window that did
        # not follow the main window. Once built, the real host is the answer.
        if self._overlay is not None:
            return self._overlay
        return self._frame.overlayHost()

    def outputHost(self):
        return self._output

    def legendAvoidRects(self) -> list:
        """V-01 (read-only): what floats over the viewport - the floating settings
        panel, the floating Output or its pill, the panel's
        chip - as QRects in global screen pixels, for on-canvas overlays such as
        the Results legend to keep clear of. Empty in Classic."""
        from PySide6.QtCore import QPoint, QRect
        if not self._free:
            return []
        regions = self._frame.regions()
        out = []
        for r in (regions.sheet, regions.con, regions.cchip, regions.schip):
            if r.isEmpty() or not r.intersects(regions.vp):
                continue        # docked panels sit beside the viewport, not on it
            p = self._frame.mapToGlobal(QPoint(r.x, r.y))
            out.append(QRect(p.x(), p.y(), r.w, r.h))
        bar = self._chrome._bars['bot'] if self._chrome is not None else None
        if bar is not None and bar.chromeWantsShown():          # also while hidden: a legend must not jump as it opens
            out.append(QRect(bar.mapToGlobal(QPoint(0, 0)), bar.size()))
        # R11.26 B5: the options bar and its open group
        options = getattr(getattr(self, '_tools', None), 'optionsBar', lambda: None)()
        if options is not None and options.wanted():
            for w in (self._chrome.bar('right'), options.panel if options.groupOpen() else None):
                if w is not None and w.isVisible():
                    out.append(QRect(w.mapToGlobal(QPoint(0, 0)), w.size()))
        return out

    def actions(self):
        return self._actions

    def chrome(self):
        """The ViewportChrome, or None until the first non-Classic layout."""
        return self._chrome

    def addHostsBuiltHook(self, hook) -> None:
        """Call `hook(self)` once the free-layout hosts exist (now, if they
        already do). Tools that live on the bars or in the output area install
        here, so Classic never builds them (R3)."""
        self._hostsBuiltHooks.append(hook)
        if self._hostsBuilt:
            self._runHostsBuiltHook(hook)

    def _runHostsBuiltHook(self, hook) -> None:
        try:
            hook(self)
        except Exception:
            logger.exception('viewport tool hook failed')

    def isClassic(self) -> bool:
        """Today's window: only while `frame.LEGACY_CLASSIC`. The Classic
        preset is otherwise a free layout with the output tabbed beside Mesh."""
        from foamflow.view.shell import frame
        return frame.LEGACY_CLASSIC and getattr(self._state, 'preset', 'classic') == 'classic'

    def setLayoutPreset(self, name: str) -> None:
        self.apply(LS.applyPreset(LS.rememberSizes(self._state), name))

    def apply(self, state) -> None:
        """One layout transition (I-11)."""
        # Layout state, not a configuration field: a dataclass copy with the
        # window's current width (LayoutState is a dataclass, WP-10).
        state = dataclasses.replace(state.copy(), windowWidth=max(self._window.width(), 1))
        caret = _captureCaret()
        try:
            self._applyNow(state)
        finally:
            _restoreCaret(caret)
            if caret is not None:
                _guardCaret(caret)

    def _applyNow(self, state) -> None:
        from foamflow.view.shell import frame
        classic = frame.LEGACY_CLASSIC and getattr(state, 'preset', 'classic') == 'classic'
        if classic:
            if self._free:
                self._leaveFree(state)
            else:
                self._frame.apply(state)
        else:
            if not self._free:
                self._enterFree(state)
            self._syncing = True
            try:
                self._syncHosts(state)
            finally:
                self._syncing = False
            self._frame.apply(state)
            QTimer.singleShot(0, self._fitSheetToPage)   # a preset's sw can be under the page
            self._shellOverlays(True)   # docks built after _enterFree (Line-Wrap)
        self._state = state
        self._afterChange()

    def installViewMenu(self, menuView):
        from foamflow.view.shell.layout_actions import installViewMenu
        self._actions = installViewMenu(menuView, self)
        if self._statusWidgets is not None:
            self._actions.setToastSink(self._statusWidgets.showToast)
        self._actions.refresh()
        self._installMenuBarTitle()
        return self._actions

    def onPageChanged(self, toPage) -> None:
        fromPage, self._lastPage = self._lastPage, toPage
        self.pageChanged.emit(toPage)
        self._syncSheetTitle()
        QTimer.singleShot(0, self._fitSheetToPage)
        if self._actions is None or fromPage is None:
            return
        try:
            self._actions.onPageChanged(fromPage, toPage)
        except Exception:
            logger.exception('layout auto-switch failed')

    def onSolverStatus(self, status) -> None:
        """The output chip names the run state while the output is minimised."""
        name = getattr(status, 'name', str(status)); getattr(getattr(self, '_tools', None), 'onSolverStatus', lambda _r: None)(name == 'RUNNING')  # noqa: E702 FA-A14-9
        text = {'NONE': 'Idle', 'WAITING': 'Waiting', 'RUNNING': 'Running',
                'ENDED': 'Ended', 'ERROR': 'Error'}.get(name, name.title())
        if self._output is not None:
            try:
                self._output.setStatus(text)
            except Exception:
                logger.debug('output chip status not set', exc_info=True)

    def refreshOutline(self) -> None:
        if self._outline is not None:
            try:
                self._outline.refresh()
            except Exception:
                logger.debug('outline refresh failed', exc_info=True)

    def revealOutput(self, name: str) -> bool:
        if self._output is not None and self._free:
            return self._output.reveal(name)
        return False

    def placeOutputDock(self, dock) -> None:
        """A dock added after start-up (Results > Plots) joins the output area."""
        if self._output is not None and self._free:
            self._output.place(dock)
        self._tools.plotOpened(dock)
        try:
            dock.destroyed.connect(lambda *_a, d=dock: self._tools.plotClosed(d))
        except Exception:
            logger.debug('placeOutputDock: ignored', exc_info=True)

    def viewportTools(self):
        return self._tools

    def save(self) -> None:
        state = self._state
        try:
            if self.isClassic():
                self._frame.syncFromSplitter()
                state = self._frame.state()
                for key in ('navW', 'sw'):
                    setattr(self._state, key, getattr(state, key))
            LS.save(LS.rememberSizes(self._state))
        except Exception:
            logger.exception('viewport layout not saved')

    def close(self) -> None:
        self._saveTimer.stop()
        self.save()
        try:
            from foamflow.view.results.graphics import viewport_framing
            viewport_framing.setClearProvider(None)
        except Exception:
            logger.debug('close: ignored', exc_info=True)

    # ---- transitions ----------------------------------------------------

    def _buildHosts(self) -> None:
        if self._hostsBuilt:
            return
        from foamflow.view.shell.outline_host import OutlineHost
        from foamflow.view.shell.output_host import OutputHostImpl
        from foamflow.view.shell.sheet_host import SheetHost
        from foamflow.view.shell.viewport_chrome import OverlayHostImpl, ViewportChrome
        frame = self._frame
        self._outline = OutlineHost(self._container, self._navigatorView, frame)
        ribbon = self._outline.ribbonWidget()
        ribbon.setParent(frame)
        self._sheet = SheetHost(frame)
        self._overlay = OverlayHostImpl(frame)
        self._chrome = ViewportChrome(self._overlay)
        self._output = OutputHostImpl(manager=self._dockView.manager,
                                      mesh=self._renderingDock,
                                      docks=self._dockView.outputDocks())
        self._output.chipWidget().setParent(frame)

        self._outline.modeChanged.connect(lambda m: self._edit(nav=m))
        self._outline.widthRequested.connect(lambda w: self._edit(navW=int(w)))
        self._sheet.modeChanged.connect(lambda m: self._edit(sheet=m))
        self._sheet.sideChanged.connect(lambda s: self._edit(side=s))
        self._sheet.widthRequested.connect(lambda w: self._edit(sw=int(w)))
        self._sheet.heightRequested.connect(lambda h: self._edit(sfh=int(h)))
        self._sheet.heightReset.connect(lambda: self._edit(sfh=0))
        self._chrome.pinToggled.connect(self._onPin)
        self._chrome.shownChanged.connect(self._onShown)
        self._output.minimisedChanged.connect(lambda m: self._edit(con=not m))
        self._output.bandResized.connect(self._onBandResized)
        self._output.floatGeometryChanged.connect(
            lambda x, y, w, h: self._edit(cfx=int(x), cfy=int(y), cfw=int(w), cfh=int(h)))
        self._output.floatGeometryReset.connect(self._onFloatOutputReset)
        self._output.bandResetRequested.connect(self._onBandReset)
        self._output.ratioChanged.connect(self._onRatioChanged)
        self._output.ratioResetRequested.connect(self._onRatioReset)
        self._hostsBuilt = True
        for hook in list(self._hostsBuiltHooks):
            self._runHostsBuiltHook(hook)

    def _enterFree(self, state) -> None:
        self._buildHosts()
        # The frame first takes the columns out of the splitter (no hosts yet),
        # then each host takes its instance back from the frame.
        self._frame.setHosts(relayout=False, outlineHost=None, sheetHost=None,
                             chrome=None, outputHost=None, overlayHost=None)
        self._frame.apply(state)
        self._reclaimContainer()
        self._sheet.hostStack(self._ui.formView)
        view = self._renderingView()
        if view is not None:
            try:
                self._chrome.adopt(view)
            except Exception:
                logger.exception('viewport controls not re-housed')
        self._chrome.setActive(True)
        self._showHosts(True)
        self._dockView.setCentralRendering(True)
        self._frame.setHosts(relayout=False, outlineHost=self._outline,
                             sheetHost=self._sheet, chrome=self._chrome,
                             outputHost=self._output, overlayHost=self._overlay)
        self._free = True
        self._syncSheetTitle()
        QTimer.singleShot(0, self._fitSheetToPage)
        self._suppressEmptyHint(True)
        self._shellOverlays(True)

    def _suppressEmptyHint(self, on: bool) -> None:
        try:
            from foamflow.view.results.workspace.graphics_viewport_host import GraphicsViewportHost
            dock = self._renderingDock
            hosts = list(dock.findChildren(GraphicsViewportHost)) if dock is not None else []
            for host in hosts:
                host.setEmptyHintSuppressed(on)
        except Exception:
            logger.debug('canvas hint not toggled', exc_info=True)

    def _syncSheetTitle(self) -> None:
        """The sheet's header and its minimised chip name the page (mockup
        `#schip` reads "Boundary Conditions"); nothing else gives them a title."""
        if self._sheet is None or self._lastPage is None:
            return
        value = getattr(self._lastPage, 'value', self._lastPage)
        menu = getattr(self._navigatorView, '_menu', {})
        item = menu.get(value)
        if item is None:
            # R11.26 RG-26: Display States and View Settings are tabs of Scenes: name the page that is open
            from foamflow.view.main_window.navigator_view import RESULTS_FOLDED_MENUS
            folded = RESULTS_FOLDED_MENUS.get(value)
            item = menu.get(folded.value) if folded is not None else None
        if item is None:
            return
        try:
            parent = item.parent()
            self._sheet.setTitle(item.text(0), parent.text(0) if parent is not None else '')
        except Exception:
            logger.debug('sheet title not set', exc_info=True)

    def _leaveFree(self, state) -> None:
        self._suppressEmptyHint(False)
        self._shellOverlays(False)
        self._showPageTitles()
        self._sheet.releaseStack()
        try:
            self._chrome.release()
        except Exception:
            logger.exception('viewport controls not given back')
        self._chrome.setActive(False)
        self._showHosts(False)
        self._frame.setHosts(relayout=False, outlineHost=None, sheetHost=None,
                             chrome=None, outputHost=None, overlayHost=None)
        self._free = False
        self._frame.apply(state)          # the columns go back into the splitter
        self._container.setMinimumWidth(0)
        self._dockView.setCentralRendering(False)
        try:
            self._dockView.placeOutput('classic', 'bottom', {})
        except Exception:
            logger.exception('output docks not returned to the centre')
        self._output._arrangement = 'classic'
        self._resetWindowCenter()

    def _reclaimContainer(self) -> None:
        page = self._outline.findChild(type(self._container), 'shell.outline.treePage')
        if page is None or self._container.parentWidget() is page:
            return
        self._container.setParent(page)
        page.layout().addWidget(self._container, 1)
        self._container.show()

    def _showHosts(self, on: bool) -> None:
        for w in (self._outline, self._sheet):
            if w is not None and not on:
                w.hide()
        if not on:
            for w in (self._outline.ribbonWidget(), self._sheet.chipWidget(),
                      self._output.chipWidget()):
                w.hide()
            for w, _anchor in self._overlay.anchors():
                w.hide()

    def _syncHosts(self, state) -> None:
        sheet = self._sheet
        try:
            sheet.setStandardWidth(LS.standardSizes(state.preset, state.windowWidth)['sw'])
        except Exception:
            logger.debug('_syncHosts: ignored', exc_info=True)
        if sheet.side() != state.side:
            sheet.setSide(state.side)
        if sheet.mode() != state.sheet:
            sheet.setMode(state.sheet)
        chrome = self._chrome
        for edge in I.EDGES:
            want = bool(state.shown.get(edge, True))
            if chrome.isShown(edge) != want:
                chrome.setShown(edge, want)
            pin = bool(state.pins.get(edge, False))
            if chrome.isPinned(edge) != pin:
                chrome.setPinned(edge, pin)
        out = self._output
        sizes = {k: getattr(state, k) for k in ('paneA', 'paneB', 'ratio', 'conTab',
                                                'cfw', 'cfh', 'cfx', 'cfy')}
        sizes['tilesRatio'] = getattr(state, 'tratio', None) or LS.TILES_RATIO
        mode = state.outMode
        try:
            # mockup Classic: the output docks are tabs beside Mesh, so the
            # Mesh area shows its tab bar; every other arrangement hides it
            self._dockView.setCentralRendering(mode != 'classic')
            self._outClassic = mode == 'classic'   # no output strip on the Mesh tab row
        except Exception:
            logger.debug('Region C tab bar not set', exc_info=True)
        try:
            if (out.arrangement(), out.placement()) != (mode, state.outPlace) or not out.lastBuilt():
                out.apply(mode, state.outPlace, sizes)
            out.setAutoOpen(bool(state.autoOpen))
            if state.con and out.isMinimised():
                out.restore()
            elif not state.con and not out.isMinimised():
                out.minimise()
        except Exception:
            logger.exception('output area not arranged')

    # ---- feedback from hosts ------------------------------------------------

    def _edit(self, **kv) -> None:
        if not self._free or self._syncing:
            return
        if all(getattr(self._state, k, None) == v for k, v in kv.items()):
            return
        self._state = _set(self._state, **kv)
        self._frame.apply(self._state)
        if kv.get('sheet') == 'float':
            QTimer.singleShot(0, self._fitSheetHeight)    # F-01: measured while it was minimised?
        self._afterChange()

    def _onBandResized(self, size: int) -> None:
        """S-01: a dragged output divider is the new requested band height
        (bottom) or column width (right); kept per layout and saved."""
        if self._state.outPlace == 'right':
            self._edit(cw=max(I.SNAP_RIGHT_OUTPUT, int(size)))
        elif self._state.outPlace == 'bottom':
            self._edit(ch=max(I.SNAP_BAND, int(size)))

    def _onRatioChanged(self, arrangement: str, ratio: float) -> None:
        """S-05: a dragged pane divider is kept per layout and saved."""
        self._edit(**{'tratio' if arrangement == 'tiles' else 'ratio': float(ratio)})

    def _onRatioReset(self, arrangement: str) -> None:
        key = 'tratio' if arrangement == 'tiles' else 'ratio'
        std = LS.standardSizes(self._state.preset, self._state.windowWidth)[key]
        self._edit(**{key: std})
        out = self._output
        if out is None:
            return
        if key == 'ratio':
            out.setRatio(std)
        else:
            out.setTilesRatio(std)

    def _onBandReset(self) -> None:
        """S-04: double-click on the output divider: the layout's standard size."""
        std = LS.standardSizes(self._state.preset, self._state.windowWidth)
        if self._state.outPlace == 'right':
            self._edit(cw=std['cw'])
        elif self._state.outPlace == 'bottom':
            self._edit(ch=std['ch'])

    def _onFloatOutputReset(self) -> None:
        """Double-click on an edge of the floating output: the layout's
        standard size, back in the bottom-right corner."""
        from foamflow.view.shell.geometry import FLOAT_OUTPUT_UNMOVED
        std = LS.standardSizes(self._state.preset, self._state.windowWidth)
        self._edit(cfw=std['cfw'], cfh=std['cfh'], cfx=FLOAT_OUTPUT_UNMOVED[0], cfy=FLOAT_OUTPUT_UNMOVED[1])

    def _onPin(self, edge, on) -> None:
        pins = dict(self._state.pins)
        pins[edge] = bool(on)
        self._edit(pins=pins)

    def _onShown(self, edge, on) -> None:
        shown = dict(self._state.shown)
        shown[edge] = bool(on)
        self._edit(shown=shown)

    def _onSplitterMoved(self, *_):
        if not self.isClassic():
            return
        self._frame.syncFromSplitter()
        fs = self._frame.state()
        self._state.navW, self._state.sw = fs.navW, fs.sw
        self._saveTimer.start()

    def _onRegionsChanged(self, regions) -> None:
        if not self._free:
            return
        clear = self._clearRects()
        renderer = self._renderer()
        if clear is None or renderer is None:
            return
        try:
            from foamflow.view.results.graphics import viewport_framing
            viewport_framing.framing().recentre(renderer, clear[0], clear[1])
            view = self._renderingView()
            refit = getattr(getattr(view, '_view', None), 'refitUntouched', None)
            if view is not None and not (callable(refit) and refit(clear[0].h, clear[0].w)):
                view.refresh()      # a floating panel moved: the canvas itself did not
            viewport_framing.clearChanged()
        except Exception:
            logger.debug('recentre failed', exc_info=True)

    def _afterChange(self) -> None:
        if self._statusWidgets is not None:
            try:
                self._statusWidgets.update(self._state)
            except Exception:
                logger.debug('status widgets not updated', exc_info=True)
        if self._actions is not None:
            self._actions.refresh()
        self.stateChanged.emit(self._state)
        self._refreshResultsShellMode()
        self._saveTimer.start()

    def _refreshResultsShellMode(self) -> None:
        """WP-20: the Results page swaps its toolbar and pages on Classic/free.
        (Display States and View Settings have no outline rows in any layout:
        they are tabs of Scenes, RESULTS_PAGE_MENUS.)"""
        page = getattr(getattr(self._window, '_visualResultsPage', None), 'widget', None)
        if page is not None and hasattr(page, 'refreshShellMode'):
            try:
                page.refreshShellMode()
            except Exception:
                logger.debug('results page shell mode not refreshed', exc_info=True)

    # ---- framing ------------------------------------------------------------

    def _legendRects(self):
        """The free area as if the options of a graphic were closed; `legendAvoidRects` holds where they lie."""
        return self._clearRects(self._frame.regionsWithoutOptions()) if self._free else None

    def _clearRects(self, regions=None):
        if not self._free:
            return None
        regions = regions or self._frame.regions()
        clear, vp = regions.clear, regions.vp
        if clear.isEmpty() or vp.isEmpty():
            return None
        # Regions are frame coordinates; the renderer works in the canvas, which
        # covers the viewport rect, so both are given relative to the viewport.
        return (I.Rect(clear.x - vp.x, clear.y - vp.y, clear.w, clear.h),
                I.Rect(0, 0, vp.w, vp.h))

    def _renderingView(self):
        if self._renderingViewGetter is None:
            return None
        try:
            return self._renderingViewGetter()
        except Exception:
            logger.debug('rendering view not available', exc_info=True)
            return None

    def _renderer(self):
        view = self._renderingView()
        inner = getattr(view, '_view', None)
        fn = getattr(inner, 'renderer', None)
        try:
            return fn() if callable(fn) else None
        except Exception:
            return None

    def _resetWindowCenter(self) -> None:
        renderer = self._renderer()
        if renderer is None:
            return
        try:
            renderer.GetActiveCamera().SetWindowCenter(0.0, 0.0)
        except Exception:
            logger.debug('window centre not reset', exc_info=True)

    def _fitSheetToPage(self) -> None:
        """Widen an open sheet to the current page's minimum width.  The stack's
        own floor is lifted so the sheet can be narrow (sheet_host), but a form
        never shrinks below its floor: at the standard 380 the BC page's button
        row was clipped ("Edi...") and its tree repainted a stale copy of it."""
        sheet = self._sheet
        if not self._free or sheet is None or self._state.sheet == 'min':
            return
        stack = getattr(sheet, '_stack', None)
        page = stack.currentWidget() if stack is not None else None
        if page is None or stack.width() <= 0:
            return
        self._hidePageTitle(page)
        inner = page.widget() if hasattr(page, 'widget') and callable(page.widget) else None
        need = (inner if inner is not None else page).minimumSizeHint().width()
        if inner is not None:
            need += page.verticalScrollBar().sizeHint().width() + 2 * page.frameWidth()
        need += sheet.width() - stack.width()
        self._edit(sw=self._sheetWidthFor(int(need)))
        self._fitSheetHeight()

    def _sheetWidthFor(self, need: int) -> int:
        """R11.26 RG-118: one width for all Results pages (each used to widen the panel to its own minimum, so it
        jumped from page to page); leaving Results gives back the width it had before."""
        from foamflow.view.shell.viewport_tools import isResultsPage
        now, kept = self._state.sw, getattr(self, '_widthBeforeResults', None)
        if isResultsPage(self._lastPage):
            wide = max(now, RESULTS_SHEET_W)
            if kept is None:
                self._widthBeforeResults = (now, wide)
            return max(wide, need)
        if kept is not None:
            self._widthBeforeResults = None
            if now == kept[1]:                 # not dragged by the user meanwhile
                now = kept[0]
        return max(now, need)

    def _fitSheetHeight(self) -> None:
        """F-01: a floating sheet is as tall as its page needs (the solver caps
        it by the viewport); a height the user dragged (`sfh`) wins. Measured
        for every page and again when the page lays itself out anew (a section
        opened), so the sheet grows and shrinks with it."""
        sheet = self._sheet
        if not self._free or sheet is None:
            return
        stack = getattr(sheet, '_stack', None)
        page = stack.currentWidget() if stack is not None else None
        if page is None:
            return
        self._watchPageLayout(page)
        need = FULL_H if page.property('fillsSheet') else sheet.contentHeight(page)      # Results: lists take the whole height
        if need <= 0 or need == getattr(self._state, 'sheetContentH', 0):
            return
        # a measurement, not a user choice: the layout is not marked changed
        state = self._state.copy()
        state.sheetContentH = int(need)
        self._state = state
        self._frame.apply(state)

    def _watchPageLayout(self, page) -> None:
        watched = self.__dict__.get('_layoutWatched')
        inner = page.widget() if hasattr(page, 'widget') and callable(page.widget) else page
        if inner is None or watched is inner:
            return
        if getattr(self, '_layoutWatch', None) is None:
            self._layoutWatch = _LayoutWatch(self)
        if watched is not None:
            try:
                watched.removeEventFilter(self._layoutWatch)
            except RuntimeError:      # the page was deleted meanwhile
                pass
        inner.installEventFilter(self._layoutWatch)
        self._layoutWatched = inner

    def _hidePageTitle(self, page) -> None:
        """The sheet header names the page, so the form's own bold title and
        the rule under it would say it twice (mockup: one header).  Classic
        has no header and gets them back in _leaveFree."""
        from foamflow.view.main_window.content_view import pageTitleWidgets
        inner = page.widget() if hasattr(page, 'widget') and callable(page.widget) else page
        hidden = self.__dict__.setdefault('_hiddenTitles', [])
        for w in pageTitleWidgets(inner):
            if w.isVisibleTo(inner):
                w.hide()
                hidden.append(w)

    def _showPageTitles(self) -> None:
        for w in self.__dict__.pop('_hiddenTitles', []):
            try:
                w.show()
            except RuntimeError:      # the page was deleted meanwhile
                pass

    def _shellOverlays(self, on: bool) -> None:
        """The mockup's canvas carries neither the logo watermark nor the old
        display panel's ">" handle (the Display list replaces it); Classic
        keeps both."""
        view = self._renderingView()
        overlay = getattr(view, '_overlayFrame', None)
        handle = getattr(overlay, '_controlHandle', None)
        if handle is not None:
            if on and not overlay.isCollapsed():
                overlay._handleClicked(None)        # fold the open panel away
            handle.setVisible(not on)
        # the console's Wrap button is the same switch as its Line-Wrap box
        # (N-08 keeps the box); the mockup's one-strip output shows the button
        from PySide6.QtWidgets import QCheckBox
        for box in self._window.findChildren(QCheckBox, 'lineWrap'):
            box.setVisible(not on)
        logo = getattr(getattr(view, '_view', None), '_logoWidget', None)
        if logo is not None:
            try:
                logo.SetEnabled(0 if on else 1)
            except Exception:
                logger.debug('logo not toggled', exc_info=True)
        # the output area's one strip: tabs + console tools + window buttons
        strip = getattr(self, '_outputStrip', None)
        if strip is None:
            from foamflow.view.shell.output_strip import OutputStrip
            strip = self._outputStrip = OutputStrip(self._window, self, 'shell.output')
        strip.setActive(on and not getattr(self, '_outClassic', False))

    def _installMenuBarTitle(self) -> None:
        """Mockup: the case and solver read at the right end of the menu bar
        ("FoamFlow — cylinder2D · OpenFOAM v13"), mirroring the window title."""
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QLabel
        bar = getattr(self._window, 'menuBar', None)
        if not callable(bar) or getattr(self, '_menuTitle', None) is not None:
            return
        label = QLabel(menuBarTitle(self._window.windowTitle()))
        label.setObjectName('shell.menubar.title')
        # colour, padding and size come from base.qss.tmpl (QLabel#shell.menubar.title)
        self._window.windowTitleChanged.connect(lambda t: label.setText(menuBarTitle(t)))
        bar().setCornerWidget(label, Qt.Corner.TopRightCorner)
        self._menuTitle = label


class _LayoutWatch(QObject):
    """F-01: a page that lays itself out anew (a section opened or closed,
    rows added) is measured again, once the burst of layout requests is over."""

    def __init__(self, controller: ShellController):
        super().__init__(controller)
        self._controller = controller
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(60)
        self._timer.timeout.connect(controller._fitSheetHeight)

    def eventFilter(self, obj, event) -> bool:
        try:
            from PySide6.QtCore import QEvent
            if event.type() == QEvent.Type.LayoutRequest:
                self._timer.start()
        except Exception:  # noqa: BLE001  a Qt virtual must not raise
            logger.debug('page layout not watched', exc_info=True)
        return False


def menuBarTitle(windowTitle: str) -> str:
    """'FoamFlow [build ...] — name (C:\\...\\case)' -> 'FoamFlow — name · OpenFOAM v13'
    (mockup). The window title keeps the full path; the menu bar has no room."""
    from pathlib import PureWindowsPath
    head, sep, rest = (windowTitle or '').partition(' — ')
    app = head.split(' [', 1)[0].strip() or 'FoamFlow'
    if not sep:
        return app
    rest = rest.strip()
    if rest.endswith(')') and ' (' in rest:
        name = rest[:rest.rindex(' (')]
    else:
        name = PureWindowsPath(rest).name or rest
    return f'{app} — {name} · OpenFOAM v13'


# ---------------------------------------------------------------------------
# App API (S6-unlisted part 4): the shell's provider (``host.attach('shell',
# ...)``) for the shell family's operations (foamflow/commands/shell/ops.py:
# shell.state, the layout presets and View menu layout actions, the edge
# bars' shown / pinned flags, the navigator page, an output tab, the Panels
# toggles). The viewport chrome's hide / show and pin controls
# (``_onShown`` / ``_onPin``) run shell.region.*; the old bodies stay as
# ``...Local``. Appended: nothing above moves.



class _ShellOp:
    """An operation drives the controller: its routed slots keep their bodies."""

    def __init__(self, ctl):
        self._ctl = ctl

    def __enter__(self):
        self._ctl._commandDepth = getattr(self._ctl, '_commandDepth', 0) + 1
        return self._ctl

    def __exit__(self, *exc):
        self._ctl._commandDepth -= 1
        return False


def _menuItems():
    from foamflow.view.main_window.navigator_view import MenuItem
    return {m.name[len('MENU_'):].lower(): m for m in MenuItem}


class ShellCommandHost:
    """The provider of the shell family (one per controller)."""

    def __init__(self, controller):
        self._ctl = controller

    def alive(self) -> bool:
        try:
            import shiboken6
            return shiboken6.isValid(self._ctl)
        except Exception:  # noqa: BLE001 - not a Qt object: alive while referenced
            return True

    def owns(self, obj) -> bool:
        return obj is self._ctl

    # -- reads
    def _layout(self) -> dict:
        return self._ctl.state().toDict()

    def _actions(self):
        acts = self._ctl.actions()
        if acts is None:
            from foamflow.commands.errors import PreconditionFailed
            raise PreconditionFailed('the View menu has no layout actions yet', reason='no_menu')
        return acts

    def _page(self) -> str:
        nav = self._ctl._navigatorView
        value = nav.currentMenu()
        for key, item in _menuItems().items():
            if item.value == value:
                return key
        return ''

    def _panels(self) -> list:
        acts = self._ctl.actions()
        if acts is None:
            return []
        return [a for a in acts.existingActions() if a.text() and a.isCheckable()]

    def shellState(self) -> dict:
        from foamflow.view.shell import layout_actions as LA
        state = self._ctl.state()
        specs = LA.buildSpecs()
        return {'layout': self._layout(), 'preset': state.preset, 'classic': bool(self._ctl.isClassic()),
                'checks': sorted(s.objectName for s in specs if s.checked is not None and s.checked(state)),
                'actions': [{'action': s.objectName, 'text': s.text, 'kind': s.kind} for s in specs],
                'page': self._page(), 'pages': sorted(_menuItems()),
                'panels': [{'panel': a.text(), 'shown': bool(a.isChecked())} for a in self._panels()],
                'hosts': {'free': bool(self._ctl._free), 'built': bool(self._ctl._hostsBuilt)}}

    # -- the layout
    def layoutPreset(self, preset) -> dict:
        with _ShellOp(self._ctl):
            self._ctl.setLayoutPreset(preset)
        return {'layout': self._layout()}

    def layoutAction(self, action) -> dict:
        from foamflow.view.shell import layout_actions as LA
        acts = self._actions()
        names = [n[len(LA.ACTION_PREFIX):] for n in acts.actionNames()]
        name = action[len(LA.ACTION_PREFIX):] if action.startswith(LA.ACTION_PREFIX) else action
        if name not in names:
            from foamflow.commands.shell import kit
            raise kit.bad('action', 'not_a_choice', f'{action!r} is not a layout action ({", ".join(names)})')
        with _ShellOp(self._ctl):
            acts.trigger(name)
        return {'action': name, 'layout': self._layout()}

    def regionShown(self, edge, on) -> dict:
        with _ShellOp(self._ctl):
            ShellController._onShownLocal(self._ctl, edge, bool(on))
        return {'layout': self._layout()}

    def regionPin(self, edge, on) -> dict:
        with _ShellOp(self._ctl):
            ShellController._onPinLocal(self._ctl, edge, bool(on))
        return {'layout': self._layout()}

    # -- pages, output, panels
    def pageSelect(self, page) -> dict:
        items = _menuItems()
        item = items.get(page)
        if item is None:
            from foamflow.commands.shell import kit
            raise kit.bad('page', 'not_a_choice', f'{page!r} is not a navigator page ({", ".join(sorted(items))})')
        with _ShellOp(self._ctl):
            self._ctl._navigatorView.setCurrentMenu(item.value)
        return {'page': self._page(), 'layout': self._layout()}

    def outputReveal(self, name) -> dict:
        with _ShellOp(self._ctl):
            revealed = bool(self._ctl.revealOutput(name))
        return {'name': name, 'revealed': revealed}

    def panelSet(self, panel, shown) -> dict:
        act = next((a for a in self._panels() if a.text() == panel), None)
        if act is None:
            from foamflow.commands.errors import NotFound
            raise NotFound(f'no Panels toggle {panel!r}', id=panel)
        if bool(act.isChecked()) != bool(shown):
            with _ShellOp(self._ctl):
                act.trigger()
        return {'panel': panel, 'shown': bool(act.isChecked())}


def _shellRouted(ctl) -> bool:
    """A chrome control of this controller runs the operation: the shell
    provider is this controller's, no operation runs it now, and the edit
    would reach the layout (free layout, not syncing the hosts)."""
    from foamflow.commands.shell import host
    prov = host.attached('shell')
    return (prov is not None and prov.owns(ctl) and not getattr(ctl, '_commandDepth', 0)
            and ctl._free and not ctl._syncing)


def _onShownCommand(self, edge, on) -> None:
    if not _shellRouted(self) or edge not in ('top', 'bot', 'right'):
        return ShellController._onShownLocal(self, edge, on)
    from foamflow.commands import execute
    res = execute('shell.region.shown.set', {'edge': edge, 'on': bool(on)})
    if not res['ok']:
        logger.debug('shell.region.shown.set refused: %s', res['error'])
    return None


def _onPinCommand(self, edge, on) -> None:
    if not _shellRouted(self) or edge not in ('top', 'bot', 'right', 'disp'):
        return ShellController._onPinLocal(self, edge, on)
    from foamflow.commands import execute
    res = execute('shell.region.pin.set', {'edge': edge, 'on': bool(on)})
    if not res['ok']:
        logger.debug('shell.region.pin.set refused: %s', res['error'])
    return None


_ShellControllerInitNoCommands = ShellController.__init__


def _shellControllerInitCommands(self, *args, **kwargs):
    _ShellControllerInitNoCommands(self, *args, **kwargs)
    from foamflow.commands.shell import host
    self._shellCommandHost = ShellCommandHost(self)
    host.attach('shell', self._shellCommandHost)


for _name, _fn in (('_onShown', _onShownCommand), ('_onPin', _onPinCommand)):
    setattr(ShellController, _name + 'Local', getattr(ShellController, _name))
    _fn.__name__ = _name
    _fn.__qualname__ = 'ShellController.' + _name
    _fn.__wrapped__ = getattr(ShellController, _name + 'Local')
    setattr(ShellController, _name, _fn)
_shellControllerInitCommands.__name__ = '__init__'
_shellControllerInitCommands.__qualname__ = 'ShellController.__init__'
_shellControllerInitCommands.__wrapped__ = _ShellControllerInitNoCommands
ShellController.__init__ = _shellControllerInitCommands
del _name, _fn


# S6Bc: a click on an output dock's tab as the operation shell.dock.focus
# (foamflow/commands/shell/ops_s6bc.py). Appended so no register-cited line moves.
def _dockFocusCommand(self, name) -> dict:
    ctl = self._ctl
    dock = ctl._dockView._docks.get(name)
    if dock is None:
        from foamflow.commands.errors import NotFound
        raise NotFound(f'the window has no dock {name!r} ({", ".join(sorted(ctl._dockView._docks))})')
    with _ShellOp(ctl):
        try:
            dock.tabWidget().clicked.emit()             # what the tab's own click runs
        except Exception:                                # noqa: BLE001 - no tab: the window's focus
            ctl._dockView.focusDock(dock)
    return {'name': name, 'current': bool(dock.isCurrentTab())}


ShellCommandHost.dockFocus = _dockFocusCommand


# FF-0283: the shell provider's controller, public (the layout provider and the View menu read it here,
# not through the private ``_ctl``). Appended so no register-cited line moves.
def _shellCommandHostController(self):
    """The ShellController this provider acts on (None once it is gone)."""
    return self._ctl if self.alive() else None


ShellCommandHost.controller = _shellCommandHostController


#: a page with the property ``fillsSheet`` asks for this height; the solver caps it by the viewport
FULL_H = 10000


#: the side panel's width on every Results page: the widest of them fits (RG-118)
RESULTS_SHEET_W = 440
