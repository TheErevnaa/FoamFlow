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
        from foamflow.view.field_units import get_unit_for_xpath
        unit_suffix = get_unit_for_xpath(xpath)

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

# Theme-aware validation styles (work in both dark and light modes)
_STYLE_VALID = 'border: 1px solid #4caf50;'      # Green border
_STYLE_INTERMEDIATE = 'border: 1px solid #ff9800;'  # Orange border
_STYLE_INVALID = 'border: 1px solid #f44336;'       # Red border
_STYLE_DEFAULT = ''                                   # No custom border


def apply_validated_style(widget):
    """Connect a QLineEdit with a validator to live visual feedback.

    Changes the widget border color based on validation state:
    - Green: valid input
    - Orange: intermediate (partially valid, e.g., typing in progress)
    - Red: invalid input
    - Default: no validator set

    Args:
        widget: A QLineEdit with a validator already set via setValidator().
    """
    def _update_style():
        validator = widget.validator()
        if not validator:
            widget.setStyleSheet(_STYLE_DEFAULT)
            return
        text = widget.text()
        if not text:
            widget.setStyleSheet(_STYLE_DEFAULT)
            return
        state, _, _ = validator.validate(text, 0)
        if state == QValidator.State.Acceptable:
            widget.setStyleSheet(_STYLE_VALID)
        elif state == QValidator.State.Intermediate:
            widget.setStyleSheet(_STYLE_INTERMEDIATE)
        else:
            widget.setStyleSheet(_STYLE_INVALID)

    widget.textChanged.connect(_update_style)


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
