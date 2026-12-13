# -*- coding: utf-8 -*-
"""Units of the classic Surface / Volume / Point report values (GH U-2).

The classic dialogs run their own function objects; the value they read is the
stored one.  Here it is shown by the one display rule
(``foamflow.base.units.field_units``): kinematic pressure family values on an
incompressible case in Pa (x the reference density the forces use) unless the
project shows kinematic pressure, Celsius fields in °C, everything else in the
unit of its field file.  Nothing stored changes.
"""
from __future__ import annotations

import logging
import numbers

from foamflow.base.units import field_units

logger = logging.getLogger(__name__)


def _quantity():
    from foamflow.services.results_api import _quantity
    return _quantity


def surfaceDisplay(reportType, fieldName: str, rname: str) -> field_units.Display:
    """Display of a classic surface report of ``fieldName`` (the classic
    mass flow rate sums phi as it is: in kg/s on a compressible case, else
    x the reference density like the Quantities report, else m³/s)."""
    try:
        qc = _quantity()
        if reportType.value == 'massFlowRate':
            basis = qc.massFlowBasis(rname)
            if basis.field == 'phi':
                return field_units.Display(unit=basis.unit, factor=float(basis.scale),
                                           converted=basis.scale != 1.0, tooltip=basis.note)
            return field_units.Display(unit=qc.unitText(qc.fieldDimensions('phi', rname)) or 'm³/s')
        return qc.surfaceDisplay(reportType, fieldName, rname)
    except Exception:   # noqa: BLE001 - a unit problem never stops a report
        logger.warning('surface report unit of %s not resolved', fieldName, exc_info=True)
        return field_units.Display()


def volumeDisplay(reportType, fieldName: str, rname: str) -> field_units.Display:
    try:
        return _quantity().volumeDisplay(reportType, fieldName, rname)
    except Exception:   # noqa: BLE001
        logger.warning('volume report unit of %s not resolved', fieldName, exc_info=True)
        return field_units.Display()


def pointDisplay(fieldName: str, rname: str) -> field_units.Display:
    try:
        return _quantity().valueDisplay(fieldName, rname)
    except Exception:   # noqa: BLE001
        logger.warning('point report unit of %s not resolved', fieldName, exc_info=True)
        return field_units.Display()


def shown(value, display: field_units.Display):
    """``value`` as shown (numbers only; text such as 'failed' passes)."""
    if isinstance(value, numbers.Real) and not isinstance(value, bool):
        return display.value(float(value))
    return value


def withUnit(text: str, display: field_units.Display) -> str:
    """'1.234 Pa'; the text alone without a unit ('-' is not written)."""
    unit = display.unit if display.unit not in ('', '-') else ''
    return f'{text} {unit}' if unit and text else text
