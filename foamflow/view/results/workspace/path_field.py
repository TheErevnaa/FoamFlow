"""A path line edit that shows its middle elided until it is edited (UI2 PKG-01).

The folder name at the end stays visible in a narrow panel; the full path is
the tooltip and `text()` always returns the full path.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QSizePolicy,
                               QVBoxLayout, QWidget)


class ElidedPathEdit(QLineEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._full = ''
        self._showing = False
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.textEdited.connect(self._edited)

    # -- the full path is the value ------------------------------------
    def text(self) -> str:
        return self._full if self._showing else super().text()

    def setText(self, text: str) -> None:
        self._full = text or ''
        self._showing = False
        self.setToolTip(self._full)
        super().setText(self._full)          # textChanged carries the full path
        if not self.hasFocus():
            self._elide()

    def _edited(self, text: str) -> None:
        self._full = text
        self.setToolTip(text)

    def _elide(self) -> None:
        width = max(0, self.width() - 12)
        shown = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideMiddle, width)
        was = self.blockSignals(True)
        super().setText(shown)
        self.blockSignals(was)
        self.setCursorPosition(0)
        self._showing = shown != self._full

    def _restore(self) -> None:
        if self._showing:
            self._showing = False
            was = self.blockSignals(True)
            super().setText(self._full)
            self.blockSignals(was)

    def focusInEvent(self, event) -> None:
        self._restore()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self._elide()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if not self.hasFocus():
            self._elide()


def pathBlock(label: str, edit: QLineEdit, *buttons: QWidget) -> QWidget:
    """Label on its own line, then the path field full width with the buttons at its right."""
    holder = QWidget()
    lay = QVBoxLayout(holder)
    lay.setContentsMargins(0, 1, 0, 1)
    lay.setSpacing(2)
    if label:
        title = QLabel(label)
        title.setObjectName((edit.objectName() or 'path') + '.label')
        lay.addWidget(title)
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(4)
    row.addWidget(edit, 1)
    for b in buttons:
        row.addWidget(b)
    lay.addLayout(row)
    return holder
