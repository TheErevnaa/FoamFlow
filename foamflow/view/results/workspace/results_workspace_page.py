#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Region-B Results category controller for the three-region shell."""
from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import fields, is_dataclass
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

import qasync
from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox,
                               QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
                               QFrame, QInputDialog, QLineEdit, QMenu, QMessageBox, QPushButton, QSplitter,
                               QSizePolicy, QSpinBox, QStackedWidget, QToolButton,
                               QVBoxLayout, QWidget)

from foamflow.app import app
from foamflow.base.graphic.color_scheme import ColormapScheme, colormapName
from foamflow.base.graphic.display_item import DisplayItem
from foamflow.base.graphic.graphic import StreamlineType
from foamflow.base.graphic.scene_model import (DisplayState, Scene,
                                               ResultsWorkspaceStateManager)
from foamflow.base.plot.plot_definition import (PlotDefinition,
                                                 PlotDefinitionManager)
from foamflow.base.report.report import ReportDefinition
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
from foamflow.view.widgets.content_page import ContentPage
from foamflow.view.widgets.flow_layout import FlowLayout
from foamflow.view.widgets.dialog_helper import showModelessEditor

from .graphics_viewport_host import GraphicsViewportHost
from .results_object import ResultsCategory, ResultsObjectRef
from .results_tree import ResultsTree
from .scaffold_actions import SCAFFOLD_MENU, dialogFor, newScaffold

logger = logging.getLogger(__name__)

# Report / plot object rows (title, kind). Kinds map to the existing dialogs /
# plot widgets in ResultsWorkspacePage._openReport / _openPlot (increments 5-6).
_REPORT_TYPES = (
    ('Force', 'force'),
    ('Point', 'point'),
    ('Surface', 'surface'),
    ('Volume', 'volume'),
    ('Flux', 'flux'),
    ('Collateral Fields', 'collateral'),
    ('Function Object', 'functionObject'),
    ('DPM Summary', 'dpm'),
)
_PLOT_TYPES = (
    ('XY', 'xy'),
    ('History', 'history'),
    ('Histogram', 'histogram'),
    ('FFT', 'fft'),
)

_GRAPHICS_KIND_TO_GROUP = {
    'mesh': 'mesh',
    'scaffold': 'contours',
    'contour': 'contours',
    'vectors': 'vectors',
    'pathlines': 'pathlines',
    'particles': 'particleTracks',
    'particleTracks': 'particleTracks',
    'clip': 'more',
    'threshold': 'more',
    'isoVolume': 'more',
    'setsVtk': 'more',
}

_MESH_DISPLAY_SCAFFOLD_NAME = '__foamflow_mesh_display_boundaries__'
_MESH_DISPLAY_GRAPHIC_NAME = 'mesh-display'

_VIEW_SETTINGS = (
    ('Views', 'views'),
    ('Background', 'background'),
    ('Lights', 'lights'),
    ('Annotations', 'annotations'),
    ('Colormap', 'colormap'),
)

_ANIMATION_TYPES = (
    ('Time playback', 'time'),
    ('Orbit', 'orbit'),
    ('Camera path', 'camera'),
)


def _stableUid(*parts):
    return uuid5(NAMESPACE_URL, 'foamflow.results.workspace:' + ':'.join(
        str(part) for part in parts))


def _persist(item: DisplayItem) -> None:
    """Persist a DisplayItem change the same way the existing controls do, but
    tolerate the absence of a running event loop (offscreen tests)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    asyncio.create_task(item.markUpdated())


def _persistGraphic(graphic) -> None:
    if graphic is None:
        return
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        try:
            graphic.saveToCoreDB()
        except Exception:
            logger.debug('workspace: graphic save skipped', exc_info=True)
        return
    if hasattr(graphic, 'notifyReportUpdated'):
        asyncio.create_task(graphic.notifyReportUpdated())


# ---------------------------------------------------------------------- #
# Property panels
# ---------------------------------------------------------------------- #
class _MediaSavedToast(QFrame):
    """Small non-modal capture notification with direct file actions."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._path = None
        self.setObjectName('resultsMediaSavedToast')
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setAutoFillBackground(True)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 8, 8, 8)
        self._label = QLabel()
        self._label.setMinimumWidth(220)
        self._label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self._open = QPushButton(self.tr('Open'))
        self._open.setObjectName('mediaSavedOpen')
        self._show = QPushButton(self.tr('Show in Folder'))
        self._show.setObjectName('show')
        self._dismiss = QToolButton()
        self._dismiss.setObjectName('dismiss')
        self._dismiss.setText('×')
        row.addWidget(self._label, 1)
        row.addWidget(self._open)
        row.addWidget(self._show)
        row.addWidget(self._dismiss)
        self._open.clicked.connect(self._openPath)
        self._show.clicked.connect(self._showFolder)
        self._dismiss.clicked.connect(self.hide)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)
        self.hide()

    def notify(self, path) -> None:
        self._path = Path(path)
        self._label.setText(self.tr('Saved {0}').format(self._path.name))
        self.adjustSize()
        self.reposition()
        self.show()
        self.raise_()
        self._timer.start(12000)

    def reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        size = self.sizeHint()
        width = min(max(440, size.width()), max(240, parent.width() - 24))
        height = size.height()
        self.setGeometry(max(12, parent.width() - width - 12), 54,
                         width, height)

    def _openPath(self) -> None:
        if self._path is None:
            return
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._path)))

    def _showFolder(self) -> None:
        if self._path is None:
            return
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._path.parent)))


class _InfoPanel(QWidget):
    """Details + an Open action for launchable objects (reports, plots)."""

    _LAUNCHABLE = (ResultsCategory.SURFACES, ResultsCategory.REPORTS,
                   ResultsCategory.PLOTS, ResultsCategory.IMAGES,
                   ResultsCategory.VIEW_SETTINGS,
                   ResultsCategory.ANIMATIONS)

    openRequested = Signal(object)  # ResultsObjectRef

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ref: ResultsObjectRef | None = None
        layout = QVBoxLayout(self)
        self._layout = layout
        layout.setContentsMargins(8, 8, 8, 8)
        self._title = QLabel(self.tr('Select an object'))
        font = self._title.font()
        font.setBold(True)
        font.setPointSize(font.pointSize() + 1)
        self._title.setFont(font)
        self._detail = QLabel('')
        self._detail.setWordWrap(True)
        self._detail.setTextFormat(Qt.TextFormat.RichText)
        self._open = QPushButton(self.tr('Open...'))
        self._open.setObjectName('infoPanelOpen')
        self._open.clicked.connect(self._emitOpen)
        self._open.hide()
        self._hint = QLabel(self.tr('Use the tree, toolbar, or context menu to '
                                    'open actions for this object.'))
        self._hint.setWordWrap(True)
        self._hint.setEnabled(False)
        layout.addWidget(self._title)
        layout.addWidget(self._detail)
        layout.addSpacing(8)
        layout.addWidget(self._open)
        layout.addWidget(self._hint)
        layout.addStretch(1)

    def bind(self, ref: ResultsObjectRef | None):
        self._ref = ref
        if ref is None:
            self._title.setText(self.tr('Select an object'))
            self._detail.clear()
            self._open.hide()
            self._hint.hide()
            return
        self._title.setText(ref.title)
        rows = [(self.tr('Category'), ref.category.value),
                (self.tr('Type'), ref.kind or '-')]
        if ref.subtitle:
            rows.append((self.tr('Detail'), ref.subtitle))
        if ref.category is ResultsCategory.IMAGES and ref.payload is not None:
            entry = ref.payload
            rows.extend((
                (self.tr('File'), entry.path.name),
                (self.tr('Format'), entry.kind),
                (self.tr('Size'), f'{entry.size:,} bytes'),
                (self.tr('Dimensions'),
                 ('{0} x {1}'.format(*entry.dimensions)
                  if entry.dimensions else '-')),
                (self.tr('Status'), self.tr('Ready') if entry.valid
                 else self.tr('Corrupt or unsupported')),
            ))
        self._detail.setText(
            '<br>'.join(f'<b>{label}:</b> {value}' for label, value in rows))
        if ref.category in self._LAUNCHABLE:
            self._open.setText(self.tr('Open {0}...').format(ref.title))
            self._open.show()
            self._hint.hide()
        else:
            self._open.hide()
            self._hint.show()

    def _emitOpen(self):
        if self._ref is not None:
            self.openRequested.emit(self._ref)


class GraphicsObjectPanel(QWidget):
    """Common Fluent-style actions for a named Graphics object."""

    openRequested = Signal(object)
    addRequested = Signal(object)
    editRequested = Signal(object)
    deleteRequested = Signal(object)
    settingsRequested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ref: ResultsObjectRef | None = None
        self._loading = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        self._title = QLabel('')
        font = self._title.font()
        font.setBold(True)
        font.setPointSize(font.pointSize() + 1)
        self._title.setFont(font)
        self._summary = QLabel('')
        self._summary.setWordWrap(True)
        self._summary.setTextFormat(Qt.TextFormat.RichText)
        self._display = QPushButton(self.tr('Display'))
        self._display.setObjectName('display')
        self._display.clicked.connect(lambda: self._emit(self.openRequested))
        self._add = QPushButton(self.tr('Add To Active Window'))
        self._add.setObjectName('add')
        self._add.clicked.connect(lambda: self._emit(self.addRequested))
        self._edit = QPushButton(self.tr('Edit Graphic...'))
        self._edit.setObjectName('graphicEdit')
        self._edit.clicked.connect(lambda: self._emit(self.editRequested))
        self._delete = QPushButton(self.tr('Delete Graphic'))
        self._delete.setObjectName('graphicDelete')
        self._delete.clicked.connect(lambda: self._emit(self.deleteRequested))
        self._settings = QPushButton(self.tr('Advanced Settings...'))
        self._settings.setObjectName('settings')
        self._settings.clicked.connect(lambda: self._emit(self.settingsRequested))
        layout.addWidget(self._title)
        layout.addWidget(self._summary)

        self._contourBox = QWidget()
        contourForm = QFormLayout(self._contourBox)
        contourForm.setContentsMargins(0, 6, 0, 0)
        self._levels = QSpinBox()
        self._levels.setObjectName('levels')
        self._levels.setRange(1, 256)
        self._levels.valueChanged.connect(self._onContourChanged)
        contourForm.addRow(self.tr('Levels'), self._levels)
        self._contourMode = QComboBox()
        self._contourMode.setObjectName('contourMode')
        self._contourMode.addItem(self.tr('Filled'), '')
        self._contourMode.addItem(self.tr('Lines'), 'lines')
        self._contourMode.addItem(self.tr('Banded'), 'banded')
        self._contourMode.addItem(self.tr('Filled + lines'), 'both')
        self._contourMode.currentIndexChanged.connect(self._onContourChanged)
        contourForm.addRow(self.tr('Contour mode'), self._contourMode)
        self._explicitLevels = QLineEdit()
        self._explicitLevels.setObjectName('explicitLevels')
        self._explicitLevels.setPlaceholderText(self.tr('comma-separated values'))
        self._explicitLevels.editingFinished.connect(self._onContourChanged)
        contourForm.addRow(self.tr('Explicit levels'), self._explicitLevels)
        self._colormap = QComboBox()
        self._colormap.setObjectName('colormap')
        for scheme in ColormapScheme:
            self._colormap.addItem(colormapName.get(scheme, scheme.name), scheme)
        self._colormap.currentIndexChanged.connect(self._onContourChanged)
        contourForm.addRow(self.tr('Colormap'), self._colormap)
        self._legendTitle = QLineEdit()
        self._legendTitle.setObjectName('legendTitle')
        self._legendTitle.editingFinished.connect(self._onContourChanged)
        contourForm.addRow(self.tr('Legend title'), self._legendTitle)
        self._legendLabels = QSpinBox()
        self._legendLabels.setObjectName('legendLabels')
        self._legendLabels.setRange(2, 64)
        self._legendLabels.valueChanged.connect(self._onContourChanged)
        contourForm.addRow(self.tr('Legend labels'), self._legendLabels)
        self._legendFormat = QLineEdit()
        self._legendFormat.setObjectName('legendFormat')
        self._legendFormat.editingFinished.connect(self._onContourChanged)
        contourForm.addRow(self.tr('Legend format'), self._legendFormat)
        self._legendOrientation = QComboBox()
        self._legendOrientation.setObjectName('legendOrientation')
        self._legendOrientation.addItem(self.tr('Horizontal'), 'horizontal')
        self._legendOrientation.addItem(self.tr('Vertical'), 'vertical')
        self._legendOrientation.currentIndexChanged.connect(self._onContourChanged)
        contourForm.addRow(self.tr('Legend orientation'), self._legendOrientation)
        self._useRange = QCheckBox(self.tr('Manual range'))
        self._useRange.setObjectName('useRange')
        self._useRange.toggled.connect(self._onContourChanged)
        contourForm.addRow(self._useRange)
        self._rangeMin = QLineEdit()
        self._rangeMin.setObjectName('rangeMin')
        self._rangeMin.editingFinished.connect(self._onContourChanged)
        contourForm.addRow(self.tr('Min'), self._rangeMin)
        self._rangeMax = QLineEdit()
        self._rangeMax.setObjectName('rangeMax')
        self._rangeMax.editingFinished.connect(self._onContourChanged)
        contourForm.addRow(self.tr('Max'), self._rangeMax)
        self._clip = QCheckBox(self.tr('Clip to range'))
        self._clip.setObjectName('clip')
        self._clip.toggled.connect(self._onContourChanged)
        contourForm.addRow(self._clip)
        self._surfaces = QLabel('')
        self._surfaces.setWordWrap(True)
        contourForm.addRow(self.tr('Surfaces'), self._surfaces)
        layout.addWidget(self._contourBox)

        self._vectorBox = QWidget()
        vectorForm = QFormLayout(self._vectorBox)
        vectorForm.setContentsMargins(0, 6, 0, 0)
        self._vectorScale = QLineEdit()
        self._vectorScale.setObjectName('vectorScale')
        self._vectorScale.editingFinished.connect(self._onVectorChanged)
        vectorForm.addRow(self.tr('Scale factor'), self._vectorScale)
        self._vectorStyle = QComboBox()
        self._vectorStyle.setObjectName('vectorStyle')
        for label, value in ((self.tr('Arrow'), 'arrow'), (self.tr('Cone'), 'cone'),
                             (self.tr('Line'), 'line'), (self.tr('Sphere'), 'sphere')):
            self._vectorStyle.addItem(label, value)
        self._vectorStyle.currentIndexChanged.connect(self._onVectorChanged)
        vectorForm.addRow(self.tr('Glyph'), self._vectorStyle)
        self._vectorMax = QSpinBox()
        self._vectorMax.setObjectName('vectorMax')
        self._vectorMax.setRange(1, 1_000_000)
        self._vectorMax.valueChanged.connect(self._onVectorChanged)
        vectorForm.addRow(self.tr('Max vectors'), self._vectorMax)
        self._vectorSampling = QComboBox()
        self._vectorSampling.setObjectName('vectorSampling')
        self._vectorSampling.addItem(self.tr('Random'), 'random')
        self._vectorSampling.addItem(self.tr('Stride'), 'stride')
        self._vectorSampling.currentIndexChanged.connect(self._onVectorChanged)
        vectorForm.addRow(self.tr('Sampling'), self._vectorSampling)
        self._vectorStride = QSpinBox()
        self._vectorStride.setObjectName('vectorStride')
        self._vectorStride.setRange(1, 100_000)
        self._vectorStride.valueChanged.connect(self._onVectorChanged)
        vectorForm.addRow(self.tr('Stride'), self._vectorStride)
        self._vectorFixed = QCheckBox(self.tr('Fixed length'))
        self._vectorFixed.setObjectName('vectorFixed')
        self._vectorFixed.toggled.connect(self._onVectorChanged)
        vectorForm.addRow(self._vectorFixed)
        self._vectorColorBy = QLineEdit()
        self._vectorColorBy.setObjectName('vectorColorBy')
        self._vectorColorBy.setPlaceholderText(self.tr("empty = active field, fixed = solid"))
        self._vectorColorBy.editingFinished.connect(self._onVectorChanged)
        vectorForm.addRow(self.tr('Color by'), self._vectorColorBy)
        self._vectorClampMin = QDoubleSpinBox()
        self._vectorClampMin.setObjectName('vectorClampMin')
        self._vectorClampMin.setRange(0.0, 1e12)
        self._vectorClampMin.setDecimals(6)
        self._vectorClampMin.valueChanged.connect(self._onVectorChanged)
        vectorForm.addRow(self.tr('Clamp min'), self._vectorClampMin)
        self._vectorClampMax = QDoubleSpinBox()
        self._vectorClampMax.setObjectName('vectorClampMax')
        self._vectorClampMax.setRange(0.0, 1e12)
        self._vectorClampMax.setDecimals(6)
        self._vectorClampMax.valueChanged.connect(self._onVectorChanged)
        vectorForm.addRow(self.tr('Clamp max'), self._vectorClampMax)
        self._vectorSurfaces = QLabel('')
        self._vectorSurfaces.setWordWrap(True)
        vectorForm.addRow(self.tr('Surfaces'), self._vectorSurfaces)
        layout.addWidget(self._vectorBox)

        self._pathlineBox = QWidget()
        pathForm = QFormLayout(self._pathlineBox)
        pathForm.setContentsMargins(0, 6, 0, 0)
        self._stepSize = QLineEdit()
        self._stepSize.setObjectName('stepSize')
        self._stepSize.editingFinished.connect(self._onPathlineChanged)
        pathForm.addRow(self.tr('Step size'), self._stepSize)
        self._maxSteps = QSpinBox()
        self._maxSteps.setObjectName('maxSteps')
        self._maxSteps.setRange(1, 1_000_000)
        self._maxSteps.valueChanged.connect(self._onPathlineChanged)
        pathForm.addRow(self.tr('Max steps'), self._maxSteps)
        self._maxLength = QLineEdit()
        self._maxLength.setObjectName('maxLength')
        self._maxLength.editingFinished.connect(self._onPathlineChanged)
        pathForm.addRow(self.tr('Max length'), self._maxLength)
        self._accuracy = QCheckBox(self.tr('Accuracy control'))
        self._accuracy.setObjectName('accuracy')
        self._accuracy.toggled.connect(self._onPathlineChanged)
        pathForm.addRow(self._accuracy)
        self._tolerance = QLineEdit()
        self._tolerance.setObjectName('tolerance')
        self._tolerance.editingFinished.connect(self._onPathlineChanged)
        pathForm.addRow(self.tr('Tolerance'), self._tolerance)
        self._lineStyle = QComboBox()
        self._lineStyle.setObjectName('lineStyle')
        for streamlineType in StreamlineType:
            self._lineStyle.addItem(streamlineType.value.title(), streamlineType)
        self._lineStyle.currentIndexChanged.connect(self._onPathlineChanged)
        pathForm.addRow(self.tr('Style'), self._lineStyle)
        self._lineWidth = QLineEdit()
        self._lineWidth.setObjectName('lineWidth')
        self._lineWidth.editingFinished.connect(self._onPathlineChanged)
        pathForm.addRow(self.tr('Line width'), self._lineWidth)
        self._pathPattern = QComboBox()
        self._pathPattern.setObjectName('pathPattern')
        self._pathPattern.addItem(self.tr('Solid'), 'solid')
        self._pathPattern.addItem(self.tr('Dashed'), 'dashed')
        self._pathPattern.addItem(self.tr('Dotted'), 'dotted')
        self._pathPattern.currentIndexChanged.connect(self._onPathlineChanged)
        pathForm.addRow(self.tr('Line pattern'), self._pathPattern)
        self._pathArrows = QCheckBox(self.tr('Show direction arrows'))
        self._pathArrows.setObjectName('pathArrows')
        self._pathArrows.toggled.connect(self._onPathlineChanged)
        pathForm.addRow(self._pathArrows)
        self._pathArrowSpacing = QDoubleSpinBox()
        self._pathArrowSpacing.setObjectName('pathArrowSpacing')
        self._pathArrowSpacing.setRange(0.001, 1_000_000.0)
        self._pathArrowSpacing.setDecimals(3)
        self._pathArrowSpacing.setValue(1.0)
        self._pathArrowSpacing.valueChanged.connect(self._onPathlineChanged)
        pathForm.addRow(self.tr('Arrow spacing'), self._pathArrowSpacing)
        self._direction = QComboBox()
        self._direction.setObjectName('direction')
        self._direction.addItem(self.tr('Forward'), 'forward')
        self._direction.addItem(self.tr('Backward'), 'backward')
        self._direction.addItem(self.tr('Forward and backward'), 'both')
        self._direction.currentIndexChanged.connect(self._onPathlineChanged)
        pathForm.addRow(self.tr('Direction'), self._direction)
        self._pathlineSurfaces = QLabel('')
        self._pathlineSurfaces.setWordWrap(True)
        pathForm.addRow(self.tr('Seed surfaces'), self._pathlineSurfaces)
        layout.addWidget(self._pathlineBox)

        self._particleBox = QWidget()
        particleForm = QFormLayout(self._particleBox)
        particleForm.setContentsMargins(0, 6, 0, 0)
        self._showParticles = QCheckBox(self.tr('Show particles'))
        self._showParticles.setObjectName('showParticles')
        self._showParticles.toggled.connect(self._onParticleChanged)
        particleForm.addRow(self._showParticles)
        self._particleSpheres = QCheckBox(self.tr('As spheres'))
        self._particleSpheres.setObjectName('particleSpheres')
        self._particleSpheres.toggled.connect(self._onParticleChanged)
        particleForm.addRow(self._particleSpheres)
        self._showTracks = QCheckBox(self.tr('Show tracks'))
        self._showTracks.setObjectName('showTracks')
        self._showTracks.toggled.connect(self._onParticleChanged)
        particleForm.addRow(self._showTracks)
        self._sizeByD = QCheckBox(self.tr('Scale by diameter'))
        self._sizeByD.setObjectName('sizeByD')
        self._sizeByD.toggled.connect(self._onParticleChanged)
        particleForm.addRow(self._sizeByD)
        self._particleSizeScale = QDoubleSpinBox()
        self._particleSizeScale.setObjectName('particleSizeScale')
        self._particleSizeScale.setRange(0.0001, 1_000_000.0)
        self._particleSizeScale.setDecimals(4)
        self._particleSizeScale.valueChanged.connect(self._onParticleChanged)
        particleForm.addRow(self.tr('Size scale'), self._particleSizeScale)
        self._particleFixedSize = QDoubleSpinBox()
        self._particleFixedSize.setObjectName('particleFixedSize')
        self._particleFixedSize.setRange(1e-9, 1_000_000_000.0)
        self._particleFixedSize.setDecimals(6)
        self._particleFixedSize.valueChanged.connect(self._onParticleChanged)
        particleForm.addRow(self.tr('Fixed size'), self._particleFixedSize)
        self._particleEveryNth = QSpinBox()
        self._particleEveryNth.setObjectName('particleEveryNth')
        self._particleEveryNth.setRange(1, 100_000)
        self._particleEveryNth.valueChanged.connect(self._onParticleChanged)
        particleForm.addRow(self.tr('Every Nth'), self._particleEveryNth)
        self._particleMaxCount = QSpinBox()
        self._particleMaxCount.setObjectName('particleMaxCount')
        self._particleMaxCount.setRange(1, 10_000_000)
        self._particleMaxCount.valueChanged.connect(self._onParticleChanged)
        particleForm.addRow(self.tr('Max count'), self._particleMaxCount)
        self._trackStyle = QComboBox()
        self._trackStyle.setObjectName('trackStyle')
        self._trackStyle.addItem(self.tr('Line'), 'line')
        self._trackStyle.addItem(self.tr('Tube'), 'tube')
        self._trackStyle.currentIndexChanged.connect(self._onParticleChanged)
        particleForm.addRow(self.tr('Track style'), self._trackStyle)
        self._particleTubeRadius = QDoubleSpinBox()
        self._particleTubeRadius.setObjectName('particleTubeRadius')
        self._particleTubeRadius.setRange(1e-9, 1_000_000_000.0)
        self._particleTubeRadius.setDecimals(6)
        self._particleTubeRadius.valueChanged.connect(self._onParticleChanged)
        particleForm.addRow(self.tr('Tube radius'), self._particleTubeRadius)
        self._historyLength = QSpinBox()
        self._historyLength.setObjectName('historyLength')
        self._historyLength.setRange(0, 100_000)
        self._historyLength.valueChanged.connect(self._onParticleChanged)
        particleForm.addRow(self.tr('History length'), self._historyLength)
        layout.addWidget(self._particleBox)

        layout.addSpacing(8)
        layout.addWidget(self._settings)
        layout.addWidget(self._display)
        layout.addWidget(self._add)
        layout.addWidget(self._edit)
        layout.addWidget(self._delete)
        layout.addStretch(1)

    def bind(self, ref: ResultsObjectRef):
        self._loading = True
        try:
            self._ref = ref
            graphic = ref.payload
            items = list(getattr(graphic, 'displayItems', {}).values())
            visible = sum(1 for item in items if getattr(item, 'visibility', False))
            field = getattr(graphic, 'fieldDisplayName', '') \
                or getattr(getattr(graphic, 'field', None), 'text', '-')
            rows = [
                (self.tr('Type'), ref.kind or '-'),
                (self.tr('Field'), field),
                (self.tr('Time'), getattr(graphic, 'time', '-')),
                (self.tr('Surfaces'), f'{visible}/{len(items)} visible'),
            ]
            if ref.subtitle:
                rows.append((self.tr('Detail'), ref.subtitle))
            self._title.setText(ref.title)
            self._summary.setText(
                '<br>'.join(f'<b>{label}:</b> {value}' for label, value in rows))
            self._settings.setVisible(ref.kind in (
                'vectors', 'pathlines', 'particleTracks'))
            self._bindContourControls(ref, graphic, items)
            self._bindVectorControls(ref, graphic, items)
            self._bindPathlineControls(ref, graphic, items)
            self._bindParticleControls(ref, graphic)
        finally:
            self._loading = False

    def _bindContourControls(self, ref: ResultsObjectRef, graphic, items):
        isContour = ref.kind == 'contour'
        self._contourBox.setVisible(isContour)
        if not isContour:
            return
        self._levels.setValue(int(getattr(graphic, 'numberOfLevels', 256)))
        props = self._firstItemProperties(items)
        self._contourMode.setCurrentIndex(max(0, self._contourMode.findData(
            props.get('contour.mode', ''))))
        self._explicitLevels.setText(str(props.get('contour.levels', '')))
        scheme = getattr(graphic, 'colorScheme', ColormapScheme.BlueToRedRainbow)
        index = self._colormap.findData(scheme)
        self._colormap.setCurrentIndex(max(0, index))
        options = getattr(graphic, 'renderOptions', {})
        self._legendTitle.setText(str(options.get(
            'colormap.title', getattr(graphic, 'fieldDisplayName', '') or '')))
        self._legendLabels.setValue(self._propInt(options, 'colormap.labels', 5))
        self._legendFormat.setText(str(options.get('colormap.format', '%-#6.5g')))
        self._legendOrientation.setCurrentIndex(max(
            0, self._legendOrientation.findData(
                options.get('colormap.orientation', 'horizontal'))))
        self._useRange.setChecked(bool(getattr(graphic, 'useCustomRange', False)))
        self._rangeMin.setText(str(getattr(graphic, 'customRangeMin', '0.0')))
        self._rangeMax.setText(str(getattr(graphic, 'customRangeMax', '0.0')))
        self._clip.setChecked(bool(getattr(graphic, 'clipToRange', False)))
        names = []
        for item in items:
            try:
                names.append(item.name)
            except Exception:
                names.append(str(getattr(item, 'scaffoldUuid', 'surface')))
        self._surfaces.setText(', '.join(names) if names else '-')

    def _bindVectorControls(self, ref: ResultsObjectRef, graphic, items):
        isVector = ref.kind == 'vectors'
        self._vectorBox.setVisible(isVector)
        if not isVector:
            return
        self._vectorScale.setText(str(getattr(graphic, 'vectorScaleFactor', '1.0')))
        props = self._firstItemProperties(items)
        self._vectorStyle.setCurrentIndex(max(0, self._vectorStyle.findData(
            props.get('vector.style', 'arrow'))))
        self._vectorMax.setValue(int(getattr(graphic, 'vectorNumMax', 1000)))
        self._vectorSampling.setCurrentIndex(max(0, self._vectorSampling.findData(
            props.get('vector.sampling', 'random'))))
        self._vectorStride.setValue(self._propInt(props, 'vector.stride', 1))
        self._vectorFixed.setChecked(bool(getattr(graphic, 'vectorFixedLength', False)))
        self._vectorColorBy.setText(str(props.get('vector.colorField', '')))
        self._vectorClampMin.setValue(self._propFloat(props, 'vector.clampMin', 0.0))
        self._vectorClampMax.setValue(self._propFloat(props, 'vector.clampMax', 0.0))
        self._vectorSurfaces.setText(self._itemNames(items))

    def _bindPathlineControls(self, ref: ResultsObjectRef, graphic, items):
        isPathline = ref.kind == 'pathlines'
        self._pathlineBox.setVisible(isPathline)
        if not isPathline:
            return
        self._stepSize.setText(str(getattr(graphic, 'stepSize', '0.1')))
        self._maxSteps.setValue(int(getattr(graphic, 'maxSteps', 2000)))
        self._maxLength.setText(str(getattr(graphic, 'maxLength', '10.0')))
        self._accuracy.setChecked(bool(getattr(graphic, 'accuracyControl', False)))
        self._tolerance.setText(str(getattr(graphic, 'tolerance', '1.0e-6')))
        style = getattr(graphic, 'streamlineType', StreamlineType.RIBBON)
        self._lineStyle.setCurrentIndex(max(0, self._lineStyle.findData(style)))
        self._lineWidth.setText(str(getattr(graphic, 'lineWidth', '0.01')))
        props = self._firstItemProperties(items)
        self._pathPattern.setCurrentIndex(max(0, self._pathPattern.findData(
            props.get('stream.linePattern', 'solid'))))
        self._pathArrows.setChecked(self._propBool(props, 'stream.arrows', False))
        self._pathArrowSpacing.setValue(
            self._propFloat(props, 'stream.arrowSpacing', 1.0))
        forward = any(getattr(item, 'streamlinesIntegrateForward', True)
                      for item in items) if items else True
        backward = any(getattr(item, 'streamlinesIntegrateBackward', False)
                       for item in items) if items else False
        direction = 'both' if forward and backward else 'backward' if backward else 'forward'
        self._direction.setCurrentIndex(max(0, self._direction.findData(direction)))
        self._pathlineSurfaces.setText(self._itemNames(items))

    def _bindParticleControls(self, ref: ResultsObjectRef, graphic):
        isParticle = ref.kind == 'particleTracks'
        self._particleBox.setVisible(isParticle)
        if not isParticle:
            return
        props = getattr(graphic, 'renderOptions', {})
        self._showParticles.setChecked(self._propBool(props, 'particles.show', True))
        self._particleSpheres.setChecked(self._propBool(props, 'particles.spheres', True))
        self._showTracks.setChecked(self._propBool(props, 'particles.tracks', False))
        self._sizeByD.setChecked(self._propBool(props, 'particles.sizeByD', True))
        self._particleSizeScale.setValue(
            self._propFloat(props, 'particles.sizeScale', 1.0))
        self._particleFixedSize.setValue(
            self._propFloat(props, 'particles.fixedSize', 0.001))
        self._particleEveryNth.setValue(
            self._propInt(props, 'particles.everyNth', 1))
        self._particleMaxCount.setValue(
            self._propInt(props, 'particles.maxCount', 50000))
        self._trackStyle.setCurrentIndex(max(0, self._trackStyle.findData(
            props.get('particles.trackStyle', 'line'))))
        self._particleTubeRadius.setValue(
            self._propFloat(props, 'particles.tubeRadius', 0.002))
        self._historyLength.setValue(
            self._propInt(props, 'particles.historyLength', 0))

    @staticmethod
    def _propBool(props, key: str, default: bool = False) -> bool:
        value = props.get(key, 'true' if default else 'false')
        return str(value).lower() == 'true'

    @staticmethod
    def _propFloat(props, key: str, default: float) -> float:
        try:
            return float(props.get(key, default))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _propInt(props, key: str, default: int) -> int:
        try:
            return int(props.get(key, default))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _itemNames(items) -> str:
        names = []
        for item in items:
            try:
                names.append(item.name)
            except Exception:
                names.append(str(getattr(item, 'scaffoldUuid', 'surface')))
        return ', '.join(names) if names else '-'

    @staticmethod
    def _firstItemProperties(items) -> dict:
        if not items:
            return {}
        props = getattr(items[0], 'properties', None)
        return props if isinstance(props, dict) else {}

    def _onContourChanged(self, *unused):
        if self._loading or self._ref is None:
            return
        graphic = self._ref.payload
        if graphic is None:
            return
        graphic.numberOfLevels = int(self._levels.value())
        graphic.colorScheme = self._colormap.currentData()
        options = getattr(graphic, 'renderOptions', None)
        if not isinstance(options, dict):
            options = {}
            graphic.renderOptions = options
        options['colormap.title'] = self._legendTitle.text().strip() \
            or getattr(graphic, 'fieldDisplayName', '')
        options['colormap.labels'] = str(self._legendLabels.value())
        options['colormap.format'] = self._legendFormat.text().strip() or '%-#6.5g'
        options['colormap.orientation'] = self._legendOrientation.currentData()
        graphic.useCustomRange = bool(self._useRange.isChecked())
        graphic.customRangeMin = self._rangeMin.text().strip() or '0.0'
        graphic.customRangeMax = self._rangeMax.text().strip() or '0.0'
        graphic.clipToRange = bool(self._clip.isChecked())
        for item in getattr(graphic, 'displayItems', {}).values():
            props = getattr(item, 'properties', None)
            if not isinstance(props, dict):
                item.properties = {}
                props = item.properties
            props['contour.mode'] = self._contourMode.currentData()
            props['contour.bands'] = str(self._levels.value())
            props['contour.levels'] = self._explicitLevels.text().strip()
        _persistGraphic(graphic)

    def _onVectorChanged(self, *unused):
        if self._loading or self._ref is None:
            return
        graphic = self._ref.payload
        if graphic is None:
            return
        graphic.vectorScaleFactor = self._vectorScale.text().strip() or '1.0'
        graphic.vectorNumMax = int(self._vectorMax.value())
        graphic.vectorFixedLength = bool(self._vectorFixed.isChecked())
        for item in getattr(graphic, 'displayItems', {}).values():
            props = getattr(item, 'properties', None)
            if not isinstance(props, dict):
                item.properties = {}
                props = item.properties
            props['vector.style'] = self._vectorStyle.currentData()
            props['vector.sampling'] = self._vectorSampling.currentData()
            props['vector.stride'] = str(self._vectorStride.value())
            props['vector.colorField'] = self._vectorColorBy.text().strip()
            props['vector.clampMin'] = str(self._vectorClampMin.value())
            props['vector.clampMax'] = str(self._vectorClampMax.value())
        _persistGraphic(graphic)

    def _onPathlineChanged(self, *unused):
        if self._loading or self._ref is None:
            return
        graphic = self._ref.payload
        if graphic is None:
            return
        graphic.stepSize = self._stepSize.text().strip() or '0.1'
        graphic.maxSteps = int(self._maxSteps.value())
        graphic.maxLength = self._maxLength.text().strip() or '10.0'
        graphic.accuracyControl = bool(self._accuracy.isChecked())
        graphic.tolerance = self._tolerance.text().strip() or '1.0e-6'
        graphic.streamlineType = self._lineStyle.currentData()
        graphic.lineWidth = self._lineWidth.text().strip() or '0.01'
        direction = self._direction.currentData()
        for item in getattr(graphic, 'displayItems', {}).values():
            if direction == 'both':
                item.streamlinesIntegrateForward = True
                item.streamlinesIntegrateBackward = True
            elif direction == 'backward':
                item.streamlinesIntegrateForward = False
                item.streamlinesIntegrateBackward = True
            else:
                item.streamlinesIntegrateForward = True
                item.streamlinesIntegrateBackward = False
            props = getattr(item, 'properties', None)
            if not isinstance(props, dict):
                item.properties = {}
                props = item.properties
            props['stream.linePattern'] = self._pathPattern.currentData()
            props['stream.arrows'] = 'true' if self._pathArrows.isChecked() else 'false'
            props['stream.arrowSpacing'] = str(self._pathArrowSpacing.value())
        _persistGraphic(graphic)

    def _onParticleChanged(self, *unused):
        if self._loading or self._ref is None:
            return
        graphic = self._ref.payload
        if graphic is None:
            return
        props = getattr(graphic, 'renderOptions', None)
        if props is None:
            graphic.renderOptions = {}
            props = graphic.renderOptions
        props['particles.show'] = 'true' if self._showParticles.isChecked() else 'false'
        props['particles.spheres'] = 'true' if self._particleSpheres.isChecked() else 'false'
        props['particles.tracks'] = 'true' if self._showTracks.isChecked() else 'false'
        props['particles.sizeByD'] = 'true' if self._sizeByD.isChecked() else 'false'
        props['particles.sizeScale'] = str(self._particleSizeScale.value())
        props['particles.fixedSize'] = str(self._particleFixedSize.value())
        props['particles.everyNth'] = str(self._particleEveryNth.value())
        props['particles.maxCount'] = str(self._particleMaxCount.value())
        props['particles.trackStyle'] = self._trackStyle.currentData()
        props['particles.tubeRadius'] = str(self._particleTubeRadius.value())
        props['particles.historyLength'] = str(self._historyLength.value())
        _persistGraphic(graphic)

    def _emit(self, signal):
        if self._ref is not None:
            signal.emit(self._ref)


class SurfacePanel(QWidget):
    """Common properties/actions for a sampling surface (Scaffold)."""

    editRequested = Signal(object)
    deleteRequested = Signal(object)

    _SKIP = {'instanceUpdated', 'uuid', 'name'}

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ref: ResultsObjectRef | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        self._title = QLabel('')
        font = self._title.font()
        font.setBold(True)
        font.setPointSize(font.pointSize() + 1)
        self._title.setFont(font)
        self._summary = QLabel('')
        self._summary.setWordWrap(True)
        self._summary.setTextFormat(Qt.TextFormat.RichText)
        self._edit = QPushButton(self.tr('Edit Surface...'))
        self._edit.setObjectName('surfaceEdit')
        self._edit.clicked.connect(lambda: self._emit(self.editRequested))
        self._delete = QPushButton(self.tr('Delete Surface'))
        self._delete.setObjectName('surfaceDelete')
        self._delete.clicked.connect(lambda: self._emit(self.deleteRequested))
        layout.addWidget(self._title)
        layout.addWidget(self._summary)
        layout.addSpacing(8)
        layout.addWidget(self._edit)
        layout.addWidget(self._delete)
        layout.addStretch(1)

    def bind(self, ref: ResultsObjectRef):
        self._ref = ref
        scaffold = ref.payload
        rows = [(self.tr('Type'), ref.subtitle or type(scaffold).__name__)]
        for label, value in self._surfaceRows(scaffold):
            rows.append((label, value))
        self._title.setText(ref.title)
        self._summary.setText(
            '<br>'.join(f'<b>{label}:</b> {value}' for label, value in rows))

    def _surfaceRows(self, scaffold):
        if not is_dataclass(scaffold):
            return []
        rows = []
        for field in fields(scaffold):
            name = field.name
            if name in self._SKIP or name.startswith('_'):
                continue
            value = getattr(scaffold, name, None)
            if callable(value):
                continue
            rows.append((self._label(name), self._value(value)))
            if len(rows) >= 8:
                break
        return rows

    @staticmethod
    def _label(name: str) -> str:
        label = []
        for char in name:
            if label and char.isupper() and not label[-1].isspace():
                label.append(' ')
            label.append(char)
        text = ''.join(label).replace('_', ' ').strip()
        return text[:1].upper() + text[1:]

    @staticmethod
    def _value(value) -> str:
        if isinstance(value, (list, tuple)):
            return ', '.join(str(item) for item in value)
        return str(value)

    def _emit(self, signal):
        if self._ref is not None:
            signal.emit(self._ref)


class _ActionSummaryPanel(QWidget):
    openRequested = Signal(object)
    deleteRequested = Signal(object)

    def __init__(self, title: str, primaryText: str, objectNamePrefix: str,
                 parent=None):
        super().__init__(parent)
        self._ref: ResultsObjectRef | None = None
        layout = QVBoxLayout(self)
        self._layout = layout
        layout.setContentsMargins(8, 8, 8, 8)
        self._title = QLabel('')
        font = self._title.font()
        font.setBold(True)
        font.setPointSize(font.pointSize() + 1)
        self._title.setFont(font)
        self._summary = QLabel('')
        self._summary.setWordWrap(True)
        self._summary.setTextFormat(Qt.TextFormat.RichText)
        self._primary = QPushButton(primaryText)
        self._primary.setObjectName(f'{objectNamePrefix}Primary')
        self._primary.clicked.connect(self._emitOpen)
        self._delete = QPushButton(title)
        self._delete.setObjectName(f'{objectNamePrefix}Delete')
        self._delete.clicked.connect(self._emitDelete)
        layout.addWidget(self._title)
        layout.addWidget(self._summary)
        layout.addSpacing(8)
        layout.addWidget(self._primary)
        layout.addWidget(self._delete)
        layout.addStretch(1)

    def _emitOpen(self):
        if self._ref is not None:
            self.openRequested.emit(self._ref)

    def _emitDelete(self):
        if self._ref is not None:
            self.deleteRequested.emit(self._ref)


class ScenePanel(_ActionSummaryPanel):
    updateRequested = Signal(object)

    def __init__(self, parent=None):
        super().__init__('Delete Scene', 'Activate Scene', 'scene', parent)
        self._loading = False
        self._memberWidgets = []
        self._membersLayout = QVBoxLayout()
        self._membersLayout.setContentsMargins(0, 0, 0, 0)
        self._membersLayout.setSpacing(4)
        self._layout.insertLayout(3, self._membersLayout)

    def bind(self, ref: ResultsObjectRef):
        self._loading = True
        try:
            self._ref = ref
            scene: Scene = ref.payload
            self._clearMemberControls()
            self._title.setText(ref.title)
            self._summary.setText(
                '<b>Members:</b> {0}<br>{1}'.format(
                    len(scene.members),
                    self.tr('Use visibility and opacity to compose this scene.')))
            if not scene.members:
                empty = QLabel(self.tr('No graphics captured.'))
                empty.setEnabled(False)
                self._membersLayout.addWidget(empty)
                self._memberWidgets.append((empty, None))
                return
            for index, member in enumerate(scene.members):
                row = QWidget()
                rowLayout = QHBoxLayout(row)
                rowLayout.setContentsMargins(0, 0, 0, 0)
                rowLayout.setSpacing(6)
                visible = QCheckBox(str(member.graphicUuid)[:8])
                visible.setObjectName(f'memberVisible_{member.graphicUuid}')
                visible.setChecked(member.visible)
                visible.toggled.connect(
                    lambda checked, i=index: self._memberVisibleChanged(i, checked))
                opacity = QDoubleSpinBox()
                opacity.setObjectName(f'memberOpacity_{member.graphicUuid}')
                opacity.setRange(0.0, 1.0)
                opacity.setSingleStep(0.05)
                opacity.setDecimals(2)
                opacity.setValue(float(member.opacity))
                opacity.valueChanged.connect(
                    lambda value, i=index: self._memberOpacityChanged(i, value))
                rowLayout.addWidget(visible, stretch=1)
                rowLayout.addWidget(opacity)
                self._membersLayout.addWidget(row)
                self._memberWidgets.append((visible, opacity))
        finally:
            self._loading = False

    def _clearMemberControls(self):
        while self._membersLayout.count():
            item = self._membersLayout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._memberWidgets = []

    def _memberVisibleChanged(self, index: int, checked: bool):
        if self._loading or self._ref is None:
            return
        scene: Scene = self._ref.payload
        if 0 <= index < len(scene.members):
            scene.members[index].visible = bool(checked)
            self.updateRequested.emit(self._ref)

    def _memberOpacityChanged(self, index: int, value: float):
        if self._loading or self._ref is None:
            return
        scene: Scene = self._ref.payload
        if 0 <= index < len(scene.members):
            scene.members[index].opacity = float(value)
            self.updateRequested.emit(self._ref)


class DisplayStatePanel(_ActionSummaryPanel):
    updateRequested = Signal(object)

    def __init__(self, parent=None):
        super().__init__('Delete Display State', 'Apply Display State',
                         'displayState', parent)
        self._update = QPushButton(self.tr('Update From Active Window'))
        self._update.setObjectName('update')
        self._update.clicked.connect(self._emitUpdate)
        self._layout.insertWidget(4, self._update)

    def bind(self, ref: ResultsObjectRef):
        self._ref = ref
        state: DisplayState = ref.payload
        camera = self.tr('saved') if state.cameraJson else self.tr('not saved')
        rows = [str(uid)[:8] for uid in state.visibleGraphics]
        if not rows:
            rows = [self.tr('No visible graphics captured.')]
        self._title.setText(ref.title)
        self._summary.setText(
            '<b>Visible graphics:</b> {0}<br>'
            '<b>Camera:</b> {1}<br><br>{2}'.format(
                len(state.visibleGraphics), camera, '<br>'.join(rows)))

    def _emitUpdate(self):
        if self._ref is not None:
            self.updateRequested.emit(self._ref)


class ReportPanel(QWidget):
    openRequested = Signal(object)
    deleteRequested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ref: ResultsObjectRef | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        self._title = QLabel('')
        font = self._title.font()
        font.setBold(True)
        font.setPointSize(font.pointSize() + 1)
        self._title.setFont(font)
        self._summary = QLabel('')
        self._summary.setWordWrap(True)
        self._summary.setTextFormat(Qt.TextFormat.RichText)
        self._open = QPushButton(self.tr('Open Report'))
        self._open.setObjectName('reportOpen')
        self._open.clicked.connect(lambda: self._emit(self.openRequested))
        self._delete = QPushButton(self.tr('Delete Report'))
        self._delete.setObjectName('reportDelete')
        self._delete.clicked.connect(lambda: self._emit(self.deleteRequested))
        layout.addWidget(self._title)
        layout.addWidget(self._summary)
        layout.addSpacing(8)
        layout.addWidget(self._open)
        layout.addWidget(self._delete)
        layout.addStretch(1)

    def bind(self, ref: ResultsObjectRef):
        self._ref = ref
        report = ref.payload
        rows = [(self.tr('Type'), ref.subtitle or ref.kind or '-')]
        if report is not None:
            fields = getattr(report, 'fields', [])
            patches = getattr(report, 'patches', [])
            rows.extend([
                (self.tr('Region'), getattr(report, 'region', '') or '-'),
                (self.tr('Fields'), ', '.join(fields) if fields else '-'),
                (self.tr('Patches'), ', '.join(patches) if patches else '-'),
            ])
        else:
            rows.append((self.tr('Mode'), self.tr('New report launcher')))
        self._title.setText(ref.title)
        self._summary.setText(
            '<br>'.join(f'<b>{label}:</b> {value}' for label, value in rows))
        self._delete.setVisible(report is not None)

    def _emit(self, signal):
        if self._ref is not None:
            signal.emit(self._ref)


class PlotPanel(QWidget):
    openRequested = Signal(object)
    deleteRequested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ref: ResultsObjectRef | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        self._title = QLabel('')
        font = self._title.font()
        font.setBold(True)
        font.setPointSize(font.pointSize() + 1)
        self._title.setFont(font)
        self._summary = QLabel('')
        self._summary.setWordWrap(True)
        self._summary.setTextFormat(Qt.TextFormat.RichText)
        self._open = QPushButton(self.tr('Open Plot'))
        self._open.setObjectName('plotOpen')
        self._open.clicked.connect(lambda: self._emit(self.openRequested))
        self._delete = QPushButton(self.tr('Delete Plot Definition'))
        self._delete.setObjectName('plotDelete')
        self._delete.clicked.connect(lambda: self._emit(self.deleteRequested))
        layout.addWidget(self._title)
        layout.addWidget(self._summary)
        layout.addSpacing(8)
        layout.addWidget(self._open)
        layout.addWidget(self._delete)
        layout.addStretch(1)

    def bind(self, ref: ResultsObjectRef):
        self._ref = ref
        plot = ref.payload
        rows = [(self.tr('Type'), ref.subtitle or ref.kind or '-')]
        if isinstance(plot, PlotDefinition):
            rows.append((self.tr('Options'), str(len(plot.options))))
        else:
            rows.append((self.tr('Mode'), self.tr('New plot launcher')))
        self._title.setText(ref.title)
        self._summary.setText(
            '<br>'.join(f'<b>{label}:</b> {value}' for label, value in rows))
        self._delete.setVisible(isinstance(plot, PlotDefinition))

    def _emit(self, signal):
        if self._ref is not None:
            signal.emit(self._ref)


class _PropertyHost(QWidget):
    """Routes the selected object to the right property panel by (category, kind)."""

    itemChanged = Signal(object)   # forwarded ResultsObjectRef (graphics edit)
    openRequested = Signal(object)  # forwarded ResultsObjectRef (report/plot open)
    addRequested = Signal(object)
    editRequested = Signal(object)
    deleteRequested = Signal(object)
    updateRequested = Signal(object)
    settingsRequested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._stack = QStackedWidget()
        self._info = _InfoPanel()
        self._info.openRequested.connect(self.openRequested)
        self._surface = SurfacePanel()
        self._surface.editRequested.connect(self.editRequested)
        self._surface.deleteRequested.connect(self.deleteRequested)
        self._graphicObject = GraphicsObjectPanel()
        self._graphicObject.openRequested.connect(self.openRequested)
        self._graphicObject.addRequested.connect(self.addRequested)
        self._graphicObject.editRequested.connect(self.editRequested)
        self._graphicObject.deleteRequested.connect(self.deleteRequested)
        self._graphicObject.settingsRequested.connect(self.settingsRequested)
        self._scene = ScenePanel()
        self._scene.openRequested.connect(self.openRequested)
        self._scene.deleteRequested.connect(self.deleteRequested)
        self._scene.updateRequested.connect(self.updateRequested)
        self._displayState = DisplayStatePanel()
        self._displayState.openRequested.connect(self.openRequested)
        self._displayState.deleteRequested.connect(self.deleteRequested)
        self._displayState.updateRequested.connect(self.updateRequested)
        self._report = ReportPanel()
        self._report.openRequested.connect(self.openRequested)
        self._report.deleteRequested.connect(self.deleteRequested)
        self._plot = PlotPanel()
        self._plot.openRequested.connect(self.openRequested)
        self._plot.deleteRequested.connect(self.deleteRequested)
        self._stack.addWidget(self._info)
        self._stack.addWidget(self._surface)
        self._stack.addWidget(self._graphicObject)
        self._stack.addWidget(self._scene)
        self._stack.addWidget(self._displayState)
        self._stack.addWidget(self._report)
        self._stack.addWidget(self._plot)
        layout.addWidget(self._stack)
        self._stack.setCurrentWidget(self._info)

    def showRef(self, ref: ResultsObjectRef | None):
        if (ref is not None and ref.category is ResultsCategory.SURFACES
              and ref.payload is not None):
            self._surface.bind(ref)
            self._stack.setCurrentWidget(self._surface)
        elif (ref is not None and ref.category is ResultsCategory.GRAPHICS
              and ref.owner_uid is not None):
            self._graphicObject.bind(ref)
            self._stack.setCurrentWidget(self._graphicObject)
        elif (ref is not None and ref.category is ResultsCategory.SCENES
              and isinstance(ref.payload, Scene)):
            self._scene.bind(ref)
            self._stack.setCurrentWidget(self._scene)
        elif (ref is not None and ref.category is ResultsCategory.DISPLAY_STATES
              and isinstance(ref.payload, DisplayState)):
            self._displayState.bind(ref)
            self._stack.setCurrentWidget(self._displayState)
        elif ref is not None and ref.category is ResultsCategory.REPORTS:
            self._report.bind(ref)
            self._stack.setCurrentWidget(self._report)
        elif ref is not None and ref.category is ResultsCategory.PLOTS:
            self._plot.bind(ref)
            self._stack.setCurrentWidget(self._plot)
        else:
            self._info.bind(ref)
            self._stack.setCurrentWidget(self._info)


# ---------------------------------------------------------------------- #
# Workspace page
# ---------------------------------------------------------------------- #
class ResultsWorkspacePage(ContentPage):
    def useFormScrollArea(self):
        return False

    def __init__(self, parent):
        super().__init__(parent)
        self._activeCategory = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(6)

        self._toolbar = self._buildToolbar()
        outer.addWidget(self._toolbar)

        # Region B owns the compact object list and properties.  It never owns
        # or embeds a renderer; the shell-owned Mesh tab remains in Region C.
        self._treePane = QWidget(self)
        treeLayout = QVBoxLayout(self._treePane)
        treeLayout.setContentsMargins(0, 0, 0, 0)
        treeLayout.setSpacing(4)
        self._treeFilter = QLineEdit()
        self._treeFilter.setObjectName('treeFilter')
        self._treeFilter.setPlaceholderText(self.tr('Filter objects...'))
        treeLayout.addWidget(self._treeFilter)
        self._tree = ResultsTree()
        self._tree.setMinimumWidth(190)
        treeLayout.addWidget(self._tree, stretch=1)
        self._treePane.setMinimumWidth(190)
        self._propertyHost = _PropertyHost(self)
        self._propertyHost.setMinimumWidth(230)
        self._categorySplitter = QSplitter(Qt.Orientation.Vertical, self)
        self._categorySplitter.setObjectName('resultsCategorySplitter')
        self._categorySplitter.setChildrenCollapsible(False)
        self._categorySplitter.addWidget(self._treePane)
        self._categorySplitter.addWidget(self._propertyHost)
        self._categorySplitter.setStretchFactor(0, 1)
        self._categorySplitter.setStretchFactor(1, 0)
        self._categorySplitter.setSizes([420, 260])
        outer.addWidget(self._categorySplitter, stretch=1)

        window = getattr(app, 'window', None)
        viewport = (window.resultsViewportHost()
                    if window is not None
                    and hasattr(window, 'resultsViewportHost') else None)
        self._ownsViewport = viewport is None
        self._viewport = viewport or GraphicsViewportHost(persistent=True)
        if not self._ownsViewport:
            self._viewport.ensureView()

        self._statusStrip = QLabel()
        self._statusStrip.setObjectName('resultsCategoryStatusStrip')
        self._statusStrip.setEnabled(False)
        self._statusStrip.setMinimumWidth(0)
        self._statusStrip.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._statusStrip.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        outer.addWidget(self._statusStrip)
        self._mediaToast = _MediaSavedToast(self)

        self._backgroundTasks = set()
        self._modelessDialogs = set()
        self._project = None
        self._disposed = False

        self._connectSignalsSlots()
        self._populate()
        self._updateStatusStrip()

    def setActiveCategory(self, category: ResultsCategory) -> None:
        """Present one Results category selected by the main navigator.

        Category routing updates Region B only; Region C focus is untouched.
        """
        if not isinstance(category, ResultsCategory):
            raise TypeError('category must be a ResultsCategory')
        self._activeCategory = category
        for candidate, item in self._tree._categoryItems.items():
            item.setHidden(candidate is not category)
        self._tree.clearSelection()
        self._propertyHost.showRef(None)
        self._updateCategoryToolbar(category)

    def activeCategory(self):
        return self._activeCategory

    def _configureTool(self, tool) -> None:
        """Install the complete creation/action inventory on a category tool.

        Keeping this mapping in the controller makes the tool windows thin
        views and prevents the compact central toolbar from becoming another
        permanent results panel.
        """
        actions = []
        if tool.category is ResultsCategory.SURFACES:
            actions = [
                (self.tr(label), lambda checked=False, k=kind: self._addSurface(k))
                for label, kind in SCAFFOLD_MENU
            ]
        elif tool.category is ResultsCategory.GRAPHICS:
            actions = [
                (self.tr('Mesh Display'), lambda: self._queueNewGraphic('mesh')),
                (self.tr('Contour'), lambda: self._queueNewGraphic('contour')),
                (self.tr('Vectors'), lambda: self._queueNewGraphic('vectors')),
                (self.tr('Pathlines'), lambda: self._queueNewGraphic('pathlines')),
                (self.tr('Particle Tracks'),
                 lambda: self._queueNewGraphic('particleTracks')),
                (self.tr('Custom'), lambda: self._queueNewGraphic('custom')),
            ]
        elif tool.category is ResultsCategory.SCENES:
            actions = [(self.tr('Save Active Window as Scene'),
                        self._saveActiveWindowAsScene)]
        elif tool.category is ResultsCategory.IMAGES:
            actions = [
                (self.tr('Capture Image'), self._takeScreenshot),
                (self.tr('Start / Stop Recording'), self._toggleRecording),
                (self.tr('Refresh Library'), self._populate),
            ]
        elif tool.category is ResultsCategory.REPORTS:
            actions = [
                (self.tr('New {0} Definition').format(title),
                 lambda checked=False, k=kind: self._newReportDefinition(k))
                for title, kind in _REPORT_TYPES if kind != 'functionObject'
            ]
        elif tool.category is ResultsCategory.PLOTS:
            actions = [
                (self.tr('New {0} Definition').format(title),
                 lambda checked=False, k=kind: self._newPlotDefinition(k))
                for title, kind in _PLOT_TYPES
            ]
        elif tool.category is ResultsCategory.DISPLAY_STATES:
            actions = [(self.tr('Save Current Display State'),
                        self._saveCurrentDisplayState)]
        elif tool.category is ResultsCategory.VIEW_SETTINGS:
            actions = [(self.tr('Open Scene Tools'), self._openSceneTools)]
        elif tool.category is ResultsCategory.ANIMATIONS:
            actions = [(self.tr('Open Animation Tools'),
                        self._openAnimationTools)]
        tool.setCreateActions(actions)

    def _showModeless(self, dialog) -> None:
        """Keep every workflow editor alive without making it modal."""
        self._modelessDialogs.add(dialog)
        dialog.destroyed.connect(
            lambda *_args, d=dialog: self._modelessDialogs.discard(d))
        showModelessEditor(
            self, dialog, f'results.{type(dialog).__name__}')

    def _startTask(self, coroutine):
        """Retain fire-and-forget work and surface uncaught failures."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            logger.warning('Results action ignored because no event loop is running')
            if hasattr(coroutine, 'close'):
                coroutine.close()
            return None
        task = loop.create_task(coroutine)
        self._backgroundTasks.add(task)
        task.add_done_callback(self._backgroundTasks.discard)

        def reportFailure(done):
            if done.cancelled():
                return
            try:
                done.result()
            except Exception:
                logger.exception('Unhandled Results background action')

        task.add_done_callback(reportFailure)
        return task

    def _updateCategoryToolbar(self, category: ResultsCategory) -> None:
        common = {self._refreshButton}
        visibleByCategory = {
            ResultsCategory.SURFACES: {self._addSurfaceButton},
            ResultsCategory.GRAPHICS: {
                self._contourButton, self._vectorsButton,
                self._pathlinesButton, self._newGraphicButton,
                self._fitButton,
            },
            ResultsCategory.SCENES: {
                self._saveSceneButton, self._sceneToolsButton},
            ResultsCategory.IMAGES: {
                self._imageButton, self._recordButton},
            ResultsCategory.REPORTS: {self._reportButton},
            ResultsCategory.PLOTS: {self._plotButton},
            ResultsCategory.DISPLAY_STATES: {
                self._saveDisplayStateButton},
            ResultsCategory.VIEW_SETTINGS: {self._sceneToolsButton},
            ResultsCategory.ANIMATIONS: {
                self._animationButton, self._recordButton},
        }
        visible = common | visibleByCategory.get(category, set())
        for button in self._categoryToolbarButtons:
            button.setVisible(button in visible)

    # ------------------------------------------------------------------ #
    def _buildToolbar(self) -> QWidget:
        # FlowLayout so buttons keep their full label and wrap to the next line
        # when the Results pane is narrow (instead of being squeezed/elided).
        bar = QWidget()
        # Let the parent vertical layout grow the bar when buttons wrap.
        policy = bar.sizePolicy()
        policy.setHeightForWidth(True)
        bar.setSizePolicy(policy)
        row = FlowLayout(bar)
        row.setSpacing(6)

        self._addSurfaceButton = QToolButton()
        self._addSurfaceButton.setObjectName('addSurfaceButton')
        self._addSurfaceButton.setText(self.tr('Add surface'))
        self._addSurfaceButton.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self._addSurfaceButton.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self._addSurfaceButton)
        for label, kind in SCAFFOLD_MENU:
            menu.addAction(self.tr(label),
                           lambda checked=False, k=kind: self._addSurface(k))
        self._addSurfaceButton.setMenu(menu)
        row.addWidget(self._addSurfaceButton)

        self._contourButton = QPushButton(self.tr('Contour'))
        self._contourButton.setObjectName('contourButton')
        self._contourButton.clicked.connect(lambda: self._queueNewGraphic('contour'))
        row.addWidget(self._contourButton)

        self._vectorsButton = QPushButton(self.tr('Vectors'))
        self._vectorsButton.setObjectName('vectorsButton')
        self._vectorsButton.clicked.connect(lambda: self._queueNewGraphic('vectors'))
        row.addWidget(self._vectorsButton)

        self._pathlinesButton = QPushButton(self.tr('Pathlines'))
        self._pathlinesButton.setObjectName('pathlinesButton')
        self._pathlinesButton.clicked.connect(lambda: self._queueNewGraphic('pathlines'))
        row.addWidget(self._pathlinesButton)

        self._newGraphicButton = QToolButton()
        self._newGraphicButton.setObjectName('newGraphicButton')
        self._newGraphicButton.setText(self.tr('More Graphics'))
        self._newGraphicButton.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextOnly)
        self._newGraphicButton.setPopupMode(
            QToolButton.ToolButtonPopupMode.InstantPopup)
        graphicsMenu = QMenu(self._newGraphicButton)
        for label, preset in (
                (self.tr('Mesh Display'), 'mesh'),
                (self.tr('Particle Tracks...'), 'particleTracks'),
                (self.tr('Custom...'), 'custom')):
            graphicsMenu.addAction(
                label, lambda checked=False, k=preset: self._queueNewGraphic(k))
        self._newGraphicButton.setMenu(graphicsMenu)
        row.addWidget(self._newGraphicButton)

        self._reportButton = QToolButton()
        self._reportButton.setObjectName('reportButton')
        self._reportButton.setText(self.tr('Report'))
        self._reportButton.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextOnly)
        self._reportButton.setPopupMode(
            QToolButton.ToolButtonPopupMode.InstantPopup)
        reportMenu = QMenu(self._reportButton)
        for title, kind in _REPORT_TYPES:
            reportMenu.addAction(
                self.tr('{0}...').format(title),
                lambda checked=False, k=kind: self._openReport(k))
        reportMenu.addSeparator()
        for title, kind in _REPORT_TYPES:
            if kind == 'functionObject':
                continue
            reportMenu.addAction(
                self.tr('New {0} Definition...').format(title),
                lambda checked=False, k=kind: self._newReportDefinition(k))
        self._reportButton.setMenu(reportMenu)
        row.addWidget(self._reportButton)

        self._plotButton = QToolButton()
        self._plotButton.setObjectName('plotButton')
        self._plotButton.setText(self.tr('Plot'))
        self._plotButton.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextOnly)
        self._plotButton.setPopupMode(
            QToolButton.ToolButtonPopupMode.InstantPopup)
        plotMenu = QMenu(self._plotButton)
        for title, kind in _PLOT_TYPES:
            plotMenu.addAction(
                self.tr('{0}...').format(title),
                lambda checked=False, k=kind: self._openPlot(k))
        plotMenu.addSeparator()
        for title, kind in _PLOT_TYPES:
            plotMenu.addAction(
                self.tr('New {0} Definition...').format(title),
                lambda checked=False, k=kind: self._newPlotDefinition(k))
        self._plotButton.setMenu(plotMenu)
        row.addWidget(self._plotButton)

        self._fitButton = QPushButton(self.tr('Fit view'))
        self._fitButton.setObjectName('fitButton')
        self._fitButton.clicked.connect(self._fitView)
        row.addWidget(self._fitButton)

        self._refreshButton = QPushButton(self.tr('Refresh'))
        self._refreshButton.setObjectName('refreshButton')
        self._refreshButton.clicked.connect(self._populate)
        row.addWidget(self._refreshButton)

        self._applicationDocksButton = QPushButton(
            self.tr('Show Console / Mesh'))
        self._applicationDocksButton.setObjectName('applicationDocksButton')
        self._applicationDocksButton.setToolTip(self.tr(
            'Toggle the standard Console, Mesh, Residuals, and Monitor docks.'))
        self._applicationDocksButton.clicked.connect(
            self._toggleApplicationDocks)
        row.addWidget(self._applicationDocksButton)

        self._imageButton = QPushButton(self.tr('Image'))
        self._imageButton.setObjectName('imageButton')
        self._imageButton.clicked.connect(self._takeScreenshot)
        row.addWidget(self._imageButton)

        self._recordButton = QPushButton(self.tr('Record'))
        self._recordButton.setObjectName('recordButton')
        self._recordButton.setToolTip(self.tr(
            'Start or stop video recording for the active Results viewport.'))
        self._recordButton.clicked.connect(self._toggleRecording)
        row.addWidget(self._recordButton)

        self._animationButton = QPushButton(self.tr('Animation'))
        self._animationButton.setObjectName('animationButton')
        self._animationButton.clicked.connect(self._openAnimationTools)
        row.addWidget(self._animationButton)

        self._sceneToolsButton = QPushButton(self.tr('Scene Tools'))
        self._sceneToolsButton.setObjectName('sceneToolsButton')
        self._sceneToolsButton.clicked.connect(self._openSceneTools)
        row.addWidget(self._sceneToolsButton)

        self._saveSceneButton = QPushButton(self.tr('Save Scene'))
        self._saveSceneButton.setObjectName('saveSceneButton')
        self._saveSceneButton.clicked.connect(self._saveActiveWindowAsScene)
        row.addWidget(self._saveSceneButton)

        self._saveDisplayStateButton = QPushButton(self.tr('Save Display State'))
        self._saveDisplayStateButton.setObjectName('saveDisplayStateButton')
        self._saveDisplayStateButton.clicked.connect(self._saveCurrentDisplayState)
        row.addWidget(self._saveDisplayStateButton)

        self._categoryToolbarButtons = (
            self._addSurfaceButton,
            self._contourButton,
            self._vectorsButton,
            self._pathlinesButton,
            self._newGraphicButton,
            self._reportButton,
            self._plotButton,
            self._fitButton,
            self._refreshButton,
            self._applicationDocksButton,
            self._imageButton,
            self._recordButton,
            self._animationButton,
            self._sceneToolsButton,
            self._saveSceneButton,
            self._saveDisplayStateButton,
        )

        return bar

    def _connectSignalsSlots(self):
        self._tree.objectSelected.connect(self._propertyHost.showRef)
        self._tree.objectActivated.connect(self._onActivated)
        self._tree.contextRequested.connect(self._onContext)
        self._tree.visibilityToggled.connect(self._onVisibility)
        self._treeFilter.textChanged.connect(self._tree.setFilterText)
        self._propertyHost.itemChanged.connect(self._tree.updateObject)
        self._propertyHost.openRequested.connect(self._open)
        self._propertyHost.addRequested.connect(self._addToActiveWindow)
        self._propertyHost.editRequested.connect(self._editRef)
        self._propertyHost.deleteRequested.connect(self._deleteRef)
        self._propertyHost.updateRequested.connect(self._updateRef)
        self._propertyHost.settingsRequested.connect(self._openAdvancedGraphicSettings)

        # Migrated from GraphicsPage: refresh the VTK reader when a solve ends
        # so new results appear. Guarded so offscreen construction (no Project)
        # never fails.
        try:
            from foamflow.coredb.project import Project
            self._project = Project.instance()
            self._project.solverStatusChanged.connect(self._solverStatusChanged)
        except Exception:
            self._project = None
        from foamflow.services.results.media_service import MediaService
        MediaService().mediaCreated.connect(self._mediaCreated)
        MediaService().mediaChanged.connect(self._populate)

    def _disconnectSignalsSlots(self):
        if self._project is not None:
            try:
                self._project.solverStatusChanged.disconnect(self._solverStatusChanged)
            except Exception:
                logger.debug('Solver-status signal already disconnected',
                             exc_info=True)

        from foamflow.services.results.media_service import MediaService
        for signal, slot in ((MediaService().mediaCreated, self._mediaCreated),
                             (MediaService().mediaChanged, self._populate)):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass

    def _mediaCreated(self, path) -> None:
        from foamflow.services.results.media_service import MediaService
        resolved = Path(path).resolve()
        selected = None
        for entry in MediaService().entries():
            if entry.path.resolve() == resolved:
                selected = entry.uid
                break
        self._populate(selectUid=selected)
        self._mediaToast.notify(path)

    def resizeEvent(self, event):
        toast = getattr(self, '_mediaToast', None)
        if toast is not None:
            toast.reposition()
        return super().resizeEvent(event)

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        self._disconnectSignalsSlots()
        for task in tuple(self._backgroundTasks):
            task.cancel()
        self._backgroundTasks.clear()
        for dialog in tuple(self._modelessDialogs):
            dialog.close()
        self._modelessDialogs.clear()
        if self._ownsViewport:
            self._viewport.clear()
            self._viewport.dispose()

    def closeEvent(self, event):
        self.dispose()
        return super().closeEvent(event)

    def showEvent(self, event):
        if not event.spontaneous():
            self._populate()
            self._checkDecomposedOnly()      # migrated from GraphicsPage
            self._scheduleRefreshReader()
        return super().showEvent(event)

    # ---- reader / case state (migrated from GraphicsPage) ------------ #
    @qasync.asyncSlot()
    async def _solverStatusChanged(self, status, name, liveStatusChanged):
        from foamflow.solver_status import SolverStatus
        if status in (SolverStatus.ENDED, SolverStatus.ERROR):
            await self.refreshReader()
            self._populate()

    async def refreshReader(self):
        from foamflow.openfoam.openfoam_reader import OpenFOAMReader
        async with OpenFOAMReader() as reader:
            await reader.refresh()

    def _scheduleRefreshReader(self):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        self._startTask(self.refreshReader())

    def _checkDecomposedOnly(self):
        """Warn (never block) when only decomposed (processor*) results exist."""
        from foamflow.openfoam.file_system import FileSystem
        try:
            root = FileSystem.caseRoot()
        except Exception:
            return
        if root is None or not Path(root).is_dir():
            return
        from foamflow.services.results.result_readiness_service import ResultReadinessService
        if ResultReadinessService(root).inspect().decomposed_only:
            QMessageBox.information(
                self, self.tr('Decomposed Case'),
                self.tr('Only decomposed (processor*) results were found.\n'
                        'Open Parallel Environment and use Reconstruct Latest or '
                        'Reconstruct All before loading processor-only results.'))

    # ------------------------------------------------------------------ #
    def _populate(self, selectUid=None):
        state = self._tree.saveState()
        self._tree.beginReconcile()
        self._tree.ensureDefaultGroups()
        surfaceCount = 0
        graphicCount = 0

        # Surfaces: scaffolds (planes, iso-surfaces, ...) managed in-workspace.
        try:
            db = ScaffoldsDB()
            for scaffold in db.getScaffolds().values():
                if getattr(scaffold, 'name', '') == _MESH_DISPLAY_SCAFFOLD_NAME:
                    continue
                surfaceCount += 1
                self._tree.addObject(ResultsObjectRef(
                    category=ResultsCategory.SURFACES,
                    title=scaffold.name,
                    kind='scaffold',
                    subtitle=db.scaffoldTypeString(scaffold.uuid) or '',
                    checkable=False,
                    uid=scaffold.uuid,
                    payload=scaffold))
        except Exception:
            logger.debug('workspace: surfaces population skipped', exc_info=True)

        # Graphics: each visual report's display items as editable rows.
        try:
            from foamflow.base.graphic.graphics_db import GraphicsDB
            for graphic in GraphicsDB().getVisualReports().values():
                graphicCount += 1
                self._addGraphicItems(graphic)
        except Exception:
            logger.debug('workspace: graphics population skipped', exc_info=True)

        # Reports: saved function-object reports first, then launchable actions.
        try:
            from foamflow.base.report.report import ReportManager
            reportLabels = dict((kind, title) for title, kind in _REPORT_TYPES)
            for report in ReportManager.getReportDefinitions():
                self._tree.addObject(ResultsObjectRef(
                    category=ResultsCategory.REPORTS,
                    title=report.name,
                    kind=report.kind,
                    subtitle=reportLabels.get(report.kind, report.kind),
                    uid=report.uuid,
                    checkable=False,
                    payload=report))
            for report in ReportManager.getFunctionObjectReports():
                self._tree.addObject(ResultsObjectRef(
                    category=ResultsCategory.REPORTS,
                    title=report.name,
                    kind='functionObjectInstance',
                    subtitle=report.functionObjectKey,
                    uid=report.uuid,
                    checkable=False,
                    payload=report))
        except Exception:
            logger.debug('workspace: saved reports population skipped',
                         exc_info=True)

        # Saved plot definitions first, then launchable plot actions.
        try:
            for plot in PlotDefinitionManager.plots():
                label = dict((kind, title) for title, kind in _PLOT_TYPES).get(
                    plot.kind, plot.kind)
                self._tree.addObject(ResultsObjectRef(
                    category=ResultsCategory.PLOTS,
                    title=plot.name,
                    kind=plot.kind,
                    subtitle=label,
                    uid=plot.uuid,
                    checkable=False,
                    payload=plot))
        except Exception:
            logger.debug('workspace: saved plots population skipped',
                         exc_info=True)

        # Report / Plot launchable actions (open the existing dialogs/widgets).
        self._tree.addObject(ResultsObjectRef(
            category=ResultsCategory.REPORTS,
            title=self.tr('New Report...'),
            kind='newReport',
            uid=_stableUid('report-action', 'newReport'),
            checkable=False))
        for title, kind in _REPORT_TYPES:
            self._tree.addObject(ResultsObjectRef(
                category=ResultsCategory.REPORTS, title=title, kind=kind,
                uid=_stableUid('report-action', kind),
                checkable=False))
        for title, kind in _PLOT_TYPES:
            self._tree.addObject(ResultsObjectRef(
                category=ResultsCategory.PLOTS, title=title, kind=kind,
                uid=_stableUid('plot-action', kind),
                checkable=False))

        # Fluent-style saved scenes/display states.
        try:
            for scene in ResultsWorkspaceStateManager.scenes():
                self._tree.addObject(ResultsObjectRef(
                    category=ResultsCategory.SCENES,
                    title=scene.name,
                    kind='scene',
                    subtitle=self.tr('{0} members').format(len(scene.members)),
                    uid=scene.uuid,
                    checkable=False,
                    payload=scene))
            for displayState in ResultsWorkspaceStateManager.displayStates():
                self._tree.addObject(ResultsObjectRef(
                    category=ResultsCategory.DISPLAY_STATES,
                    title=displayState.name,
                    kind='display-state',
                    subtitle=self.tr('{0} visible graphics').format(
                        len(displayState.visibleGraphics)),
                    uid=displayState.uuid,
                    checkable=False,
                    payload=displayState))
        except Exception:
            logger.debug('workspace: scene/display state population skipped',
                         exc_info=True)

        # Images and recordings are first-class case media objects.  Signature
        # validation keeps malformed files out of VTK readers.
        try:
            from foamflow.services.results.media_service import MediaService
            for entry in MediaService().entries():
                subtitle = entry.kind if entry.valid else self.tr('Invalid media file')
                self._tree.addObject(ResultsObjectRef(
                    category=ResultsCategory.IMAGES,
                    title=entry.name,
                    kind=entry.kind,
                    subtitle=subtitle,
                    uid=entry.uid,
                    checkable=False,
                    payload=entry))
        except Exception:
            logger.debug('workspace: media population skipped', exc_info=True)

        # View Settings / Animations: settings entry points.
        for title, kind in _VIEW_SETTINGS:
            self._tree.addObject(ResultsObjectRef(
                category=ResultsCategory.VIEW_SETTINGS, title=title, kind=kind,
                uid=_stableUid('view-settings', kind),
                checkable=False))
        for title, kind in _ANIMATION_TYPES:
            self._tree.addObject(ResultsObjectRef(
                category=ResultsCategory.ANIMATIONS, title=title, kind=kind,
                uid=_stableUid('animation', kind),
                checkable=False))
        self._tree.endReconcile()
        self._updateViewportState(surfaceCount, graphicCount)
        self._tree.restoreState(state)
        if selectUid is not None:
            self._tree.selectObject(selectUid)
        self._updateStatusStrip(surfaceCount=surfaceCount)
        self._publishOutlineRefs()

    def _publishOutlineRefs(self):
        window = getattr(app, 'window', None)
        navigator = getattr(window, '_navigatorView', None) if window is not None else None
        if navigator is not None and hasattr(navigator, 'replaceResultsObjects'):
            navigator.replaceResultsObjects(self._tree.refs())

    def _updateViewportState(self, surfaceCount: int, graphicCount: int):
        if self._viewport.currentGraphicUid is not None:
            return
        try:
            from foamflow.openfoam.file_system import FileSystem
            hasMesh = FileSystem.hasPolyMesh()
            times = FileSystem.times(FileSystem.caseRoot())
        except Exception:
            hasMesh = False
            times = []
        if not hasMesh:
            self._viewport.setState('no-mesh', actions=[
                (self.tr('Refresh'), self._populate),
                (self.tr('Setup'), lambda: self._navigateToMenu('MENU_SETUP_GENERAL')),
            ])
        elif surfaceCount == 0:
            self._viewport.setState('no-surfaces', actions=[
                (self.tr('Create Plane'), lambda: self._addSurface('plane')),
                (self.tr('Create Boundary Surface'), lambda: self._addSurface('boundary')),
                (self.tr('Mesh Display'), lambda: self._queueNewGraphic('mesh')),
            ])
        elif graphicCount == 0:
            self._viewport.setState('no-graphics', actions=[
                (self.tr('New Contour'), lambda: self._queueNewGraphic('contour')),
                (self.tr('Mesh Display'), lambda: self._queueNewGraphic('mesh')),
            ])
        else:
            self._viewport.setState('empty')

    @staticmethod
    def _navigateToMenu(menuName: str):
        try:
            from foamflow.view.main_window.navigator_view import MenuItem
            navigator = getattr(app.window, '_navigatorView', None)
            item = getattr(MenuItem, menuName)
            if navigator is not None:
                navigator.setCurrentMenu(item.value)
        except Exception:
            logger.debug('workspace: navigation action skipped', exc_info=True)

    def _updateStatusStrip(self, surfaceCount: int | None = None):
        if surfaceCount is None:
            try:
                surfaceCount = sum(
                    getattr(scaffold, 'name', '') != _MESH_DISPLAY_SCAFFOLD_NAME
                    for scaffold in ScaffoldsDB().getScaffolds().values())
            except Exception:
                surfaceCount = 0
        activeUids = self._viewport.activeGraphicUids()
        activeGraphic = self._resolveGraphic(activeUids[-1]) if activeUids else None
        active = getattr(activeGraphic, 'name', '-') if activeGraphic is not None else '-'
        caseTime = '-'
        field = '-'
        if activeGraphic is not None:
            field = getattr(activeGraphic, 'fieldDisplayName', '') \
                or getattr(getattr(activeGraphic, 'field', None), 'text', '-')
        cells = '-'
        try:
            mesh = getattr(activeGraphic, 'internalMesh', None)
            if mesh is not None:
                cells = f'{mesh.GetNumberOfCells():,}'
        except Exception:
            cells = '-'
        itemCount = '-'
        visibleItems = '-'
        if activeGraphic is not None:
            items = list(getattr(activeGraphic, 'displayItems', {}).values())
            itemCount = str(len(items))
            visibleItems = str(sum(
                1 for item in items
                if getattr(item, 'visibility', False)
                or getattr(item, 'vectorsOn', False)
                or getattr(item, 'streamlinesOn', False)))
        timeSummary = '-'
        try:
            from foamflow.openfoam.file_system import FileSystem
            from foamflow.services.results.time_directory_service import TimeDirectoryService
            times = TimeDirectoryService.names(FileSystem.caseRoot())
            if times:
                caseTime = times[-1]
                timeSummary = self.tr('{0} folders, latest {1}').format(
                    len(times), times[-1])
        except Exception:
            timeSummary = '-'
        self._statusStrip.setText(
            self.tr('Case time: {0} | Available times: {1} | Active: {2} | '
                    'Field: {3} | Cells: {4} | Surfaces: {5} | '
                    'Visible items: {6}/{7} | Scene objects: {8}').format(
                        caseTime, timeSummary, active, field, cells, surfaceCount,
                        visibleItems, itemCount, len(activeUids)))
        self._statusStrip.setToolTip(self._statusStrip.text())

    def _addGraphicItems(self, graphic):
        kind, group, subtitle = self._classifyGraphic(graphic)
        visible = any(
            getattr(item, 'visibility', False)
            or getattr(item, 'vectorsOn', False)
            or getattr(item, 'streamlinesOn', False)
            for item in getattr(graphic, 'displayItems', {}).values())
        self._tree.addObject(ResultsObjectRef(
            category=ResultsCategory.GRAPHICS,
            title=graphic.name,
            kind=kind,
            subcategory=group,
            subtitle=subtitle,
            visible=visible,
            owner_uid=graphic.uuid,
            uid=graphic.uuid,
            payload=graphic))

    @staticmethod
    def _classifyGraphic(graphic):
        items = list(getattr(graphic, 'displayItems', {}).values())
        itemTypes = [getattr(item, 'itemType', 'scaffold') for item in items]
        if (getattr(graphic, 'renderOptions', {}).get('mesh.display') == 'true'
                or any(t == 'mesh' for t in itemTypes)):
            return 'mesh', 'mesh', 'mesh display'
        if any(t == 'particleTracks' for t in itemTypes):
            return 'particleTracks', 'particleTracks', 'particle tracks'
        if any(t in ('pathlines', 'particles') for t in itemTypes) \
                or any(getattr(item, 'streamlinesOn', False) for item in items):
            return 'pathlines', 'pathlines', 'pathlines'
        if getattr(graphic, 'includeVectors', False) \
                or any(t == 'vectors' for t in itemTypes) \
                or any(getattr(item, 'vectorsOn', False) for item in items):
            return 'vectors', 'vectors', 'vectors'
        primary = itemTypes[0] if itemTypes else 'contour'
        group = _GRAPHICS_KIND_TO_GROUP.get(primary, 'more')
        if group == 'contours':
            fieldName = getattr(getattr(graphic, 'field', None), 'displayName', '')
            return 'contour', group, fieldName or getattr(graphic, 'fieldDisplayName', '')
        return primary, group, primary

    def _fitView(self):
        view = self._viewport.currentView()
        if view is not None:
            view.fitCamera()

    def _toggleApplicationDocks(self):
        window = getattr(app, 'window', None)
        if window is None or not hasattr(window, 'toggleResultsDock'):
            return
        visible = bool(window.toggleResultsDock())
        self._applicationDocksButton.setText(
            self.tr('Hide Console / Monitor') if visible
            else self.tr('Show Console / Mesh'))

    def _onActivated(self, ref: ResultsObjectRef):
        self._open(ref)

    def selectOutlineRef(self, ref: ResultsObjectRef) -> None:
        self._tree.selectObject(ref.uid)
        self._propertyHost.showRef(ref)

    def activateOutlineRef(self, ref: ResultsObjectRef) -> None:
        self._onActivated(ref)

    def contextOutlineRef(self, ref, globalPos) -> None:
        self._onContext(ref, globalPos)

    def visibilityOutlineRef(self, ref: ResultsObjectRef, visible: bool) -> None:
        self._onVisibility(ref, visible)

    def _displayRef(self, ref: ResultsObjectRef) -> None:
        if ref.checkable and not ref.visible:
            ref.visible = True
            self._onVisibility(ref, True)
        self._open(ref)

    @staticmethod
    def _focusMeshForDisplay() -> None:
        window = getattr(app, 'window', None)
        if window is not None and hasattr(window, 'focusMeshTab'):
            window.focusMeshTab()

    def _revertRef(self, ref: ResultsObjectRef) -> None:
        uid = ref.uid
        self._populate(selectUid=uid)

    def _createForCategory(self, category: ResultsCategory) -> None:
        actions = {
            ResultsCategory.SURFACES: lambda: self._addSurface('plane'),
            ResultsCategory.GRAPHICS: lambda: self._queueNewGraphic('custom'),
            ResultsCategory.SCENES: self._saveActiveWindowAsScene,
            ResultsCategory.IMAGES: self._takeScreenshot,
            ResultsCategory.REPORTS: self._newReportFromSelector,
            ResultsCategory.PLOTS: lambda: self._newPlotDefinition('xy'),
            ResultsCategory.DISPLAY_STATES: self._saveCurrentDisplayState,
            ResultsCategory.VIEW_SETTINGS: self._openSceneTools,
            ResultsCategory.ANIMATIONS: self._openAnimationTools,
        }
        action = actions.get(category)
        if action is not None:
            action()

    def _open(self, ref: ResultsObjectRef):
        """Route activation / "Open" to the right action by category+kind:
        Graphics -> consolidated viewport; Reports -> report dialog;
        Plots -> plot widget; Scene/View Settings/Animations -> viewport tools."""
        if ref is None:
            return
        if ref.category is ResultsCategory.SURFACES and ref.payload is not None:
            self._editScaffold(ref.payload)
        elif ref.category is ResultsCategory.GRAPHICS and ref.owner_uid is not None:
            graphic = self._resolveGraphic(ref.owner_uid)
            if graphic is not None:
                self._viewport.showGraphic(graphic)
                self._focusMeshForDisplay()
                self._updateStatusStrip()
        elif ref.category is ResultsCategory.REPORTS:
            if ref.kind == 'newReport':
                self._newReportFromSelector()
                return
            kind = 'functionObject' if ref.kind == 'functionObjectInstance' else ref.kind
            if isinstance(ref.payload, ReportDefinition):
                self._openReport(kind, ref.payload)
            else:
                self._openReport(kind)
        elif ref.category is ResultsCategory.PLOTS:
            if isinstance(ref.payload, PlotDefinition):
                self._openPlot(ref.kind, ref.payload)
            else:
                self._openPlot(ref.kind)
        elif ref.category is ResultsCategory.SCENES:
            self._openScene(ref.payload)
        elif ref.category is ResultsCategory.DISPLAY_STATES:
            self._applyDisplayState(ref.payload)
        elif ref.category is ResultsCategory.IMAGES and ref.payload is not None:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(ref.payload.path)))
        elif ref.category is ResultsCategory.VIEW_SETTINGS:
            self._openSceneTools()
        elif ref.category is ResultsCategory.ANIMATIONS:
            self._openAnimationTools()
        logger.debug('workspace: open %s/%s', ref.category.value, ref.kind)

    def _currentViewOrWarn(self, *, requireGraphic=False):
        """Return the permanent Results canvas, including mesh-only state."""
        view = self._viewport.currentView()
        if view is None or (requireGraphic
                            and self._viewport.currentGraphicUid is None):
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.information(
                self, self.tr('Results Viewport'),
                (self.tr('Display a Graphics object first.') if requireGraphic
                 else self.tr('The Results viewport is not ready yet. Open a '
                              'Results category and try again.')))
            return None
        return view

    def _openSceneTools(self):
        # View controls belong to the permanent canvas and remain useful in a
        # mesh-only case. Saving a Scene still performs its own visible-
        # graphics validation.
        view = self._currentViewOrWarn()
        if view is not None and hasattr(view, 'openSceneMenu'):
            view.openSceneMenu()

    def _openAnimationTools(self):
        # Keep the time/camera tools reachable without manufacturing a dummy
        # Graphic; the toolbar itself enables only operations supported by the
        # current case.
        view = self._currentViewOrWarn()
        if view is not None and hasattr(view, 'openTimeToolbar'):
            view.openTimeToolbar()

    def _openAdvancedGraphicSettings(self, ref: ResultsObjectRef):
        if ref is None or ref.owner_uid is None:
            return
        graphic = self._resolveGraphic(ref.owner_uid)
        if graphic is None:
            return
        self._viewport.showGraphic(graphic)
        view = self._viewport.currentView()
        if view is None:
            return
        opened = False
        if ref.kind == 'vectors' and hasattr(view, 'openVectorOptionsForGraphic'):
            opened = bool(view.openVectorOptionsForGraphic(ref.owner_uid))
        elif ref.kind == 'pathlines' and hasattr(view, 'openPathlineOptionsForGraphic'):
            opened = bool(view.openPathlineOptionsForGraphic(ref.owner_uid))
        elif (ref.kind == 'particleTracks'
              and hasattr(view, 'openParticleOptionsForGraphic')):
            opened = bool(view.openParticleOptionsForGraphic(ref.owner_uid))
        if not opened:
            QMessageBox.information(
                self, self.tr('Advanced Settings'),
                self.tr('Display the graphics object first, then try again.'))

    def _takeScreenshot(self):
        view = self._currentViewOrWarn()
        if view is None:
            return
        if hasattr(view, '_takeScreenshot'):
            view._takeScreenshot()
            return
        try:
            from foamflow.view.results.graphics import scene_tools
            renderWindow = view._view.renderer().GetRenderWindow()
            scene_tools.takeScreenshot(view, renderWindow, view._sceneManager,
                                       view._view.refresh)
        except Exception:
            logger.exception('workspace: screenshot failed')
            QMessageBox.warning(
                self, self.tr('Screenshot'),
                self.tr('Screenshot is not available for this view.'))

    def _toggleRecording(self):
        view = self._currentViewOrWarn()
        if view is None:
            return
        try:
            from foamflow.view.results.graphics import scene_tools
            controller = getattr(view, '_videoController', None)
            if controller is None:
                renderWindow = view._view.renderer().GetRenderWindow()
                controller = scene_tools.VideoRecordingController(renderWindow)
                view._videoController = controller
            if controller.recording:
                controller.stop(self)
                self._recordButton.setText(self.tr('Record'))
                toolbar = getattr(view, '_timeToolbar', None)
                if toolbar is not None and hasattr(toolbar, 'syncRecordingState'):
                    toolbar.syncRecordingState()
                return
            if controller.start(self, sceneManager=view._sceneManager,
                                refresh=view._view.refresh):
                controller.grab()
                self._recordButton.setText(self.tr('Stop Recording'))
                if hasattr(view, 'openTimeToolbar'):
                    view.openTimeToolbar()
                toolbar = getattr(view, '_timeToolbar', None)
                if toolbar is not None and hasattr(toolbar, 'syncRecordingState'):
                    toolbar.syncRecordingState()
        except Exception:
            logger.exception('workspace: video recording failed')
            self._recordButton.setText(self.tr('Record'))
            QMessageBox.warning(
                self, self.tr('Record'),
                self.tr('Video recording is not available for this view.'))

    def _openReport(self, kind: str, definition: ReportDefinition | None = None):
        from foamflow.view.results.reports.collateral_fields_report_dialog import CollateralFieldsReportDialog
        from foamflow.view.results.reports.dpm_summary_dialog import DPMSummaryDialog
        from foamflow.view.results.reports.flux_report_dialog import FluxReportDialog
        from foamflow.view.results.reports.force_report_dialog import ForceReportDialog
        from foamflow.view.results.reports.function_object_report_dialog import FunctionObjectReportDialog
        from foamflow.view.results.reports.point_report_dialog import PointReportDialog
        from foamflow.view.results.reports.surface_report_dialog import SurfaceReportDialog
        from foamflow.view.results.reports.volume_report_dialog import VolumeReportDialog

        classes = {
            'force': ForceReportDialog, 'point': PointReportDialog,
            'surface': SurfaceReportDialog, 'volume': VolumeReportDialog,
            'flux': FluxReportDialog, 'collateral': CollateralFieldsReportDialog,
            'functionObject': FunctionObjectReportDialog, 'dpm': DPMSummaryDialog,
        }
        cls = classes.get(kind)
        if cls is None:
            return
        try:
            self._dialog = cls(self)
            if definition is not None:
                from foamflow.view.results.reports.report_definition_adapter import attachReportDefinition
                attachReportDefinition(self._dialog, definition)
            self._showModeless(self._dialog)
        except Exception:
            logger.exception('workspace: failed to open report %s', kind)

    def _openPlot(self, kind: str, definition: PlotDefinition | None = None):
        from PySide6.QtWidgets import QDialog
        from foamflow.view.results.plots.plots_page import (FftTab, HistogramTab,
                                                            HistoryTab, XyTab)
        widgets = {'xy': XyTab, 'history': HistoryTab,
                   'histogram': HistogramTab, 'fft': FftTab}
        cls = widgets.get(kind)
        if cls is None:
            return
        try:
            dialog = QDialog(self)
            dialog.setWindowTitle(self.tr('Plot - {0}').format(kind.upper()))
            layout = QVBoxLayout(dialog)
            layout.setContentsMargins(6, 6, 6, 6)
            widget = cls(dialog)
            if definition is not None:
                from foamflow.view.results.plots.plot_definition_adapter import attachPlotDefinition
                attachPlotDefinition(widget, definition)
            layout.addWidget(widget)
            dialog.resize(680, 480)
            self._plotDialog = dialog
            dialog.show()
        except Exception:
            logger.exception('workspace: failed to open plot %s', kind)

    @staticmethod
    def _resolveGraphic(ownerUid):
        try:
            from foamflow.base.graphic.graphics_db import GraphicsDB
            return GraphicsDB().getVisualReport(ownerUid)
        except Exception:
            logger.debug('workspace: could not resolve graphic', exc_info=True)
            return None

    def _onContext(self, ref, globalPos):
        if ref is None:
            item = self._tree.itemAt(self._tree.viewport().mapFromGlobal(globalPos))
            if item is not None:
                self._onCategoryContext(item, globalPos)
            return
        if ref.category is ResultsCategory.SURFACES and ref.payload is not None:
            menu = QMenu(self)
            menu.addAction(self.tr('Edit...'),
                           lambda: self._editScaffold(ref.payload))
            menu.addAction(self.tr('Delete'),
                           lambda: self._deleteScaffold(ref.payload))
            menu.exec(globalPos)
        elif ref.category is ResultsCategory.GRAPHICS and ref.owner_uid is not None:
            menu = QMenu(self)
            menu.addAction(self.tr('Display'),
                           lambda: self._open(ref))
            menu.addAction(self.tr('Add To > Active Window'),
                           lambda: self._addToActiveWindow(ref))
            menu.addAction(self.tr('Add To > Scene...'),
                           lambda: self._addGraphicToScene(ref.owner_uid))
            menu.addAction(self.tr('Edit graphic...'),
                           lambda: self._editGraphic(ref.owner_uid))
            menu.addAction(self.tr('Duplicate'),
                           lambda: self._queueDuplicateGraphic(ref.owner_uid))
            menu.addAction(self.tr('Delete graphic'),
                           lambda: self._deleteGraphic(ref.owner_uid))
            menu.exec(globalPos)
        elif ref.category is ResultsCategory.SCENES and isinstance(ref.payload, Scene):
            menu = QMenu(self)
            menu.addAction(self.tr('Activate Scene'), lambda: self._open(ref))
            menu.addAction(self.tr('Delete Scene'), lambda: self._deleteScene(ref.payload))
            menu.exec(globalPos)
        elif (ref.category is ResultsCategory.DISPLAY_STATES
              and isinstance(ref.payload, DisplayState)):
            menu = QMenu(self)
            menu.addAction(self.tr('Apply Display State'), lambda: self._open(ref))
            menu.addAction(self.tr('Delete Display State'),
                           lambda: self._deleteDisplayState(ref.payload))
            menu.exec(globalPos)
        elif ref.category is ResultsCategory.PLOTS and isinstance(ref.payload, PlotDefinition):
            menu = QMenu(self)
            menu.addAction(self.tr('Open Plot'), lambda: self._open(ref))
            menu.addAction(self.tr('Delete Plot Definition'),
                           lambda: self._deletePlotDefinition(ref.payload))
            menu.exec(globalPos)
        elif (ref.category is ResultsCategory.REPORTS
              and isinstance(ref.payload, ReportDefinition)):
            menu = QMenu(self)
            menu.addAction(self.tr('Open Report'), lambda: self._open(ref))
            menu.addAction(self.tr('Delete Report Definition'),
                           lambda: self._deleteReport(ref.payload))
            menu.exec(globalPos)
        elif ref.category is ResultsCategory.IMAGES and ref.payload is not None:
            menu = QMenu(self)
            menu.addAction(self.tr('Open'), lambda: self._open(ref))
            menu.addAction(self.tr('Show in Folder'),
                           lambda: self._showMediaInFolder(ref.payload))
            menu.addAction(self.tr('Rename...'),
                           lambda: self._renameMedia(ref.payload))
            menu.addSeparator()
            menu.addAction(self.tr('Delete'),
                           lambda: self._deleteMedia(ref.payload))
            menu.exec(globalPos)

    def _onCategoryContext(self, item, globalPos):
        if item is self._tree._categoryItems.get(ResultsCategory.SCENES):
            menu = QMenu(self)
            menu.addAction(self.tr('Save Active Window as Scene...'),
                           self._saveActiveWindowAsScene)
            menu.exec(globalPos)
        elif item is self._tree._categoryItems.get(ResultsCategory.DISPLAY_STATES):
            menu = QMenu(self)
            menu.addAction(self.tr('Save Current Display State...'),
                           self._saveCurrentDisplayState)
            menu.exec(globalPos)
        elif item is self._tree._categoryItems.get(ResultsCategory.PLOTS):
            menu = QMenu(self)
            for title, kind in _PLOT_TYPES:
                menu.addAction(self.tr('New {0} Plot Definition...').format(title),
                               lambda _checked=False, k=kind: self._newPlotDefinition(k))
            menu.exec(globalPos)
        elif item is self._tree._categoryItems.get(ResultsCategory.REPORTS):
            menu = QMenu(self)
            for title, kind in _REPORT_TYPES:
                if kind == 'functionObject':
                    continue
                menu.addAction(self.tr('New {0} Report Definition...').format(title),
                               lambda _checked=False, k=kind: self._newReportDefinition(k))
            menu.exec(globalPos)
        else:
            for (category, key), groupItem in self._tree._groupItems.items():
                if category is ResultsCategory.GRAPHICS and groupItem is item:
                    preset = {
                        'mesh': 'mesh',
                        'contours': 'contour',
                        'vectors': 'vectors',
                        'pathlines': 'pathlines',
                        'particleTracks': 'particleTracks',
                    }.get(key)
                    if preset is not None:
                        menu = QMenu(self)
                        menu.addAction(self.tr('New...'),
                                       lambda _checked=False, k=preset:
                                       self._queueNewGraphic(k))
                        menu.exec(globalPos)
                    return

    def _addToActiveWindow(self, ref):
        graphic = self._resolveGraphic(ref.owner_uid)
        if graphic is not None:
            self._viewport.addGraphic(graphic)
            self._focusMeshForDisplay()
            self._updateStatusStrip()

    def _addGraphicToScene(self, ownerUid):
        scenes = ResultsWorkspaceStateManager.scenes()
        if not scenes:
            name, ok = QInputDialog.getText(
                self, self.tr('Add To Scene'), self.tr('Scene name:'),
                text=self.tr('scene-1'))
            if not ok or not name.strip():
                return
            try:
                ResultsWorkspaceStateManager.addScene(
                    Scene.new(name.strip(), [ownerUid]))
                self._populate(selectUid=ownerUid)
            except Exception as exc:
                logger.exception('workspace: failed to create scene')
                QMessageBox.warning(self, self.tr('Add To Scene'), str(exc))
            return

        labels = [scene.name for scene in scenes]
        label, ok = QInputDialog.getItem(
            self, self.tr('Add To Scene'), self.tr('Scene:'), labels, 0, False)
        if not ok or not label:
            return
        scene = scenes[labels.index(label)]
        if ownerUid not in [member.graphicUuid for member in scene.members]:
            from foamflow.base.graphic.scene_model import SceneMember
            scene.members.append(SceneMember(ownerUid))
            try:
                ResultsWorkspaceStateManager.updateScene(scene)
                self._populate(selectUid=ownerUid)
            except Exception as exc:
                logger.exception('workspace: failed to update scene')
                QMessageBox.warning(self, self.tr('Add To Scene'), str(exc))

    def _queueDuplicateGraphic(self, ownerUid):
        self._startTask(self._duplicateGraphic(ownerUid))

    async def _duplicateGraphic(self, ownerUid):
        graphic = self._resolveGraphic(ownerUid)
        if graphic is None:
            return None
        from foamflow.base.graphic.graphic import Graphic
        from foamflow.base.graphic.graphics_db import GraphicsDB

        element = graphic.toElement()
        newUid = uuid4()
        element.find('uuid').text = str(newUid)
        kind, _group, _subtitle = self._classifyGraphic(graphic)
        prefix = {
            'particleTracks': 'particle-tracks',
            'mesh': 'mesh-display',
        }.get(kind, kind)
        element.find('name').text = self._nextGraphicName(prefix)
        clone = Graphic.fromElement(element)
        try:
            await clone.updatePolyMesh()
        except Exception:
            logger.debug('workspace: duplicate graphic mesh refresh skipped',
                         exc_info=True)
        await GraphicsDB().addVisualReport(clone)
        self._populate(selectUid=clone.uuid)
        return clone

    @staticmethod
    def _uniqueGraphicName(baseName):
        try:
            from foamflow.base.graphic.graphics_db import GraphicsDB
            existing = {
                graphic.name for graphic in GraphicsDB().getVisualReports().values()
            }
        except Exception:
            existing = set()
        if baseName not in existing:
            return baseName
        for index in range(2, 1000):
            candidate = f'{baseName} {index}'
            if candidate not in existing:
                return candidate
        return f'{baseName} {uuid4()}'

    def _openScene(self, scene):
        if not isinstance(scene, Scene):
            return
        members = []
        for member in scene.members:
            graphic = self._resolveGraphic(member.graphicUuid)
            if graphic is not None:
                members.append((member, graphic))
        if not members:
            return
        self._viewport.showGraphic(members[0][1])
        for _member, graphic in members[1:]:
            self._viewport.addGraphic(graphic)
        for member, _graphic in members:
            self._viewport.applyGraphicDisplayProperties(
                member.graphicUuid, visible=member.visible,
                opacity=member.opacity)
        if scene.cameraJson:
            try:
                self._viewport.restoreCamera(json.loads(scene.cameraJson))
            except Exception:
                logger.exception('workspace: failed to restore scene camera')
        self._focusMeshForDisplay()
        self._updateStatusStrip()

    def _applyDisplayState(self, displayState):
        if not isinstance(displayState, DisplayState):
            return
        graphics = []
        for uid in displayState.visibleGraphics:
            graphic = self._resolveGraphic(uid)
            if graphic is not None:
                graphics.append(graphic)
        if not graphics:
            return
        if self._viewport.showGraphic(graphics[0]):
            for graphic in graphics[1:]:
                self._viewport.addGraphic(graphic)
            if displayState.cameraJson:
                try:
                    self._viewport.restoreCamera(json.loads(displayState.cameraJson))
                except Exception:
                    logger.exception('workspace: failed to restore display-state camera')
            self._focusMeshForDisplay()
            self._updateStatusStrip()

    def _activeGraphicUidsOrWarn(self) -> list:
        uids = self._viewport.activeGraphicUids()
        if not uids:
            QMessageBox.information(
                self, self.tr('Results'),
                self.tr('Display one or more graphics objects first.'))
        return uids

    def _saveActiveWindowAsScene(self):
        uids = self._activeGraphicUidsOrWarn()
        if not uids:
            return
        name, ok = QInputDialog.getText(
            self, self.tr('Save Scene'), self.tr('Scene name:'),
            text=self.tr('scene-1'))
        if not ok or not name.strip():
            return
        try:
            camera = self._viewport.serializeCamera()
            ResultsWorkspaceStateManager.addScene(Scene.new(
                name.strip(), uids,
                cameraJson=json.dumps(camera) if camera else ''))
            self._populate()
        except Exception as exc:
            logger.exception('workspace: failed to save scene')
            QMessageBox.warning(self, self.tr('Save Scene'), str(exc))

    def _saveCurrentDisplayState(self):
        uids = self._activeGraphicUidsOrWarn()
        if not uids:
            return
        name, ok = QInputDialog.getText(
            self, self.tr('Save Display State'),
            self.tr('Display state name:'), text=self.tr('display-state-1'))
        if not ok or not name.strip():
            return
        try:
            camera = self._viewport.serializeCamera()
            cameraJson = json.dumps(camera) if camera else ''
            ResultsWorkspaceStateManager.addDisplayState(
                DisplayState.new(name.strip(), uids, cameraJson=cameraJson))
            self._populate()
        except Exception as exc:
            logger.exception('workspace: failed to save display state')
            QMessageBox.warning(self, self.tr('Save Display State'), str(exc))

    def _deleteRef(self, ref: ResultsObjectRef):
        if ref.category is ResultsCategory.SURFACES and ref.payload is not None:
            self._deleteScaffold(ref.payload)
        elif ref.category is ResultsCategory.GRAPHICS and ref.owner_uid is not None:
            self._deleteGraphic(ref.owner_uid)
        elif (ref.category is ResultsCategory.REPORTS
              and (ref.kind == 'functionObjectInstance'
                   or isinstance(ref.payload, ReportDefinition))
              and ref.payload is not None):
            self._deleteReport(ref.payload)
        elif (ref.category is ResultsCategory.SCENES
                and isinstance(ref.payload, Scene)):
            self._deleteScene(ref.payload)
        elif (ref.category is ResultsCategory.DISPLAY_STATES
              and isinstance(ref.payload, DisplayState)):
            self._deleteDisplayState(ref.payload)
        elif (ref.category is ResultsCategory.PLOTS
              and isinstance(ref.payload, PlotDefinition)):
            self._deletePlotDefinition(ref.payload)
        elif ref.category is ResultsCategory.IMAGES and ref.payload is not None:
            self._deleteMedia(ref.payload)

    def _showMediaInFolder(self, entry) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(entry.path.parent)))

    def _renameMedia(self, entry) -> None:
        name, ok = QInputDialog.getText(
            self, self.tr('Rename Media'), self.tr('File name:'),
            text=entry.path.name)
        if not ok or not name.strip() or name.strip() == entry.path.name:
            return
        try:
            from foamflow.services.results.media_service import MediaService
            MediaService().rename(entry, name.strip())
        except Exception as exc:
            QMessageBox.warning(self, self.tr('Rename Media'), str(exc))

    def _deleteMedia(self, entry) -> None:
        if QMessageBox.question(
                self, self.tr('Delete Media'),
                self.tr('Permanently delete "{0}"?').format(entry.path.name)) \
                != QMessageBox.StandardButton.Yes:
            return
        try:
            from foamflow.services.results.media_service import MediaService
            MediaService().delete(entry)
        except Exception as exc:
            QMessageBox.warning(self, self.tr('Delete Media'), str(exc))

    def _editRef(self, ref: ResultsObjectRef):
        if ref.category is ResultsCategory.SURFACES and ref.payload is not None:
            self._editScaffold(ref.payload)
        elif ref.category is ResultsCategory.GRAPHICS and ref.owner_uid is not None:
            self._editGraphic(ref.owner_uid)

    def _updateRef(self, ref: ResultsObjectRef):
        if ref.category is ResultsCategory.SCENES and isinstance(ref.payload, Scene):
            try:
                ResultsWorkspaceStateManager.updateScene(ref.payload)
                self._tree.updateObject(ref)
            except Exception as exc:
                logger.exception('workspace: failed to update scene')
                QMessageBox.warning(self, self.tr('Update Scene'), str(exc))
            return
        if (ref.category is not ResultsCategory.DISPLAY_STATES
                or not isinstance(ref.payload, DisplayState)):
            return
        uids = self._activeGraphicUidsOrWarn()
        if not uids:
            return
        camera = self._viewport.serializeCamera()
        updated = DisplayState(
            uuid=ref.payload.uuid,
            name=ref.payload.name,
            visibleGraphics=uids,
            cameraJson=json.dumps(camera) if camera else '',
        )
        try:
            ResultsWorkspaceStateManager.updateDisplayState(updated)
            self._populate()
        except Exception as exc:
            logger.exception('workspace: failed to update display state')
            QMessageBox.warning(self, self.tr('Update Display State'), str(exc))

    def _deleteScene(self, scene: Scene):
        ResultsWorkspaceStateManager.removeScene(scene.uuid)
        self._populate()

    def _deleteDisplayState(self, displayState: DisplayState):
        ResultsWorkspaceStateManager.removeDisplayState(displayState.uuid)
        self._populate()

    def _newPlotDefinition(self, kind: str):
        defaultName = PlotDefinitionManager.newName(kind)
        name, ok = QInputDialog.getText(
            self, self.tr('New Plot Definition'),
            self.tr('Plot name:'), text=defaultName)
        if not ok or not name.strip():
            return
        try:
            PlotDefinitionManager.addPlot(PlotDefinition.new(name.strip(), kind))
            self._populate()
        except Exception as exc:
            logger.exception('workspace: failed to save plot definition')
            QMessageBox.warning(self, self.tr('New Plot Definition'), str(exc))

    def _deletePlotDefinition(self, plot: PlotDefinition):
        PlotDefinitionManager.removePlot(plot.uuid)
        self._populate()

    def _newReportDefinition(self, kind: str):
        from foamflow.base.report.report import ReportManager
        labels = dict((k, t) for t, k in _REPORT_TYPES)
        defaultName = ReportManager.newDefinitionName(kind)
        name, ok = QInputDialog.getText(
            self, self.tr('New Report Definition'),
            self.tr('Report name:'), text=defaultName)
        if not ok or not name.strip():
            return
        try:
            ReportManager.addReportDefinition(ReportDefinition.new(
                name.strip(), kind, options={'title': labels.get(kind, kind)}))
            self._populate()
        except Exception as exc:
            logger.exception('workspace: failed to save report definition')
            QMessageBox.warning(self, self.tr('New Report Definition'), str(exc))

    def _newReportFromSelector(self):
        labels = [title for title, kind in _REPORT_TYPES if kind != 'functionObject']
        label, ok = QInputDialog.getItem(
            self, self.tr('New Report'), self.tr('Report type:'),
            labels, 0, False)
        if not ok or not label:
            return
        kindByLabel = dict(_REPORT_TYPES)
        kind = kindByLabel.get(label)
        if kind:
            self._newReportDefinition(kind)

    def _deleteReport(self, report):
        try:
            from foamflow.base.report.report import ReportManager
            if isinstance(report, ReportDefinition):
                ReportManager.removeReportDefinition(report.uuid)
            else:
                ReportManager.removeFunctionObjectReport(report.uuid)
            self._populate()
        except Exception as exc:
            logger.exception('workspace: failed to delete report')
            QMessageBox.warning(self, self.tr('Delete Report'), str(exc))

    # ---- graphic edit / delete --------------------------------------- #
    def _editGraphic(self, ownerUid):
        from foamflow.services.workflow_api_facade import WorkflowAPIFacade
        from foamflow.view.results.graphics.graphic_dialog import GraphicDialog
        graphic = self._resolveGraphic(ownerUid)
        if graphic is None:
            return
        times = WorkflowAPIFacade.instance().get_times()
        self._editingGraphic = graphic
        self._graphicEditDialog = GraphicDialog(self, graphic, times)
        self._graphicEditDialog.accepted.connect(self._onGraphicEdited)
        self._showModeless(self._graphicEditDialog)

    @qasync.asyncSlot()
    async def _onGraphicEdited(self):
        graphic = getattr(self, '_editingGraphic', None)
        if graphic is None:
            return
        await graphic.notifyReportUpdated()
        self._editingGraphic = None
        self._populate()

    @qasync.asyncSlot()
    async def _deleteGraphic(self, ownerUid):
        from foamflow.base.graphic.graphics_db import GraphicsDB
        graphic = self._resolveGraphic(ownerUid)
        if graphic is None:
            return
        if QMessageBox.question(
                self, self.tr('Delete graphic'),
                self.tr('Remove "{0}"?').format(graphic.name)) \
                != QMessageBox.StandardButton.Yes:
            return
        await GraphicsDB().removeVisualReport(graphic)
        if self._viewport.currentGraphicUid == ownerUid:
            self._viewport.clear()
        self._populate()

    # ---- graphic creation (closes the last gap before nav switch) ---- #
    def _queueNewGraphic(self, preset='custom'):
        self._startTask(self._newGraphic(preset))

    @qasync.asyncSlot()
    async def _newGraphic(self, preset='custom'):
        if preset == 'mesh':
            await self._newMeshGraphic()
            return
        from uuid import uuid4

        from foamflow.base.graphic.graphic import Graphic
        from foamflow.base.graphic.graphics_db import GraphicsDB
        from foamflow.services.workflow_api_facade import WorkflowAPIFacade
        from foamflow.view.results.graphics.graphic_dialog import GraphicDialog

        if len(ScaffoldsDB().getScaffolds()) == 0:
            QMessageBox.warning(self, self.tr('New graphic'),
                                self.tr('Create a surface first — a graphic is '
                                        'drawn on one or more surfaces.'))
            return
        times = WorkflowAPIFacade.instance().get_times()
        if not times:
            QMessageBox.warning(self, self.tr('New graphic'),
                                self.tr('No results to display yet.'))
            return
        prefix = {
            'contour': 'contour',
            'vectors': 'vectors',
            'pathlines': 'pathlines',
            'particleTracks': 'particle-tracks',
            'custom': 'graphic',
        }.get(preset, 'graphic')
        report = Graphic(
            uuid=uuid4(), name=GraphicsDB().getNewGraphicName(prefix))
        report.time = times[-1]
        if preset == 'vectors':
            report.includeVectors = True
        dialog = GraphicDialog(self, report, times)
        dialog.accepted.connect(
            lambda r=report, p=preset:
            self._startTask(self._commitGraphicCreated(r, p)))
        self._showModeless(dialog)

    @qasync.asyncSlot()
    async def _newMeshGraphic(self):
        from uuid import uuid4

        from foamflow.base.graphic.display_item import DisplayItem
        from foamflow.base.graphic.graphic import Graphic
        from foamflow.base.graphic.graphics_db import GraphicsDB

        existing = self._existingMeshGraphic()
        if existing is not None:
            self._viewport.showGraphic(existing)
            self._updateStatusStrip()
            return

        scaffold = await self._ensureMeshDisplayScaffold()
        if scaffold is None:
            QMessageBox.warning(
                self, self.tr('Mesh Display'),
                self.tr('No boundary mesh is available to display. Load a mesh, '
                        'then refresh Results.'))
            return

        name = self._nextGraphicName(_MESH_DISPLAY_GRAPHIC_NAME)
        report = Graphic(uuid=uuid4(), name=name)
        report.time = self._latestResultTime()
        report.fieldDisplayName = self.tr('Mesh')
        report.renderOptions['mesh.display'] = 'true'
        item = DisplayItem(scaffoldUuid=scaffold.uuid,
                           itemType='mesh',
                           solidColor=True,
                           color=QColor.fromString('#d8dde3'),
                           edges=True,
                           faces=True,
                           properties={'mesh.display': 'true'})
        report.displayItems[scaffold.uuid] = item
        item.instanceUpdated.asyncConnect(report._displayItemUpdated)
        try:
            await report.updatePolyMesh()
            await GraphicsDB().addVisualReport(report)
            self._populate()
            self._viewport.showGraphic(report)
            self._updateStatusStrip()
        except Exception as exc:
            logger.exception('workspace: failed to create mesh display graphic')
            QMessageBox.warning(self, self.tr('Mesh Display'), str(exc))

    @staticmethod
    def _latestResultTime() -> str:
        try:
            from foamflow.services.workflow_api_facade import WorkflowAPIFacade
            times = WorkflowAPIFacade.instance().get_times()
            return times[-1] if times else '0'
        except Exception:
            return '0'

    @staticmethod
    def _nextGraphicName(base: str) -> str:
        try:
            from foamflow.base.graphic.graphics_db import GraphicsDB
            names = {
                g.name.casefold()
                for g in GraphicsDB().getVisualReports().values()}
        except Exception:
            names = set()
        index = 1
        while f'{base}-{index}'.casefold() in names:
            index += 1
        return f'{base}-{index}'

    @staticmethod
    def _existingMeshGraphic():
        try:
            from foamflow.base.graphic.graphics_db import GraphicsDB
            for graphic in GraphicsDB().getVisualReports().values():
                if getattr(graphic, 'renderOptions', {}).get('mesh.display') == 'true':
                    return graphic
                for item in getattr(graphic, 'displayItems', {}).values():
                    if (getattr(item, 'itemType', '') == 'mesh'
                            or getattr(item, 'properties', {}).get('mesh.display') == 'true'):
                        return graphic
        except Exception:
            logger.debug('workspace: mesh graphic lookup skipped', exc_info=True)
        return None

    @staticmethod
    async def _ensureMeshDisplayScaffold():
        from foamflow.base.scaffold.boundary_scaffold import BoundaryScaffold
        from foamflow.coredb import coredb

        if not coredb.loaded():
            return None
        boundaryIds = []
        try:
            db = coredb.CoreDB()
            for regionName in db.getRegions():
                for boundaryId, _name, _type in db.getBoundaryConditions(regionName):
                    boundaryIds.append(str(boundaryId))
        except Exception:
            logger.debug('workspace: boundary list unavailable', exc_info=True)
            return None
        if not boundaryIds:
            return None

        scaffolds = ScaffoldsDB()
        for scaffold in scaffolds.getScaffolds().values():
            if (isinstance(scaffold, BoundaryScaffold)
                    and scaffold.name == _MESH_DISPLAY_SCAFFOLD_NAME):
                if list(scaffold.boundaries) != boundaryIds:
                    scaffold.boundaries = boundaryIds
                    await scaffold.markUpdated()
                return scaffold

        from uuid import uuid4
        scaffold = BoundaryScaffold(uuid=uuid4(),
                                    name=_MESH_DISPLAY_SCAFFOLD_NAME,
                                    boundaries=boundaryIds)
        await scaffolds.addScaffold(scaffold)
        return scaffold

    async def _commitGraphicCreated(self, report, preset='custom'):
        from foamflow.base.graphic.graphics_db import GraphicsDB
        self._applyGraphicPreset(report, preset)
        await GraphicsDB().addVisualReport(report)
        createdUid = report.uuid
        self._populate(selectUid=createdUid)
        self._viewport.addGraphic(report)
        self._focusMeshForDisplay()
        self._updateStatusStrip()

    @staticmethod
    def _applyGraphicPreset(graphic, preset='custom'):
        if preset == 'vectors':
            graphic.includeVectors = True
        for item in getattr(graphic, 'displayItems', {}).values():
            if preset == 'contour':
                item.itemType = 'contour'
            elif preset == 'vectors':
                item.itemType = 'vectors'
                item.vectorsOn = True
            elif preset == 'pathlines':
                item.itemType = 'pathlines'
                item.visibility = False
                item.streamlinesOn = True
            elif preset == 'particleTracks':
                item.itemType = 'particleTracks'
                item.visibility = False

    # ---- scaffold (surface) management (increment 7) ----------------- #
    def _addSurface(self, kind: str):
        scaffold = newScaffold(kind)
        if scaffold is None:
            return
        dialog = dialogFor(self, scaffold, isNew=True)
        if dialog is None:
            return
        from foamflow.view.results.scaffolds.surface_preview_controller import SurfacePreviewController
        dialog._surfacePreview = SurfacePreviewController(dialog, scaffold)
        dialog.accepted.connect(
            lambda s=scaffold:
            self._startTask(self._commitScaffoldCreated(s)))
        self._showModeless(dialog)

    async def _commitScaffoldCreated(self, scaffold):
        await ScaffoldsDB().addScaffold(scaffold)
        createdUid = scaffold.uuid
        self._populate(selectUid=createdUid)

    def _editScaffold(self, scaffold):
        dialog = dialogFor(self, scaffold, isNew=False)
        if dialog is None:
            return
        from foamflow.view.results.scaffolds.surface_preview_controller import SurfacePreviewController
        dialog._surfacePreview = SurfacePreviewController(dialog, scaffold)
        dialog.accepted.connect(
            lambda s=scaffold:
            self._startTask(self._commitScaffoldEdited(s)))
        self._showModeless(dialog)

    async def _commitScaffoldEdited(self, scaffold):
        await scaffold.markUpdated()
        self._populate()

    @qasync.asyncSlot()
    async def _deleteScaffold(self, scaffold):
        from foamflow.base.graphic.graphics_db import GraphicsDB
        if GraphicsDB().isScaffoldUsed(scaffold.uuid):
            QMessageBox.warning(
                self, self.tr('Delete surface'),
                self.tr('This surface is used by a graphics report and cannot '
                        'be deleted.'))
            return
        if QMessageBox.question(
                self, self.tr('Delete surface'),
                self.tr('Remove "{0}"?').format(scaffold.name)) \
                != QMessageBox.StandardButton.Yes:
            return
        await ScaffoldsDB().removeScaffold(scaffold)
        self._populate()

    def _onVisibility(self, ref: ResultsObjectRef, visible: bool):
        if isinstance(ref.payload, DisplayItem):
            ref.payload.visibility = visible
            _persist(ref.payload)
        elif ref.category is ResultsCategory.GRAPHICS and ref.owner_uid is not None:
            graphic = self._resolveGraphic(ref.owner_uid)
            if graphic is None:
                return
            for item in getattr(graphic, 'displayItems', {}).values():
                key = 'workspace.visibilityFacets'
                if not visible:
                    item.properties[key] = json.dumps({
                        'surface': bool(item.visibility),
                        'vectors': bool(item.vectorsOn),
                        'pathlines': bool(item.streamlinesOn),
                    })
                    item.visibility = False
                    item.vectorsOn = False
                    item.streamlinesOn = False
                else:
                    try:
                        facets = json.loads(item.properties.get(key, ''))
                    except (TypeError, ValueError):
                        facets = {}
                    if facets:
                        item.visibility = bool(facets.get('surface'))
                        item.vectorsOn = bool(facets.get('vectors'))
                        item.streamlinesOn = bool(facets.get('pathlines'))
                    elif ref.kind == 'vectors':
                        item.visibility = False
                        item.vectorsOn = True
                    elif ref.kind == 'pathlines':
                        item.visibility = False
                        item.streamlinesOn = True
                    else:
                        item.visibility = True
                _persist(item)
