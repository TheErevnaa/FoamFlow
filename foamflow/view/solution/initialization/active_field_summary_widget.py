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

_AUTHORING_DISPLAY: dict[str, str] = {
    "user_authored":     "user-authored",
    "generated_default": "generated",
    "model_specific":    "model-specific",
    "dynamic_pattern":   "dynamic",
    "output_only":       "output-only",
    "deferred":          "curated ⏳",
    "curated":           "curated ⏳",
}

_AUTHORING_TOOLTIPS: dict[str, str] = {
    "user_authored":
        "You set the initial value for this field in the Initialization panel.",
    "generated_default":
        "This field is generated automatically from your solver settings "
        "(e.g. turbulent viscosity from k and ε).",
    "model_specific":
        "This field is required by the active physical model and is written "
        "with model-specific defaults.",
    "dynamic_pattern":
        "This field is generated dynamically from phase/species names in your "
        "material configuration.",
    "output_only":
        "This is a solver-generated or post-processing field (e.g. phi, Phi, "
        "mag(U)). It cannot be set by the user — OpenFOAM writes it.",
    "deferred":
        "This field is planned for a future workflow (e.g. flueGas for the "
        "stack-plume model). The writer exists in principle but is not yet "
        "fully wired for your current configuration.",
    "curated":
        "This field is curated — it is tracked in the field manifest and will "
        "be enabled when the corresponding workflow is available.",
}

# Per-field-name tooltip overrides (take precedence over authoring-mode tooltips).
# Used for fields where the authoring-mode tooltip would be ambiguous.
_FIELD_NAME_TOOLTIPS: dict[str, str] = {
    "T.solid":
        "Porous solid-matrix temperature (non-LTE model).\n\n"
        "This field is written when the porous non-local-thermal-equilibrium "
        "(non-LTE) model is enabled in the Porous Zone settings.  The phase "
        "name \"solid\" is a fixed OpenFOAM v13 convention referring to the "
        "porous solid matrix — it is NOT a user-defined material phase.\n\n"
        "This is distinct from T.air, T.water, etc., which are per-phase "
        "temperatures in compressible VoF cases.\n\n"
        "Reference: tutorials/fluid/blockedChannel/0/T.solid\n"
        "GUI gate (future sprint): Setup \u2192 Cell Zones \u2192 Porous Zone "
        "\u2192 Thermal tab.",
}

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
        self._title_label.setText("Active Field Set — not yet configured")
        self._badge_label.setText("")
        self._status_label.setText("")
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
        self._toggle_btn.setFixedSize(20, 20)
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
        # Title
        if status.total == 0:
            self._title_label.setText("Active Field Set — no fields resolved")
        else:
            self._title_label.setText(
                f"Active Field Set — {status.total} field{'s' if status.total != 1 else ''} resolved"
            )

        # Status badge colour
        badge_text = status.status_text
        badge_colour = _status_text_color(badge_text)
        bg_colour = status_colors.token('bg.hover')
        self._status_label.setText(badge_text)
        self._status_label.setStyleSheet(
            f"font-size: 10px; font-weight: 600; padding: 1px 6px; "
            f"border-radius: 3px; background: {bg_colour}; color: {badge_colour};"
        )

        # Badge breakdown
        self._badge_label.setText(status.label)

    # ------------------------------------------------------------------
    # Table population
    # ------------------------------------------------------------------

    def _build_table(self, fields: List[ResolvedField]) -> None:
        self._table.setRowCount(0)
        if not fields:
            return

        # Group: base fields first, then phase-qualified, output-only last
        ordered = sorted(
            fields,
            key=lambda f: (
                2 if f.is_output_only else (1 if f.is_phase_qualified else 0),
                f.category,
                f.canonical_name,
            ),
        )

        self._table.setRowCount(len(ordered))
        for row, f in enumerate(ordered):
            # Field name
            field_item = _make_item(f.canonical_name)
            # Tool-tip: field-name override first, then authoring-mode fallback
            tip = _FIELD_NAME_TOOLTIPS.get(
                f.canonical_name,
                _AUTHORING_TOOLTIPS.get(f.authoring_mode, ""),
            )
            if f.is_output_only:
                tip = _AUTHORING_TOOLTIPS["output_only"]
            if f.is_curated:
                tip = _AUTHORING_TOOLTIPS["deferred"]
            if f.nav_hint:
                tip += "\n\nClick to navigate to the relevant GUI section."
            field_item.setToolTip(tip)

            self._table.setItem(row, _COL_FIELD, field_item)
            self._table.setItem(
                row, _COL_CATEGORY, _make_item(f.category)
            )
            self._table.setItem(
                row, _COL_AUTHORING,
                _make_item(_AUTHORING_DISPLAY.get(f.authoring_mode, f.authoring_mode))
            )
            self._table.setItem(
                row, _COL_PANEL, _make_item(f.gui_panel or "—")
            )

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
            # Find corresponding field object to check if navigable
            for f in self._fields:
                if f.canonical_name == canonical:
                    if f.is_output_only or f.is_curated:
                        tip = _AUTHORING_TOOLTIPS.get(
                            f.authoring_mode, "No navigation target."
                        )
                        QToolTip.showText(
                            self._table.cursor().pos(), tip, self._table
                        )
                        return
                    break
            self.fieldNavigationRequested.emit(canonical)
