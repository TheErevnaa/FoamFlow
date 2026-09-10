#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Helpers that work around two QStackedWidget / QScrollArea sizing quirks.

VScrollArea
    Scrolls only vertically. A plain ``widgetResizable`` QScrollArea drops the inner
    widget's minimum *width*, so a form pane can shrink below the width its content
    needs and clip it (or demand a horizontal scrollbar). This keeps the width floor
    — forms stay fully visible without resizing the window — while letting tall
    content scroll vertically instead of forcing the window past the screen.

makeStackSizeToCurrentPage
    A QStackedWidget reports its size hints as the max over *all* pages, so it is as
    tall as its tallest (often hidden) page. This makes a stack size to its *current*
    page instead, by marking non-current pages' vertical size policy Ignored — so a
    short page (e.g. Dynamic Mesh "None") doesn't inherit a tall sibling's height and
    show a needless scrollbar / empty space.
"""

import shiboken6
from PySide6.QtCore import QEvent, QObject, QTimer, Qt
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QFrame, QGridLayout, QLineEdit, QScrollArea,
    QSizePolicy, QStackedWidget, QTabWidget, QVBoxLayout, QWidget,
)

# Uniform maximum width for form-page content. Without a cap, widgetResizable stretches
# every field to the full pane width, so forms look sparse and "extremely wide". Capping
# keeps fields compact and the pane narrow (it also leaves more room for the 3D view).
# Tune this single value to scale all form pages together.
FORM_CONTENT_MAX_WIDTH = 560
NUMERICAL_CONTENT_MAX_WIDTH = 720

DIALOG_MARGIN = 12
SECTION_SPACING = 10
GROUP_MARGIN = 10
FORM_ROW_SPACING = 6
COMPACT_SPACING = 4
STANDARD_INPUT_HEIGHT = 28
SELECTION_INDICATOR_SIZE = 16
MIN_CLICK_TARGET = 24
NUMERIC_FIELD_MIN_WIDTH = 72
NUMERIC_FIELD_MAX_WIDTH = 120


class VScrollArea(QScrollArea):
    def __init__(self, parent=None, contentMaxWidth=FORM_CONTENT_MAX_WIDTH):
        super().__init__(parent)
        self._contentMaxWidth = int(contentMaxWidth)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def setWidget(self, widget):
        # Cap content width so fields don't stretch across a wide pane. Left-aligned
        # (the scroll area pins its widget top-left), so capped content hugs the left.
        if widget is not None:
            widget.setMaximumWidth(self._contentMaxWidth)
        super().setWidget(widget)

    def setContentMaxWidth(self, width):
        self._contentMaxWidth = max(1, int(width))
        if self.widget() is not None:
            self.widget().setMaximumWidth(self._contentMaxWidth)
        self.updateGeometry()

    def contentMaxWidth(self):
        return self._contentMaxWidth

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        widget = self.widget()
        if widget is not None:
            width = widget.minimumSizeHint().width()
            if width <= 0:
                width = widget.sizeHint().width()
            width = min(width, self._contentMaxWidth)
            width += self.verticalScrollBar().sizeHint().width()
            hint.setWidth(width)
        return hint


def configure_form_layout(layout: QFormLayout, *, wrap=False):
    """Apply consistent margins, spacing, alignment, and field growth."""
    layout.setContentsMargins(GROUP_MARGIN, GROUP_MARGIN, GROUP_MARGIN, GROUP_MARGIN)
    layout.setHorizontalSpacing(SECTION_SPACING)
    layout.setVerticalSpacing(FORM_ROW_SPACING)
    layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    layout.setRowWrapPolicy(
        QFormLayout.RowWrapPolicy.WrapLongRows
        if wrap else QFormLayout.RowWrapPolicy.DontWrapRows
    )
    return layout


def configure_numeric_field(widget: QLineEdit, minimum=NUMERIC_FIELD_MIN_WIDTH,
                            maximum=NUMERIC_FIELD_MAX_WIDTH):
    """Keep scalar fields compact so adjacent value columns cannot overflow."""
    widget.setMinimumWidth(int(minimum))
    widget.setMaximumWidth(int(maximum))
    widget.setMinimumHeight(STANDARD_INPUT_HEIGHT)
    policy = widget.sizePolicy()
    policy.setHorizontalPolicy(QSizePolicy.Policy.Preferred)
    widget.setSizePolicy(policy)
    return widget


def keep_combo_text_discoverable(combo: QComboBox):
    """Mirror the complete selected caption into a tooltip."""
    combo.setToolTip(combo.currentText())
    combo.currentTextChanged.connect(combo.setToolTip)
    policy = combo.sizePolicy()
    policy.setHorizontalPolicy(QSizePolicy.Policy.Expanding)
    combo.setSizePolicy(policy)
    combo.setMinimumHeight(STANDARD_INPUT_HEIGHT)
    return combo


class ResponsiveGridWidget(QWidget):
    """Reflow section widgets between one and two columns by available width."""
    def __init__(self, parent=None, breakpoint=760, columns=2,
                 independent_columns=False):
        super().__init__(parent)
        self._breakpoint = int(breakpoint)
        self._wideColumns = max(1, int(columns))
        self._independentColumns = bool(independent_columns)
        self._items = []
        self._columns = 0
        self._layout = QGridLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setHorizontalSpacing(SECTION_SPACING)
        self._layout.setVerticalSpacing(SECTION_SPACING)
        self._columnHosts = []
        self._columnLayouts = []
        if self._independentColumns:
            for column in range(self._wideColumns):
                host = QWidget(self)
                host_layout = QVBoxLayout(host)
                host_layout.setContentsMargins(0, 0, 0, 0)
                host_layout.setSpacing(SECTION_SPACING)
                host_policy = host.sizePolicy()
                host_policy.setHorizontalPolicy(QSizePolicy.Policy.Expanding)
                host_policy.setVerticalPolicy(QSizePolicy.Policy.Maximum)
                host.setSizePolicy(host_policy)
                self._layout.addWidget(
                    host, 0, column, Qt.AlignmentFlag.AlignTop)
                self._columnHosts.append(host)
                self._columnLayouts.append(host_layout)

    def addSection(self, widget):
        self._items.append(widget)
        if self._independentColumns:
            policy = widget.sizePolicy()
            policy.setHorizontalPolicy(QSizePolicy.Policy.Expanding)
            policy.setVerticalPolicy(QSizePolicy.Policy.Maximum)
            widget.setSizePolicy(policy)
        self._reflow(force=True)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reflow()

    def _reflow(self, force=False):
        columns = self._wideColumns if self.width() >= self._breakpoint else 1
        if not force and columns == self._columns:
            return
        self._columns = columns

        if self._independentColumns:
            for column_layout in self._columnLayouts:
                for widget in self._items:
                    column_layout.removeWidget(widget)
            for column, host in enumerate(self._columnHosts):
                host.setVisible(column < columns)
                self._layout.setColumnStretch(
                    column, 1 if column < columns else 0)
            for index, widget in enumerate(self._items):
                column = index % columns
                self._columnLayouts[column].addWidget(
                    widget, 0, Qt.AlignmentFlag.AlignTop)
            self.updateGeometry()
            return

        for widget in self._items:
            self._layout.removeWidget(widget)
        for index, widget in enumerate(self._items):
            self._layout.addWidget(widget, index // columns, index % columns)
        for column in range(self._wideColumns):
            self._layout.setColumnStretch(column, 1 if column < columns else 0)


class _ResponsiveTabLabelController(QObject):
    """Fit a complete tab set by preferring concise labels before arrows."""

    _HORIZONTAL_CHROME = 10  # 4px local padding per side + borders

    def __init__(self, tabs, compact_labels):
        super().__init__(tabs)
        self._tabs = tabs
        self._standard = [tabs.tabText(i) for i in range(tabs.count())]
        self._compact = list(compact_labels)
        if len(self._standard) != len(self._compact):
            raise ValueError('compact tab label count must match tab count')
        self._pending = False
        bar = tabs.tabBar()
        bar.setExpanding(False)
        bar.setUsesScrollButtons(False)
        tabs.setStyleSheet(
            'QTabBar::tab { padding: 6px 4px; } '
            'QTabBar::tab:selected { font-weight: bold; }'
        )
        tabs.installEventFilter(self)
        bar.installEventFilter(self)
        self._apply()

    def eventFilter(self, watched, event):
        if event.type() in (
            QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.LayoutRequest,
            QEvent.Type.FontChange, QEvent.Type.StyleChange,
        ):
            self._schedule()
        return super().eventFilter(watched, event)

    def _schedule(self):
        if self._pending:
            return
        self._pending = True
        QTimer.singleShot(0, self._apply)

    def _required_width(self, labels):
        metrics = self._tabs.tabBar().fontMetrics()
        return sum(
            metrics.horizontalAdvance(label) + self._HORIZONTAL_CHROME
            for label in labels
        )

    def _set_labels(self, labels):
        for index, label in enumerate(labels):
            if self._tabs.tabText(index) != label:
                self._tabs.setTabText(index, label)

    def _apply(self):
        self._pending = False
        # The relayout is deferred through a zero-timer, so the QTabWidget can be
        # destroyed between the schedule and the callback — closing a dialog that
        # owns tabs does exactly that. Touching the dead wrapper raised out of
        # QApplication.processEvents(), i.e. from whatever code happened to be
        # pumping events at the time, which is nowhere near the cause.
        if not shiboken6.isValid(self._tabs):
            return
        if self._tabs.count() != len(self._standard):
            return
        if not self._tabs.isVisible():
            self._set_labels(self._standard)
            self._tabs.tabBar().setUsesScrollButtons(False)
            return
        # A non-expanding QTabBar shrinks itself to its contents, so its own
        # width is not the available tab-row width and creates a one-pixel
        # feedback loop that keeps arrows enabled.  The QTabWidget owns the
        # actual row budget.
        available = max(1, self._tabs.width() - 2)
        if self._required_width(self._standard) <= available:
            labels = self._standard
        else:
            labels = self._compact
        self._set_labels(labels)
        self._tabs.tabBar().setUsesScrollButtons(
            self._required_width(labels) > available
        )


def configure_responsive_tabs(tabs: QTabWidget, compact_labels):
    """Keep all tabs reachable with full labels normally and concise labels compact.

    Existing rich tooltips are preserved. Tabs without a tooltip receive their
    complete caption as the tooltip before any compact caption is applied.
    """
    for index in range(tabs.count()):
        if not tabs.tabToolTip(index):
            tabs.setTabToolTip(index, tabs.tabText(index))
    controller = _ResponsiveTabLabelController(tabs, compact_labels)
    tabs._responsiveLabelController = controller
    return controller


def makeStackSizeToCurrentPage(stack: QStackedWidget):
    """Make `stack` size to its current page instead of the tallest page."""
    stackPolicy = stack.sizePolicy()
    stackPolicy.setVerticalPolicy(QSizePolicy.Policy.Maximum)
    stack.setSizePolicy(stackPolicy)

    def _apply(index):
        for i in range(stack.count()):
            page = stack.widget(i)
            policy = page.sizePolicy()
            policy.setHorizontalPolicy(
                QSizePolicy.Policy.Preferred if i == index else QSizePolicy.Policy.Ignored)
            policy.setVerticalPolicy(
                QSizePolicy.Policy.Preferred if i == index else QSizePolicy.Policy.Ignored)
            page.setSizePolicy(policy)
        current = stack.widget(index)
        if current is not None:
            current.adjustSize()
        stack.updateGeometry()

    stack.currentChanged.connect(_apply)
    _apply(stack.currentIndex())
