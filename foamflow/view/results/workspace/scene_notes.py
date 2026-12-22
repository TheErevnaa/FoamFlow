#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Scene tools > Notes: a small form with click-to-place (R11.26, RG-106).

Notes and dimension lines had to be typed as ``text | corner | size`` and
``x1,y1 -> x2,y2 | label``; a corner spelled wrong put the note behind the settings
panel.  Each note is now a row with its text, place and size.  A place is a corner of
the free part of the view or a point clicked in it (``'at': [x, y]``, parts of the view
from the bottom left).  What is stored (``renderOptions['annotations']``: ``texts`` and
``arrows``) and the way it is written are unchanged; the old text fields stay as the
page's own store, unseen.
"""
from __future__ import annotations

import logging

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFormLayout, QLabel, QLineEdit, QListWidget, QSpinBox,
                               QVBoxLayout, QWidget)

from foamflow.view.widgets.narrow_widgets import WrapRowLayout

logger = logging.getLogger(__name__)

POINT = 'point'


class ClickPlace(QObject):
    """Takes the next ``count`` left clicks on ``target`` and hands their places over
    (parts of the view, from the bottom left). Escape or a new start ends it."""

    def __init__(self, target, count, done, cancelled=None):
        super().__init__(target)
        self._target, self._count, self._done, self._cancelled = target, count, done, cancelled
        self._points = []
        self._cursor = target.cursor()
        target.setCursor(Qt.CursorShape.CrossCursor)
        from PySide6.QtWidgets import QApplication
        self._app = QApplication.instance()
        self._app.installEventFilter(self)

    def stop(self) -> None:
        if self._app is None:
            return
        self._app.removeEventFilter(self)
        self._app = None
        self._target.setCursor(self._cursor)
        self.deleteLater()

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.stop()
            if self._cancelled is not None:
                self._cancelled()
            return True
        if watched is not self._target:
            return False
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            at = event.position()
            w, h = max(1, self._target.width()), max(1, self._target.height())
            self._points.append([round(min(1.0, max(0.0, at.x() / w)), 4),
                                 round(min(1.0, max(0.0, 1.0 - at.y() / h)), 4)])
            return True
        if kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            if len(self._points) >= self._count:
                points = self._points
                self.stop()
                self._done(points)
            return True
        return False


class NotesForm(QWidget):
    """The notes and dimension lines of the view, one row each."""

    def __init__(self, page):
        super().__init__(page)
        from foamflow.view.results.graphics import scene_tools as st
        self._page = page
        self._items: list = []                  # ('text' | 'arrow', stored dict)
        self._loading = False
        self._placing = None
        tr = self.tr
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self._list = page._reg('noteList', QListWidget())
        self._list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._list.setFixedHeight(self._list.fontMetrics().lineSpacing() * 4 + 14)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.setTextElideMode(Qt.TextElideMode.ElideRight)
        lay.addWidget(self._list)
        buttons = QWidget()
        row = WrapRowLayout(buttons, spacing=6)
        self._add = page._reg('noteAdd', page._button('', tr('Add note'), self.addNote))
        self._addLine = page._reg('noteLine', page._button('', tr('Add dimension line'), self.addLine))
        self._addLine.setToolTip(tr('Click its two ends in the 3D view'))
        self._remove = page._reg('noteRemove', page._button('', tr('Remove'), self.removeSelected))
        for button in (self._add, self._addLine, self._remove):
            row.addWidget(button)
        lay.addWidget(buttons)
        fields = QWidget()
        form = QFormLayout(fields)
        form.setContentsMargins(0, 0, 0, 0)
        self._text = page._reg('noteText', QLineEdit())
        self._place = page._reg('notePlace', QComboBox())
        for corner, label in st.CORNERS:
            self._place.addItem(tr(label), corner)
        self._place.addItem(tr('Where I click'), POINT)
        self._size = page._reg('noteSize', QSpinBox())
        self._size.setRange(6, 96)
        self._size.setValue(18)
        self._size.setSuffix(tr(' pt'))
        form.addRow(tr('Text'), self._text)
        form.addRow(tr('Place'), self._place)
        form.addRow(tr('Size'), self._size)
        self._form, self._fields = form, fields
        lay.addWidget(fields)
        self._hint = QLabel()
        self._hint.setObjectName('results.scenes.tool.noteHint')
        self._hint.setWordWrap(True)
        self._hint.setProperty('muted', True)
        lay.addWidget(self._hint)
        lay.addStretch(1)               # RG-202: room the form row keeps from before falls below, not between rows
        self._list.currentRowChanged.connect(lambda _i: self._showSelected())
        self._text.textEdited.connect(lambda _t: self._edited())
        self._size.valueChanged.connect(lambda _v: self._edited())
        self._place.activated.connect(self._placeChosen)
        self._showSelected()

    # ------------------------------------------------------------ what is stored
    def load(self, texts, arrows) -> None:
        """Show the stored notes (the page's own ``_syncing`` guard is set)."""
        self.stopPlacing()
        row = self._list.currentRow()
        self._items = [('text', dict(t)) for t in texts or () if isinstance(t, dict) and t.get('text')]
        self._items += [('arrow', dict(a)) for a in arrows or () if isinstance(a, dict)]
        self._refill(row)

    def texts(self) -> list:
        return [dict(item) for kind, item in self._items if kind == 'text' and item.get('text')]

    def arrows(self) -> list:
        return [dict(item) for kind, item in self._items if kind == 'arrow']

    def _store(self) -> None:
        """Hand the rows to the page's fields and write them the page's own way."""
        from foamflow.view.results.graphics import scene_tools as st
        from foamflow.view.results.workspace import scene_callouts as sc
        page = self._page
        held, page._syncing = page._syncing, True
        try:
            page._annText.setPlainText(st.formatAnnotationLines(self.texts()))
            page._arrowText.setText(sc.formatArrowLines(self.arrows()))
        finally:
            page._syncing = held
        page._later('ann', page._writeAnnotations)

    # ------------------------------------------------------------ the list
    def _label(self, kind, item) -> str:
        from foamflow.view.results.graphics import scene_tools as st
        if kind == 'arrow':
            return self.tr('Line: {0}').format(item.get('text') or self.tr('no text'))
        corner = dict(st.CORNERS).get(item.get('corner') or '')
        where = self.tr(corner) if corner else (
            self.tr('placed by hand') if 'at' in item or 'x' in item else self.tr(dict(st.CORNERS)['top-left']))
        return f'{item.get("text", "")}  ({where})'

    def _refill(self, row=-1) -> None:
        self._loading = True
        self._list.clear()
        for kind, item in self._items:
            self._list.addItem(self._label(kind, item))
        self._list.setCurrentRow(min(max(row, 0), len(self._items) - 1) if self._items else -1)
        self._loading = False
        self._showSelected()

    def _selected(self):
        row = self._list.currentRow()
        return self._items[row] if 0 <= row < len(self._items) else (None, None)

    def _showSelected(self) -> None:
        if self._loading:
            return
        kind, item = self._selected()
        self._fields.setVisible(kind is not None)
        self._remove.setEnabled(kind is not None)
        self._say('' if self._items else self.tr('No notes yet. Add a note, then type its text and choose its place.'))
        if kind is None:
            return
        self._loading = True
        self._form.setRowVisible(self._place, kind == 'text')
        self._form.setRowVisible(self._size, kind == 'text')
        if self._text.text() != str(item.get('text', '')):
            self._text.setText(str(item.get('text', '')))
        self._size.setValue(int(item.get('size', 18)))
        where = item.get('corner') or (POINT if 'at' in item or 'x' in item else 'top-left')
        self._place.setCurrentIndex(max(0, self._place.findData(where)))
        self._loading = False
        self._fitRow()

    def _say(self, text) -> None:
        self._hint.setText(text)
        self._hint.setVisible(bool(text))
        self._fitRow()

    def _fitRow(self) -> None:
        """RG-202: the form this stands in kept the height of the hint after it was hidden: a gap above Text."""
        self.layout().invalidate()
        self.updateGeometry()
        outer = self.parentWidget().layout() if self.parentWidget() is not None else None
        if outer is not None:
            outer.invalidate()

    def _edited(self) -> None:
        kind, item = self._selected()
        if self._loading or kind is None:
            return
        text = self._text.text().strip()
        if kind == 'text':
            if not text:
                self._say(self.tr('Type the text of the note.'))
                return
            item['size'] = self._size.value()
        item['text'] = text
        self._list.currentItem().setText(self._label(kind, item))
        self._say('')
        self._store()

    # ------------------------------------------------------------ actions
    def addNote(self) -> None:
        self._items.append(('text', {'text': self.tr('Note'), 'corner': 'top-left', 'size': 18}))
        self._refill(len(self._items) - 1)
        self._store()
        self._text.setFocus()
        self._text.selectAll()

    def removeSelected(self) -> None:
        row = self._list.currentRow()
        if 0 <= row < len(self._items):
            del self._items[row]
            self._refill(row)
            self._store()

    def addLine(self) -> None:
        def place(points):
            self._items.append(('arrow', {'from': points[0], 'to': points[1], 'text': ''}))
            self._refill(len(self._items) - 1)
            self._store()
            self._text.setFocus()
        self._askClicks(2, place, self.tr('Click the two ends in the 3D view. The arrow head is at the second. '
                                          'Esc cancels.'))

    def _placeChosen(self, _index) -> None:
        kind, item = self._selected()
        if self._loading or kind != 'text':
            return
        where = self._place.currentData()
        if where != POINT:
            self.stopPlacing()
            for key in ('at', 'x', 'y'):
                item.pop(key, None)
            item['corner'] = where
            self._list.currentItem().setText(self._label(kind, item))
            self._store()
            return

        def place(points):
            for key in ('corner', 'x', 'y'):
                item.pop(key, None)
            item['at'] = points[0]
            self._refill(self._list.currentRow())
            self._store()
        self._askClicks(1, place, self.tr('Click in the 3D view where the note goes. Esc cancels.'))

    # ------------------------------------------------------------ clicks
    def _target(self):
        view = self._page._quietView()
        return getattr(getattr(view, '_view', None), '_widget', None)

    def _askClicks(self, count, done, text) -> None:
        self.stopPlacing()
        target = self._target()
        if target is None:
            self._showSelected()
            self._say(self.tr('Show a graphic in the 3D view first.'))
            return

        def finished(points):
            self._placing = None
            done(points)

        def cancelled():
            self._placing = None
            self._showSelected()
        self._say(text)
        self._placing = ClickPlace(target, count, finished, cancelled)

    def stopPlacing(self) -> None:
        if self._placing is not None:
            self._placing.stop()
            self._placing = None

    def hideEvent(self, event):
        super().hideEvent(event)
        self.stopPlacing()


def install(page, form) -> None:
    """The form in place of the typed fields, which stay as the page's store."""
    page._notes = NotesForm(page)
    form.insertRow(0, page._notes)
    for widget in (page._annText, page._arrowText, page._toolButtons.get('annFormat'),
                   page._toolButtons.get('arrowFormat')):
        if widget is not None:
            form.setRowVisible(widget, False)


def noteTexts(page, typed):
    """The page's notes: the form's rows, or the typed lines when those were changed (by a command)."""
    from foamflow.view.results.graphics import scene_tools as st
    notes = getattr(page, '_notes', None)
    if notes is not None and typed == st.formatAnnotationLines(notes.texts()):
        return notes.texts()
    return st.parseAnnotationLines(typed, getattr(page, '_annItems', ()))


def noteArrows(page):
    from foamflow.view.results.workspace import scene_callouts as sc
    typed = page._arrowText.text()
    notes = getattr(page, '_notes', None)
    if notes is not None and typed == sc.formatArrowLines(notes.arrows()):
        return notes.arrows()
    return sc.parseArrowLines(typed)
