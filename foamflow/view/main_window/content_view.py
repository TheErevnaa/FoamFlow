#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QScrollArea

from foamflow.view.widgets.layout_sizing import VScrollArea


class ContentView:
    def __init__(self, stackedWidget, mainWindow):
        self._view = stackedWidget
        # The Designer file contains legacy placeholder widgets in addition to
        # the real empty page.  Never infer that stack index > 0 is a FoamFlow
        # ContentPage; only widgets registered in ``_scrolls`` are saveable
        # application pages.
        if self._view.count():
            self._view.setCurrentIndex(0)
        # Each page is wrapped in its own vertical scroll area (page.widget ->
        # VScrollArea) so a tall page (e.g. Dynamic Mesh) scrolls within its own
        # viewport instead of forcing the whole window past the bottom of the screen.
        # Wrapping per page — rather than wrapping the shared QStackedWidget once — is
        # essential: a stacked widget's minimumSizeHint is the max over ALL pages, so a
        # single wrapper would stretch every short page to the tallest page's height
        # (empty space + a stray scrollbar on pages that don't need one). VScrollArea
        # scrolls only vertically and keeps each page's width floor, so forms aren't
        # horizontally clipped / don't require widening the window.
        self._scrolls = {}

    def _wrap(self, widget, useFormScrollArea=True):
        if not useFormScrollArea:
            return widget
        contentMaxWidth = None
        if hasattr(widget, 'formContentMaxWidth'):
            contentMaxWidth = widget.formContentMaxWidth()
        scroll = VScrollArea() if contentMaxWidth is None else VScrollArea(
            contentMaxWidth=contentMaxWidth)
        scroll.setWidget(widget)
        return scroll

    def changePane(self, page):
        if page.widget not in self._scrolls:
            self.addPage(page)
        self._view.setCurrentWidget(self._scrolls[page.widget])

    def addPage(self, page):
        useFormScrollArea = True
        if hasattr(page.widget, 'useFormScrollArea'):
            useFormScrollArea = page.widget.useFormScrollArea()
        scroll = self._wrap(page.widget, useFormScrollArea)
        self._scrolls[page.widget] = scroll
        return self._view.addWidget(scroll)

    def removePage(self, page):
        scroll = self._scrolls.pop(page.widget, None)
        if scroll is None:
            return
        dispose = getattr(page.widget, 'dispose', None)
        if callable(dispose):
            dispose()
        self._view.removeWidget(scroll)
        scroll.deleteLater()  # deletes the wrapped page.widget along with it

    def currentPage(self):
        current = self._view.currentWidget()
        for pageWidget, container in self._scrolls.items():
            if container is current:
                return pageWidget
        return None
