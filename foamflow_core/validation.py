#!/usr/bin/env python
# -*- coding: utf-8 -*-

from typing import Optional

from PySide6.QtCore import QCoreApplication


FLOAT_PATTERN = r'[-+]?\d*\.?\d+([eE][-+]?\d+)?'

FLOAT_EXPRESSION = f'^{FLOAT_PATTERN}$'


class ValidationResult:
    def __init__(self, text):
        self._text = text

    def text(self):
        return self._text


class FloatValidationResult(ValidationResult):
    def __init__(self, text):
        super().__init__(text)

    def float(self):
        return float(self._text)


def validateFloat(input: str, name: str,
                  low: Optional[float] = None, high: Optional[float] = None, lowInclusive=True, highInclusive=True):
    def rangeToText():
        if high is None:
            if lowInclusive:
                return f' (value ≥ {low})'
            else:
                return f' (value > {low})'

        lowText = ' ('
        if low is not None:
            if lowInclusive:
                lowText =  f' ({low} ≤ '
            else:
                lowText =  f' ({low} < '

        if highInclusive:
            return f'{lowText}value ≤ {high})'
        else:
            return f'{lowText}value < {high})'

    try:
        v = _schemaFloat(input)
    except ValueError as e:
        raise ValueError(f'{name} - {str(e)}')

    # float() accepts 'nan', 'inf' and '-inf'. NaN compares False against
    # every bound below, so it passed any range; no setting holds either.
    if v != v or v in (float('inf'), float('-inf')):
        raise ValueError(f"{name} - {QCoreApplication.translate('Validation', 'Not a finite number')}")

    if low is not None:
        if v < low or (v == low and not lowInclusive):
            raise ValueError(f"{name} - {QCoreApplication.translate('Validation', 'Out of Range')}{rangeToText()}")
    if high is not None:
        if v > high or (v == high and not highInclusive):
            raise ValueError(f"{name} - {QCoreApplication.translate('Validation', 'Out of Range')}{rangeToText()}")

    return FloatValidationResult(input)


# b113. float() also reads '1_000', '1_0.5' (PEP 515 digit grouping) and any
# Unicode decimal digit ('١٢', full-width '１'). The text is what
# a dialog writes, and the CoreDB schema's xs:double refuses all of them, so
# the save failed later as a DocumentInvalid instead of here with the field
# name. Only the xs:double lexical form passes; surrounding whitespace is
# still allowed, as float() allowed it. [0-9], not \d: \d is Unicode-wide.
import re as _re  # noqa: E402

_DOUBLE_LEXICAL = _re.compile(r'[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?')


def _schemaFloat(text):
    if isinstance(text, str) and _DOUBLE_LEXICAL.fullmatch(text.strip()) is None:
        raise ValueError(f'could not convert string to float: {text!r}')
    return float(text)
