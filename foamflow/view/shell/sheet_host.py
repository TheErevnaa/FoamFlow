#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Settings sheet host (WP-13, plan §8 card, §0.3.1 sheet row, N-05, N-37).

`SheetHost` re-houses today's `_ui.formView` QStackedWidget (the SAME instance,
I-02; the pages inside are untouched) in a docked, floating or minimised sheet
on the left or right of the viewport. It is a plain child widget of whatever
`ShellFrame` parents it to (a floating sheet is a child QFrame over the
viewport, never a top-level window).

The host does not own the layout state. It reports user intent through
signals (`modeChanged`, `sideChanged`, `widthRequested`) and obeys the solver
through `applyRegions(regions)`; ShellFrame (WP-11) wires the two together.
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QSizePolicy, QTextEdit, QToolButton, QVBoxLayout, QWidget,
)
import logging
from foamflow.view.shell import interfaces as I
from foamflow.view.shell.viewport_chrome import qtGuard
from foamflow.view.theming.theme_manager import themeManager

#: Fallbacks when no theme is initialised (unit tests): dark-theme-like values.
_FALLBACK = {
    'bg.elevated': '#252a31', 'bg.base': '#1b1f24', 'border': '#3a414a',
    'border.subtle': '#2c323a',
    'text.primary': '#e6e9ee', 'text.muted': '#8d96a3', 'accent': '#4c9be8',
    'accent.hover': '#6bb0f0', 'bg.hover': '#303640',
}

GRIP_W = 6
HEADER_H = 40
DEFAULT_STANDARD_W = 360
FLOAT_MIN_H = 200
EDGE_T = 6
CORNER_T = 12


def _enumValue(e) -> int:
    """An enum's integer (PySide6 enums do not mix with `&`)."""
    return int(getattr(e, 'value', e))


def _tok(key: str) -> str:
    """Token colour as a hex string, with a fallback when no theme is loaded."""
    try:
        if themeManager.tokens() is not None:
            return themeManager.colorHex(key)
    except Exception:
        logging.getLogger(__name__).debug('_tok: ignored', exc_info=True)
    return _FALLBACK[key]


class _Body(QWidget):
    """Holds the hosted stack at full size WITHOUT a layout, so the stack's
    minimumSizeHint (the max over every page) cannot stop the sheet from being
    dragged down to the snap point (260)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('shell.sheet.body')
        self._stack = None
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)

    def setStack(self, stack):
        self._stack = stack
        self._fit()

    def minimumSizeHint(self):
        return QSize(0, 0)

    def sizeHint(self):
        return QSize(DEFAULT_STANDARD_W, 200)

    @qtGuard()
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        if self._stack is not None and self._stack.parent() is self:
            self._stack.setGeometry(0, 0, self.width(), self.height())


FLOAT_INSET = 6      # the corner radius (owner spec 2026-12-07: smooth_corners.RADIUS)


class _Grip(QWidget):
    """The width grip on the sheet's free edge (mockup `#sgrip`)."""

    pressed = Signal()
    dragged = Signal(int)       # signed horizontal delta in logical px since press
    released = Signal()
    doubleClicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('shell.sheet.grip')
        self.setCursor(Qt.CursorShape.SizeHorCursor)
        self.setToolTip(self.tr('Drag to change the width. Double-click to reset.'))
        self.setFixedWidth(GRIP_W)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self._startX = 0
        self._dragging = False
        self._hover = False
        self._snap = False

    def setSnap(self, snap: bool):
        if snap != self._snap:
            self._snap = snap
            self.update()

    def isDragging(self) -> bool:
        return self._dragging

    @qtGuard()
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._startX = event.globalPosition().toPoint().x()
            self.pressed.emit()
            event.accept()
        else:
            super().mousePressEvent(event)

    @qtGuard()
    def mouseMoveEvent(self, event):
        # A flag, not event.buttons(): synthetic moves carry no button state.
        if self._dragging:
            self.dragged.emit(event.globalPosition().toPoint().x() - self._startX)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    @qtGuard()
    def mouseReleaseEvent(self, event):
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            self.released.emit()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    @qtGuard()
    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            self.doubleClicked.emit()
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

    @qtGuard()
    def paintEvent(self, event):
        if not (self._hover or self._dragging):
            return
        painter = QPainter(self)
        colour = QColor(_tok('accent'))
        colour.setAlpha(255 if self._snap else 140)
        painter.fillRect(self.rect().adjusted(GRIP_W // 2 - 1, 0, -(GRIP_W // 2 - 1), 0), colour)


class _EdgeHandle(QWidget):
    """One invisible resize handle of the floating sheet (any edge/corner)."""

    pressed = Signal()
    dragged = Signal(int, int)   # dx, dy in logical px since press
    released = Signal()
    doubleClicked = Signal()

    _CURSORS = {
        'l': Qt.CursorShape.SizeHorCursor, 'r': Qt.CursorShape.SizeHorCursor,
        't': Qt.CursorShape.SizeVerCursor, 'b': Qt.CursorShape.SizeVerCursor,
        'tl': Qt.CursorShape.SizeFDiagCursor, 'br': Qt.CursorShape.SizeFDiagCursor,
        'tr': Qt.CursorShape.SizeBDiagCursor, 'bl': Qt.CursorShape.SizeBDiagCursor,
    }

    def __init__(self, edges, parent=None):
        super().__init__(parent)
        self.edges = edges
        self.setObjectName('shell.sheet.resize.' + edges)
        self.setCursor(self._CURSORS[edges])
        self._start = None

    @qtGuard()
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = event.globalPosition().toPoint()
            self.pressed.emit()
            event.accept()

    @qtGuard()
    def mouseMoveEvent(self, event):
        if self._start is not None:
            d = event.globalPosition().toPoint() - self._start
            self.dragged.emit(d.x(), d.y())
            event.accept()

    @qtGuard()
    def mouseReleaseEvent(self, event):
        if self._start is not None and event.button() == Qt.MouseButton.LeftButton:
            self._start = None
            self.released.emit()
            event.accept()

    @qtGuard()
    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = None
            self.doubleClicked.emit()
            event.accept()


class _Chip(QWidget):
    """The restore chip (mockup `#schip`): vertical text on the edge."""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('shell.sheet.chip')
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setToolTip(self.tr('Restore the settings sheet (Ctrl+\\)'))
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self._text = ''
        self._side = 'left'
        self._hover = False
        self.setAccessibleName(self.tr('Restore settings sheet'))

    def setText(self, text: str):
        self._text = text
        self.updateGeometry()
        self.update()

    def text(self) -> str:
        return self._text

    def setSide(self, side: str):
        self._side = side
        self._smoothCorners()
        self.update()

    def side(self) -> str:
        return self._side

    def maskRadii(self) -> tuple:
        """(top-left, top-right, bottom-right, bottom-left): the one 6 px
        corner on the free side, square against the window edge."""
        from foamflow.view.theming.smooth_corners import RADIUS
        return (0, RADIUS, RADIUS, 0) if self._side == 'left' else (RADIUS, 0, 0, RADIUS)

    @staticmethod
    def borderColour() -> QColor:
        return QColor(_tok('border'))

    def _smoothCorners(self) -> None:
        from foamflow.view.theming import smooth_corners
        smooth_corners.smooth(self, radii=lambda w: w.maskRadii(), fill=self.borderColour,
                              fringe=False)   # the border ends hard on the mask edge (point 4)

    def sizeHint(self):
        fm = QFontMetrics(self._font())
        return QSize(fm.height() + 16, fm.horizontalAdvance(self._text) + 16)

    def _font(self):
        font = QFont(self.font())
        font.setBold(True)
        return font

    @qtGuard()
    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    @qtGuard()
    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit()
            event.accept()
        else:
            super().keyPressEvent(event)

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

    @qtGuard()
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Owner spec 2026-12-07 points 3 and 4: the tab fills its rectangle
        # square; smooth_corners cuts the one 6 px corner on its free side
        # and blends that fringe from the border colour; the border is the
        # mask's own edge pixels, painted without anti-aliasing, and none on
        # the side that stands against the window edge.
        from foamflow.view.theming import smooth_corners
        painter.fillRect(self.rect(), QColor(_tok('bg.elevated')))
        edge = smooth_corners.edge_pixels(self.width(), self.height(), self.maskRadii(),
                                          'l' if self._side == 'left' else 'r')
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setClipRegion(edge)
        painter.fillRect(self.rect(), self.borderColour())
        painter.restore()
        painter.setPen(QColor(_tok('accent' if self._hover or self.hasFocus() else 'text.primary')))
        painter.setFont(self._font())
        painter.translate(self.width() / 2.0, self.height() / 2.0)
        # Left chip reads bottom-to-top, right chip top-to-bottom (mockup).
        painter.rotate(-90 if self._side == 'left' else 90)
        fm = painter.fontMetrics()
        painter.drawText(QPoint(-fm.horizontalAdvance(self._text) // 2, fm.ascent() // 2 - 1), self._text)


class SheetHost(QWidget):
    """Docked / floating / minimised host of the settings sheet."""

    modeChanged = Signal(str)       # 'docked' | 'float' | 'min'
    sideChanged = Signal(str)       # 'left' | 'right'
    widthRequested = Signal(int)    # requested width in logical px (never < 260 while dragging)
    heightRequested = Signal(int)   # float mode only: requested height (>= 200, clamped)
    heightReset = Signal()          # float mode only: back to the automatic height (double-click)
    geometryRequested = Signal(QRect)   # float mode only: new rect in parent coordinates

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('shell.sheet')
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._mode = 'docked'
        self._prevMode = 'docked'
        self._side = 'left'
        self._title = ''
        self._group = ''
        self._standardW = DEFAULT_STANDARD_W
        self._lastWidth = DEFAULT_STANDARD_W
        self._dragStartW = 0
        self._dragRaw = 0
        self._stack = None
        self._stackOrigParent = None
        self._stackOrigMinW = 0
        self._savedFocus = None
        self._shadow = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._header = QFrame(self)
        self._header.setObjectName('shell.sheet.header')
        self._header.setFixedHeight(HEADER_H)
        head = QHBoxLayout(self._header)
        head.setContentsMargins(14, 0, 6, 0)
        head.setSpacing(4)
        self._titleLabel = QLabel(self._header)
        self._titleLabel.setObjectName('shell.sheet.title')
        self._groupLabel = QLabel(self._header)
        self._groupLabel.setObjectName('shell.sheet.group')
        self._pinButton = self._makeButton('shell.sheet.pin', '◉', checkable=True)
        self._swapButton = self._makeButton('shell.sheet.swap', '⇄')
        self._minButton = self._makeButton('shell.sheet.minimise', '—')
        head.addWidget(self._titleLabel)
        head.addWidget(self._groupLabel)
        head.addStretch(1)
        head.addWidget(self._pinButton)
        head.addWidget(self._swapButton)
        head.addWidget(self._minButton)
        self._titleLabel.setMinimumWidth(0)
        self._groupLabel.setMinimumWidth(0)
        root.addWidget(self._header)

        self._body = _Body(self)
        root.addWidget(self._body, 1)

        self._grip = _Grip(self)
        self._bounds = None             # QRect: the viewport (regions.vp) or the parent rect
        self._resizeStart = QRect()
        self._handles = []
        for edges in ('l', 'r', 't', 'b', 'tl', 'tr', 'bl', 'br'):
            handle = _EdgeHandle(edges, self)
            handle.pressed.connect(self._onEdgePressed)
            handle.dragged.connect(lambda dx, dy, h=handle: self._onEdgeDragged(h.edges, dx, dy))
            handle.doubleClicked.connect(lambda h=handle: self._onEdgeReset(h.edges))
            handle.hide()
            self._handles.append(handle)
        self._chip = _Chip()

        self._pinButton.clicked.connect(self._onPin)
        self._swapButton.clicked.connect(self._onSwap)
        self._minButton.clicked.connect(self._onMinimise)
        self._chip.clicked.connect(self.toggleMinimised)
        self._grip.pressed.connect(self._onGripPressed)
        self._grip.dragged.connect(self._onGripDragged)
        self._grip.released.connect(self._onGripReleased)
        self._grip.doubleClicked.connect(self._onGripReset)

        try:
            themeManager.themeChanged.connect(self._restyle)
        except Exception:
            logging.getLogger(__name__).debug('__init__: ignored', exc_info=True)
        self._restyle()
        self._syncChrome()

    # ------------------------------------------------------------- building
    def _makeButton(self, name, text, checkable=False):
        button = QToolButton(self._header)
        button.setObjectName(name)
        button.setText(text)
        button.setCheckable(checkable)
        button.setAutoRaise(True)
        button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        button.setFixedSize(26, 26)
        return button

    def _restyle(self, *_):
        text, muted = _tok('text.primary'), _tok('text.muted')
        # B1-from-LA: the sheet edge and the header underline are hairlines
        border, elevated, hover = _tok('border.subtle'), _tok('bg.elevated'), _tok('bg.hover')
        accent = _tok('accent')
        from foamflow.view.shell.metrics import RADIUS_CONTROL, panelRadius
        radius = panelRadius(self._mode == 'float')
        if self._side == 'left':
            edge = 'border-right: 1px solid %s;' % border
        else:
            edge = 'border-left: 1px solid %s;' % border
        if self._mode == 'float':
            # owner spec 2026-12-07 point 4: no edge line or ring round a
            # floating panel; point 3: it fills square (radius 0), the
            # corners are cut by smooth_corners
            edge = 'border: 0;'
            radius = 0
        self.setStyleSheet(
            'QWidget[objectName="shell.sheet"] { background: %(bg)s; %(edge)s border-radius: %(radius)dpx; }'
            'QFrame[objectName="shell.sheet.header"] { background: transparent; border: 0; '
            'border-bottom: 1px solid %(border)s; }'
            # F-05: the theme's UI face, scaled (metrics.TITLE_SCALE), not a fixed face and size
            'QLabel[objectName="shell.sheet.title"] { color: %(text)s; font-size: %(title).1fpt; font-weight: 600; }'
            'QLabel[objectName="shell.sheet.group"] { color: %(muted)s; font-size: 11.5px; margin-left: 6px; }'
            'QFrame[objectName="shell.sheet.header"] QToolButton { color: %(muted)s; border: 0; border-radius: %(ctl)dpx; }'
            'QFrame[objectName="shell.sheet.header"] QToolButton:hover { background: %(hover)s; color: %(text)s; }'
            'QFrame[objectName="shell.sheet.header"] QToolButton:checked { color: %(accent)s; background: transparent; }'
            # mockup .pin: 24 px, the PIN svg at 13 px
            'QToolButton[objectName="shell.sheet.pin"] { min-width: 24px; max-width: 24px;'
            ' min-height: 24px; max-height: 24px; padding: 0; qproperty-iconSize: 13px 13px; }'
            # one surface: the page paints the sheet's colour, not a grey frame
            'QStackedWidget#formView, QStackedWidget#formView > QScrollArea,'
            ' QStackedWidget#formView > QScrollArea > QWidget#qt_scrollarea_viewport,'
            ' QStackedWidget#formView > QScrollArea > QWidget > QWidget'
            ' { background: %(bg)s; border: 0; }'
            % dict(bg=elevated, edge=edge, radius=radius, border=border, text=text,
                   muted=muted, hover=hover, accent=accent, title=self._titlePt(),
                   ctl=RADIUS_CONTROL))
        self._chip._smoothCorners()
        self._chip.update()
        # floating over the native canvas the sheet is native: one smooth 6 px
        # corner (smooth_corners), square fill, no ring (owner spec 2026-12-07)
        from foamflow.view.shell.backdrop import smoothRoundedEdges
        smoothRoundedEdges(self, lambda w: panelRadius(w._mode == 'float'), fill='bg.elevated')
        # mockup `.pin`: a pin glyph, muted; `.pin.on`: the same in the accent
        # (the same PIN polygon the toolbox draws)
        try:
            from foamflow.view.shell.viewport_chrome import _pinIcon
            self._pinButton.setIcon(_pinIcon())
            self._pinButton.setText('')
            self._pinButton.setFixedSize(24, 24)
        except Exception:  # noqa: BLE001
            logging.getLogger(__name__).debug('_restyle: ignored', exc_info=True)

    def _titlePt(self) -> float:
        """F-05: the title size from the theme: the UI font the window has
        (the theme's sheet sets it), scaled by metrics.TITLE_SCALE."""
        from foamflow.view.shell.metrics import TITLE_SCALE
        source = self.parentWidget() or self
        font = source.font()
        pt = font.pointSizeF()
        if pt <= 0:                        # a pixel-sized font: 96 dpi points
            pt = font.pixelSize() * 72.0 / 96.0
        return round(max(6.0, pt) * TITLE_SCALE, 1)

    def _ringColours(self, _w=None):
        """F-03: a floating sheet's edge: the shadow colour outside, the
        border line inside; none when docked (square, its one side line)."""
        # owner spec 2026-12-07 point 4: no ring and no edge line
        return ()

    @staticmethod
    def _shadowColour() -> QColor:
        colour = QColor(_tok('bg.base')).darker(300)
        colour.setAlpha(170)
        return colour

    # ----------------------------------------------------------- the stack
    def hostStack(self, stack) -> None:
        """Re-parent the SAME QStackedWidget instance into the body (I-02).
        Keyboard focus and the in-progress text of a focused line edit inside
        it survive: the widgets are not recreated, and focus is handed back
        after the re-parent."""
        if stack is self._stack:
            return
        if self._stack is not None:
            self.releaseStack()
        focus = self._focusInside(stack)
        state = self._captureEdit(focus)
        self._stack = stack
        self._stackOrigParent = stack.parentWidget()
        self._stackOrigMinW = stack.minimumWidth()
        # The 340 floor of today's formView must not stop the sheet at 260.
        stack.setMinimumWidth(0)
        if stack.testAttribute(Qt.WidgetAttribute.WA_NativeWindow):
            # The VTK canvas makes the stack native.  Reparented under an ALIEN
            # body its HWND stays a Win32 child of the sheet: the form drew 40px
            # high, over the header, with a stale copy of its button row left
            # underneath.  The body gets its own HWND first.
            self._body.winId()
        stack.setParent(self._body)
        self._body.setStack(stack)
        stack.show()
        self._restoreFocus(focus, state)

    def releaseStack(self):
        """Give the stack back to its original parent (Classic fallback).
        Returns the stack. The caller re-inserts it into its splitter."""
        stack = self._stack
        if stack is None:
            return None
        focus = self._focusInside(stack)
        state = self._captureEdit(focus)
        self._body.setStack(None)
        stack.setMinimumWidth(self._stackOrigMinW)
        stack.setParent(self._stackOrigParent)
        self._stack = None
        self._restoreFocus(focus, state)
        return stack

    def stack(self):
        return self._stack

    @staticmethod
    def _focusInside(stack):
        focus = QApplication.focusWidget()
        if focus is not None and (focus is stack or stack.isAncestorOf(focus)):
            return focus
        return None

    @staticmethod
    def _captureEdit(widget):
        if isinstance(widget, QLineEdit):
            return (widget.cursorPosition(), widget.selectionStart(), len(widget.selectedText()))
        return None

    @staticmethod
    def _restoreFocus(widget, state):
        if widget is None:
            return
        widget.setFocus(Qt.FocusReason.OtherFocusReason)
        if state is not None and isinstance(widget, QLineEdit):
            pos, start, length = state
            if length and start >= 0:
                widget.setSelection(start, length)
            else:
                widget.setCursorPosition(pos)

    # --------------------------------------------------------------- state
    def mode(self) -> str:
        return self._mode

    def side(self) -> str:
        return self._side

    def lastWidth(self) -> int:
        """Last open width (>= 260); restored when the sheet leaves 'min'."""
        return self._lastWidth

    def standardWidth(self) -> int:
        return self._standardW

    def setStandardWidth(self, width: int) -> None:
        """The layout's standard width (§0.3.1); double-click on the grip
        requests it."""
        self._standardW = max(I.SNAP_SHEET, int(width))

    def setMode(self, mode: str) -> None:
        if mode not in I.SHEET_MODES:
            raise ValueError('sheet mode must be one of %s, got %r' % (I.SHEET_MODES, mode))
        if mode == self._mode:
            return
        focus = self._focusInside(self._stack) if self._stack is not None else None
        state = self._captureEdit(focus)
        if mode == 'min':
            self._savedFocus = (focus, state)
        wasMin = self._mode == 'min'
        if not wasMin:
            self._prevMode = self._mode
        self._mode = mode
        self._syncChrome()
        self.modeChanged.emit(mode)
        if mode == 'min':
            self.hide()
        elif wasMin:
            self.show()
            if self._savedFocus is not None:
                focus, state = self._savedFocus
                self._savedFocus = None
                self._restoreFocus(focus, state)

    def setSide(self, side: str) -> None:
        if side not in I.SHEET_SIDES:
            raise ValueError('sheet side must be one of %s, got %r' % (I.SHEET_SIDES, side))
        if side == self._side:
            return
        self._side = side
        self._syncChrome()
        self.sideChanged.emit(side)

    def toggleMinimised(self) -> None:
        """Ctrl+\\ (WP-17 binds the key) and the chip. Restoring returns the
        previous mode at the last open width."""
        if self._mode == 'min':
            self.setMode(self._prevMode if self._prevMode in ('docked', 'float') else 'docked')
            self.widthRequested.emit(self._lastWidth)
        else:
            self.setMode('min')

    def setTitle(self, title: str, group: str = '') -> None:
        self._title = title
        self._group = group
        self._titleLabel.setText(title)
        self._groupLabel.setText(group)
        self._groupLabel.setVisible(bool(group))
        self._chip.setText('▸ ' + title)
        self._chip.resize(self._chip.sizeHint())

    def title(self) -> str:
        return self._title

    def group(self) -> str:
        return self._group

    def chipWidget(self) -> QWidget:
        """The restore chip (SCHIP). ShellFrame places it (or call
        `applyRegions`, which does)."""
        return self._chip

    # --------------------------------------------------------- appearance
    def _syncChrome(self):
        floating = self._mode == 'float'
        self._pinButton.blockSignals(True)
        self._pinButton.setChecked(not floating)
        self._pinButton.blockSignals(False)
        self._pinButton.setToolTip(
            self.tr('Pin: dock the sheet') if floating
            else self.tr('Unpin: let the sheet float over the model'))
        self._swapButton.setToolTip(self.tr('Move to the other side'))
        self._minButton.setToolTip(self.tr('Minimise (Ctrl+\\)'))
        # A graphics effect cannot render a native window: over the VTK canvas
        # the sheet and its children are native, and the shadow left the
        # header unpainted and stale page content (a second button row) on
        # screen. The float border alone outlines the sheet there.
        native = self.testAttribute(Qt.WidgetAttribute.WA_NativeWindow) or any(
            w.testAttribute(Qt.WidgetAttribute.WA_NativeWindow)
            for w in self.findChildren(QWidget))
        # owner spec 2026-12-07 point 4: no shadow round a floating panel
        del native
        if self._shadow is not None:
            self.setGraphicsEffect(None)   # deletes the effect
            self._shadow = None
        # floating: the page stops short of the rounded corners, which only the
        # sheet's own panel can draw smoothly (a child is cut by the 1-bit mask)
        # F-03: and stops short of the ring, so no child covers the edge
        from foamflow.view.shell.metrics import RING_W
        ring = RING_W if floating else 0
        self.layout().setContentsMargins(ring, ring, ring, FLOAT_INSET if floating else 0)
        self._chip.setSide(self._side)
        self._restyle()
        self._placeGrip()

    def contentHeight(self, page=None) -> int:
        """F-01: the height a floating sheet needs to show `page` (default:
        the current page) without scrolling: header, the page's own height
        and the float inset. A page in a scroll area reports its inner
        widget's height; a list or tree that would stretch adds the rows it
        cannot show. 0 when nothing is hosted."""
        stack = self._stack
        if page is None:
            page = stack.currentWidget() if stack is not None else None
        if page is None:
            return 0
        from PySide6.QtWidgets import QAbstractItemView
        inner = page.widget() if hasattr(page, 'widget') and callable(page.widget) else None
        body = inner if inner is not None else page
        height = max(body.sizeHint().height(), body.minimumSizeHint().height())
        if inner is not None:
            height += 2 * page.frameWidth()
        for view in body.findChildren(QAbstractItemView):
            policy = view.sizePolicy().verticalPolicy()
            if not view.isVisibleTo(body) or \
                    not _enumValue(policy) & _enumValue(QSizePolicy.PolicyFlag.ExpandFlag):
                continue
            want = view.viewportSizeHint().height() + 2 * view.frameWidth()
            if view.horizontalScrollBar().isVisibleTo(view):
                want += view.horizontalScrollBar().sizeHint().height()
            height += max(0, want - view.sizeHint().height())
        return int(height + HEADER_H + FLOAT_INSET + 2)

    def hasShadow(self) -> bool:
        return self._shadow is not None

    def shadowEffect(self):
        return self._shadow

    def _placeGrip(self):
        # The grip straddles the free edge (mockup: -3px outside the box).
        x = self.width() - GRIP_W + GRIP_W // 2 if self._side == 'left' else -(GRIP_W // 2)
        x = min(max(x, -GRIP_W), self.width())
        self._grip.setGeometry(x, 0, GRIP_W, self.height())
        floating = self._mode == 'float'
        self._grip.setVisible(not floating)
        if not floating:
            self._grip.raise_()
        w, h, e, c = self.width(), self.height(), EDGE_T, CORNER_T
        rects = {
            'l': (0, c, e, h - 2 * c), 'r': (w - e, c, e, h - 2 * c),
            't': (c, 0, w - 2 * c, e), 'b': (c, h - e, w - 2 * c, e),
            'tl': (0, 0, c, c), 'tr': (w - c, 0, c, c),
            'bl': (0, h - c, c, c), 'br': (w - c, h - c, c, c),
        }
        for handle in self._handles:
            handle.setGeometry(*rects[handle.edges])
            # the floating sheet is anchored at the top margin (it is not moved,
            # F-04): its height is changed from the bottom edge only
            handle.setVisible(floating and 't' not in handle.edges)
            if floating:
                handle.raise_()

    @qtGuard()
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._placeGrip()

    # ------------------------------------------------------------- buttons
    def _onPin(self):
        if self._mode == 'min':
            return
        self.setMode('docked' if self._mode == 'float' else 'float')

    def _onSwap(self):
        self.setSide('right' if self._side == 'left' else 'left')

    def _onMinimise(self):
        if self._mode != 'min':
            self.setMode('min')

    # ------------------------------------------------- float edge resizing
    def _boundsRect(self):
        if self._bounds is not None and not self._bounds.isEmpty():
            return self._bounds
        parent = self.parentWidget()
        return parent.rect() if parent is not None else self.geometry()

    def _onEdgePressed(self):
        self._resizeStart = self.geometry()

    def _onEdgeDragged(self, edges, dx, dy):
        """Resize the floating sheet from any edge or corner. The dragged
        edge is clamped to the viewport and the size to 260 x 200; the
        opposite edge never moves."""
        if self._mode != 'float':
            return
        b, g = self._boundsRect(), self._resizeStart
        x0, y0 = g.left(), g.top()
        x1, y1 = x0 + g.width(), y0 + g.height()
        if 'l' in edges:
            x0 = max(b.left(), min(x0 + dx, x1 - I.SNAP_SHEET))
        if 'r' in edges:
            x1 = min(b.left() + b.width(), max(x1 + dx, x0 + I.SNAP_SHEET))
        if 't' in edges:
            y0 = max(b.top(), min(y0 + dy, y1 - FLOAT_MIN_H))
        if 'b' in edges:
            y1 = min(b.top() + b.height(), max(y1 + dy, y0 + FLOAT_MIN_H))
        rect = QRect(x0, y0, x1 - x0, y1 - y0)
        if rect == self.geometry():
            return
        wChanged, hChanged = rect.width() != self.width(), rect.height() != self.height()
        self.setGeometry(rect)
        if rect.width() >= I.SNAP_SHEET:
            self._lastWidth = rect.width()
        self.geometryRequested.emit(rect)
        if wChanged:
            self.widthRequested.emit(rect.width())
        if hChanged:
            self.heightRequested.emit(rect.height())

    def _onEdgeReset(self, edges):
        """Double-click on an edge: the bottom returns the height to automatic,
        a side returns the standard width."""
        if self._mode != 'float':
            return
        if 'b' in edges or 't' in edges:
            self.heightReset.emit()
        else:
            self._onGripReset()

    # ---------------------------------------------------------------- grip
    def _onGripPressed(self):
        self._dragStartW = self.width()
        self._dragRaw = self._dragStartW

    def _onGripDragged(self, dx: int):
        raw = self._dragStartW + (dx if self._side == 'left' else -dx)
        self._dragRaw = raw
        self._grip.setSnap(raw < I.SNAP_SHEET)
        # Stop at the snap point while dragging; release decides (below ->
        # chip). Emitting < 260 mid-drag would let the solver hide the grip
        # under the pointer.
        width = max(I.SNAP_SHEET, int(raw))
        if raw >= I.SNAP_SHEET:
            self._lastWidth = int(raw)     # a snap-bound drag never becomes the restore width
        self.widthRequested.emit(width)

    def _onGripReleased(self):
        snap = self._dragRaw < I.SNAP_SHEET
        self._grip.setSnap(False)
        if snap:
            self.setMode('min')

    def _onGripReset(self):
        self._lastWidth = self._standardW
        self.widthRequested.emit(self._standardW)

    # -------------------------------------------------------------- solver
    def applyRegions(self, regions: I.Regions) -> None:
        """Place the sheet at `regions.sheet` and the chip at `regions.schip`.
        A request the solver laid out minimised (`'sheet' in
        regions.minimised`) puts the host into 'min' (snap, §0.3.1)."""
        if 'sheet' in regions.minimised and self._mode != 'min':
            self.setMode('min')
        rect = regions.sheet
        if not regions.vp.isEmpty():
            self._bounds = QRect(regions.vp.x, regions.vp.y, regions.vp.w, regions.vp.h)
        if self._mode == 'min' or rect.isEmpty():
            self.hide()
        else:
            if rect.w >= I.SNAP_SHEET:
                self._lastWidth = rect.w
            self.setGeometry(rect.x, rect.y, rect.w, rect.h)
            self.show()
            self.raise_()
        chip = self._chip
        parent = self.parentWidget()
        if parent is not None and chip.parentWidget() is not parent:
            chip.setParent(parent)
        chipRect = regions.schip
        if self._mode == 'min' and not chipRect.isEmpty():
            # the chip is as long as its title, so a long page name is not cut
            chip.setGeometry(chipRect.x, chipRect.y, chipRect.w,
                             max(chipRect.h, chip.sizeHint().height()))
            chip.show()
            chip.raise_()
        else:
            chip.hide()


def _tinted(name: str, colour: str, size: int = 15):
    """An ionicon recoloured to one flat colour (a pin that follows the theme)."""
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QPainter, QPixmap
    from foamflow.view.theming.icons import themedIcon
    src = themedIcon(name).pixmap(QSize(size, size))
    out = QPixmap(src.size())
    out.setDevicePixelRatio(src.devicePixelRatio())
    out.fill(QColor(0, 0, 0, 0))
    p = QPainter(out)
    p.drawPixmap(0, 0, src)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    p.fillRect(out.rect(), QColor(colour))
    p.end()
    return out

