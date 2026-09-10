#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from PySide6.QtWidgets import QWidget


class ContentPage(QWidget):
    def __init__(self, parent):
        super().__init__(parent)

    def useFormScrollArea(self):
        """Whether this page should use the compact form scroll wrapper.

        Most FOAMFlow pages are forms and should keep the existing capped-width
        behavior. Region-B category pages such as Results need the full
        available width for graphics and splitters.
        """
        return True

    @qasync.asyncSlot()
    async def save(self):
        return True

    def checkToQuit(self):
        return True
