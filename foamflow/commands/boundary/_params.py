# -*- coding: utf-8 -*-
"""FF-0285: the one ``$name`` resolver of the boundary family.

A boundary value may name a batch parameter (``$NAME``). Every rule of the
family resolves it here: the run's parameters (``UserParameters``: the
store's batch defaults at case load, with a batch case's own values), then the
store's batch parameters (one declared after the run-time parameters were
last set). ``pfloat`` is ``PFloat`` with this resolver; the boundary rules
import it in place of ``PFloat`` (its texts and its checks are PFloat's).
"""
from __future__ import annotations

import sys
from typing import Optional


def parameter_value(name: str) -> Optional[str]:
    """The value text of batch parameter ``name``, or None when there is none."""
    from foamflow.services.user_parameters import UserParameters
    try:
        return UserParameters().getValue(name)
    except LookupError:
        pass
    from foamflow.coredb.batch_parameter_db import BatchParametersDB
    try:
        return BatchParametersDB.defaultValue(name)
    except (LookupError, AttributeError):
        return None


def pfloat(text: str, name: str = '', low: float = -sys.float_info.max, high: float = sys.float_info.max,
           lowInclusive: bool = True, highInclusive: bool = True):
    """``PFloat(text, ...)`` whose ``$name`` resolves through :func:`parameter_value`."""
    from PySide6.QtCore import QCoreApplication
    from foamflow_core.pfloat import PFloat
    t = text.strip()
    if not t.startswith('$') or len(t) < 2:
        return PFloat(text, name, low, high, lowInclusive, highInclusive)
    value = parameter_value(t[1:])
    if value is None:
        raise ValueError(f"{name} - {QCoreApplication.translate('PFloat', 'Invalid User Parameter')}")
    out = PFloat(str(value), name, low, high, lowInclusive, highInclusive)
    out._text, out._isParam = t, True
    return out


__all__ = ['parameter_value', 'pfloat']

# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# A number-conversion refusal names the field, says why and what to enter (numbers.not_a_number_text):
# "Turbulent Intensity: 'lots' is not a number; enter a number." The range checks and their texts
# stay PFloat's. Every rule of the family imports pfloat from here at call time, so this is the one place.
_pfloat_python_texts = pfloat


def pfloat(text: str, name: str = '', low: float = -sys.float_info.max, high: float = sys.float_info.max,
           lowInclusive: bool = True, highInclusive: bool = True):
    from .numbers import conversion_refusal
    refused = conversion_refusal(name, text, parameter_value)
    if refused:
        raise ValueError(refused)
    return _pfloat_python_texts(text, name, low, high, lowInclusive, highInclusive)


pfloat.__wrapped__ = _pfloat_python_texts
