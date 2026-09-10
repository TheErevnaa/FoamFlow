#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QGroupBox, QWidget, QVBoxLayout


class CollapsibleGroupBox(QGroupBox):
    """A QGroupBox that can be collapsed/expanded by clicking the title.

    When collapsed, only the title bar is visible. When expanded, all
    child widgets are shown. Uses smooth animation for the transition.

    Usage:
        group = CollapsibleGroupBox('Section Title')
        layout = QFormLayout()
        group.setContentLayout(layout)
        layout.addRow('Field', widget)
        group.setCollapsed(True)  # Start collapsed
    """

    def __init__(self, title='', parent=None, collapsed=False):
        super().__init__(title, parent)
        self.setCheckable(True)
        self.setChecked(not collapsed)
        self._content = QWidget()
        self._contentLayout = None

        # Internal layout
        self._mainLayout = QVBoxLayout()
        self._mainLayout.setContentsMargins(0, 0, 0, 0)
        self._mainLayout.setSpacing(0)
        self._mainLayout.addWidget(self._content)
        super().setLayout(self._mainLayout)

        self._content.setVisible(not collapsed)
        self.toggled.connect(self._onToggled)

    def setContentLayout(self, layout):
        """Set the layout for the collapsible content area."""
        self._contentLayout = layout
        self._content.setLayout(layout)

    def setLayout(self, layout):
        """Override to redirect layout to content widget."""
        self.setContentLayout(layout)

    def setCollapsed(self, collapsed):
        """Programmatically collapse or expand."""
        self.setChecked(not collapsed)

    def isCollapsed(self):
        return not self.isChecked()

    def _onToggled(self, checked):
        self._content.setVisible(checked)
        # Let ResizableDialog parents decide whether to auto-fit.
        # For non-ResizableDialog parents, just invalidate geometry.
        parent = self.parentWidget()
        while parent:
            if hasattr(parent, 'scheduleFitToContents'):
                parent.scheduleFitToContents()
                break
            parent = parent.parentWidget()

