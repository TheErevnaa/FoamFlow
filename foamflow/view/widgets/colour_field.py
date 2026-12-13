#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""UI2 PKG-09 (UI-E-004): the one colour input of the GUI.

* ``ColourSwatch`` - a button filled with the colour; a click opens the palette.
* ``HexEdit`` - a ``#rrggbb`` (``#aarrggbb`` with alpha) box that outlines bad
  input in the theme's danger colour while you type.
* ``ColourField`` - swatch + hex box side by side (about 150 px, fits the 420 px
  panel); signal ``colourChanged(QColor)``; ``colour()`` / ``setColour()`` /
  ``setAlphaEnabled()``.
* ``PalettePopup`` / ``openPalette`` - the popup with Theme, Recent and Standard
  colours, a hex box and "More colours..." (QColorDialog, alpha when enabled).
  Every colour site calls ``openPalette`` (the only place that opens a
  QColorDialog), so there is one palette and one "Recent" list (per process,
  at most 8 entries, newest first).

Everything around the data colour (border, disabled look, error outline,
popup frame) comes from theme tokens and follows a live theme switch.
"""
from __future__ import annotations

import re
from typing import Callable, List, Optional

from PySide6.QtCore import QEvent, QObject, QPoint, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QColorDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QToolButton, QVBoxLayout, QWidget)
import logging

logger = logging.getLogger(__name__)

HEX_PATTERN = r'#[0-9a-fA-F]{6}'
_HEX_RE = re.compile(r'^#[0-9a-fA-F]{6}$')
_HEXA_RE = re.compile(r'^#[0-9a-fA-F]{8}$')

MAX_RECENT = 8
COLUMNS = 8
# data colours (what the user may paint with), not theme chrome
STANDARD = ('#000000', '#404040', '#808080', '#bfbfbf', '#ffffff', '#d62728', '#ff7f0e',
            '#f2c200', '#2ca02c', '#17becf', '#1f77b4', '#9467bd', '#e377c2', '#8c564b')
# (label, token) for the Theme row
THEME_TOKENS = (('Background', 'bg.base'), ('Panel', 'bg.elevated'), ('Text', 'text.primary'),
                ('Muted text', 'text.muted'), ('Border', 'border'), ('Accent', 'accent'),
                ('Success', 'status.success.text'), ('Warning', 'status.warning.text'),
                ('Danger', 'status.danger.text'), ('Chart background', 'chart.bg'),
                ('Chart foreground', 'chart.fg'), ('Chart grid', 'chart.grid'))

_recent: List[QColor] = []


# --------------------------------------------------------------------------- #
# theme helpers (re-exported by results.graphics.colormap_colour_field)
# --------------------------------------------------------------------------- #
def tokenHex(key: str, fallback: str = '') -> str:
    """The theme colour for ``key`` (the light theme's before a theme is
    applied, LOOK-10); ``fallback`` only for a key the theme does not have."""
    from foamflow.view.theming.colors import tokenHex as themeHex
    try:
        return themeHex(key)
    except KeyError:
        logger.debug('colour token %r unknown', key, exc_info=True)
        return fallback


def connectThemeChanged(owner: QObject) -> None:
    """Call ``owner._onThemeChanged`` on a live theme switch (a bound QObject
    method, so Qt drops the connection when ``owner`` dies)."""
    try:
        from foamflow.view.theming.theme_manager import themeManager
        themeManager.themeChanged.connect(owner._onThemeChanged)
    except Exception as exc:                                          # noqa: BLE001
        logger.debug('theme manager unavailable: %s', exc)


def cssColour(colour: QColor) -> str:
    """A stylesheet colour that keeps the alpha channel."""
    if colour.alpha() >= 255:
        return colour.name()
    r, g, b, a = colour.getRgb()
    return f'rgba({r}, {g}, {b}, {a})'


def swatchStyleSheet(colour: QColor) -> str:
    """Style of a colour swatch: the data colour fills it; the border and the
    disabled look are theme tokens (never a stale literal)."""
    text = '#000000' if colour.lightnessF() > 0.5 else '#ffffff'
    border = tokenHex('border')
    off_bg = tokenHex('bg.elevated')
    off_fg = tokenHex('text.disabled')
    return (f'QPushButton {{ background-color: {cssColour(colour)}; color: {text}; '
            f'border: 1px solid {border}; }}'
            f'QPushButton:disabled {{ background-color: {off_bg}; color: {off_fg}; }}')


def parseColour(text: str, alpha: bool = False) -> Optional[QColor]:
    """``#rrggbb`` (or ``#aarrggbb`` when ``alpha``) -> QColor, else None."""
    text = (text or '').strip()
    if _HEX_RE.match(text) or (alpha and _HEXA_RE.match(text)):
        colour = QColor(text)
        return colour if colour.isValid() else None
    return None


def colourText(colour: QColor, alpha: bool = False) -> str:
    """The hex text of ``colour`` (``#aarrggbb`` only when alpha is on and used)."""
    if alpha and colour.alpha() < 255:
        return colour.name(QColor.NameFormat.HexArgb)
    return colour.name()


# --------------------------------------------------------------------------- #
# recent colours
# --------------------------------------------------------------------------- #
def recentColours() -> List[QColor]:
    return [QColor(c) for c in _recent]


def rememberColour(colour) -> None:
    """Put ``colour`` first in the per-process Recent list (no duplicates, 8 max)."""
    colour = QColor(colour)
    if not colour.isValid():
        return
    _recent[:] = [c for c in _recent if c != colour]
    _recent.insert(0, colour)
    del _recent[MAX_RECENT:]


def clearRecent() -> None:
    del _recent[:]


def themeColours() -> List[tuple]:
    """``[(label, QColor)]`` for the Theme row, read from the live tokens."""
    out = []
    for label, key in THEME_TOKENS:
        hexValue = tokenHex(key)
        colour = QColor(hexValue)
        if hexValue and colour.isValid():
            out.append((label, colour))
    return out


def _chipPixmap(colour: QColor, size: int = 20) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    if colour.alpha() < 255:                       # checkerboard under transparency
        for i in range(0, size, 5):
            for j in range(0, size, 5):
                p.fillRect(i, j, 5, 5, QColor(190, 190, 190) if (i // 5 + j // 5) % 2
                           else QColor(255, 255, 255))
    p.fillRect(0, 0, size, size, colour)
    p.setPen(QColor(tokenHex('border')))
    p.drawRect(0, 0, size - 1, size - 1)
    p.end()
    return pm


# --------------------------------------------------------------------------- #
# the hex box
# --------------------------------------------------------------------------- #
class HexEdit(QLineEdit):
    """A ``#rrggbb`` box; bad text gets a theme-token error outline as you type."""

    def __init__(self, parent=None, alpha: bool = False):
        super().__init__(parent)
        self._alpha = alpha
        self.setMaximumWidth(84 if not alpha else 96)
        self.setPlaceholderText('#aarrggbb' if alpha else '#rrggbb')
        self.setMaxLength(9 if alpha else 7)
        self._retip()
        self.textChanged.connect(self._restyle)
        connectThemeChanged(self)
        self._restyle()

    def _retip(self):
        self.setToolTip(self.tr('Colour as #aarrggbb (eight hexadecimal digits)') if self._alpha
                        else self.tr('Colour as #rrggbb (six hexadecimal digits)'))

    def setAlphaEnabled(self, on: bool) -> None:
        self._alpha = bool(on)
        self.setMaximumWidth(96 if on else 84)
        self.setMaxLength(9 if on else 7)
        self.setPlaceholderText('#aarrggbb' if on else '#rrggbb')
        self._retip()
        self._restyle()

    def alphaEnabled(self) -> bool:
        return self._alpha

    def parsed(self) -> Optional[QColor]:
        return parseColour(self.text(), self._alpha)

    def isValidColour(self) -> bool:
        return self.parsed() is not None

    def hasAcceptableInput(self) -> bool:                      # noqa: N802 (Qt name)
        return self.isValidColour()

    def _restyle(self, *_):
        bad = bool(self.text()) and not self.isValidColour()
        self.setProperty('invalid', bad)
        self.setStyleSheet(
            f'QLineEdit {{ border: 1px solid {tokenHex("status.danger.text")}; }}'
            if bad else '')

    def _onThemeChanged(self, *_):
        self._restyle()


# --------------------------------------------------------------------------- #
# the palette popup
# --------------------------------------------------------------------------- #
class PalettePopup(QFrame):
    """Theme / Recent / Standard colours, a hex box, "More colours...".

    Non-blocking: ``picked(QColor)`` is emitted once, then the popup closes.
    """

    picked = Signal(QColor)

    def __init__(self, current, alpha: bool = False, parent=None, title: str = ''):
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName('colourPalettePopup')
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self._alpha = alpha
        self._title = title
        self._current = QColor(current) if QColor(current).isValid() else QColor('#ffffff')
        self._done = False
        self._paint()
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(4)
        self.themeChips = self._section(
            root, 'themeSection', self.tr('Theme'),
            [(label, c) for label, c in themeColours()])
        self.recentChips = self._section(
            root, 'recentSection', self.tr('Recent'),
            [(colourText(c, alpha), c) for c in recentColours()])
        self.standardChips = self._section(
            root, 'standardSection', self.tr('Standard'),
            [(c, QColor(c)) for c in STANDARD]
            + ([(self.tr('Transparent'), QColor(0, 0, 0, 0))] if alpha else []))
        self.hex = HexEdit(self, alpha=alpha)
        self.hex.setObjectName('colourPopupHex')
        self.hex.setText(colourText(self._current, alpha))
        self.hex.setMaximumWidth(120)
        self.hex.returnPressed.connect(self._fromHex)
        root.addWidget(self.hex)
        self.more = QPushButton(self.tr('More colours...'))
        self.more.setObjectName('colourPopupMore')
        self.more.clicked.connect(self._moreColours)
        root.addWidget(self.more)
        connectThemeChanged(self)

    def _paint(self):
        self.setStyleSheet(
            f'QFrame#colourPalettePopup {{ background: {tokenHex("bg.elevated")};'
            f' border: 1px solid {tokenHex("border")}; }}'
            f'QFrame#colourPalettePopup QLabel {{ color: {tokenHex("text.muted")}; }}')

    def _onThemeChanged(self, *_):
        self._paint()

    def _section(self, root, name, title, entries):
        label = QLabel(title)
        label.setObjectName(name + 'Title')
        root.addWidget(label)
        holder = QWidget()
        holder.setObjectName(name)
        grid = QGridLayout(holder)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(3)
        chips = []
        for i, (tip, colour) in enumerate(entries):
            chip = QToolButton()
            chip.setAutoRaise(True)
            chip.setIcon(QIcon(_chipPixmap(colour)))
            chip.setIconSize(QSize(20, 20))
            chip.setToolTip(f'{tip}  {colourText(colour, True)}'
                            if tip != colourText(colour, True) else tip)
            chip.setProperty('colourHex', colourText(colour, True))
            chip.clicked.connect(lambda _=False, c=QColor(colour): self._choose(c))
            grid.addWidget(chip, i // COLUMNS, i % COLUMNS)
            chips.append(chip)
        if not entries:
            empty = QLabel(self.tr('(none yet)'))
            empty.setObjectName(name + 'Empty')
            grid.addWidget(empty, 0, 0)
        root.addWidget(holder)
        return chips

    def _fromHex(self):
        colour = self.hex.parsed()
        if colour is not None:
            self._choose(colour)

    def _choose(self, colour: QColor):
        if self._done:
            return
        self._done = True
        colour = QColor(colour)
        if not self._alpha:
            colour.setAlpha(255)
        rememberColour(colour)
        self.picked.emit(colour)
        self.close()

    def _moreColours(self):
        parent = self.parentWidget()
        self.hide()
        title = self._title or self.tr('Colour')
        if self._alpha:
            colour = QColorDialog.getColor(self._current, parent, title,
                                           QColorDialog.ColorDialogOption.ShowAlphaChannel)
        else:
            colour = QColorDialog.getColor(self._current, parent, title)
        if colour.isValid():
            self._choose(colour)
        else:
            self._done = True
            self.close()


def openPalette(anchor: QWidget, current, callback: Callable[[QColor], None],
                alpha: bool = False, title: str = '') -> PalettePopup:
    """Show the colour palette under ``anchor``; ``callback(QColor)`` runs when a
    colour is chosen (never on cancel).  The one entry point for every site."""
    popup = PalettePopup(current, alpha, anchor, title)
    popup.picked.connect(callback)
    anchor._colourPopup = popup                       # keep it alive while open
    popup.adjustSize()
    below = anchor.mapToGlobal(QPoint(0, anchor.height()))
    try:
        screen = anchor.screen().availableGeometry()
        x = max(screen.left(), min(below.x(), screen.right() - popup.width()))
        y = below.y()
        if y + popup.height() > screen.bottom():
            y = max(screen.top(), anchor.mapToGlobal(QPoint(0, 0)).y() - popup.height())
        below = QPoint(x, y)
    except Exception as exc:                                          # noqa: BLE001
        logger.debug('popup placement failed: %s', exc)
    popup.move(below)
    popup.show()
    return popup


# --------------------------------------------------------------------------- #
# the swatch and the field
# --------------------------------------------------------------------------- #
class ColourSwatch(QPushButton):
    """A button filled with the edited colour; a click opens the palette."""

    colorChanged = Signal(QColor)

    def __init__(self, name: str = '', color='#ffffff', parent=None, showText: bool = True,
                 alpha: bool = False):
        super().__init__(parent)
        if name:
            self.setObjectName(name)
        self._color = QColor(color)
        self._alpha = alpha
        self._showText = showText
        self.setMinimumWidth(48)
        self.setToolTip(self.tr('Pick a colour'))
        self.clicked.connect(self._pick)
        self._paint()
        connectThemeChanged(self)

    def _onThemeChanged(self, *_):
        self._paint()

    def color(self) -> QColor:
        return QColor(self._color)

    def setColor(self, color) -> None:
        color = QColor(color)
        if not color.isValid() or color == self._color:
            return
        self._color = color
        self._paint()
        self.colorChanged.emit(QColor(color))

    def showColor(self, color) -> None:
        """Show ``color`` (swatch and its hex box) without emitting
        ``colorChanged``: for syncing from stored state, which is not a pick."""
        color = QColor(color)
        if not color.isValid() or color == self._color:
            return
        self._color = color
        self._paint()
        field = getattr(self, '_hexField', None)
        if field is not None:
            field._fromSwatch(color)

    def alphaEnabled(self) -> bool:
        return self._alpha

    def setAlphaEnabled(self, on: bool) -> None:
        self._alpha = bool(on)

    def _paint(self):
        self.setText(colourText(self._color, self._alpha) if self._showText else '')
        # the swatch IS the edited data colour; border and disabled look are tokens
        self.setStyleSheet(swatchStyleSheet(self._color))

    def _pick(self):
        openPalette(self, self._color, self.setColor, self._alpha, self.toolTip())


class HexField(HexEdit):
    """The hex box of one swatch: two-way linked."""

    def __init__(self, swatch, parent=None):
        super().__init__(parent, alpha=getattr(swatch, 'alphaEnabled', lambda: False)())
        self._swatch = swatch
        # No objectName of its own: the swatch keeps the control's name and address,
        # the hex box is its accessory (found through swatch._hexField / hexFor).
        self.setProperty('hexFor', swatch.objectName())
        self.setText(colourText(swatch.color(), self._alpha))
        self.setEnabled(swatch.isEnabled())
        swatch.colorChanged.connect(self._fromSwatch)
        swatch.installEventFilter(self)
        self.editingFinished.connect(self._toSwatch)

    def _fromSwatch(self, colour) -> None:
        text = colourText(QColor(colour), self._alpha)
        if self.text().lower() != text:
            self.setText(text)

    def _toSwatch(self) -> None:
        colour = self.parsed()
        if colour is not None:
            self._swatch.setColor(colour)
        else:
            self.setText(colourText(self._swatch.color(), self._alpha))   # revert

    def eventFilter(self, obj, event):
        if obj is self._swatch and event.type() == QEvent.Type.EnabledChange:
            self.setEnabled(self._swatch.isEnabled())
        return super().eventFilter(obj, event)


def hexFieldFor(swatch) -> HexField:
    """The one hex box paired with ``swatch`` (created on first use)."""
    field = getattr(swatch, '_hexField', None)
    if field is None:
        field = swatch._hexField = HexField(swatch)
    return field


def pairedWithHex(swatch, parent=None) -> QWidget:
    """Swatch + its hex box side by side, for a layout cell."""
    box = QWidget(parent)
    layout = QHBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)
    layout.addWidget(swatch)
    layout.addWidget(hexFieldFor(swatch))
    return box


class PaletteChooser(QObject):
    """A dialog-shaped handle on the palette for sites that have no swatch of
    their own (a context-menu entry, a toolbar button): ``setCurrentColor``,
    ``open()``, then ``accepted`` / ``colorSelected(QColor)`` and
    ``selectedColor()``."""

    accepted = Signal()
    colorSelected = Signal(QColor)

    def __init__(self, anchor: QWidget, alpha: bool = False, title: str = ''):
        super().__init__(anchor)
        self._anchor = anchor
        self._alpha = alpha
        self._title = title
        self._current = QColor('#ffffff')
        self._selected = QColor()

    def setCurrentColor(self, colour) -> None:
        self._current = QColor(colour)

    def currentColor(self) -> QColor:
        return QColor(self._current)

    def selectedColor(self) -> QColor:
        return QColor(self._selected)

    def open(self) -> None:
        openPalette(self._anchor, self._current, self._chosen, self._alpha, self._title)

    def _chosen(self, colour: QColor) -> None:
        self._selected = self._current = QColor(colour)
        self.colorSelected.emit(QColor(colour))
        self.accepted.emit()


class ColourField(QWidget):
    """Swatch + validated hex box; the colour input every site uses."""

    colourChanged = Signal(QColor)

    def __init__(self, colour='#ffffff', parent=None, alpha: bool = False, name: str = ''):
        super().__init__(parent)
        if name:
            self.setObjectName(name)
        self.swatch = ColourSwatch('', colour, self, showText=False, alpha=alpha)
        self.swatch.setObjectName((name or 'colourField') + 'Swatch')
        self.swatch.setFixedWidth(34)
        self.hexEdit = hexFieldFor(self.swatch)
        self.hexEdit.setObjectName((name or 'colourField') + 'Hex')
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(self.swatch)
        layout.addWidget(self.hexEdit)
        self.setMaximumWidth(160)
        self.swatch.colorChanged.connect(self.colourChanged)

    def colour(self) -> QColor:
        return self.swatch.color()

    def setColour(self, colour) -> None:
        self.swatch.setColor(colour)

    def text(self) -> str:
        """The hex text as shown (what a plain hex QLineEdit used to give)."""
        return self.hexEdit.text()

    def setText(self, text: str) -> None:
        """Type ``text`` into the hex box: a valid colour is applied, bad text
        stays visible with the error outline."""
        self.hexEdit.setText(text)
        colour = self.hexEdit.parsed()
        if colour is not None:
            self.swatch.setColor(colour)

    def isValidColour(self) -> bool:
        return self.hexEdit.isValidColour()

    def alphaEnabled(self) -> bool:
        return self.swatch.alphaEnabled()

    def setAlphaEnabled(self, on: bool) -> None:
        self.swatch.setAlphaEnabled(on)
        self.hexEdit.setAlphaEnabled(on)
        self.hexEdit._fromSwatch(self.swatch.color())
        self.swatch._paint()
