#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The Customise-layout dialog (WP-17, mockup `renderCust`).

It edits a COPY of `shell.state()`. OK applies the copy through
`shell.apply(state)` (I-11); Cancel and Esc drop it. Colours come from the
widget palette (I-07); no colour is hard-coded.
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QDialog, QDialogButtonBox, QGroupBox, QHBoxLayout,
    QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget,
)

from foamflow.view.shell import interfaces as I
from foamflow.view.shell.layout_actions import PRESET_NAME, edit, editPin

OBJECT_NAME = 'shell.customise'

_PRESET_DESC = {
    'classic': "today's window", 'setup': 'tree + docked page',
    'run': 'console | residuals', 'results': 'big model', 'focus': 'model only',
}

# UI-C-012: the dialog is two groups.  "Layout" = where the panes sit and
# whether the layout follows the section; "Style" = the tools, bars and overlays.
_LAYOUT_SEGMENTS = ('outPlace', 'outMode', 'nav', 'sheet', 'side')
_LAYOUT_TOGGLES = ('autoSwitch', 'autoOpen')

# (title, key, [(value, label)])
_SEGMENTS = (
    ('Output area', 'outPlace', (('bottom', 'Under the model'), ('right', 'Right side'), ('float', 'Floating'))),
    ('Arrange', 'outMode', (('tabs', 'Tabs'), ('split', 'Split'), ('tiles', 'Tiles'))),
    ('Outline', 'nav', (('tree', 'Tree'), ('rail', 'Icons'), ('hidden', 'Hidden'))),
    ('Settings sheet', 'sheet', (('docked', 'Docked'), ('float', 'Floating'), ('min', 'Tab'))),
    ('Sheet side', 'side', (('left', 'Left'), ('right', 'Right'))),
    ('Viewport tools', 'tbMode', (('edges', 'Edge bars'), ('float', 'Floating toolbox'))),
)

# (key, label)
_TOGGLES = (
    ('autoSwitch', 'Switch layout with the section (Results gets the big model)'),
    ('autoOpen', 'Open the output area when a run starts'),
    ('pin.top', 'Pin the top toolbar'),
    ('pin.right', 'Pin the side rail'),
    ('pin.bot', 'Pin the bottom bar'),
    ('legend', 'Colour legend'),
    ('triad', 'Axes triad'),
    ('showClear', 'Show the clear area (dashed)'),
    ('newMarks', 'Mark new controls with a green dot'),
)


class _PresetMini(QWidget):
    """A small schematic of one preset, painted from the preset's own state."""

    def __init__(self, preset: str, parent=None):
        super().__init__(parent)
        self._preset = preset
        self._state = None
        self.setFixedSize(80, 34)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def setPresetState(self, state) -> None:
        self._state = state
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        pal = self.palette()
        ink = pal.windowText().color()
        fill = pal.windowText().color()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(ink)
        pen.setCosmetic(True)
        p.setPen(pen)
        p.setOpacity(0.5)
        p.drawRoundedRect(QRectF(0.5, 0.5, 79, 33), 3, 3)
        st = self._state
        if st is None:
            return
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill)
        nav = {'tree': 14, 'rail': 4}.get(st.nav, 0)
        if nav:
            p.setOpacity(0.35)
            p.drawRect(QRectF(1, 1, nav, 32))
        if st.sheet == 'docked':
            p.setOpacity(0.25)
            p.drawRect(QRectF(1 + nav, 1, 20, 32))
        elif st.sheet == 'float':
            p.setOpacity(0.3)
            p.drawRoundedRect(QRectF(4 + nav, 4, 17, 26), 2, 2)
        x0 = 1 + nav + (20 if st.sheet != 'min' else 0)
        band = bool(st.con) and st.outMode != 'classic'
        if band:
            y = 19 if st.ch > 250 else 24
            p.setOpacity(0.3)
            p.drawRect(QRectF(x0, y, 79 - x0, 33 - y))
        elif st.con and st.outMode == 'classic':
            p.setOpacity(0.35)
            p.drawRect(QRectF(x0, 1, 79 - x0, 4))
        p.setOpacity(1.0)
        p.setBrush(pal.highlight())
        cy = (10 if st.ch > 250 else 13) if band else 18
        p.drawEllipse(QRectF((x0 + 79) / 2 - 4, cy - 4, 8, 8))


class CustomiseDialog(QDialog):
    """Edits a copy of the shell's LayoutState; OK applies it."""

    applied = Signal(object)

    def __init__(self, shell: Any, parent=None):
        super().__init__(parent)
        self.setObjectName(OBJECT_NAME)
        self.setWindowTitle(self.tr('Customise the layout'))
        self.setModal(False)
        self._shell = shell
        self._state = shell.state().copy()
        self._edits: list = []      # T3-23: what the user did, replayed on OK
        self._seg: dict = {}        # (key, value) -> QPushButton
        self._tog: dict = {}        # key -> QCheckBox
        self._cards: dict = {}      # preset -> QToolButton
        self._minis: dict = {}
        self._segButtons: list = []
        self._syncing = False
        self._build()
        self._sync()

    # -- public ---------------------------------------------------------------
    def state(self):
        """The edited copy (not yet applied)."""
        return self._state

    def control(self, key: str, value=None):
        """The widget for a setting, for tests: `('nav','rail')` or `('legend')`."""
        if value is None:
            return self._tog.get(key)
        return self._seg.get((key, value))

    def presetCard(self, name: str):
        return self._cards[name]

    def accept(self) -> None:
        # T3-23: the shell's layout may have changed while the dialog was open
        # (an auto-switch, a View-menu choice): apply the user's edits to the
        # layout that is current now, not the copy taken when it opened.
        state = self._shell.state().copy()
        for step in self._edits:
            state = step(state)
        self._state = state
        self._shell.apply(self._state)
        self.applied.emit(self._state)
        super().accept()

    # -- construction -----------------------------------------------------------
    def _build(self) -> None:
        root = QVBoxLayout(self)
        head = QLabel(self.tr('Start from a layout, then change any part. '
                              'Saved for you, not for the project.'), self)
        head.setWordWrap(True)
        root.addWidget(head)

        row = QHBoxLayout()
        grp = QButtonGroup(self)
        grp.setExclusive(True)
        for name in I.PRESETS:
            card = QToolButton(self)
            card.setObjectName('shell.cust.preset.' + name)
            card.setCheckable(True)
            card.setToolTip(_PRESET_DESC[name])
            card.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            card.setText(PRESET_NAME[name])
            lay = QVBoxLayout(card)
            lay.setContentsMargins(6, 4, 6, 18)
            mini = _PresetMini(name, card)
            lay.addWidget(mini, 0, Qt.AlignmentFlag.AlignHCenter)
            card.setMinimumSize(96, 62)
            card.clicked.connect(lambda _c=False, n=name: self._onPreset(n))
            grp.addButton(card)
            self._cards[name] = card
            self._minis[name] = mini
            row.addWidget(card)
        root.addLayout(row)

        layoutBox = self._groupBox('layout', self.tr('Layout'), root)
        styleBox = self._groupBox('style', self.tr('Style'), root)
        for title, key, opts in _SEGMENTS:
            host = layoutBox if key in _LAYOUT_SEGMENTS else styleBox
            host.addWidget(self._heading(title))
            h = QHBoxLayout()
            g = QButtonGroup(self)
            g.setExclusive(True)
            for value, label in opts:
                b = QPushButton(label, self)
                b.setObjectName('shell.cust.%s.%s' % (key, value))
                b.setCheckable(True)
                self._segButtons.append(b)
                b.clicked.connect(lambda _c=False, k=key, v=value: self._onSegment(k, v))
                g.addButton(b)
                self._seg[(key, value)] = b
                h.addWidget(b)
            h.addStretch(1)
            host.addLayout(h)

        layoutBox.addWidget(self._heading(self.tr('Behaviour')))
        styleBox.addWidget(self._heading(self.tr('Bars and overlays')))
        for key, label in [t for t in _TOGGLES if t[0] not in _NO_READER]:   # FA-A15-6
            cb = QCheckBox(label, self)
            cb.setObjectName('shell.cust.' + key)
            cb.clicked.connect(lambda _c=False, k=key: self._onToggle(k))
            self._tog[key] = cb
            (layoutBox if key in _LAYOUT_TOGGLES else styleBox).addWidget(cb)
        self._restyleButtons()
        from foamflow.view.theming import themeManager
        themeManager.themeChanged.connect(self._restyleButtons)   # bound: dies with the dialog

        quick = QHBoxLayout()
        for name, label in (('setup', self.tr('Standard layout')), ('classic', self.tr('Back to Classic'))):
            b = QPushButton(label, self)
            b.setObjectName('shell.cust.quick.' + name)
            b.clicked.connect(lambda _c=False, n=name: self._onPreset(n))
            quick.addWidget(b)
        quick.addStretch(1)
        root.addLayout(quick)

        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel, self)
        box.setObjectName('shell.cust.buttons')
        box.button(QDialogButtonBox.StandardButton.Ok).setObjectName('shell.cust.ok')
        box.button(QDialogButtonBox.StandardButton.Cancel).setObjectName('shell.cust.cancel')
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        root.addWidget(box)

    def _groupBox(self, name: str, title: str, root) -> QVBoxLayout:
        box = QGroupBox(title, self)
        box.setObjectName('shell.cust.group.' + name)
        inner = QVBoxLayout(box)
        root.addWidget(box)
        return inner

    def _restyleButtons(self, *_) -> None:
        """Toggle buttons: a border that reads on both themes (3:1 or better)."""
        from foamflow.view.theming.status_colors import token
        sheet = ('QPushButton { border: 1px solid %s; border-radius: 4px; padding: 3px 10px; }'
                 'QPushButton:checked { border-color: %s; font-weight: bold; }'
                 % (token('text.secondary'), token('accent')))
        for b in self._segButtons:
            b.setStyleSheet(sheet)

    def _heading(self, text: str) -> QLabel:
        lab = QLabel(text, self)
        f = lab.font()
        f.setBold(True)
        lab.setFont(f)
        return lab

    # -- edits (all on the copy) --------------------------------------------------
    def _onPreset(self, name: str) -> None:
        from foamflow.view.shell import layout_state
        self._state = layout_state.applyPreset(self._state, name)
        self._edits.append(lambda st, n=name: layout_state.applyPreset(st, n))
        self._sync()

    def _onSegment(self, key: str, value: str) -> None:
        kv = {key: value}
        if key in ('outMode', 'outPlace'):
            kv['con'] = True
        self._state = edit(self._state, **kv)
        self._edits.append(lambda st, kv=kv: edit(st, **kv))
        self._sync()

    def _onToggle(self, key: str) -> None:
        if key.startswith('pin.'):
            edge = key[4:]
            self._state = editPin(self._state, edge)
            on = bool(self._state.pins.get(edge, False))
            self._edits.append(lambda st, e=edge, on=on:
                               editPin(st, e) if bool(st.pins.get(e, False)) != on else st)
        else:
            on = not getattr(self._state, key)
            self._state = edit(self._state, **{key: on})
            self._edits.append(lambda st, k=key, on=on: edit(st, **{k: on}))
        self._sync()

    # -- view sync ------------------------------------------------------------------
    def _sync(self) -> None:
        st = self._state
        self._syncing = True
        try:
            for name, card in self._cards.items():
                card.setChecked(st.preset == name)
            for (key, value), b in self._seg.items():
                b.setChecked(getattr(st, key) == value)
            for key, cb in self._tog.items():
                on = bool(st.pins.get(key[4:], False)) if key.startswith('pin.') else bool(getattr(st, key))
                cb.setChecked(on)
            for name, mini in self._minis.items():
                mini.setPresetState(st if st.preset == name else _presetOf(name, st))
        finally:
            self._syncing = False


def _presetOf(name: str, current):
    """The preset's own state, for its schematic; falls back to `current`."""
    try:
        from foamflow.view.shell import layout_state
        return layout_state.presetState(name)
    except Exception:
        return current


# FA-A15-6: saved LayoutState fields that nothing on screen reads.  They are
# not offered; the viewport toolbar holds the real legend and axis switches.
_NO_READER = frozenset({'legend', 'triad', 'showClear', 'newMarks'})


# ---- GW.6 lane A (common/04_customise_shell, owner-approved widget decision 2026-12-07) --------------------------
# - 'Standard layout' / 'Back to Classic' move from the bottom-left to a 'Reset' row under the preset tiles, and
#   the Setup tile reads 'Setup (standard)' so the two names match;
# - each layout / style choice is one row: caption left, segments right (about a third less height);
# - Behaviour (the two check boxes) is its own small section inside Layout, set apart from the layout parts;
# - the preset tiles have one height, and a segment button is never narrower than its caption ('Under the
#   model', 'Edge bars' were clipped).
# Only widgets move: objectNames, signals, control() / presetCard() and the OK path are as before.
_gw6_customise_build_before = CustomiseDialog._build
_GW6_SEGMENT_TITLES = frozenset(title for title, _key, _opts in _SEGMENTS)


def _gw6RowsLabelLeft(dialog, host: QVBoxLayout) -> None:
    from foamflow.view.widgets.layout_items import layoutAt, widgetAt; i = 0  # no bare itemAt wrappers
    while i < host.count() - 1:
        label = widgetAt(host, i)
        row = layoutAt(host, i + 1)
        if isinstance(label, QLabel) and label.text() in _GW6_SEGMENT_TITLES and isinstance(row, QHBoxLayout):
            host.removeWidget(label)
            label.setMinimumWidth(110)
            row.insertWidget(0, label)
        i += 1


def _gw6Build(self) -> None:
    _gw6_customise_build_before(self)
    root = self.layout()
    # Reset row under the tiles.
    quick = None
    from foamflow.view.widgets.layout_items import childLayouts, layoutWidgets  # no bare itemAt, no takeAt + re-add of a layout (a double free)
    for lay in childLayouts(root):
        if any(isinstance(w, QPushButton) and w.objectName().startswith('shell.cust.quick.')
               for w in layoutWidgets(lay)):
            root.removeItem(lay)
            quick = lay
            break
    tilesRow = None
    for lay in childLayouts(root):
        if lay.indexOf(self._cards[I.PRESETS[0]]) >= 0:
            tilesRow = root.indexOf(lay)
            break
    if quick is not None and tilesRow is not None:
        quick.setParent(None)
        caption = QLabel(self.tr('Reset'), self)
        caption.setObjectName('shell.cust.resetCaption')
        quick.insertWidget(0, caption)
        root.insertLayout(tilesRow + 1, quick)
    if 'setup' in self._cards:
        self._cards['setup'].setText(self.tr('%s (standard)') % PRESET_NAME['setup'])
    # Even tile heights; the caption sits under the schematic (a blank icon of the schematic's size holds its
    # place, so the text is no longer drawn over it).
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QIcon, QPixmap
    blank = QPixmap(80, 34)
    blank.fill(Qt.GlobalColor.transparent)
    for card in self._cards.values():
        card.setIcon(QIcon(blank))
        card.setIconSize(QSize(80, 34))
        card.layout().setContentsMargins(6, 4, 6, 4)
    tallest = max([74] + [card.sizeHint().height() for card in self._cards.values()])
    for card in self._cards.values():
        card.setMinimumHeight(max(card.minimumHeight(), tallest))
    # Label-left rows; Behaviour as its own small section in Layout.
    boxes = {b.objectName(): b for b in self.findChildren(QGroupBox)}
    layoutBox = boxes.get('shell.cust.group.layout')
    styleBox = boxes.get('shell.cust.group.style')
    for box in (layoutBox, styleBox):
        if box is not None:
            _gw6RowsLabelLeft(self, box.layout())
    if layoutBox is not None:
        host = layoutBox.layout()
        behaviour = QGroupBox(self.tr('Behaviour'), layoutBox)
        behaviour.setObjectName('shell.cust.group.behaviour')
        behaviourLayout = QVBoxLayout(behaviour)
        for w in reversed(layoutWidgets(host)):
            # layoutWidgets: read without wrapping the items (no bare itemAt)
            if isinstance(w, QLabel) and w.text() == self.tr('Behaviour'):
                host.removeWidget(w)
                w.hide()
                w.deleteLater()
        for key in _LAYOUT_TOGGLES:
            cb = self._tog.get(key)
            if cb is not None:
                host.removeWidget(cb)
                behaviourLayout.addWidget(cb)
        host.addWidget(behaviour)
    # A segment never narrower than its caption (the stylesheet's padding is 10 px a side, plus the border).
    for b in self._segButtons:
        b.setMinimumWidth(b.fontMetrics().horizontalAdvance(b.text()) + 26)


CustomiseDialog._build = _gw6Build
