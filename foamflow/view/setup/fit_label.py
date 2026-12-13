#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""A word-wrapped QLabel that asks for the height its text needs at its width.

A wrapped QLabel inside nested form layouts and group boxes can be given one
line less than its text needs when the page is squeezed, and then clips the
last line (UI-A-026). ``FitLabel`` re-reads ``heightForWidth`` on every resize
and sets that as its minimum height, so the layout grows instead.
"""

from PySide6.QtWidgets import QLabel


class FitLabel(QLabel):
    def __init__(self, text='', parent=None):
        super().__init__(text, parent)
        self.setWordWrap(True)

    def _fitHeight(self):
        need = self.heightForWidth(self.width()) if self.width() > 0 else 0
        if need > 0 and need != self.minimumHeight():
            self.setMinimumHeight(need)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fitHeight()

    def setText(self, text):
        super().setText(text)
        self._fitHeight()
