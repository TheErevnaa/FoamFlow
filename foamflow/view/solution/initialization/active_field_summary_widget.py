# -*- coding: utf-8 -*-
"""
ActiveFieldSummaryWidget — Phase B.

A collapsible expert panel for the Initialization page that displays
the full set of initial fields the adapter will write, enriched with
category, authoring mode, and GUI panel metadata.

Layout:
    ┌─────────────────────────────────────────────────────────────────┐
    │ ▶  Active Field Set — 18 fields resolved        [Valid / …]     │  ← always visible
    │    6 user-authored · 10 generated · 2 output-only               │  ← always visible
    │━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━│
    │  Field        │ Category    │ Authoring        │ GUI Panel       │  ← expanded
    │  U            │ momentum    │ user_authored    │ …               │
    │  p            │ pressure    │ user_authored    │ …               │
    │  k            │ turbulence  │ generated        │ …               │
    │  phi          │ post        │ output_only      │ …               │  (greyed)
    │  flueGas      │ scalar      │ curated          │ …               │  (amber)
    └─────────────────────────────────────────────────────────────────┘
"""

from __future__ import annotations

from typing import List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from foamflow.openfoam.v13.active_field_resolver import (
    AUTHORING_MODE_COLOURS,
    CATEGORY_COLOURS,
    FieldSetStatus,
    ResolvedField,
)
from foamflow.view.theming import themeManager
from foamflow.view.theming import status_colors
from foamflow.commands.initialization import rules as _af

# ---------------------------------------------------------------------------
# Colour palette — resolved from theme tokens so the panel reads in both themes.
# ---------------------------------------------------------------------------
_ROW_ALPHA = 180  # for QColor.setAlpha; tables use named colours so keep full

# Authoring modes that get a subtle accent-tinted row vs. the elevated surface.
_ACCENT_ROWS = {"user_authored", "model_specific", "dynamic_pattern"}
_WARN_ROWS = {"deferred", "curated"}


def _status_text_color(badge_text: str) -> str:
    if badge_text == "Valid":
        return status_colors.success()
    if badge_text == "No fields resolved":
        return status_colors.warning()
    return status_colors.danger()

# S4-unlisted: the order, texts, tooltips and navigation of the rows are the
# rules of foamflow/commands/initialization/rules.py (operation
# initialization.active_fields.get).
_AUTHORING_DISPLAY = _af.AUTHORING_DISPLAY
_AUTHORING_TOOLTIPS = _af.AUTHORING_TOOLTIPS
_FIELD_NAME_TOOLTIPS = _af.FIELD_NAME_TOOLTIPS

# Table columns
_COL_FIELD    = 0
_COL_CATEGORY = 1
_COL_AUTHORING = 2
_COL_PANEL    = 3
_N_COLS       = 4
_COL_HEADERS  = ["Field", "Category", "Authoring", "GUI Panel"]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_item(text: str, align=Qt.AlignmentFlag.AlignLeft) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setTextAlignment(align | Qt.AlignmentFlag.AlignVCenter)
    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return item


def _apply_row_style(
    table: QTableWidget,
    row: int,
    field: ResolvedField,
) -> None:
    if field.authoring_mode in _WARN_ROWS:
        bg = QColor(status_colors.token('bg.hover'))
    elif field.authoring_mode in _ACCENT_ROWS:
        bg = QColor(status_colors.token('bg.hover'))
    else:
        bg = QColor(status_colors.token('bg.elevated'))
    fg_cat   = QColor(CATEGORY_COLOURS.get(field.category, status_colors.primary()))
    fg_auth  = QColor(AUTHORING_MODE_COLOURS.get(field.authoring_mode, status_colors.primary()))
    fg_field = QColor(status_colors.primary())

    if field.is_output_only:
        fg_field = QColor(status_colors.muted())

    for col in range(_N_COLS):
        item = table.item(row, col)
        if item is None:
            continue
        item.setBackground(bg)
        if col == _COL_FIELD:
            item.setForeground(fg_field)
            if field.is_phase_qualified:
                font = item.font()
                font.setBold(True)
                item.setFont(font)
            if field.is_output_only or field.is_curated:
                font = item.font()
                font.setItalic(True)
                item.setFont(font)
        elif col == _COL_CATEGORY:
            item.setForeground(fg_cat)
        elif col == _COL_AUTHORING:
            item.setForeground(fg_auth)


# ---------------------------------------------------------------------------
# Widget
# ---------------------------------------------------------------------------

class ActiveFieldSummaryWidget(QWidget):
    """
    Collapsible expert panel showing the resolved active field set.

    Signals
    -------
    fieldNavigationRequested(str)
        Emitted when the user clicks a navigable field row.
        Payload is the canonical field name (e.g. "k", "alpha.water").
        Connected in Phase C to ``InitializationPage._navigateToField``.
    """

    fieldNavigationRequested = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._fields: List[ResolvedField] = []
        self._expanded = False
        self._setup_ui()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def populate(
        self,
        resolved_fields: List[ResolvedField],
        status: FieldSetStatus,
    ) -> None:
        """Refresh the widget from a new resolver result."""
        self._fields = resolved_fields
        self._refresh_header(status)
        self._build_table(resolved_fields)

    def clear(self) -> None:
        """Reset to empty / unconfigured state."""
        self._fields = []
        self._title_label.setText(_af.EMPTY_HEADER['title'])
        self._badge_label.setText(_af.EMPTY_HEADER['badge'])
        self._status_label.setText(_af.EMPTY_HEADER['status'])
        self._table.setRowCount(0)

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 4, 0, 4)
        root.setSpacing(2)

        # ── Separator line above the panel ───────────────────────────
        self._sep = sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setFrameShadow(QFrame.Shadow.Sunken)
        root.addWidget(sep)

        # ── Header row (always visible) ───────────────────────────────
        self._header_frame = header_frame = QFrame()
        header_layout = QVBoxLayout(header_frame)
        header_layout.setContentsMargins(8, 6, 8, 6)
        header_layout.setSpacing(2)

        # Top row: toggle button + title + status badge
        top_row = QHBoxLayout()
        top_row.setSpacing(6)

        self._toggle_btn = QPushButton("▶")
        self._toggle_btn.setObjectName('toggle_btn')
        self._toggle_btn.setFlat(True)
        self._toggle_btn.setFixedSize(28, 24)
        self._toggle_btn.clicked.connect(self._toggle_expand)
        top_row.addWidget(self._toggle_btn)

        self._title_label = QLabel("Active Field Set — resolving…")
        top_row.addWidget(self._title_label, 1)

        self._status_label = QLabel()
        self._status_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        top_row.addWidget(self._status_label)
        header_layout.addLayout(top_row)

        # Second row: badge breakdown
        self._badge_label = QLabel()
        header_layout.addWidget(self._badge_label)

        root.addWidget(header_frame)

        # ── Table (hidden by default) ─────────────────────────────────
        self._table = QTableWidget()
        self._table.setColumnCount(_N_COLS)
        self._table.setHorizontalHeaderLabels(_COL_HEADERS)
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setAlternatingRowColors(False)   # we do our own row colouring
        self._table.setShowGrid(True)
        self._table.setGridStyle(Qt.PenStyle.DotLine)

        hh = self._table.horizontalHeader()
        hh.setSectionResizeMode(_COL_FIELD,     QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(_COL_CATEGORY,  QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(_COL_AUTHORING, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(_COL_PANEL,     QHeaderView.ResizeMode.Stretch)

        self._table.setVisible(False)
        self._table.setMaximumHeight(320)
        self._table.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum
        )
        self._table.cellClicked.connect(self._on_cell_clicked)
        self._table.setMouseTracking(True)
        root.addWidget(self._table)

        self._status = None
        self._applyTheme()
        themeManager.themeChanged.connect(self._onThemeChanged)

    # ------------------------------------------------------------------
    # Theming
    # ------------------------------------------------------------------

    def _applyTheme(self) -> None:
        t = status_colors.token
        self._sep.setStyleSheet(f"color: {t('border')};")
        self._header_frame.setStyleSheet(
            f"QFrame {{ background: {t('bg.elevated')}; border-radius: 4px; }}"
        )
        self._toggle_btn.setStyleSheet(
            f"QPushButton {{ font-size: 10px; color: {t('text.muted')}; border: none; }}"
            f"QPushButton:hover {{ color: {t('text.primary')}; }}"
        )
        self._title_label.setStyleSheet(
            f"font-weight: 600; font-size: 11px; color: {t('text.primary')};"
        )
        self._badge_label.setStyleSheet(
            f"font-size: 10px; color: {t('text.muted')}; margin-left: 26px;"
        )
        self._table.setStyleSheet(
            f"QTableWidget {{ border: 1px solid {t('border')}; font-size: 11px; }}"
            f"QTableWidget::item {{ padding: 3px 6px; }}"
            f"QTableWidget::item:selected {{ background: {t('selection.bg')}; color: {t('text.primary')}; }}"
            f"QHeaderView::section {{"
            f"  background-color: {t('bg.base')};"
            f"  font-size: 10px; font-weight: 600; color: {t('text.muted')};"
            f"  padding: 4px; border: none; border-bottom: 1px solid {t('border')};"
            f"}}"
        )

    def _onThemeChanged(self, *_) -> None:
        self._applyTheme()
        if self._status is not None:
            self._refresh_header(self._status)
            self._build_table(self._fields)

    # ------------------------------------------------------------------
    # Header refresh
    # ------------------------------------------------------------------

    def _refresh_header(self, status: FieldSetStatus) -> None:
        self._status = status
        head = _af.header(status)
        self._title_label.setText(head['title'])
        self._title_label.setToolTip(head['title_tooltip'])

        # Status badge colour
        badge_text = head['status']
        badge_colour = _status_text_color(badge_text)
        bg_colour = status_colors.token('bg.hover')
        self._status_label.setText(badge_text)
        self._status_label.setStyleSheet(
            f"font-size: 10px; font-weight: 600; padding: 1px 6px; "
            f"border-radius: 3px; background: {bg_colour}; color: {badge_colour};"
        )

        # Badge breakdown
        self._badge_label.setText(head['badge'])

    # ------------------------------------------------------------------
    # Table population
    # ------------------------------------------------------------------

    def _build_table(self, fields: List[ResolvedField]) -> None:
        self._table.setRowCount(0)
        if not fields:
            return

        # Group: base fields first, then phase-qualified, output-only last
        ordered = _af.ordered_fields(fields)

        self._table.setRowCount(len(ordered))
        for row, f in enumerate(ordered):
            values = _af.field_row(f)
            field_item = _make_item(values['field'])
            field_item.setToolTip(values['tooltip'])

            self._table.setItem(row, _COL_FIELD, field_item)
            self._table.setItem(row, _COL_CATEGORY, _make_item(values['category']))
            self._table.setItem(row, _COL_AUTHORING, _make_item(values['authoring']))
            self._table.setItem(row, _COL_PANEL, _make_item(values['panel']))

            # Apply row colour and font styles
            _apply_row_style(self._table, row, f)

            # Store canonical name in row for navigation
            self._table.item(row, _COL_FIELD).setData(
                Qt.ItemDataRole.UserRole, f.canonical_name
            )

        self._table.resizeRowsToContents()

    # ------------------------------------------------------------------
    # Expand / collapse
    # ------------------------------------------------------------------

    def _toggle_expand(self) -> None:
        self._expanded = not self._expanded
        self._table.setVisible(self._expanded)
        self._toggle_btn.setText("▼" if self._expanded else "▶")

    # ------------------------------------------------------------------
    # Phase C: row click navigation
    # ------------------------------------------------------------------

    def _on_cell_clicked(self, row: int, col: int) -> None:
        item = self._table.item(row, _COL_FIELD)
        if item is None:
            return
        canonical = item.data(Qt.ItemDataRole.UserRole)
        if canonical:
            target, tip = _af.navigation(self._fields, canonical)
            if target is None:
                QToolTip.showText(self._table.cursor().pos(), tip, self._table)
                return
            self.fieldNavigationRequested.emit(target)
