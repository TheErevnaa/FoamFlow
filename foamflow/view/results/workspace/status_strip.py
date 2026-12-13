"""The footer status strip: its fields wrap onto as many lines as the panel needs (UI-F-015).

`text()` stays the one-line text (fields joined by ' | '); a field longer than
the width is still cut with an ellipsis and the tooltip carries the whole line.
"""
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QSizePolicy

from foamflow.view.widgets.narrow_widgets import ElidedLabel

SEPARATOR = ' | '


class StatusStrip(ElidedLabel):
    def __init__(self, text: str = '', parent=None):
        super().__init__(text, parent)
        policy = QSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def lines(self, width: int) -> list:
        metrics = self.fontMetrics()
        out, current = [], ''
        for field in self.text().split(SEPARATOR):
            trial = field if not current else current + SEPARATOR + field
            if current and metrics.horizontalAdvance(trial) > width:
                out.append(current)
                current = field
            else:
                current = trial
        out.append(current)
        return out

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        m = self.contentsMargins()
        inner = max(1, width - m.left() - m.right())
        return len(self.lines(inner)) * self.fontMetrics().lineSpacing() + m.top() + m.bottom() + 2

    def sizeHint(self) -> QSize:
        return QSize(0, self.heightForWidth(max(1, self.width() or 338)))

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self.fontMetrics().lineSpacing() + 2)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.updateGeometry()

    def setText(self, text: str) -> None:
        super().setText(text)
        self.updateGeometry()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        rect = self.contentsRect()
        step = self.fontMetrics().lineSpacing()
        for i, line in enumerate(self.lines(rect.width())):
            shown = self.fontMetrics().elidedText(line, Qt.TextElideMode.ElideRight, rect.width())
            self.style().drawItemText(
                painter, QRect(rect.left(), rect.top() + i * step, rect.width(), step),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                self.palette(), self.isEnabled(), shown, self.foregroundRole())
