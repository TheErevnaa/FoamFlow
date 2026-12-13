#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QScrollArea

from foamflow.view.widgets.layout_sizing import VScrollArea
from foamflow.view.widgets.layout_items import childLayouts, layoutEntries, layoutWidgets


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
        scroll = self._wrap(modernSpacing(page.widget), useFormScrollArea)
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


PAGE_MARGINS = (6, 6, 6, 6)
GROUP_MARGINS = (6, 4, 6, 6)
ROW_SPACING = 4
COLUMN_SPACING = 8


def modernSpacing(widget):
    """A dense page: a 6px gutter, 4px between rows and 8px between a label
    and its field, so the model keeps the screen.  The .ui files carry Qt's
    9/11px defaults; container rows (a plain QWidget holding a filter or a
    button row) lose theirs entirely, so no gutter stacks on a gutter.  A
    layout set to 0 on purpose (a toolbar row) keeps its 0."""
    from PySide6.QtWidgets import QFormLayout, QGridLayout, QGroupBox

    def grow(layout):
        if layout.spacing() > 0:
            layout.setSpacing(ROW_SPACING)
        if isinstance(layout, (QFormLayout, QGridLayout)):
            if layout.horizontalSpacing() > 0:
                layout.setHorizontalSpacing(COLUMN_SPACING)
            if layout.verticalSpacing() > 0:
                layout.setVerticalSpacing(ROW_SPACING)

    def walk(layout):
        grow(layout)
        for child in childLayouts(layout):
            walk(child)

    if widget is None:          # a menu entry whose page is not built yet
        return widget
    top = widget.layout()
    if top is not None:
        m = top.contentsMargins()
        if max(m.left(), m.top(), m.right(), m.bottom()) > 0:
            top.setContentsMargins(*PAGE_MARGINS)
        walk(top)
        from PySide6.QtWidgets import QWidget
        for row in layoutWidgets(top):
            # a bare container row: its own 9px would stack on the gutter
            if type(row) is QWidget and row.layout() is not None:
                row.layout().setContentsMargins(0, 0, 0, 0)
                walk(row.layout())
    for box in widget.findChildren(QGroupBox):
        if box.layout() is not None:
            box.layout().setContentsMargins(*GROUP_MARGINS)
            walk(box.layout())
    return widget


def pageTitleWidgets(widget):
    """The page's own heading: a leading QLabel and the horizontal rule right
    under it, as the Designer pages draw it.  Empty when the page has none."""
    from PySide6.QtWidgets import QFrame, QLabel
    top = widget.layout() if widget is not None else None
    if top is None or top.count() < 2:
        return []
    (first, _l0), (second, _l1) = layoutEntries(top)[:2]
    if not isinstance(first, QLabel) or not first.font().bold():
        return []
    if isinstance(second, QFrame) and second.frameShape() == QFrame.Shape.HLine:
        return [first, second]
    return [first]
