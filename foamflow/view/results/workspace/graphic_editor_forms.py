#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Form plumbing for the inline graphics editor (WP-C, Results overhaul).

One ``EditorForm`` per editor tab: labelled rows in the mockup's order
(``gspec`` / ``COLSPEC`` / ``DISPSPEC`` / ``FILTSPEC``), section headings, and
rows that show only while a condition holds (the mockup's ``if:``).

A row's field is either a widget RE-HOUSED from an existing panel (same
instance, so the panel's own save path still reads it) or a small new widget
whose value the editor writes to the model the backend reads.  Nothing here
stores a value of its own.
"""
from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QAbstractButton, QAbstractSpinBox,
                               QComboBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QPushButton, QWidget)
from foamflow.view.widgets.colour_field import ColourSwatch, hexFieldFor; from foamflow.view.widgets.xyz_boxes import rowWidget  # noqa: E702


class EditorForm(QWidget):
    """A tab page: a QFormLayout plus visibility conditions."""

    changed = Signal()

    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        self.setObjectName(f'results.graphicEditor.tab.{name}')
        self._form = QFormLayout(self)
        self._form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self._form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self._conditional: list[tuple[QWidget, Callable[[], bool]]] = []
        self._labels: dict[str, QWidget] = {}

    # -- rows ----------------------------------------------------------------
    def section(self, title: str, when: Optional[Callable[[], bool]] = None) -> QLabel:
        label = QLabel(self.tr(title), self)
        label.setObjectName(f'results.graphicEditor.section.{self.objectName()}')
        font = QFont(label.font())
        font.setBold(True)
        label.setFont(font)
        self._form.addRow(label)
        if when is not None:
            self._conditional.append((label, when))
        return label

    def setLabel(self, field: QWidget, text: str) -> None:
        label = self._form.labelForField(rowWidget(field))
        if isinstance(label, QLabel):
            label.setText(self.tr(text))

    def row(self, label: str, field, when: Optional[Callable[[], bool]] = None):
        """Add ``label: field``; ``field`` is a widget or a list of widgets
        (laid out side by side).  ``None`` (no backend / no panel) adds nothing."""
        if field is None:
            return None
        if isinstance(field, (list, tuple)):
            parts = [w for w in field if w is not None]
            if not parts:
                return None
            box = QWidget(self)
            h = QHBoxLayout(box)
            h.setContentsMargins(0, 0, 0, 0)
            for w in parts:
                h.addWidget(w)
                _watch(w, self.changed.emit)
            h.addStretch(1)
            field = box
        else:
            _watch(field, self.changed.emit)
            field = rowWidget(field)        # a vector field: its X, Y, Z boxes
            field.setVisible(True)
        self._form.addRow(self.tr(label), field)
        self._labels[label] = field
        if when is not None:
            self._conditional.append((field, when))
        return field

    def rowBefore(self, anchor: QWidget, label: str, field, when=None):
        """Like ``row`` but placed just above the row holding ``anchor``
        (appended when ``anchor`` is not on this form)."""
        if field is None:
            return None
        found, _role = self._form.getWidgetPosition(rowWidget(anchor)) if anchor is not None else (-1, None)
        if found < 0:
            return self.row(label, field, when)
        _watch(field, self.changed.emit)
        field = rowWidget(field)
        field.setVisible(True)
        self._form.insertRow(found, self.tr(label), field)
        self._labels[label] = field
        if when is not None:
            self._conditional.append((field, when))
        return field

    def info(self, label: str, text, when=None) -> QLabel:
        value = QLabel(self)
        value.setObjectName(f'results.graphicEditor.info.{self.objectName()}')
        value.setWordWrap(True)
        if callable(text):
            self._conditional.append((value, when or (lambda: True)))
            value.setProperty('_textFn', True)
            self._texts = getattr(self, '_texts', [])
            self._texts.append((value, text))
            self._form.addRow(self.tr(label), value)
        else:
            value.setText(text)
            self._form.addRow(self.tr(label), value)
            if when is not None:
                self._conditional.append((value, when))
        self._labels[label] = value
        return value

    def field(self, label: str) -> Optional[QWidget]:
        return self._labels.get(label)

    def labels(self) -> list[str]:
        """Row labels in display order (sections excluded)."""
        out = []
        for i in range(self._form.rowCount()):
            item = self._form.itemAt(i, QFormLayout.ItemRole.LabelRole)
            if item is not None and isinstance(item.widget(), QLabel):
                out.append(item.widget().text())
        return out

    def visibleLabels(self) -> list[str]:
        out = []
        for i in range(self._form.rowCount()):
            item = self._form.itemAt(i, QFormLayout.ItemRole.LabelRole)
            field = self._form.itemAt(i, QFormLayout.ItemRole.FieldRole)
            if item is None or field is None or not isinstance(item.widget(), QLabel):
                continue
            if self._form.isRowVisible(i):
                out.append(item.widget().text())
        return out

    def refresh(self) -> None:
        for widget, when in self._conditional:
            try:
                visible = bool(when())
            except Exception:
                visible = True
            self._form.setRowVisible(widget, visible)
        self.refreshTexts()

    def refreshTexts(self) -> None:
        """Only the computed captions (R6-GFX-08: no row-visibility pass)."""
        for widget, fn in getattr(self, '_texts', []):
            try:
                widget.setText(str(fn()))
            except Exception:
                widget.setText('')


def _watch(widget, slot) -> None:
    """Connect the widget's value-changed signal (any common kind) to ``slot``."""
    if isinstance(widget, QComboBox):
        widget.currentIndexChanged.connect(lambda *_: slot())
    elif isinstance(widget, QAbstractButton) and widget.isCheckable():
        widget.toggled.connect(lambda *_: slot())
    elif isinstance(widget, QAbstractSpinBox):
        widget.editingFinished.connect(slot)
        if hasattr(widget, 'valueChanged'):
            widget.valueChanged.connect(lambda *_: slot())
    elif isinstance(widget, QLineEdit):
        widget.textChanged.connect(lambda *_: slot())
    elif isinstance(widget, QListWidget):
        widget.model().rowsInserted.connect(lambda *_: slot())


def combo(name: str, options, current=None, parent=None) -> QComboBox:
    """A new option combo; ``options`` is [(data, label)]."""
    box = QComboBox(parent)
    box.setObjectName(f'results.graphicEditor.{name}')
    for data, label in options:
        box.addItem(box.tr(label), data)
    if current is not None:
        index = box.findData(current)
        box.setCurrentIndex(max(0, index))
    return box


def relabel(box: Optional[QComboBox], labels: dict) -> None:
    """Show the mockup's option texts on an existing combo (data unchanged)."""
    if box is None:
        return
    for i in range(box.count()):
        text = labels.get(box.itemData(i))
        if text is not None:
            box.setItemText(i, box.tr(text))


def setComboData(box: QComboBox, data) -> None:
    index = box.findData(data)
    if index >= 0 and index != box.currentIndex():
        box.setCurrentIndex(index)


class ColorButton(ColourSwatch):
    """A colour swatch; ``color()`` / ``setColor()``; opens the shared palette."""

    def __init__(self, name: str, color: QColor, parent=None):
        super().__init__(f'results.graphicEditor.{name}', color, parent)
        self.setCheckable(False)

    def hexField(self):
        """UI-C-006: the validated #rrggbb box that goes with this swatch."""
        return hexFieldFor(self)


def container(*widgets, parent=None) -> QWidget:
    """Side-by-side holder for re-housed widgets that form one value."""
    box = QWidget(parent)
    h = QHBoxLayout(box)
    h.setContentsMargins(0, 0, 0, 0)
    for w in widgets:
        if w is not None:
            w.setVisible(True)
            h.addWidget(w)
    return box


def vecText(values) -> str:
    return ','.join(f'{float(v):g}' for v in values)
