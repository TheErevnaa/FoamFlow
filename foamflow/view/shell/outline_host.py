#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Outline host (WP-12, N-04): tree / rail / ribbon / hidden over the Outline.

The existing navigator container (objectName 'navigatorContainer', holding the
'navigatorFilter' line edit and the navigator QTreeWidget) is re-housed as the
SAME instance in tree mode (I-02).  The rail and the ribbon are two more views
over the same MenuItem list; every control calls
`NavigatorView.setCurrentMenu` (I-03), so the page-switching path is unchanged.

The host never decides its own final width: `setTreeWidth` applies the snap
rules (plan 0.3.1) and emits `widthRequested`; the WP-11 solver answers through
`applyRegions`.
"""
from __future__ import annotations

from typing import Optional
import logging
from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QMenu, QScrollArea, QSizePolicy,
    QStackedLayout, QToolButton, QTreeWidget, QVBoxLayout, QWidget)

from foamflow.view.main_window.navigator_view import (
    MenuItem, NavigatorNodeKind, _NODE_KIND_ROLE, _RESULT_REF_ROLE)
from foamflow.view.shell import interfaces as I
from foamflow.view.shell.viewport_chrome import qtGuard
from foamflow.view.theming.status_colors import token
from foamflow.view.theming.icons import themedIcon
from foamflow.view.theming.theme_manager import themeManager

#: (key, title, top MenuItem).  Titles are the group names of the mockup.
GROUPS = (
    ('setup', 'Setup', MenuItem.MENU_SETUP),
    ('solution', 'Solution', MenuItem.MENU_SOLUTION),
    ('results', 'Results', MenuItem.MENU_RESULTS),
)
RAIL_ICONS = {'setup': 'settings-outline', 'solution': 'calculator-outline',
              'results': 'bar-chart-outline'}
#: the mockup's rail draws each group as a 16 px glyph (`TREE[].ic`)
RAIL_GLYPHS = {'setup': '\u2699', 'solution': '\u2211', 'results': '\u25e9'}
#: mockup `.rb`: 34 px wide, 44 tall (the expand `.rb.exp` 30 tall)
RAIL_BTN_W, RAIL_BTN_H, RAIL_EXP_H = 34, 44, 30
#: objects the pop-up of a group lists at most (R11.26 RG-145)
FLYOUT_OBJECTS = 5


def _glyphIcon(ch: str, off: str, on: str, px: int = 16) -> QIcon:
    """`ch` drawn in the chrome's glyph face: `off` unchecked, `on` checked
    or hovered (mockup `.rb` muted, `.rb.on` / `:hover` text colour). Drawn
    at the screen's scale and fitted to the glyph's INK, not its line box: a
    tall glyph (the Solution group's n-ary sum) was cut off top and bottom."""
    from foamflow.view.shell.viewport_chrome import paintedGlyphIcon
    return paintedGlyphIcon(ch, off, on, px)
_GRIP_W = 6        # S-04: one grab width for every divider


def _mix(base: str, over: str, t: float) -> str:
    """`over` at `t` over `base` (CSS color-mix in srgb)."""
    a, b = QColor(base), QColor(over)
    return QColor(round(a.red() + (b.red() - a.red()) * t), round(a.green() + (b.green() - a.green()) * t),
                  round(a.blue() + (b.blue() - a.blue()) * t)).name()


def _slug(item: MenuItem) -> str:
    """MENU_SETUP_BOUNDARY_CONDITIONS -> 'setupBoundaryConditions'."""
    parts = item.name.lower().split('_')[1:]
    return parts[0] + ''.join(p.capitalize() for p in parts[1:])


class _Grip(QWidget):
    """Thin vertical drag handle on the right edge of the outline."""
    dragged = Signal(int)       # requested width in px (absolute)
    reset = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('shell.outline.grip')
        self.setFixedWidth(_GRIP_W)
        self.setCursor(Qt.CursorShape.SizeHorCursor)
        self.setToolTip(self.tr('Drag to resize the outline; double-click to reset'))
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self._origin = None
        self._hover = False

    @qtGuard()
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            host = self.parentWidget()
            self._origin = (event.globalPosition().x(),
                            host.width() if host is not None else 0)
            event.accept()

    @qtGuard()
    def mouseMoveEvent(self, event):
        if self._origin is not None:
            x0, w0 = self._origin
            self.dragged.emit(int(round(w0 + event.globalPosition().x() - x0)))
            event.accept()

    @qtGuard()
    def mouseReleaseEvent(self, event):
        self._origin = None
        self.update()

    @qtGuard()
    def mouseDoubleClickEvent(self, event):
        self._origin = None
        self.reset.emit()
        event.accept()

    @qtGuard()
    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    @qtGuard()
    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def isLit(self) -> bool:
        return self._hover or self._origin is not None

    @qtGuard()
    def paintEvent(self, event):
        """S-04: the accent on hover and while dragged, as the sheet's grip."""
        if not self.isLit():
            return
        from foamflow.view.shell.viewport_chrome import _tokenHex
        painter = QPainter(self)
        colour = QColor(_tokenHex('accent', '#4f8fe6'))
        colour.setAlpha(140)
        painter.fillRect(self.rect().adjusted(_GRIP_W // 2 - 1, 0, -(_GRIP_W // 2 - 1), 0), colour)
        painter.end()


class OutlineHost(QWidget):
    modeChanged = Signal(str)
    widthRequested = Signal(int)

    def __init__(self, container: QWidget, navigatorView, parent=None):
        super().__init__(parent)
        self.setObjectName('shell.outline.host')
        self._container = container
        self._nav = navigatorView
        self._tree: Optional[QTreeWidget] = container.findChild(QTreeWidget)
        self._mode = 'tree'
        self._previous = 'tree'
        self._treeW = I.OUTLINE_TREE_W
        self._lastTreeW = I.OUTLINE_TREE_W
        self._flyout: Optional[QMenu] = None
        self._railButtons: dict = {}
        self._pageButtons: dict = {}     # MenuItem.value -> ribbon QToolButton
        self._groupButtons: dict = {}
        self._railIcons: dict = {}

        # --- tree page: header + the SAME container instance (I-02)
        self._treePage = QWidget(self)
        self._treePage.setObjectName('shell.outline.treePage')
        tl = QVBoxLayout(self._treePage)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(0)
        header = QWidget(self._treePage)
        header.setObjectName('shell.outline.header')
        hl = QHBoxLayout(header)
        hl.setContentsMargins(12, 6, 6, 0)   # mockup .nh: 6 6 0 12
        self._title = QLabel(self.tr('Outline'), header)
        self._title.setObjectName('shell.outline.title')
        _caps = self._title.font()
        _caps.setCapitalization(_caps.Capitalization.AllUppercase)
        self._title.setFont(_caps)
        self._collapse = QToolButton(header)
        self._collapse.setObjectName('shell.outline.collapse')
        self._collapse.setText('«')
        self._collapse.setAutoRaise(True)
        self._collapse.setToolTip(self.tr('Collapse to Setup / Solution / Results icons (Ctrl+B)'))
        self._collapse.clicked.connect(self.toggleCollapsed)
        hl.addWidget(self._title, 1)
        hl.addWidget(self._collapse)
        tl.addWidget(header)
        container.setParent(self._treePage)
        container.setMinimumWidth(0)     # the 190 px floor would defeat the snap rules
        container.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        tl.addWidget(container, 1)
        # the frame may have hidden it explicitly (an empty NAV before this host
        # existed), and a layout does not show an explicitly hidden child
        container.show()

        # --- rail page
        self._railPage = QWidget(self)
        self._railPage.setObjectName('shell.outline.rail')
        self._railPage.setFixedWidth(I.OUTLINE_RAIL_W)
        rl = QVBoxLayout(self._railPage)
        # mockup .rail: a centred column, gap 4, padding 8 0
        rl.setContentsMargins(0, 8, 0, 8)
        rl.setSpacing(4)
        self._expand = QToolButton(self._railPage)
        self._expand.setObjectName('shell.outline.expand')
        self._expand.setText('»')
        self._expand.setAutoRaise(True)
        self._expand.setToolTip(self.tr('Expand the full outline (Ctrl+B)'))
        self._expand.clicked.connect(self.toggleCollapsed)
        rl.addWidget(self._expand, 0, Qt.AlignmentFlag.AlignHCenter)
        rl.addSpacing(6)                 # .rb.exp margin-bottom: 6px
        for key, title, top in GROUPS:
            b = self._makeButton(self._railPage, 'shell.outline.group.' + key,
                                 self.tr(title), compact=True)
            b.setToolTip(self.tr('%1: click for its pages').replace('%1', title))
            self._railIcons[key] = RAIL_ICONS[key]
            b.clicked.connect(lambda _=False, k=key: self.showFlyout(k))
            rl.addWidget(b, 0, Qt.AlignmentFlag.AlignHCenter)
            self._groupButtons[key] = b
        rl.addStretch(1)

        self._treePage.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self._stack = QStackedLayout()
        self._stack.addWidget(self._treePage)
        self._stack.addWidget(self._railPage)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addLayout(self._stack, 1)
        # V-05: the grip lies OVER the outline's right edge, not beside it: as a
        # layout column it left a 5 px strip of outline colour between the tree
        # and the docked panel
        self._grip = _Grip(self)
        self._grip.dragged.connect(self.setTreeWidth)
        self._grip.reset.connect(self.resetTreeWidth)
        self._placeGrip()

        # --- ribbon (placed separately by ShellFrame)
        self._ribbon = QFrame()
        self._ribbon.setObjectName('shell.outline.ribbon')
        self._ribbon.setFixedHeight(32)
        outer = QHBoxLayout(self._ribbon)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(self._ribbon)
        scroll.setObjectName('shell.outline.ribbonScroll')
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        strip = QWidget()
        strip.setObjectName('shell.outline.ribbonStrip')
        self._ribbonLayout = QHBoxLayout(strip)
        self._ribbonLayout.setContentsMargins(6, 2, 6, 2)
        self._ribbonLayout.setSpacing(2)
        scroll.setWidget(strip)
        outer.addWidget(scroll)
        self._ribbon.hide()

        self._rebuildRibbon()
        self._navConnections()
        self._syncCurrent()
        self._syncEnabled()
        self.restyle()
        themeManager.themeChanged.connect(self.restyle)  # bound: dies with the host
        self._applyMode(emit=False)

    # ------------------------------------------------------------ public API
    def mode(self) -> str:
        return self._mode

    def setMode(self, mode: str) -> None:
        self._setMode(mode, emit=True)

    def ribbonWidget(self) -> QWidget:
        return self._ribbon

    def _placeGrip(self) -> None:
        self._grip.setGeometry(self.width() - _GRIP_W, 0, _GRIP_W, self.height())
        self._grip.raise_()

    @qtGuard()
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._placeGrip()

    def treeWidth(self) -> int:
        return self._treeW

    def container(self) -> QWidget:
        return self._container

    def toggleCollapsed(self) -> None:
        """Ctrl+B: tree <-> rail; hidden and ribbon come back to the last
        tree or rail."""
        if self._mode == 'tree':
            self.setMode('rail')
        elif self._mode == 'rail':
            self.setMode('tree')
        else:
            self.setMode(self._previous if self._previous in ('tree', 'rail') else 'tree')

    def setTreeWidth(self, px: int) -> None:
        """Snap rules of plan 0.3.1: < SNAP_RAIL_HIDE hides, < SNAP_OUTLINE is
        a rail, otherwise a tree of `px`.  The request is announced through
        `widthRequested`; the solver's answer arrives in `applyRegions`."""
        px = int(px)
        if px < I.SNAP_RAIL_HIDE:
            self._setMode('hidden', emit=True)
        elif px < I.SNAP_OUTLINE:
            self._setMode('rail', emit=True)
        else:
            self._treeW = self._lastTreeW = px
            self._setMode('tree', emit=True)
        self.widthRequested.emit(px)

    def resetTreeWidth(self) -> None:
        self.setTreeWidth(I.OUTLINE_TREE_W)

    def applyRegions(self, regions: I.Regions) -> None:
        # The solver may lay out a rail for a request below the snap point; it
        # is told, not asked, so no signal goes back (no feedback loop).
        if regions.navMode in I.NAV_MODES and regions.navMode != self._mode:
            self._setMode(regions.navMode, emit=False)
        nav, rib = regions.nav, regions.rib
        if self._mode in ('tree', 'rail') and not nav.isEmpty():
            self.setGeometry(nav.x, nav.y, nav.w, nav.h)
            self.setVisible(True)
        else:
            self.setVisible(False)
        if self._mode == 'ribbon' and not rib.isEmpty():
            self._ribbon.setGeometry(rib.x, rib.y, rib.w, rib.h)
            self._ribbon.setVisible(True)
        else:
            self._ribbon.setVisible(False)

    def pages(self) -> list:
        """[(group key, MenuItem, title, enabled)] in navigator order."""
        out = []
        for key, _title, top in GROUPS:
            item = self._topItem(top)
            if item is None:
                continue
            for i in range(item.childCount()):
                child = item.child(i)
                if self._isPage(child):
                    out.append((key, MenuItem(child.type()), child.text(0),
                                not child.isDisabled()))
        return out

    def refresh(self) -> None:
        """Re-read titles and enabled state (after translate/updateEnabled)."""
        self._rebuildRibbon()
        self._syncCurrent()
        self._syncEnabled()

    def flyoutMenu(self, group: str) -> QMenu:
        """The rail's pop-up for `group`: its pages, and under a Results page
        the objects published through replaceResultsObjects.

        R11.26 RG-145: at most five objects in all, the newest; a case with many
        graphics filled the screen and hid the pages between them. The lists on
        the pages have every object."""
        menu = QMenu(self)
        menu.setObjectName('shell.outline.flyout.' + group)
        top = dict((k, t) for k, _n, t in GROUPS)[group]
        topItem = self._topItem(top)
        if topItem is None:
            return menu
        pages = [topItem.child(i) for i in range(topItem.childCount())]
        last = {str(ref.uid) for ref in [ref for child in pages if self._isPage(child)
                                    for ref in self._objectsBelow(child)][-FLYOUT_OBJECTS:]}
        for child in pages:
            if not self._isPage(child):
                continue
            value = child.type()
            act = menu.addAction(child.text(0))
            act.setObjectName('shell.outline.flyout.page.' + _slug(MenuItem(value)))
            act.setEnabled(not child.isDisabled())
            act.setCheckable(True)
            act.setChecked(self._nav.currentMenu() == value)
            act.triggered.connect(lambda _=False, v=value: self._nav.setCurrentMenu(v))
            for ref in self._objectsBelow(child):
                if str(ref.uid) not in last:
                    continue
                label = '    ' + ref.label()
                oa = menu.addAction(label)
                oa.setObjectName('shell.outline.flyout.object.' + str(ref.uid))
                oa.triggered.connect(
                    lambda _=False, u=ref.uid: self._nav.selectResultObject(u))
        return menu

    def showFlyout(self, group: str) -> None:
        self._syncEnabled()
        self._flyout = self.flyoutMenu(group)
        button = self._groupButtons[group]
        self._flyout.popup(button.mapToGlobal(button.rect().topRight()))

    def restyle(self) -> None:
        bg, fg = token('outline.bg'), token('text.primary')
        muted, hover = token('text.muted'), token('bg.hover')
        accent, sel = token('accent'), token('selection.bg')
        border = token('border')
        css = (
            'QToolButton[shellRole="btn"]{color:%s;border:0;border-radius:4px;padding:2px 6px;}'
            'QToolButton[shellRole="btn"]:hover{background:%s;}'
            'QToolButton[shellRole="btn"]:checked{background:%s;color:%s;}'
            'QToolButton[shellRole="btn"]:disabled{color:%s;}'
            # mockup .rb: muted, radius 8; small 8.5 px; .on: 22 % accent, text colour
            'QToolButton[shellRole="railBtn"]{color:%s;border:0;border-radius:8px;'
            'padding:0;font-size:8.5px;letter-spacing:0.17px;}'
            'QToolButton[shellRole="railBtn"]:hover{background:%s;color:%s;}'
            'QToolButton[shellRole="railBtn"]:checked{background:%s;color:%s;}'
            'QToolButton[shellRole="railBtn"]:disabled{color:%s;}'
        ) % (fg, hover, sel, accent, muted, muted, hover, fg, _mix(bg, accent, .22), fg, muted)
        for key in self._railIcons:
            try:
                self._groupButtons[key].setIcon(_glyphIcon(RAIL_GLYPHS[key], muted, fg))
            except Exception:  # noqa: BLE001
                logging.getLogger(__name__).debug('restyle: ignored', exc_info=True)
        self.setStyleSheet(
            'QWidget#shell\\.outline\\.host{background:%s;border-right:1px solid %s;}' % (bg, border)
            # mockup `.nh`: a small-caps muted "OUTLINE", not a bold heading
            + ('QLabel#shell\\.outline\\.title{color:%s;font-weight:600;font-size:11px;'
               'letter-spacing:0.6px;}' % muted)
            # the rail's expand and the tree's collapse are rounded buttons (mockup)
            + ('QToolButton#shell\\.outline\\.expand, QToolButton#shell\\.outline\\.collapse'
               '{color:%s;background:transparent;border:0;border-radius:6px;'
               'min-width:26px;max-width:26px;min-height:26px;max-height:26px;font-size:14px;}'
               'QToolButton#shell\\.outline\\.expand:hover, QToolButton#shell\\.outline\\.collapse:hover'
               '{background:%s;color:%s;}') % (muted, hover, fg)
            # mockup .rb.exp: 34 x 30, a hairline box, radius 8, 15 px
            + ('QToolButton#shell\\.outline\\.expand{border:1px solid %s;border-radius:8px;'
               'min-width:%dpx;max-width:%dpx;min-height:%dpx;max-height:%dpx;font-size:15px;padding:0;}'
               % (border, RAIL_BTN_W - 2, RAIL_BTN_W - 2, RAIL_EXP_H - 2, RAIL_EXP_H - 2))
            + css)
        self._ribbon.setStyleSheet(
            'QFrame#shell\\.outline\\.ribbon{background:%s;border-bottom:1px solid %s;}' % (bg, border)
            + 'QLabel{color:%s;font-weight:600;padding:0 4px;}' % muted
            + css)

    # ------------------------------------------------------------- internals
    def _setMode(self, mode: str, emit: bool) -> None:
        if mode not in I.NAV_MODES:
            raise ValueError('unknown outline mode: %r' % (mode,))
        if mode == self._mode:
            return
        if self._mode in ('tree', 'rail'):
            self._previous = self._mode
        self._mode = mode
        self._applyMode(emit)

    def _applyMode(self, emit: bool) -> None:
        mode = self._mode
        if mode == 'tree':
            self._stack.setCurrentWidget(self._treePage)
        elif mode == 'rail':
            self._stack.setCurrentWidget(self._railPage)
        self._grip.setVisible(mode == 'tree')
        self._placeGrip()
        self.layout().invalidate()
        self.layout().activate()
        if emit or self._mode != 'tree':
            self.setVisible(mode in ('tree', 'rail'))
            self._ribbon.setVisible(mode == 'ribbon')
        if emit:
            self.modeChanged.emit(mode)

    def _makeButton(self, parent, name, text, compact=False):
        b = QToolButton(parent)
        b.setObjectName(name)
        b.setText(text)
        b.setCheckable(True)
        b.setAutoRaise(True)
        # QSS id selector uses a shared role name; the real objectName is kept
        # for tests and settings (I-08).
        b.setProperty('shellRole', 'btn')
        if compact:
            # A 48 px rail cannot hold the bold group name on one line ("S...p"):
            # an icon over a small label, as the mockup's rail draws it.
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            b.setIconSize(QSize(18, 18))
            b.setFixedSize(RAIL_BTN_W, RAIL_BTN_H)
            b.setProperty('shellRole', 'railBtn')
        return b

    def _topItem(self, top: MenuItem):
        if self._tree is None:
            return None
        for i in range(self._tree.topLevelItemCount()):
            it = self._tree.topLevelItem(i)
            if it.type() == top.value:
                return it
        return None

    @staticmethod
    def _isPage(item) -> bool:
        return item.data(0, _NODE_KIND_ROLE) == NavigatorNodeKind.MENU_PAGE.value

    def _objectsBelow(self, pageItem) -> list:
        refs = []

        def walk(it):
            for i in range(it.childCount()):
                c = it.child(i)
                if c.data(0, _NODE_KIND_ROLE) == NavigatorNodeKind.RESULT_OBJECT.value:
                    ref = c.data(0, _RESULT_REF_ROLE)
                    if ref is not None:
                        refs.append(ref)
                walk(c)
        walk(pageItem)
        return refs

    def _rebuildRibbon(self) -> None:
        lay = self._ribbonLayout
        while lay.count():
            w = lay.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        self._pageButtons = {}
        pages = self.pages()
        for key, title, _top in GROUPS:
            lbl = QLabel(self.tr(title), self._ribbon)
            lbl.setObjectName('shell.outline.ribbonGroup.' + key)
            lay.addWidget(lbl)
            for k, item, text, enabled in pages:
                if k != key:
                    continue
                b = self._makeButton(None, 'shell.outline.ribbon.' + _slug(item), text)
                b.setEnabled(enabled)
                b.clicked.connect(lambda _=False, v=item.value: self._nav.setCurrentMenu(v))
                lay.addWidget(b)
                self._pageButtons[item.value] = b
        lay.addStretch(1)

    def _navConnections(self) -> None:
        self._nav.currentMenuChanged.connect(lambda *_: self._syncCurrent())
        if self._tree is not None:
            self._tree.itemChanged.connect(lambda *_: self._syncEnabled()); self._tree.currentItemChanged.connect(lambda *_: self._syncCurrent())

    def _syncCurrent(self) -> None:
        cur = _currentPage(self)
        for value, b in self._pageButtons.items():
            b.setChecked(value == cur)
        topOfCur = None
        for key, _t, top in GROUPS:
            item = self._topItem(top)
            if item is None:
                continue
            for i in range(item.childCount()):
                if item.child(i).type() == cur:
                    topOfCur = key
        for key, b in self._groupButtons.items():
            b.setChecked(key == topOfCur)

    def _syncEnabled(self) -> None:
        for _k, item, _text, enabled in self.pages():
            b = self._pageButtons.get(item.value)
            if b is not None:
                b.setEnabled(enabled)


# R11.26 (live check 2026-12-20; module tail, FF-H712): the rail and ribbon follow the outline's current row.
# They followed only ``currentMenuChanged``, which neither a Results object row nor a row the show-steps selects
# emits, so Solution stayed highlighted over an open Results page.
def _currentPage(host):
    """The page (MenuItem value) of the current outline row; for an object row, the page it is listed under."""
    item = host._tree.currentItem() if host._tree is not None else None
    while item is not None and not host._isPage(item):
        item = item.parent()
    return host._nav.currentMenu() if item is None else item.type()
