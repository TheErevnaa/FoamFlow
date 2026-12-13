# -*- coding: utf-8 -*-
"""
P1-C: Shared numeric validator helpers.

Provides factory functions for creating QDoubleValidators by physical quantity,
and a utility to apply validators + unit tooltips to QLineEdit widgets.

Usage:
    from foamflow.view.widgets.numeric_validators import apply_numeric_validator
    apply_numeric_validator(self._pressureEdit, 'pressure')
    apply_numeric_validator(self._tempEdit, 'temperature')
    apply_numeric_validator(self._emissivityEdit, 'ratio')
"""

from PySide6.QtGui import QDoubleValidator, QValidator


# Physical quantity → (min, max, decimals, notation, tooltip_suffix)
_QUANTITY_SPECS = {
    # Generic signed scientific notation
    'generic': (-1e30, 1e30, 10, QDoubleValidator.ScientificNotation, ''),
    'generic_positive': (0.0, 1e30, 10, QDoubleValidator.ScientificNotation, ''),

    # Velocity components: signed, scientific notation
    'velocity': (-1e10, 1e10, 8, QDoubleValidator.ScientificNotation, 'm/s'),

    # Pressure: signed (gauge pressure common), scientific notation
    'pressure': (-1e15, 1e15, 8, QDoubleValidator.ScientificNotation, 'Pa'),

    # Temperature: absolute zero to very high, standard notation
    'temperature': (0.0, 1e8, 6, QDoubleValidator.StandardNotation, 'K'),

    # Length / area: non-negative
    'length': (0.0, 1e15, 8, QDoubleValidator.ScientificNotation, 'm'),
    'area': (0.0, 1e15, 8, QDoubleValidator.ScientificNotation, 'm²'),

    # Ratios / fractions / emissivity: bounded 0 to 1
    'ratio': (0.0, 1.0, 6, QDoubleValidator.StandardNotation, 'dimensionless [0–1]'),
    'emissivity': (0.0, 1.0, 6, QDoubleValidator.StandardNotation, 'dimensionless [0–1]'),

    # Turbulence intensity: bounded 0 to 1 (fractional)
    'turbulence_intensity': (0.0, 1.0, 6, QDoubleValidator.StandardNotation, 'dimensionless [0–1]'),

    # Turbulence viscosity ratio: non-negative
    'viscosity_ratio': (0.0, 1e12, 6, QDoubleValidator.ScientificNotation, 'dimensionless'),

    # Direction components: signed, unnormalized allowed
    'direction': (-1e10, 1e10, 8, QDoubleValidator.StandardNotation, 'dimensionless'),

    # Angle: +/- 180 degrees
    'angle': (-180.0, 180.0, 6, QDoubleValidator.StandardNotation, 'degrees'),

    # Convergence / tolerance: small positive scientific notation
    'tolerance': (0.0, 1.0, 12, QDoubleValidator.ScientificNotation, 'dimensionless'),

    # Under-relaxation: 0 to 1
    'relaxation': (0.0, 1.0, 4, QDoubleValidator.StandardNotation, 'dimensionless [0–1]'),

    # Density: positive
    'density': (0.0, 1e10, 6, QDoubleValidator.ScientificNotation, 'kg/m³'),

    # Specific heat
    'specific_heat': (0.0, 1e10, 6, QDoubleValidator.ScientificNotation, 'J/(kg·K)'),

    # Viscosity
    'viscosity': (0.0, 1e10, 10, QDoubleValidator.ScientificNotation, 'Pa·s'),

    # Thermal conductivity
    'thermal_conductivity': (0.0, 1e10, 6, QDoubleValidator.ScientificNotation, 'W/(m·K)'),

    # Molecular weight
    'molecular_weight': (0.0, 1e6, 6, QDoubleValidator.StandardNotation, 'kg/kmol'),

    # Irradiance / solar
    'irradiance': (0.0, 5000.0, 2, QDoubleValidator.StandardNotation, 'W/m²'),

    # Albedo: 0 to 1
    'albedo': (0.0, 1.0, 4, QDoubleValidator.StandardNotation, 'dimensionless [0–1]'),

    # Porous resistance coefficients
    'resistance': (0.0, 1e20, 8, QDoubleValidator.ScientificNotation, '1/m² or 1/m'),

    # Non-negative integer-like (bands, divisions, iterations)
    'positive_integer': (1, 1e6, 0, QDoubleValidator.StandardNotation, ''),

    # Turbulence model coefficients: broad signed range
    'model_coefficient': (-1e6, 1e6, 8, QDoubleValidator.ScientificNotation, 'dimensionless'),

    # Flow rates: signed, scientific notation
    'volumeFlowRate': (-1e15, 1e15, 8, QDoubleValidator.ScientificNotation, 'm³/s'),
    'massFlowRate': (-1e15, 1e15, 8, QDoubleValidator.ScientificNotation, 'kg/s'),
}


def make_double_validator(kind: str, parent=None) -> QDoubleValidator:
    """Create a QDoubleValidator for the given physical quantity kind.

    Args:
        kind: One of the keys in _QUANTITY_SPECS (e.g., 'velocity', 'pressure',
              'temperature', 'ratio', 'direction', etc.)
        parent: Optional QObject parent.

    Returns:
        Configured QDoubleValidator.

    Raises:
        ValueError: If kind is not recognized.
    """
    if kind not in _QUANTITY_SPECS:
        raise ValueError(f"Unknown quantity kind: '{kind}'. "
                         f"Available: {sorted(_QUANTITY_SPECS.keys())}")

    vmin, vmax, decimals, notation, _ = _QUANTITY_SPECS[kind]
    validator = QDoubleValidator(vmin, vmax, decimals, parent)
    validator.setNotation(notation)
    return validator


def apply_numeric_validator(widget, kind: str, tooltip_prefix: str = '', xpath: str = None):
    """Apply a numeric validator and optional unit tooltip to a QLineEdit.

    Args:
        widget: A QLineEdit or compatible widget with setValidator/setToolTip.
        kind: Physical quantity kind (see _QUANTITY_SPECS keys).
        tooltip_prefix: Optional prefix text for the tooltip (e.g., field name).
        xpath: Optional CoreDB xpath to look up unit from field_units.py.
    """
    if widget.__class__.__name__ != 'BatchableFloatEdit':
        validator = make_double_validator(kind, widget)
        widget.setValidator(validator)

    unit_suffix = None
    if xpath:
        from foamflow.view.field_units import lookup_unit_override
        unit_suffix, _missed = lookup_unit_override(xpath)

    if not unit_suffix:
        _, _, _, _, unit_suffix = _QUANTITY_SPECS[kind]

    if unit_suffix:
        tip = f"{tooltip_prefix} [{unit_suffix}]" if tooltip_prefix else f"[{unit_suffix}]"
        # Append to existing tooltip if present
        existing = widget.toolTip()
        if existing:
            widget.setToolTip(f"{existing} — {tip}")
        else:
            widget.setToolTip(tip)


def get_available_kinds() -> list[str]:
    """Return all recognized physical quantity kind names."""
    return sorted(_QUANTITY_SPECS.keys())


# --- P2-C: Inline Validation Feedback ---

# Validation borders come from the theme's status tokens (never a baked hex), so
# they read in both themes and follow a live switch (see apply_validated_style).
_STYLE_DEFAULT = ''                                   # No custom border
_STATE_TOKENS = {
    'valid': 'status.success.text',          # green
    'intermediate': 'status.warning.text',   # orange
    'invalid': 'status.danger.text',         # red
}


def _border_style(state: str) -> str:
    """The border rule for a validation state ('' for no state), read from the tokens now."""
    key = _STATE_TOKENS.get(state)
    if key is None:
        return _STYLE_DEFAULT
    from foamflow.view.theming import themeManager
    tokens = themeManager.tokens()
    if tokens is None:
        return f'border: 1px solid {_FALLBACK_BORDER[state]};'
    return f'border: 1px solid {tokens.color(key)};'


_FALLBACK_BORDER = {'valid': 'green', 'intermediate': 'orange', 'invalid': 'red'}  # before a theme exists (tests)


def apply_validated_style(widget):
    """Connect a QLineEdit with a validator to live visual feedback.

    Changes the widget border color based on validation state:
    - Green: valid input
    - Orange: intermediate (partially valid, e.g., typing in progress)
    - Red: invalid input
    - Default: no validator set

    The colours are the theme's status tokens and are re-applied when the theme
    changes.

    Args:
        widget: A QLineEdit with a validator already set via setValidator().
    """
    def _state() -> str:
        validator = widget.validator()
        if not validator:
            return ''
        text = widget.text()
        if not text:
            return ''
        state, _, _ = validator.validate(text, 0)
        if state == QValidator.State.Acceptable:
            return 'valid'
        if state == QValidator.State.Intermediate:
            return 'intermediate'
        return 'invalid'

    def _update_style(*_):
        widget.setStyleSheet(_border_style(_state()))

    widget.textChanged.connect(_update_style)
    from foamflow.view.theming.live import onThemeChanged
    # Only a field that is showing a state is re-coloured; a plain one keeps whatever sheet it has.
    onThemeChanged(widget, lambda: _update_style() if _state() else None, runNow=False)


def apply_numeric_validator_with_feedback(widget, kind: str, tooltip_prefix: str = '', xpath: str = None):
    """Apply a numeric validator with unit tooltip AND live visual feedback.

    Combines apply_numeric_validator and apply_validated_style for convenience.

    Args:
        widget: A QLineEdit or compatible widget.
        kind: Physical quantity kind (see _QUANTITY_SPECS keys).
        tooltip_prefix: Optional prefix text for the tooltip.
        xpath: Optional CoreDB xpath to look up unit.
    """
    apply_numeric_validator(widget, kind, tooltip_prefix, xpath=xpath)
    apply_validated_style(widget)


# FF-0770 (2026-11-30): a strictly positive kind, for a value its save rule refuses at 0 (a divisor). 'generic_positive'
# is inclusive of 0 and stays for the sites whose rule takes 0. A text whose value is 0 or below is Intermediate
# (the person may still be typing 0.5), never Acceptable.
class StrictlyPositiveDoubleValidator(QDoubleValidator):
    """QDoubleValidator whose accepted values are greater than its bottom (0 by default)."""

    def validate(self, text, pos):
        state, text, pos = super().validate(text, pos)
        if state == QValidator.State.Acceptable:
            value, ok = self.locale().toDouble(text)
            if not ok:
                try:
                    value, ok = float(text), True
                except ValueError:
                    ok = False
            if ok and value <= self.bottom():
                state = QValidator.State.Intermediate
        return state, text, pos


_STRICTLY_POSITIVE_KINDS = {'generic_strictly_positive'}
_QUANTITY_SPECS['generic_strictly_positive'] = (0.0, 1e30, 10, QDoubleValidator.ScientificNotation, '')
_make_double_validator_before_ff0770 = make_double_validator


def make_double_validator(kind: str, parent=None) -> QDoubleValidator:  # noqa: F811
    """:func:`_make_double_validator_before_ff0770`, with a strictly positive validator for those kinds."""
    if kind not in _STRICTLY_POSITIVE_KINDS:
        return _make_double_validator_before_ff0770(kind, parent)
    vmin, vmax, decimals, notation, _ = _QUANTITY_SPECS[kind]
    validator = StrictlyPositiveDoubleValidator(vmin, vmax, decimals, parent)
    validator.setNotation(notation)
    return validator


make_double_validator.__wrapped__ = _make_double_validator_before_ff0770
