#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Results > Images: recipes, user presets and the region tool (WP-H).

The Images page (`images_page.py`) imports this module. It holds

* `ImageRecipe`              how one saved picture was made (mockup imgEditor:
                             Graphic, Field, Plane, Position, Time, Colour
                             scale, Camera, Size)
* `ProjectImageStore`        recipes, user presets and the export settings,
                             persisted with the project in
                             ``<case>/results/media/.images_page.json`` (the
                             media index skips dot files, so it never shows in
                             the gallery)
* `WorkspaceRecipeBackend`   records a recipe from the live graphic, applies a
                             recipe to the real VTK pipeline (graphic field,
                             colour scheme, time, plane scaffold, camera) and
                             renders it through `base/render/image_export.py`
* `RecipeEditor`             the "How image-0001.png is made" box
* `RegionDrawOverlay`        "Draw the region on the model": a rubber band over
                             the Results canvas that sets the crop region

Nothing here re-parents the VTK canvas (I-04); the overlay is its own
top-level tool window placed over the canvas.
"""
from __future__ import annotations

import dataclasses
import logging
import re
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QPainter, QPen
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout,
                               QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget)

from foamflow.view.theming.status_colors import token

logger = logging.getLogger(__name__)

# Wave 4 GFX S-MOVE: the widget-free half lives in base/render/image_recipes_store.py
from foamflow.base.render.image_recipes_store import (  # noqa: E402,F401
    _AXIS_INDEX, _GRAPHIC_KEYS, _SCAFFOLD_KEYS, _STD_DIRECTIONS, CAMERAS, PLANES, SIZES, STORE_NAME,
    STORE_VERSION, ImageRecipe, ProjectImageStore, RecipeBackend, _maybeAwait, _num, applyPlane,
    cameraKey, fieldKey, nearestCamera, nextImageName, now, parseSize, planeOf, runAsync, sizeText)
from foamflow.base.render.image_recipes_store import resolveTime as _resolveTimeIn  # noqa: E402

# user presets ("Save as preset..."), same shape as images_page.PRESETS entries
USER_PRESETS: dict = {}
USER_PREFIX = 'user:'
# settings a preset does not carry (where the files go is not a look)
_NOT_IN_PRESET = ('folder', 'preset', 'pattern', 'after')


def presetEntry(key: str) -> Optional[dict]:
    """A built-in (`images_page.PRESETS`) or user preset entry, or None."""
    from foamflow.view.results.workspace.images_page import PRESETS
    return PRESETS.get(key) or USER_PRESETS.get(key)


def presetFromSettings(name: str, settings) -> tuple:
    """(key, entry) for the current form settings saved under ``name``."""
    values = {k: v for k, v in dataclasses.asdict(settings).items() if k not in _NOT_IN_PRESET}
    key = USER_PREFIX + re.sub(r'\s+', ' ', name).strip()
    desc = f'{settings.fmt.upper()}, {settings.smode}, crop {settings.crop}, background {settings.bg}'
    return key, {'n': name.strip(), 'd': desc, 'v': values}


# ====================================================================== #
# Backend: the real VTK pipeline of the Results workspace
# ====================================================================== #
class WorkspaceRecipeBackend(RecipeBackend):
    """Recipes against the Results workspace's graphics and canvas
    (``RecipeBackend`` plus the canvas widget and the ResultsContext
    time-directory name)."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('timeDirFn', _timeDirName)
        super().__init__(*args, **kwargs)

    def viewWidget(self) -> Optional[QWidget]:
        view = self.view()
        inner = getattr(view, '_view', None)
        for w in (inner, view):
            if isinstance(w, QWidget):
                return w
        return None


def _timeDirName(value) -> str:
    from foamflow.view.results.graphics.graphic_view import _resolveTimeDirName
    return _resolveTimeDirName(value)


def resolveTime(value: float, times) -> str:
    """The case time directory nearest to ``value`` (plain number without times)."""
    return _resolveTimeIn(value, times, _timeDirName)


# ====================================================================== #
# "How image-0001.png is made"
# ====================================================================== #
class RecipeEditor(QGroupBox):
    """The imgEditor box. Edits a copy of a recipe; the page acts on the signals."""

    saveAsNewRequested = Signal(object)
    recreateRequested = Signal(object)
    showRequested = Signal(object)
    closed = Signal()

    def __init__(self, backend=None, parent=None):
        super().__init__(parent)
        self.setObjectName('results.images.recipe')
        self.setStyleSheet(f'QGroupBox#results\\.images\\.recipe {{ border: 1px solid {token("accent")}; }}')
        self._backend = backend
        self._recipe: Optional[ImageRecipe] = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 6, 8, 8)
        head = QHBoxLayout()
        self.titleLabel = QLabel()
        self.titleLabel.setObjectName('results.images.recipe.title')
        head.addWidget(self.titleLabel, 1)
        self.closeButton = QToolButton()
        self.closeButton.setObjectName('results.images.recipe.close')
        self.closeButton.setText('✕')
        self.closeButton.setToolTip('Close')
        self.closeButton.clicked.connect(self.close)
        head.addWidget(self.closeButton)
        outer.addLayout(head)
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        self._form = form

        def combo(name):
            c = QComboBox()
            c.setObjectName(f'results.images.recipe.{name}')
            return c
        self.graphicBox = combo('graphic')
        self.fieldBox = combo('field')
        self.planeBox = combo('plane')
        for plane, axis in PLANES.items():
            self.planeBox.addItem(f'{plane} plane (normal {axis.upper()})', plane)
        self.offBox = QDoubleSpinBox()
        self.offBox.setObjectName('results.images.recipe.off')
        self.offBox.setRange(-1.0e9, 1.0e9)
        self.offBox.setDecimals(4)
        self.offBox.setSingleStep(0.5)
        self.offBox.setSuffix(' m')
        self.offAxis = QLabel()
        self.offAxis.setObjectName('results.images.recipe.offAxis')
        offRow = QWidget()
        offLay = QHBoxLayout(offRow)
        offLay.setContentsMargins(0, 0, 0, 0)
        offLay.addWidget(self.offAxis)
        offLay.addWidget(self.offBox, 1)
        self.timeBox = QDoubleSpinBox()
        self.timeBox.setObjectName('results.images.recipe.t')
        self.timeBox.setRange(0.0, 1.0e9)
        self.timeBox.setDecimals(4)
        self.timeBox.setSingleStep(0.1)
        self.cmapBox = combo('cmap')
        self.viewBox = combo('view')
        for v in CAMERAS:
            self.viewBox.addItem(v, v)
        self.resBox = combo('res')
        form.addRow('Graphic', self.graphicBox)
        form.addRow('Field', self.fieldBox)
        form.addRow('Plane', self.planeBox)
        form.addRow('Position', offRow)
        form.addRow('Time', self.timeBox)
        form.addRow('Colour scale', self.cmapBox)
        form.addRow('Camera', self.viewBox)
        form.addRow('Size', self.resBox)
        self._offRow = offRow
        outer.addLayout(form)
        self.noteLabel = QLabel()
        self.noteLabel.setObjectName('results.images.recipe.note')
        self.noteLabel.setWordWrap(True)
        self.noteLabel.setStyleSheet(f'color: {token("text.muted")};')
        self.noteLabel.hide()
        outer.addWidget(self.noteLabel)
        foot = QHBoxLayout()
        self.saveNewButton = QPushButton('Save as new image')
        self.saveNewButton.setObjectName('results.images.recipe.saveNew')
        self.saveNewButton.setToolTip('Keep this image and save the edited recipe as a new one')
        self.saveNewButton.setDefault(True)
        self.recreateButton = QPushButton('Re-create')
        self.recreateButton.setObjectName('results.images.recipe.recreate')
        self.recreateButton.setToolTip('Overwrite this image')
        self.showButton = QPushButton('Show on model')
        self.showButton.setObjectName('results.images.recipe.show')
        self.showButton.setToolTip('Put these settings on the model')
        for b in (self.saveNewButton, self.recreateButton, self.showButton):
            foot.addWidget(b)
        foot.addStretch(1)
        outer.addLayout(foot)
        self.saveNewButton.clicked.connect(lambda: self.saveAsNewRequested.emit(self.recipe()))
        self.recreateButton.clicked.connect(lambda: self.recreateRequested.emit(self.recipe()))
        self.showButton.clicked.connect(lambda: self.showRequested.emit(self.recipe()))
        self.planeBox.currentIndexChanged.connect(self._syncAxis)
        self.hide()

    # -- state -------------------------------------------------------------
    def isOpen(self) -> bool:
        return self._recipe is not None and not self.isHidden()

    def setBusy(self, busy: bool) -> None:
        for b in (self.saveNewButton, self.recreateButton, self.showButton):
            b.setEnabled(not busy)

    def setNote(self, text: str) -> None:
        self.noteLabel.setText(text)
        self.noteLabel.setVisible(bool(text))

    def _syncAxis(self, *_args) -> None:
        plane = self.planeBox.currentData() or 'XY'
        self.offAxis.setText(f'<b>{PLANES[plane]} =</b>')

    @staticmethod
    def _fill(box: QComboBox, pairs, current, currentText='') -> None:
        box.blockSignals(True)
        box.clear()
        for value, text in pairs:
            box.addItem(text, value)
        if current and box.findData(current) < 0:
            box.addItem(currentText or str(current), current)
        box.setCurrentIndex(max(0, box.findData(current)))
        box.blockSignals(False)

    def load(self, recipe: ImageRecipe, note: str = '') -> None:
        r = ImageRecipe.fromDict(recipe.toDict())
        self._recipe = r
        name = Path(r.file).name if r.file else 'this image'
        self.titleLabel.setText(f'<b>How {name} is made</b>')
        b = self._backend
        self._fill(self.graphicBox, b.graphics() if b else [], r.graphicUid, r.graphicName)
        self._fill(self.fieldBox, b.fields() if b else [], r.field, r.fieldText)
        self._fill(self.cmapBox, b.colourScales() if b else [], r.cmap, r.cmap)
        sizes = [(s, s) for s in SIZES]
        self._fill(self.resBox, sizes, r.res, r.res)
        times = b.times() if b else []
        self.timeBox.setMaximum(max([1.0e9] if not times else [max(times)]))
        self.timeBox.setValue(float(r.t))
        self.viewBox.setCurrentIndex(max(0, self.viewBox.findData(r.view)))
        onPlane = bool(r.plane)
        self.planeBox.setCurrentIndex(max(0, self.planeBox.findData(r.plane or 'XY')))
        self.offBox.setValue(float(r.off))
        self._syncAxis()
        for w in (self.planeBox, self._offRow):
            w.setEnabled(onPlane)
            label = self._form.labelForField(w)
            if label is not None:
                label.setEnabled(onPlane)
        self.planeBox.setToolTip('' if onPlane else 'This graphic is not drawn on an axis plane')
        self.setNote(note)
        self.show()

    def recipe(self) -> Optional[ImageRecipe]:
        """The edited copy (the loaded recipe is not changed)."""
        if self._recipe is None:
            return None
        r = ImageRecipe.fromDict(self._recipe.toDict())
        r.graphicUid = self.graphicBox.currentData() or r.graphicUid
        r.graphicName = self.graphicBox.currentText() or r.graphicName
        if self.fieldBox.count():
            r.field, r.fieldText = self.fieldBox.currentData(), self.fieldBox.currentText()
        if self.cmapBox.count():
            r.cmap = self.cmapBox.currentData()
        r.t = float(self.timeBox.value())
        r.view = self.viewBox.currentData() or r.view
        r.res = self.resBox.currentData() or r.res
        if self._recipe.plane:
            r.plane = self.planeBox.currentData()
            r.off = float(self.offBox.value())
        if r.graphicUid != self._recipe.graphicUid:
            r.component = 0
        return r

    def loaded(self) -> Optional[ImageRecipe]:
        return self._recipe

    def close(self) -> bool:                           # noqa: D401 (Qt name)
        self._recipe = None
        self.hide()
        self.closed.emit()
        return True


# ====================================================================== #
# "Draw the region on the model"
# ====================================================================== #
class RegionDrawOverlay(QWidget):
    """A rubber band over ``target``; emits the region as view fractions.

    A separate frameless tool window placed over the target, so the VTK
    canvas is never re-parented or painted on. Esc cancels."""

    regionDrawn = Signal(float, float, float, float)
    cancelled = Signal()

    def __init__(self, target: QWidget):
        flags = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        super().__init__(None, flags)
        self.setObjectName('results.images.regionOverlay')
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._target = target
        self._start: Optional[QPoint] = None
        self._end: Optional[QPoint] = None
        self.result: Optional[tuple] = None
        self.place()

    def place(self) -> None:
        t = self._target
        top = t.mapToGlobal(QPoint(0, 0))
        self.setGeometry(QRect(top, t.size()))

    def start(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()

    def band(self) -> Optional[QRect]:
        if self._start is None or self._end is None:
            return None
        return QRect(self._start, self._end).normalized()

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            dim = QColor(token('viewport.bottom'))
            dim.setAlpha(60)            # not 0: a fully clear pixel lets the click through
            p.fillRect(self.rect(), dim)
            p.setPen(QColor(token('text.primary')))
            p.drawText(self.rect().adjusted(8, 6, -8, -6),
                       Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
                       'Drag the region to export · Esc cancels')
            r = self.band()
            if r is not None:
                pen = QPen(QColor(token('accent')), 2, Qt.PenStyle.DashLine)
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(r)
        finally:
            p.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = self._end = event.position().toPoint()
            self.update()

    def mouseMoveEvent(self, event):
        if self._start is not None:
            self._end = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event):
        if self._start is None or event.button() != Qt.MouseButton.LeftButton:
            return
        self._end = event.position().toPoint()
        s, e = self._start, self._end
        w, h = max(1, self.width()), max(1, self.height())
        if abs(e.x() - s.x()) < 3 or abs(e.y() - s.y()) < 3:
            self._start = self._end = None
            self.update()
            return
        clamp = lambda v: max(0.0, min(1.0, v))      # noqa: E731
        x0, x1 = clamp(min(s.x(), e.x()) / w), clamp(max(s.x(), e.x()) / w)
        y0, y1 = clamp(min(s.y(), e.y()) / h), clamp(max(s.y(), e.y()) / h)
        self.result = (x0, y0, x1, y1)
        self.regionDrawn.emit(x0, y0, x1, y1)
        self.close()

    def keyPressEvent(self, event: QKeyEvent):
        if event.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()
            self.close()
            return
        super().keyPressEvent(event)
