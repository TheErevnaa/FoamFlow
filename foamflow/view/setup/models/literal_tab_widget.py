#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""A QTabWidget whose titles show '&' as a plain character.

Qt reads a single '&' in a tab title as a keyboard mnemonic and drops it
('Models & Phases' is drawn as 'Models  Phases'). The bar stores the title with
'&&' so the character is drawn; ``tabText()`` hands back the title as the caller
wrote it, so code and tests that read titles see no difference.
"""

import re

from PySide6.QtWidgets import QTabWidget

_SINGLE_AMP = re.compile(r'(?<!&)&(?!&)')


def escapeAmpersands(text: str) -> str:
    return _SINGLE_AMP.sub('&&', text)


def unescapeAmpersands(text: str) -> str:
    return text.replace('&&', '&')


class LiteralAmpersandTabWidget(QTabWidget):
    def addTab(self, widget, *args):
        *lead, label = args
        return super().addTab(widget, *lead, escapeAmpersands(label))

    def insertTab(self, index, widget, *args):
        *lead, label = args
        return super().insertTab(index, widget, *lead, escapeAmpersands(label))

    def setTabText(self, index, label):
        super().setTabText(index, escapeAmpersands(label))

    def tabText(self, index):
        return unescapeAmpersands(super().tabText(index))
