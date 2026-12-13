#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Read-only OpenFOAM v13 Dynamic Mesh output summary panel."""

from __future__ import annotations

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QVBoxLayout, QWidget

from foamflow.view.theming import status_colors
from foamflow.view.setup.themed_style import themedStyle


class DynamicMeshOutputSummaryPanel(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self._summary: dict | None = None
        self._buildUi()

    def refresh(self, summary: dict):
        self._summary = summary
        self._workflowValue.setText(summary.get('workflow', 'none'))
        self._moverValue.setText(summary.get('moverType', 'none'))
        self._flavorValue.setText(summary.get('motionSolverFlavor', 'none'))
        self._filesValue.setText(', '.join(summary.get('files', []) + summary.get('auxiliaryFiles', [])) or 'none')
        blocks = summary.get('blocks', [])
        self._blocksValue.setText(', '.join(f"{b.get('name')}:{b.get('type')}" for b in blocks) or 'none')

    def showUnavailable(self, reason: str = ''):
        """Render an explicit 'unavailable' state so a failed refresh does not
        leave stale values that look like valid output."""
        self._summary = None
        for value in (self._moverValue, self._flavorValue,
                      self._filesValue, self._blocksValue):
            value.setText('unavailable')
        self._workflowValue.setText(reason or 'unavailable')

    @property
    def last_summary(self) -> dict | None:
        return self._summary

    def _buildUi(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        header = QWidget()
        header.setObjectName('panelHeader')
        themedStyle(header, lambda: (
            f'QWidget#panelHeader {{ background-color:{status_colors.token("bg.elevated")};'
            ' border-radius:4px; }'))
        headerLayout = QVBoxLayout(header)
        headerLayout.setContentsMargins(8, 4, 8, 4)
        title = QLabel('OpenFOAM v13 Output')
        titleFont = QFont()
        titleFont.setBold(True)
        title.setFont(titleFont)
        themedStyle(title, lambda: f'color:{status_colors.primary()}; font-size:12px;')
        headerLayout.addWidget(title)
        outer.addWidget(header)

        grid = QGridLayout()
        grid.setContentsMargins(8, 6, 8, 6)
        outer.addLayout(grid)

        self._workflowValue = self._addRow(grid, 0, 'Workflow')
        self._moverValue = self._addRow(grid, 1, 'mover.type')
        self._flavorValue = self._addRow(grid, 2, 'motionSolver flavor')
        self._filesValue = self._addRow(grid, 3, 'Files')
        self._blocksValue = self._addRow(grid, 4, 'Blocks')

    def _addRow(self, grid: QGridLayout, row: int, label: str) -> QLabel:
        labelWidget = QLabel(label)
        themedStyle(labelWidget, lambda: f'color:{status_colors.muted()};')
        valueWidget = QLabel('none')
        valueWidget.setWordWrap(True)
        grid.addWidget(labelWidget, row, 0)
        grid.addWidget(valueWidget, row, 1)
        return valueWidget
