#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Boundary-condition impact panel for the Dynamic Mesh workbench."""

from __future__ import annotations

from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from foamflow.view.theming import status_colors
from foamflow.view.setup.themed_style import themedStyle


class _ImpactRow(QWidget):
    def __init__(self, title: str, detail: str, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(8)

        titleLabel = QLabel(title)
        titleFont = QFont()
        titleFont.setBold(True)
        titleLabel.setFont(titleFont)
        titleLabel.setMinimumWidth(160)
        layout.addWidget(titleLabel)

        detailLabel = QLabel(detail)
        detailLabel.setWordWrap(True)
        themedStyle(detailLabel, lambda: f'color:{status_colors.muted()};')
        layout.addWidget(detailLabel, 1)


class BcImpactPanel(QFrame):
    """Read-only summary of Dynamic Mesh boundary-condition side effects."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self._impact: dict | None = None
        self._buildUi()

    def refresh(self, impact: dict):
        self._impact = impact
        self._populate(impact)

    def showUnavailable(self, reason: str = ''):
        """Render an explicit 'unavailable' state so a failed refresh does not
        leave stale content that looks like valid guidance."""
        self._impact = None
        while self._layout.count() > 1:
            item = self._layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._titleLabel.setText('BC Impact - unavailable')
        self._fieldLabel.setText('')
        self._layout.insertWidget(
            0, _ImpactRow('Error', reason or 'Could not evaluate boundary-condition impact.'))

    @property
    def last_impact(self) -> dict | None:
        return self._impact

    def _buildUi(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header = QWidget()
        header.setObjectName('panelHeader')
        themedStyle(header, lambda: (
            f'QWidget#panelHeader {{ background-color:{status_colors.token("bg.elevated")};'
            ' border-radius:4px; }'))
        headerLayout = QHBoxLayout(header)
        headerLayout.setContentsMargins(8, 4, 8, 4)

        self._titleLabel = QLabel('BC Impact - not yet evaluated')
        titleFont = QFont()
        titleFont.setBold(True)
        self._titleLabel.setFont(titleFont)
        themedStyle(self._titleLabel, lambda: f'color:{status_colors.primary()}; font-size:12px;')
        headerLayout.addWidget(self._titleLabel, 1)

        self._fieldLabel = QLabel('')
        themedStyle(self._fieldLabel, lambda: f'color:{status_colors.muted()}; font-size:10px;')
        headerLayout.addWidget(self._fieldLabel)

        outer.addWidget(header)

        self._scrollArea = QScrollArea()
        self._scrollArea.setWidgetResizable(True)
        self._scrollArea.setMaximumHeight(160)
        self._scrollArea.setFrameShape(QFrame.Shape.NoFrame)

        self._container = QWidget()
        self._layout = QVBoxLayout(self._container)
        self._layout.setContentsMargins(4, 4, 4, 4)
        self._layout.setSpacing(2)
        self._layout.addStretch()

        self._scrollArea.setWidget(self._container)
        outer.addWidget(self._scrollArea)

    def _populate(self, impact: dict):
        while self._layout.count() > 1:
            item = self._layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        requiredFields = impact.get('requiredFields', [])
        boundaries = impact.get('boundaries', [])
        notes = impact.get('notes', [])

        if not requiredFields and not boundaries:
            self._titleLabel.setText('BC Impact - no dynamic mesh boundary fields')
            self._fieldLabel.setText('')
            self._layout.insertWidget(0, _ImpactRow('Fields', 'No point-motion boundary fields are required.'))
            return

        self._titleLabel.setText(f'BC Impact - {len(boundaries)} boundary item(s)')
        self._fieldLabel.setText(', '.join(requiredFields))

        row = 0
        if requiredFields:
            self._layout.insertWidget(row, _ImpactRow('Fields', ', '.join(requiredFields)))
            row += 1

        for boundary in boundaries:
            name = boundary.get('name') or boundary.get('boundary') or ''
            field = boundary.get('generatedField', '')
            boundaryType = boundary.get('generatedBoundaryType', '')
            motionType = boundary.get('pointMotionType', '')
            body = boundary.get('body', '')
            parts = [part for part in (field, boundaryType, motionType, body) if part]
            self._layout.insertWidget(row, _ImpactRow(str(name), ' / '.join(parts)))
            row += 1

        for note in notes:
            self._layout.insertWidget(row, _ImpactRow('Note', note))
            row += 1
