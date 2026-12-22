#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""A number field for a length: the value without its trailing zeros, and the unit (R11.26, RG-104)."""
from PySide6.QtWidgets import QDoubleSpinBox


class LengthSpinBox(QDoubleSpinBox):
    """"0.001 m" instead of "0.001000000". Small lengths keep every digit they need."""

    def __init__(self, parent=None, decimals=9, minimum=1e-9, maximum=1e9):
        super().__init__(parent)
        self.setDecimals(decimals)              # before the range: Qt rounds the minimum to the decimals
        self.setRange(minimum, maximum)
        self.setSuffix(' m')

    def textFromValue(self, value):
        text = super().textFromValue(value)
        point = self.locale().decimalPoint()
        return text.rstrip('0').rstrip(point) if point in text else text
