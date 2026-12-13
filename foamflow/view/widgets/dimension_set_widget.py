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
                                QComboBox, QVBoxLayout, QHBoxLayout, QLayout,
                                QSizePolicy)
from foamflow.view.setup.models.themed_style import themedStyle
from foamflow.view.theming import status_colors


# OpenFOAM SI base dimension labels with full names and units
_DIM_LABELS = [
    ('M',  'Mass',                'kg',  'Mass exponent (kg). E.g., pressure [M=1], velocity [M=0].'),
    ('L',  'Length',              'm',   'Length exponent (m). E.g., velocity [L=1], pressure [L=-1].'),
    ('T',  'Time',                's',   'Time exponent (s). E.g., velocity [T=-1], pressure [T=-2].'),
    ('Θ',  'Temperature',         'K',   'Temperature exponent (K). Θ is the Greek letter theta. E.g., temperature field [Θ=1].'),
    ('N',  'Moles',               'kmol', 'Amount of substance exponent (kmol: OpenFOAM counts moles in kilomoles, dimensionSet.H:145). Usually 0 for CFD fields.'),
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
        self._wrapped = False
        self._setupUi()

    def _setupUi(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)
        # the width is decided by the parent; resizeEvent folds the row to 4 + 3
        outer.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)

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
        self._grid = grid
        self._bracketOpen = bracket_open
        self._cells = []        # (symbol label, spinbox, separator or None)

        for i, (short, name, unit, tooltip) in enumerate(_DIM_LABELS):
            col = 1 + i * 2  # leave a small gap column between dims

            # Symbol label in row 0
            lbl = QLabel(short)
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setToolTip(f'<b>{short}</b> — {name} ({unit})<br/><small>{tooltip}</small>')
            themedStyle(lbl, lambda: f'font-weight: bold; color: {status_colors.accent()}; '
                                     'font-size: 11px; padding-bottom: 1px;')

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
            self._spinboxes.append(spin)

            # Thin separator between spinboxes (except last)
            sep = None
            if i < len(_DIM_LABELS) - 1:
                sep = QLabel('·')
                sep.setAlignment(Qt.AlignCenter)
                themedStyle(sep, lambda: f'color: {status_colors.muted()}; font-size: 10px;')
            self._cells.append((lbl, spin, sep))

        # Closing bracket
        bracket_close = QLabel(']')
        bracket_close.setAlignment(Qt.AlignCenter)
        bracket_close.setStyleSheet(f'font-weight: bold; font-size: 14px; color: {status_colors.muted()};')
        self._bracketClose = bracket_close
        self._place(False)

        outer.addWidget(grid_widget)

        # --- Explanatory note ---
        note = QLabel(
            '<b>SI base dimension exponents</b> — '
            'M=mass(kg) · L=length(m) · T=time(s) · '
            'Θ=temperature(K) · N=moles(kmol) · I=current(A) · J=luminosity(cd)'
        )
        themedStyle(note, lambda: f'color: {status_colors.muted()}; font-size: 10px;')
        note.setWordWrap(True)
        note.setTextFormat(Qt.RichText)
        outer.addWidget(note)

        # FA-A15-2: a stored dimension string the exponents cannot show is said, not dropped.
        self._parseError = QLabel()
        self._parseError.setObjectName('dimensionParseError')
        self._parseError.setWordWrap(True)
        themedStyle(self._parseError, lambda: f'color: {status_colors.danger()}; font-size: 11px;')
        self._parseError.hide()
        outer.addWidget(self._parseError)

    # ------------------------------------------------------------------ #
    # Layout: one row of seven, or 4 + 3 when the panel is narrow (UI-B-007)
    # ------------------------------------------------------------------ #

    _ROW_NEEDS = 7 * 56 + 40        # seven 48 px boxes with gaps and the two brackets

    def isWrapped(self) -> bool:
        return self._wrapped

    def _place(self, wrapped: bool) -> None:
        grid = self._grid
        for w in [self._bracketOpen, self._bracketClose] + [x for c in self._cells for x in c if x]:
            grid.removeWidget(w)
        self._wrapped = wrapped
        per_row = 4 if wrapped else len(self._cells)
        grid.addWidget(self._bracketOpen, 0, 0, 2, 1)
        for i, (lbl, spin, sep) in enumerate(self._cells):
            row, pos = 2 * (i // per_row), i % per_row
            col = 1 + pos * 2
            grid.addWidget(lbl, row, col)
            grid.addWidget(spin, row + 1, col)
            if sep is not None:
                last_in_row = pos == per_row - 1 or i == len(self._cells) - 1
                sep.setVisible(not last_in_row)
                if not last_in_row:
                    grid.addWidget(sep, row + 1, col + 1)
        last = len(self._cells) - 1
        close_row = 2 * (last // per_row)
        grid.addWidget(self._bracketClose, close_row, 1 + ((last % per_row) + 1) * 2 - 1, 2, 1)

    _FOLDED_NEEDS = 4 * 56 + 40     # four boxes and the brackets

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        hint.setWidth(min(hint.width(), self._FOLDED_NEEDS))
        return hint

    def resizeEvent(self, event):
        super().resizeEvent(event)
        wrapped = event.size().width() < self._ROW_NEEDS
        if wrapped != self._wrapped:
            self._place(wrapped)
            self.updateGeometry()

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
        # FA-A15-2: the 5-number and named forms are read (dimensionSetIO.C:62-104);
        # an empty string is dimensionless.  What cannot be shown (a fractional or
        # out-of-range exponent, an unknown name) is reported under the boxes.
        try:
            values = parseDimensionString(text)
        except ValueError as e:
            values = [0] * 7
            self._parseError.setText(
                self.tr('The stored dimensions "{0}" cannot be shown here ({1}); '
                        'they were reset to dimensionless.').format(text, e))
            self._parseError.show()
        else:
            self._parseError.hide()
        self._updating_from_preset = True
        for i in range(7):
            self._spinboxes[i].blockSignals(True)
            self._spinboxes[i].setValue(values[i])
            self._spinboxes[i].blockSignals(False)
        self._updating_from_preset = False
        if self._show_presets:
            self._syncPresetCombo()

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

# FA-A15-2: the named dimensions of OpenFOAM 13 (dimensionSets.C:51-146), as [M L T Θ N I J].
def _dims(*v):
    return list(v) + [0] * (7 - len(v))


_NAMED_DIMENSIONS = {
    'mass': _dims(1), 'length': _dims(0, 1), 'time': _dims(0, 0, 1),
    'temperature': _dims(0, 0, 0, 1), 'moles': _dims(0, 0, 0, 0, 1),
    'current': _dims(0, 0, 0, 0, 0, 1), 'luminousIntensity': _dims(0, 0, 0, 0, 0, 0, 1),
    'area': _dims(0, 2), 'volume': _dims(0, 3), 'rate': _dims(0, 0, -1),
    'velocity': _dims(0, 1, -1), 'momentum': _dims(1, 1, -1), 'acceleration': _dims(0, 1, -2),
    'density': _dims(1, -3), 'force': _dims(1, 1, -2), 'energy': _dims(1, 2, -2),
    'power': _dims(1, 2, -3), 'pressure': _dims(1, -1, -2), 'kinematicPressure': _dims(0, 2, -2),
    'compressibility': _dims(0, -2, 2), 'gasConstant': _dims(0, 2, -2, -1),
    'specificHeatCapacity': _dims(0, 2, -2, -1), 'kinematicViscosity': _dims(0, 2, -1),
    'dynamicViscosity': _dims(1, -1, -1), 'thermalConductivity': _dims(1, 1, -3, -1),
    'volumetricFlux': _dims(0, 3, -1), 'massFlux': _dims(1, 0, -1),
}
_EXPONENT_RANGE = (-10, 10)   # the spin boxes' range


def _parseNamedDimensions(text: str) -> list:
    """`density`, `length^2 time^-1`, `mass/volume`, `(energy/mass)/temperature`."""
    import re
    tokens = re.findall(r'[A-Za-z_]\w*|[-+]?\d+(?:\.\d*)?(?:[eE][-+]?\d+)?|[\^*/()]', text)
    if ''.join(tokens) != re.sub(r'\s+', '', text):
        raise ValueError('unreadable characters')
    pos = [0]

    def peek():
        return tokens[pos[0]] if pos[0] < len(tokens) else None

    def take():
        if pos[0] >= len(tokens):
            raise ValueError('incomplete expression')
        pos[0] += 1
        return tokens[pos[0] - 1]

    def factor():
        tok = take()
        if tok == '(':
            value = expr()
            if take() != ')':
                raise ValueError('unbalanced parentheses')
        elif tok in _NAMED_DIMENSIONS:
            value = [float(x) for x in _NAMED_DIMENSIONS[tok]]
        else:
            raise ValueError(f'unknown dimension name {tok!r}')
        if peek() == '^':
            take()
            power = float(take())
            value = [x * power for x in value]
        return value

    def expr():
        value = factor()
        while peek() not in (None, ')'):
            sign = -1.0 if peek() == '/' else 1.0
            if peek() in ('*', '/'):
                take()
            value = [a + sign * b for a, b in zip(value, factor())]
        return value

    value = expr()
    if peek() is not None:
        raise ValueError('unbalanced parentheses')
    return value


def parseDimensionString(text: str) -> list:
    """The seven integer exponents of an OpenFOAM 13 dimension set, or ValueError.

    Numbered form with five or seven numbers (dimensionSetIO.C:79-101), or the named
    form (dimensionSetIO.C:71-76); an empty string is dimensionless.
    """
    cleaned = (text or '').strip()
    if cleaned.startswith('[') and cleaned.endswith(']'):
        cleaned = cleaned[1:-1].strip()
    if not cleaned:
        return [0] * 7
    parts = cleaned.split()
    try:
        numbers = [float(p) for p in parts]
    except ValueError:
        numbers = None
    if numbers is not None:
        if len(numbers) not in (5, 7):
            raise ValueError(f'{len(numbers)} numbers, OpenFOAM reads 5 or 7')
        values = numbers + [0.0] * (7 - len(numbers))
    else:
        values = _parseNamedDimensions(cleaned)
    out = []
    for v in values:
        if not float(v).is_integer():
            raise ValueError(f'the exponent {v:g} is not a whole number')
        if not _EXPONENT_RANGE[0] <= v <= _EXPONENT_RANGE[1]:
            raise ValueError(f'the exponent {v:g} is outside {_EXPONENT_RANGE[0]}..{_EXPONENT_RANGE[1]}')
        out.append(int(v))
    return out
