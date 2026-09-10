# -*- coding: utf-8 -*-
"""
P2-A: Dimension-Set Widget.

A seven-component editor for OpenFOAM dimension sets [M L T Θ N I J].
Parses and emits OpenFOAM-format dimension strings at the data boundary,
so users never need to type raw dimension-set syntax.

The widget renders in two rows for readability:
  Row 0: short symbol labels (M, L, T, Θ, N, I, J) with full-name tooltips
  Row 1: integer spinboxes for each exponent
  Row 2 (optional): presets dropdown + explanatory note

Usage:
    from foamflow.view.widgets.dimension_set_widget import DimensionSetWidget
    dim_widget = DimensionSetWidget()
    dim_widget.setDimensionString('[0 2 -1 0 0 0 0]')
    print(dim_widget.dimensionString())  # -> '[0 2 -1 0 0 0 0]'
"""

from PySide6.QtCore import Signal, Qt
from PySide6.QtWidgets import (QWidget, QLabel, QSpinBox, QGridLayout,
                                QComboBox, QVBoxLayout, QHBoxLayout,
                                QSizePolicy)
from foamflow.view.theming import status_colors


# OpenFOAM SI base dimension labels with full names and units
_DIM_LABELS = [
    ('M',  'Mass',                'kg',  'Mass exponent (kg). E.g., pressure [M=1], velocity [M=0].'),
    ('L',  'Length',              'm',   'Length exponent (m). E.g., velocity [L=1], pressure [L=-1].'),
    ('T',  'Time',                's',   'Time exponent (s). E.g., velocity [T=-1], pressure [T=-2].'),
    ('Θ',  'Temperature',         'K',   'Temperature exponent (K). Θ is the Greek letter theta. E.g., temperature field [Θ=1].'),
    ('N',  'Moles',               'mol', 'Amount of substance exponent (mol). Usually 0 for CFD fields.'),
    ('I',  'Electric Current',    'A',   'Electric current exponent (A). Usually 0 for CFD fields.'),
    ('J',  'Luminous Intensity',  'cd',  'Luminous intensity exponent (cd). Usually 0 for CFD fields.'),
]

# Common presets for quick selection — exposed in the UI dropdown
DIMENSION_PRESETS = {
    'Custom': None,                               # placeholder; user-edited
    '── Common ──': None,                         # separator
    'Dimensionless  [ ]': [0, 0, 0, 0, 0, 0, 0],
    'Velocity  [m/s]': [0, 1, -1, 0, 0, 0, 0],
    'Pressure  [Pa]': [1, -1, -2, 0, 0, 0, 0],
    'Temperature  [K]': [0, 0, 0, 1, 0, 0, 0],
    'Density  [kg/m³]': [1, -3, 0, 0, 0, 0, 0],
    'Dynamic Viscosity  [Pa·s]': [1, -1, -1, 0, 0, 0, 0],
    'Kinematic Viscosity  [m²/s]': [0, 2, -1, 0, 0, 0, 0],
    '── Energy ──': None,
    'Specific Energy  [J/kg]': [0, 2, -2, 0, 0, 0, 0],
    'Heat Flux  [W/m²]': [1, 0, -3, 0, 0, 0, 0],
    'Thermal Conductivity  [W/m·K]': [1, 1, -3, -1, 0, 0, 0],
    '── Turbulence ──': None,
    'Turb. Kinetic Energy  [m²/s²]': [0, 2, -2, 0, 0, 0, 0],
    'Dissipation Rate  [m²/s³]': [0, 2, -3, 0, 0, 0, 0],
    'Specific Dissipation Rate ω  [1/s]': [0, 0, -1, 0, 0, 0, 0],
    '── Forces ──': None,
    'Force  [N]': [1, 1, -2, 0, 0, 0, 0],
    'Power  [W]': [1, 2, -3, 0, 0, 0, 0],
}


class DimensionSetWidget(QWidget):
    """Seven-component dimension-set editor for OpenFOAM [M L T Θ N I J].

    Renders as a compact 2-row grid (symbol label + spinbox per dimension)
    with an optional preset selector dropdown and an explanatory note label.
    """

    dimensionChanged = Signal(str)

    def __init__(self, parent=None, show_presets=True):
        super().__init__(parent)
        self._spinboxes = []
        self._show_presets = show_presets
        self._updating_from_preset = False
        self._setupUi()

    def _setupUi(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)

        # --- Presets dropdown (optional) ---
        if self._show_presets:
            preset_row = QHBoxLayout()
            preset_row.setContentsMargins(0, 0, 0, 0)
            preset_lbl = QLabel('Preset:')
            preset_lbl.setStyleSheet(f'color: {status_colors.muted()}; font-size: 11px;')
            self._presetCombo = QComboBox()
            self._presetCombo.setObjectName('presetCombo')
            self._presetCombo.setToolTip(
                'Select a common dimension set as a starting point.\n'
                'Editing any spinbox below will switch this to "Custom".')
            self._presetCombo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            for label, values in DIMENSION_PRESETS.items():
                if values is None and label.startswith('──'):
                    # Separator-style label — disabled item
                    self._presetCombo.addItem(label)
                    idx = self._presetCombo.count() - 1
                    self._presetCombo.model().item(idx).setEnabled(False)
                else:
                    self._presetCombo.addItem(label, values)
            self._presetCombo.currentIndexChanged.connect(self._onPresetChanged)
            preset_row.addWidget(preset_lbl)
            preset_row.addWidget(self._presetCombo)
            outer.addLayout(preset_row)

        # --- 2-row grid: symbol labels (row 0) + spinboxes (row 1) ---
        grid_widget = QWidget()
        grid = QGridLayout(grid_widget)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(3)
        grid.setHorizontalSpacing(6)

        # Opening bracket
        bracket_open = QLabel('[')
        bracket_open.setAlignment(Qt.AlignCenter)
        bracket_open.setStyleSheet(f'font-weight: bold; font-size: 14px; color: {status_colors.muted()};')
        grid.addWidget(bracket_open, 0, 0, 2, 1)  # spans both rows

        for i, (short, name, unit, tooltip) in enumerate(_DIM_LABELS):
            col = 1 + i * 2  # leave a small gap column between dims

            # Symbol label in row 0
            lbl = QLabel(short)
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setToolTip(f'<b>{short}</b> — {name} ({unit})<br/><small>{tooltip}</small>')
            lbl.setStyleSheet(
                'font-weight: bold; color: #5b9bd5; font-size: 11px; '
                'padding-bottom: 1px;'
            )
            grid.addWidget(lbl, 0, col)

            # Spinbox in row 1
            spin = QSpinBox()
            spin.setObjectName(f'dimExponent_{short}')
            spin.setRange(-10, 10)
            spin.setValue(0)
            spin.setAlignment(Qt.AlignCenter)
            spin.setToolTip(f'<b>{short} — {name}</b> ({unit})<br/>'
                            f'Set the exponent for the {name.lower()} dimension.<br/>'
                            f'<small>{tooltip}</small>')
            spin.setMinimumWidth(48)
            spin.setMaximumWidth(62)
            spin.valueChanged.connect(self._onSpinChanged)
            grid.addWidget(spin, 1, col)
            self._spinboxes.append(spin)

            # Thin separator column between spinboxes (except last)
            if i < len(_DIM_LABELS) - 1:
                sep = QLabel('·')
                sep.setAlignment(Qt.AlignCenter)
                sep.setStyleSheet(f'color: {status_colors.muted()}; font-size: 10px;')
                grid.addWidget(sep, 1, col + 1)

        # Closing bracket
        bracket_close = QLabel(']')
        bracket_close.setAlignment(Qt.AlignCenter)
        bracket_close.setStyleSheet(f'font-weight: bold; font-size: 14px; color: {status_colors.muted()};')
        last_col = 1 + len(_DIM_LABELS) * 2
        grid.addWidget(bracket_close, 0, last_col, 2, 1)

        outer.addWidget(grid_widget)

        # --- Explanatory note ---
        note = QLabel(
            '<span style="color:#666; font-size:10px;">'
            '<b>SI base dimension exponents</b> — '
            'M=mass(kg) · L=length(m) · T=time(s) · '
            'Θ=temperature(K) · N=moles · I=current(A) · J=luminosity(cd)'
            '</span>'
        )
        note.setWordWrap(True)
        note.setTextFormat(Qt.RichText)
        outer.addWidget(note)

    # ------------------------------------------------------------------ #
    # Slots                                                                #
    # ------------------------------------------------------------------ #

    def _onPresetChanged(self, index):
        """Apply a preset to the spinboxes when the dropdown selection changes."""
        if self._updating_from_preset:
            return
        values = self._presetCombo.itemData(index)
        if values is None:
            return  # separator or 'Custom'
        self._updating_from_preset = True
        for i, val in enumerate(values[:7]):
            self._spinboxes[i].blockSignals(True)
            self._spinboxes[i].setValue(int(val))
            self._spinboxes[i].blockSignals(False)
        self._updating_from_preset = False
        self.dimensionChanged.emit(self.dimensionString())

    def _onSpinChanged(self):
        """When any spinbox changes, switch preset combo to 'Custom'."""
        if not self._updating_from_preset:
            if self._show_presets:
                self._presetCombo.blockSignals(True)
                self._presetCombo.setCurrentIndex(0)  # 'Custom'
                self._presetCombo.blockSignals(False)
        self.dimensionChanged.emit(self.dimensionString())

    # ------------------------------------------------------------------ #
    # Public API (unchanged from original)                                 #
    # ------------------------------------------------------------------ #

    def dimensionString(self) -> str:
        """Return the dimension set as OpenFOAM format string, e.g., '[0 2 -1 0 0 0 0]'."""
        values = [spin.value() for spin in self._spinboxes]
        return '[' + ' '.join(str(v) for v in values) + ']'

    def setDimensionString(self, text: str):
        """Parse an OpenFOAM dimension-set string and set the spinboxes.

        Accepts formats like '[0 2 -1 0 0 0 0]' or '0 2 -1 0 0 0 0'.
        """
        try:
            cleaned = text.strip().strip('[]')
            parts = cleaned.split()
            if len(parts) >= 7:
                self._updating_from_preset = True
                for i in range(7):
                    val = int(float(parts[i]))
                    self._spinboxes[i].blockSignals(True)
                    self._spinboxes[i].setValue(val)
                    self._spinboxes[i].blockSignals(False)
                self._updating_from_preset = False
                # Try to match the new values to a preset
                if self._show_presets:
                    self._syncPresetCombo()
        except (ValueError, IndexError):
            # If parsing fails, reset to dimensionless
            for spin in self._spinboxes:
                spin.blockSignals(True)
                spin.setValue(0)
                spin.blockSignals(False)

    def dimensions(self) -> list[int]:
        """Return the dimension exponents as a list of 7 integers."""
        return [spin.value() for spin in self._spinboxes]

    def setDimensions(self, values: list[int]):
        """Set dimension exponents from a list of 7 integers."""
        self._updating_from_preset = True
        for i, val in enumerate(values[:7]):
            self._spinboxes[i].blockSignals(True)
            self._spinboxes[i].setValue(int(val))
            self._spinboxes[i].blockSignals(False)
        self._updating_from_preset = False
        if self._show_presets:
            self._syncPresetCombo()

    def setReadOnly(self, readonly: bool):
        """Make the widget read-only or editable."""
        for spin in self._spinboxes:
            spin.setReadOnly(readonly)
            spin.setButtonSymbols(
                QSpinBox.NoButtons if readonly else QSpinBox.UpDownArrows)
        if self._show_presets:
            self._presetCombo.setEnabled(not readonly)

    # ------------------------------------------------------------------ #
    # Internal helpers                                                     #
    # ------------------------------------------------------------------ #

    def _syncPresetCombo(self):
        """Match current spinbox values to a preset entry if possible."""
        if not self._show_presets:
            return
        current = [spin.value() for spin in self._spinboxes]
        for i in range(self._presetCombo.count()):
            values = self._presetCombo.itemData(i)
            if values is not None and list(values) == current:
                self._presetCombo.blockSignals(True)
                self._presetCombo.setCurrentIndex(i)
                self._presetCombo.blockSignals(False)
                return
        # No match — set to Custom
        self._presetCombo.blockSignals(True)
        self._presetCombo.setCurrentIndex(0)
        self._presetCombo.blockSignals(False)
