#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Collapsed-by-default disclosure group for expert / Advanced parameters.

Mirrors Fluent's "Expert…" / "Advanced" button pattern.  The body widget
is hidden until the user clicks the toggle button.

Usage:
    adv = CollapsibleGroup(self.tr('Advanced'), 'advancedOptions', self)
    form = XPathForm(prefix, adv.body())
    form.addNumber(...)
    adv.setBodyWidget(form)
    layout.addWidget(adv)
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget, QVBoxLayout, QToolButton, QFrame


class CollapsibleGroup(QWidget):
    """A collapsed-by-default disclosure group for expert parameters.

    The header is a QToolButton (arrow + label); clicking it shows/hides
    the body frame.  The body is a plain QFrame so any layout or widget
    can be placed inside.

    Note: this class is intentionally distinct from CollapsibleGroupBox
    (which inherits QGroupBox).  Use CollapsibleGroup for new dialogs
    where you want the lighter-weight tool-button style.
    """

    def __init__(self, title: str, object_name: str, parent=None):
        super().__init__(parent)
        self.setObjectName(object_name)
        self._toggle = QToolButton(self)
        self._toggle.setObjectName(f'{object_name}_toggle')
        self._toggle.setText(title)
        self._toggle.setCheckable(True)
        self._toggle.setChecked(False)
        self._toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._toggle.setArrowType(Qt.ArrowType.RightArrow)
        self._toggle.setSizePolicy(
            self._toggle.sizePolicy().horizontalPolicy(),
            self._toggle.sizePolicy().verticalPolicy(),
        )
        self._toggle.setStyleSheet('QToolButton { font-weight: bold; }')
        # A long title must not set the width of the page it sits in (the
        # shell's settings sheet is 340-380 px): it is elided to the room
        # there is, whole in the tooltip.
        self._title = title
        self._toggle.setMinimumWidth(60)

        self._body = QFrame(self, objectName=f'{object_name}_body')
        self._body.setVisible(False)
        self._body.setFrameShape(QFrame.Shape.NoFrame)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        lay.addWidget(self._toggle)
        lay.addWidget(self._body)

        self._toggle.toggled.connect(self._onToggled)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def body(self) -> QFrame:
        """Return the body frame — pass as *parent* to a child widget."""
        return self._body

    def setBodyWidget(self, widget: QWidget):
        """Place *widget* inside the body frame.

        Can be called multiple times; each call appends to a VBoxLayout
        that is created lazily on the body frame.
        """
        if self._body.layout() is None:
            lay = QVBoxLayout(self._body)
            lay.setContentsMargins(16, 0, 0, 0)  # slight indent under toggle
        self._body.layout().addWidget(widget)

    def setCollapsed(self, collapsed: bool):
        """Programmatically collapse (True) or expand (False)."""
        self._toggle.setChecked(not collapsed)

    def isExpanded(self) -> bool:
        return self._toggle.isChecked()

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elideTitle()

    def _elideTitle(self):
        room = self.width() - 34          # the arrow and the button's padding
        font = self._toggle.font()
        font.setBold(True)
        from PySide6.QtGui import QFontMetrics
        text = QFontMetrics(font).elidedText(self._title, Qt.TextElideMode.ElideRight, max(room, 20))
        if text != self._toggle.text():
            self._toggle.setText(text)
        self._toggle.setToolTip(self._title if text != self._title else '')

    def _onToggled(self, on: bool):
        self._toggle.setArrowType(
            Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow
        )
        self._body.setVisible(on)
        # Visibility already invalidates the containing layout.  Never call
        # adjustSize() on the top-level window here: doing so discards a user's
        # chosen/restored geometry and can make an expanded disclosure shrink
        # an entire dialog to its current size hint.  The parent keeps its
        # geometry while the layout redistributes the available space.
        self._body.updateGeometry()
        self.updateGeometry()
