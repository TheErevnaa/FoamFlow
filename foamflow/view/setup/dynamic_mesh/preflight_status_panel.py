#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Preflight status panel widget for the Dynamic Mesh workbench.

Displays DynamicMeshPreflightService results in a collapsible panel with
colour-coded severity rows.  Designed to be embedded in DynamicMeshPage
as a dockable bottom section.

Usage::

    panel = PreflightStatusPanel(parent)
    panel.refresh(dynamic_mesh)   # call after save() or on page show
"""
from __future__ import annotations

from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QVBoxLayout, QWidget,
)

from foamflow.services.dynamic_mesh.dynamic_mesh_preflight import (
    DynamicMeshPreflightService,
    PreflightResult,
    PreflightSeverity,
)

from foamflow.view.theming import status_colors
from foamflow.view.setup.themed_style import themedStyle

# Severity → icon glyph. Colors come from theme status tokens at call time.
_SEV_ICON: dict = {
    PreflightSeverity.INFO:    'ℹ',
    PreflightSeverity.WARNING: '⚠',
    PreflightSeverity.ERROR:   '✖',
    PreflightSeverity.BLOCKED: '⛔',
}


def _sevStyle(severity):
    icon = _SEV_ICON.get(severity, '•')
    if severity == PreflightSeverity.INFO:
        return icon, status_colors.accent()
    if severity == PreflightSeverity.WARNING:
        return icon, status_colors.warning()
    if severity in (PreflightSeverity.ERROR, PreflightSeverity.BLOCKED):
        return icon, status_colors.danger()
    return icon, status_colors.muted()


class _IssueRow(QWidget):
    """Single issue row: [icon] [code] message."""

    def __init__(self, issue, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        icon_text, _colour = _sevStyle(issue.severity)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(6)

        icon_lbl = QLabel(icon_text)
        themedStyle(icon_lbl, lambda: f'color:{_sevStyle(issue.severity)[1]}; font-size:14px;')
        icon_lbl.setFixedWidth(18)
        layout.addWidget(icon_lbl)

        code_lbl = QLabel(issue.code)
        bold_font = QFont()
        bold_font.setBold(True)
        code_lbl.setFont(bold_font)
        themedStyle(code_lbl, lambda: f'color:{_sevStyle(issue.severity)[1]};')
        code_lbl.setFixedWidth(200)
        layout.addWidget(code_lbl)

        msg_lbl = QLabel(issue.message)
        msg_lbl.setWordWrap(True)
        msg_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout.addWidget(msg_lbl, 1)


class PreflightStatusPanel(QFrame):
    """Collapsible preflight status panel for the dynamic mesh workbench.

    Attributes:
        _service:   Singleton service used to run checks.
        _result:    Most recent preflight result (or None if not yet run).
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.StyledPanel)

        self._service = DynamicMeshPreflightService()
        self._result: PreflightResult | None = None
        self._expanded = True

        self._buildUi()

    # ── Public API ────────────────────────────────────────────────────────────

    def refresh(self, dynamic_mesh, backend: str = 'openfoam_v13') -> PreflightResult:
        """Run all preflight checks and update the panel.

        Args:
            dynamic_mesh: Root DynamicMesh model object.
            backend:      Backend identifier string for capability checks.

        Returns:
            The PreflightResult so callers can act on errors.
        """
        self._result = self._service.run(dynamic_mesh, backend=backend)
        self._populate(self._result)
        return self._result

    def showUnavailable(self, reason: str = ''):
        """Render an explicit 'unavailable' state so a failed refresh does not
        leave a stale preflight verdict that looks valid."""
        self._result = None
        while self._issueLayout.count() > 1:
            item = self._issueLayout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._setDot(status_colors.muted)
        self._titleLbl.setText('Preflight — unavailable')
        row = QLabel('  ⚠  ' + (reason or 'Preflight checks could not run.'))
        themedStyle(row, lambda: f'color:{status_colors.muted()}; padding:4px;')
        self._issueLayout.insertWidget(0, row)

    @property
    def last_result(self) -> PreflightResult | None:
        return self._result

    # ── Private ───────────────────────────────────────────────────────────────

    def _buildUi(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Header bar
        header = QWidget()
        header.setObjectName('preflightHeader')
        themedStyle(header, lambda: (
            f'QWidget#preflightHeader {{ background-color:{status_colors.token("bg.elevated")};'
            ' border-radius:4px; }'))
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(8, 4, 8, 4)

        self._statusDot = QLabel('●')
        self._setDot(status_colors.muted)
        h_layout.addWidget(self._statusDot)

        self._titleLbl = QLabel('Preflight — not yet run')
        title_font = QFont()
        title_font.setBold(True)
        self._titleLbl.setFont(title_font)
        themedStyle(self._titleLbl, lambda: f'color:{status_colors.primary()}; font-size:12px;')
        h_layout.addWidget(self._titleLbl, 1)

        self._toggleBtn = QPushButton('▲')
        self._toggleBtn.setObjectName('toggleBtn')
        self._toggleBtn.setFixedSize(26, 26)      # UI-F-010: one size for every disclosure arrow
        self._toggleBtn.setFlat(True)
        self._toggleBtn.setToolTip('Show or hide the preflight issue list')
        themedStyle(self._toggleBtn, lambda: f'color:{status_colors.muted()}; font-size:10px;')
        self._toggleBtn.clicked.connect(self._toggleExpand)
        h_layout.addWidget(self._toggleBtn)

        outer.addWidget(header)

        # Scrollable issue list
        self._scrollArea = QScrollArea()
        self._scrollArea.setWidgetResizable(True)
        self._scrollArea.setMaximumHeight(200)
        self._scrollArea.setFrameShape(QFrame.Shape.NoFrame)

        self._issueContainer = QWidget()
        self._issueLayout = QVBoxLayout(self._issueContainer)
        self._issueLayout.setContentsMargins(4, 4, 4, 4)
        self._issueLayout.setSpacing(2)
        self._issueLayout.addStretch()

        self._scrollArea.setWidget(self._issueContainer)
        outer.addWidget(self._scrollArea)

    def _setDot(self, colourFn):
        """Status dot whose colour is re-read from the theme on a live switch."""
        themedStyle(self._statusDot, lambda: f'color:{colourFn()}; font-size:12px;')

    def _toggleExpand(self):
        self._expanded = not self._expanded
        self._scrollArea.setVisible(self._expanded)
        self._toggleBtn.setText('▲' if self._expanded else '▼')

    def _populate(self, result: PreflightResult):
        # Clear old rows (leave stretch at end)
        while self._issueLayout.count() > 1:
            item = self._issueLayout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        if not result.issues:
            row = QLabel('  ✔  All preflight checks passed.')
            themedStyle(row, lambda: f'color:{status_colors.success()}; padding:4px;')
            self._issueLayout.insertWidget(0, row)
            self._setDot(status_colors.success)
            self._titleLbl.setText('Preflight — OK')
            return

        for i, issue in enumerate(result.issues):
            self._issueLayout.insertWidget(i, _IssueRow(issue))

        n_errors = len(result.errors())
        n_warns  = len(result.warnings())

        if result.blocked:
            dot_colour, summary = status_colors.danger, f'Preflight — BLOCKED ({n_errors} error(s))'
        elif result.has_errors:
            dot_colour, summary = status_colors.danger, f'Preflight — {n_errors} error(s), {n_warns} warning(s)'
        else:
            dot_colour, summary = status_colors.warning, f'Preflight — {n_warns} warning(s)'

        self._setDot(dot_colour)
        self._titleLbl.setText(summary)
