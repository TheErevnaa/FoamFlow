#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Region-B Results category controller for the three-region shell."""
from __future__ import annotations

import asyncio
import json
import logging
import math
from dataclasses import fields, is_dataclass
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

import qasync
from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox,
                               QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
                               QFrame, QInputDialog, QLineEdit, QMenu, QMessageBox, QPushButton, QSplitter,
                               QScrollArea, QSizePolicy, QSpinBox, QStackedWidget, QToolButton,
                               QVBoxLayout, QWidget)

from foamflow.view.widgets.length_spin_box import LengthSpinBox
from foamflow.app import app
from foamflow.base.graphic.color_scheme import DEFAULT_COLORMAP, ColormapScheme, colormapName
from foamflow.base.graphic.display_item import DisplayItem
from foamflow.base.graphic.graphic import StreamlineType
from foamflow.base.graphic import stream_scale
from foamflow.base.graphic.scene_model import (DisplayState, Scene,
                                               ResultsWorkspaceStateManager)
from foamflow.base.plot.plot_definition import (PlotDefinition,
                                                 PlotDefinitionManager)
from foamflow.base.report.report import ReportDefinition
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
from foamflow.view.results.graphics import graphic_build, graphic_eye
from foamflow.view.widgets.content_page import ContentPage
from foamflow.view.widgets.flow_layout import FlowLayout
from foamflow.view.widgets.dialog_helper import showModelessEditor

from .graphics_viewport_host import GraphicsViewportHost
from .page_registry import (ResultsPageRegistryImpl, isClassicShell,
                            menuItemForCategory)
from .results_action_bar import ResultsActionBar
from .results_object import ResultsCategory, ResultsObjectRef
from .results_tree import ResultsTree
from .scaffold_actions import SCAFFOLD_MENU, dialogFor, newScaffold
from foamflow.core_utils import tasks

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
    tasks.spawn(item.markUpdated(), owner=tasks.PROJECT, name='results display item update')


def _persistGraphic(graphic) -> None:
    if graphic is None:
        return
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        try:
            ResultsObjectsService.save_graphic(graphic)   # W3-B
        except Exception as exc:
            _graphicNotSaved(graphic, exc)   # FA-A56-14: told, not a debug line
        return
    if hasattr(graphic, 'notifyReportUpdated'):
        tasks.spawn(graphic.notifyReportUpdated(), owner=tasks.PROJECT, name='results graphic update')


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
        if ref.subtitle and ref.subtitle != ref.kind:
            rows.append((self.tr('Detail'), ref.subtitle))
        if ref.category is ResultsCategory.IMAGES and ref.payload is not None:
            entry = ref.payload
            rows.extend((
                (self.tr('File'), entry.path.name),
                (self.tr('Size'), f'{entry.size:,} bytes'),
                *([(self.tr('Dimensions'), '{0} x {1}'.format(*entry.dimensions))]
                  if entry.dimensions else []),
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
        self._levels = _checkedSpin()   # P3 VT-08: refused input is shown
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
        contourForm.addRow(self.tr('Colour map'), self._colormap)
        self._legendTitle = QLineEdit()
        self._legendTitle.setObjectName('legendTitle')
        self._legendTitle.editingFinished.connect(self._onContourChanged)
        contourForm.addRow(self.tr('Legend title'), self._legendTitle)
        self._legendLabels = _checkedSpin()   # P3 VT-08
        self._legendLabels.setObjectName('legendLabels')
        self._legendLabels.setRange(2, 64)
        self._legendLabels.valueChanged.connect(self._onContourChanged)
        contourForm.addRow(self.tr('Legend labels'), self._legendLabels)
        self._legendFormat = QLineEdit()
        self._legendFormat.setObjectName('legendFormat')
        self._legendFormat.editingFinished.connect(self._onContourChanged)
        from foamflow.view.results.workspace.number_format_row import NumberFormatRow; self._legendNumberRow = NumberFormatRow(self._legendFormat); contourForm.addRow(self.tr('Legend numbers'), self._legendNumberRow)
        self._legendOrientation = QComboBox()
        self._legendOrientation.setObjectName('legendOrientation')
        self._legendOrientation.addItem(self.tr('Horizontal'), 'horizontal')
        self._legendOrientation.addItem(self.tr('Vertical'), 'vertical')
        self._legendOrientation.currentIndexChanged.connect(self._onContourChanged)
        contourForm.addRow(self.tr('Legend orientation'), self._legendOrientation)
        self._useRange = QCheckBox(self.tr('Manual range'))
        self._useRange.setObjectName('useRange')
        self._useRange.toggled.connect(self._onUseRangeToggled)   # fields first, then the save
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
        self._vectorSampling.addItem(self.tr('Grid in a box (volume)'), 'volume')   # GH R4T (R4V B3)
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
        vectorForm.addRow(self.tr('Colour by'), self._vectorColorBy)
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
        pathForm.addRow(self.tr('Tolerance (relative)'), self._tolerance)   # GH RS (S-D7)
        self._lineStyle = QComboBox()
        self._lineStyle.setObjectName('lineStyle')
        # GH RS (S-D5): the style the lines are drawn with (stream.style), Tube included
        for value, label in (('line', 'Line'), ('ribbon', 'Ribbon'), ('tube', 'Tube')):
            self._lineStyle.addItem(self.tr(label), value)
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
        self._pathArrowSpacing = QSpinBox()   # B-16: the renderer reads an int (getInt, default 20)
        self._pathArrowSpacing.setObjectName('pathArrowSpacing')
        self._pathArrowSpacing.setRange(1, 1_000_000)
        self._pathArrowSpacing.setValue(_ARROW_SPACING_DEFAULT)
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
        _addParticleCloudSelector(self, particleForm)   # GFX-014/B-06: no cloud meant nothing rendered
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
        self._particleFixedSize = LengthSpinBox(self)
        self._particleFixedSize.setObjectName('particleFixedSize')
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
        self._particleTubeRadius = LengthSpinBox(self)
        self._particleTubeRadius.setObjectName('particleTubeRadius')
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
            visible = sum(1 for item in items if surface_details.drawn(item))    # RG-64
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
        scheme = getattr(graphic, 'colorScheme', DEFAULT_COLORMAP)
        index = self._colormap.findData(scheme)
        self._colormap.setCurrentIndex(max(0, index))
        options = getattr(graphic, 'renderOptions', {})
        self._legendTitle.setText(str(options.get(
            'colormap.title', getattr(graphic, 'fieldDisplayName', '') or '')))
        self._legendLabels.setValue(self._propInt(options, 'colormap.labels', 5))
        self._legendFormat.setText(str(options.get('colormap.format', '%-#6.5g'))); self._legendNumberRow.setLegend(lambda: _legendNumbers(graphic))
        self._legendOrientation.setCurrentIndex(max(
            0, self._legendOrientation.findData(
                options.get('colormap.orientation', 'horizontal'))))
        manual = bool(getattr(graphic, 'useCustomRange', False))
        self._useRange.setChecked(manual)
        self._showRangeFields(manual, graphic)
        self._clip.setChecked(bool(getattr(graphic, 'clipToRange', False)))
        names = []
        for item in items:
            try:
                names.append(item.name)
            except Exception:
                names.append(str(getattr(item, 'scaffoldUuid', 'surface')))
        self._surfaces.setText(', '.join(names) if names else '-')

    def _showRangeFields(self, manual: bool, graphic) -> None:
        """GH WC (S16): an automatic range shows empty, disabled Min / Max with an
        'auto' hint, not the stored custom values (0.0 by default).  Turning the
        manual range on fills them with the stored range, or with the range on
        screen when the stored one is not a usable pair."""
        if manual:
            low = str(getattr(graphic, 'customRangeMin', '0.0'))
            high = str(getattr(graphic, 'customRangeMax', '0.0'))
            try:
                usable = math.isfinite(float(low)) and math.isfinite(float(high))                     and float(low) < float(high)
            except ValueError:
                usable = False
            if not usable:
                try:
                    shown = _shownDataRange(graphic)     # FF-0761: in the shown unit
                except (AttributeError, TypeError, ValueError):
                    shown = None
                if shown is not None and shown[0] < shown[1]:
                    low, high = ('%g' % shown[0]), ('%g' % shown[1])
        for edit, value in ((self._rangeMin, low if manual else ''),
                            (self._rangeMax, high if manual else '')):
            edit.setEnabled(manual)
            edit.setText(value)
            edit.setPlaceholderText('' if manual else self.tr('auto'))

    def _onUseRangeToggled(self, on: bool) -> None:
        if self._loading or self._ref is None or self._ref.payload is None:
            return
        self._showRangeFields(bool(on), self._ref.payload)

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
        defaults = stream_scale.defaultsFor(stream_scale.units(graphic))   # GH RS (S-P1)
        self._stepSize.setText(str(getattr(graphic, 'stepSize', defaults['stepSize'])))
        self._maxSteps.setValue(int(getattr(graphic, 'maxSteps', defaults['maxSteps'])))
        self._maxLength.setText(str(getattr(graphic, 'maxLength', defaults['maxLength'])))
        props = self._firstItemProperties(items)
        # GH RS (S-D7): the check box shows the method the lines are traced with
        method = props.get('stream.integrator') or stream_scale.defaultIntegrator(graphic)
        self._accuracy.setChecked(method == 'rk45')
        self._tolerance.setText(str(getattr(graphic, 'tolerance', '1.0e-6')))
        self._tolerance.setEnabled(method == 'rk45')
        # GH RS (S-D5): the style drawn: the item's stream.style, else the graphic's
        style = props.get('stream.style') or getattr(
            getattr(graphic, 'streamlineType', None), 'value', 'ribbon')
        self._lineStyle.setCurrentIndex(max(0, self._lineStyle.findData(style)))
        self._lineWidth.setText(str(getattr(graphic, 'lineWidth', defaults['lineWidth'])))
        self._labelPathlineUnits(graphic, style)
        self._pathPattern.setCurrentIndex(max(0, self._pathPattern.findData(
            props.get('stream.linePattern', 'solid'))))
        self._pathArrows.setChecked(self._propBool(props, 'stream.arrows', False))
        self._pathArrowSpacing.setValue(   # B-16: the same int read as display_control
            _arrowSpacingOf(props))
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
        props = _bindParticleCloud(self, getattr(graphic, 'renderOptions', {}))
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
        options.pop('colormap.title', None)   # A5A-P3: an empty or auto title (the field's display name) is not stored,
        if self._legendTitle.text().strip() not in ('', getattr(graphic, 'fieldDisplayName', '')): options['colormap.title'] = self._legendTitle.text().strip()  # so the legend follows the field
        options['colormap.labels'] = str(self._legendLabels.value())
        options['colormap.format'] = self._legendFormat.text().strip() or '%-#6.5g'
        options['colormap.orientation'] = self._legendOrientation.currentData()
        graphic.useCustomRange = bool(self._useRange.isChecked())
        # GH WC (S16): empty fields on an automatic range keep the stored custom range
        keep = not graphic.useCustomRange
        graphic.customRangeMin = self._rangeMin.text().strip() or (
            str(getattr(graphic, 'customRangeMin', '0.0')) if keep else '0.0')
        graphic.customRangeMax = self._rangeMax.text().strip() or (
            str(getattr(graphic, 'customRangeMax', '0.0')) if keep else '0.0')
        from foamflow.base.units import field_units
        field_units.stampRangeUnit(graphic)   # A4-01: the boxes are in the shown unit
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
        defaults = stream_scale.defaultsFor(stream_scale.units(graphic))   # GH RS (S-P1)
        graphic.stepSize = self._stepSize.text().strip() or defaults['stepSize']
        graphic.maxSteps = int(self._maxSteps.value())
        graphic.maxLength = self._maxLength.text().strip() or defaults['maxLength']
        graphic.accuracyControl = bool(self._accuracy.isChecked())
        graphic.tolerance = self._tolerance.text().strip() or '1.0e-6'
        self._tolerance.setEnabled(self._accuracy.isChecked())
        style = self._lineStyle.currentData()
        if style in ('line', 'ribbon'):        # the stored legacy choice follows
            graphic.streamlineType = StreamlineType(self._lineStyle.currentData())
        graphic.lineWidth = self._lineWidth.text().strip() or defaults['lineWidth']
        self._labelPathlineUnits(graphic, style)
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
            # GH RS (S-D5): the item's style decides what is drawn, so the side
            # panel writes it too (before, an editor-written style won for good)
            props['stream.style'] = style
            if props.get('stream.integrator') or self._accuracy.isChecked() != (
                    stream_scale.defaultIntegrator(graphic) == 'rk45'):
                # GH RS (S-D7): accuracy control = the adaptive method
                props['stream.integrator'] = 'rk45' if self._accuracy.isChecked() else 'rk4'
        _persistGraphic(graphic)

    def _labelPathlineUnits(self, graphic, style):
        """GH RS (S-P1, S-D6): every length field shows its unit."""
        form = self._pathlineBox.layout()
        for widget, text in ((self._stepSize, stream_scale.stepLabel(graphic)),
                             (self._maxLength, stream_scale.maxLengthLabel(graphic)),
                             (self._lineWidth, stream_scale.widthLabel(graphic, style or 'line'))):
            label = form.labelForField(widget)
            if label is not None:
                label.setText(self.tr(text))
        self._lineWidth.setToolTip(self.tr(stream_scale.widthTip(graphic)))

    def _onParticleChanged(self, *unused):
        if self._loading or self._ref is None:
            return
        graphic = self._ref.payload
        if graphic is None:
            return
        props = getattr(graphic, 'renderOptions', None)
        if props is None:
            graphic.renderOptions = props = {}
        props['particles.cloud'] = _cloudQueuingReapply(self, graphic)   # GFX-014 + B-06 (queued)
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


REMESH_TIMELINE_KIND = 'remesh-timeline'     # Reports row: the event timeline of a moving-body remesh run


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
        self._graphicObject = _narrowPanel(GraphicsObjectPanel())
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
        from .remesh_timeline_panel import RemeshTimelinePanel
        self._remeshTimeline = RemeshTimelinePanel()
        self._stack.addWidget(self._remeshTimeline)
        self._stack.addWidget(self._info)
        self._stack.addWidget(self._surface)
        # UI-F-023/024: 1494 px tall, unscrolled, this page left the tree 70 px at any size
        self._graphicObjectPage = QScrollArea()
        self._graphicObjectPage.setFrameShape(QFrame.Shape.NoFrame)
        self._graphicObjectPage.setWidgetResizable(True)
        self._graphicObjectPage.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._graphicObjectPage.setWidget(self._graphicObject)
        self._stack.addWidget(self._graphicObjectPage)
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
            self._stack.setCurrentWidget(self._graphicObjectPage)
        elif (ref is not None and ref.category is ResultsCategory.SCENES
              and isinstance(ref.payload, Scene)):
            self._scene.bind(ref)
            self._stack.setCurrentWidget(self._scene)
        elif (ref is not None and ref.category is ResultsCategory.DISPLAY_STATES
              and isinstance(ref.payload, DisplayState)):
            self._displayState.bind(ref)
            self._stack.setCurrentWidget(self._displayState)
        elif (ref is not None and ref.category is ResultsCategory.REPORTS
              and ref.kind == REMESH_TIMELINE_KIND):
            self._remeshTimeline.bind(ref.payload)
            self._stack.setCurrentWidget(self._remeshTimeline)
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
        # WP-20: the grouped bar is an adapter over the 16 buttons above; the
        # old bar stays constructed (same instances) and is shown in Classic.
        self._actionBar = ResultsActionBar(self)
        outer.addWidget(self._actionBar)
        outer.addWidget(self._toolbar)
        # WP-20: the one page registry; page WPs add pages through register().
        self._pageRegistry = ResultsPageRegistryImpl()
        self._shownPage = None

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
        # WP-21: the "+" and duplicate buttons run the page's EXISTING actions.
        self._tree.bindActions(addSurface=self._addSurface,
                               newGraphic=self._queueNewGraphic,
                               duplicateGraphic=self._queueDuplicateGraphic)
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
        self._categorySplitter.setStretchFactor(1, 1)   # R11.26: the object list gets half the height
        self._categorySplitter.setSizes([500, 500])
        outer.addWidget(self._categorySplitter, stretch=1)
        self._pageHost = QStackedWidget(self)
        self._pageHost.setObjectName('results.pageHost')
        self._pageHost.hide()
        outer.addWidget(self._pageHost, stretch=1)

        window = getattr(app, 'window', None)
        viewport = (window.resultsViewportHost()
                    if window is not None
                    and hasattr(window, 'resultsViewportHost') else None)
        self._ownsViewport = viewport is None
        self._viewport = viewport or GraphicsViewportHost(persistent=True)
        if not self._ownsViewport:
            self._viewport.ensureView()

        self._statusStrip = _elidedStatusLabel()
        self._statusStrip.setObjectName('resultsCategoryStatusStrip')
        self._statusStrip.setEnabled(False)
        self._statusStrip.setMinimumWidth(0)
        self._statusStrip.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        outer.addWidget(self._statusStrip)
        self._mediaToast = _MediaSavedToast(self)

        self._backgroundTasks = set()
        self._modelessDialogs = set()
        self._project = None
        self._disposed = False

        self._connectSignalsSlots(); _followShownGraphic(self)
        self._populate()
        self._updateStatusStrip()
        self.refreshShellMode()

    def setActiveCategory(self, category: ResultsCategory) -> None:
        """Present one Results category selected by the main navigator.

        Category routing updates Region B only; Region C focus is untouched.
        """
        if not isinstance(category, ResultsCategory):
            raise TypeError('category must be a ResultsCategory')
        self._activeCategory = category
        for candidate, item in self._tree._categoryItems.items():
            item.setHidden(candidate is not category)
        self._clearSelectionForCategory()   # R6-SCN-03: keeps an open section tool
        self._propertyHost.showRef(None)
        self._updateCategoryToolbar(category)
        self.refreshShellMode()

    def pageRegistry(self):
        return self._pageRegistry

    def visibilityModel(self):
        """The one VisibilityModel shared by the tree, the display list and the viewport."""
        return self._tree.visibilityModel()

    def displayListGroups(self) -> list:
        """WP-22 row source: every graphic and surface as ``display_list.DispGroup``
        lists, keyed by the shared model's refs; a hidden object keeps its row and eye."""
        from foamflow.base.scaffold.boundary_scaffold import BoundaryScaffold
        from .display_list import DispGroup, DispItem
        model = self._tree.visibilityModel()
        graphics = DispGroup(self.tr('Graphics'), 'Graphics')
        surfaces = DispGroup(self.tr('Surfaces'), 'Surfaces')
        boundaries = DispGroup(self.tr('Boundaries'), 'Surfaces', boundary=True)
        for ref in model.trackedRefs():
            item = DispItem(ref=ref, name=ref.title)
            if ref.category is ResultsCategory.GRAPHICS:
                graphics.items.append(item)
            elif ref.category is ResultsCategory.SURFACES:
                target = boundaries if isinstance(ref.payload, BoundaryScaffold) else surfaces
                target.items.append(item)
        return [g for g in (graphics, surfaces, boundaries) if g.items]

    def _showEditor(self, editor, title: str):
        """Host an inline editor widget in a modeless dialog; it closes when the
        editor reports saved / cancelled."""
        from PySide6.QtWidgets import QDialog
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        box = QVBoxLayout(dialog)
        box.setContentsMargins(6, 6, 6, 6)
        box.addWidget(editor)
        for name in ('saved', 'cancelled'):
            signal = getattr(editor, name, None)
            if signal is not None:
                signal.connect(lambda *_a, d=dialog: d.close())
        dialog.resize(520, 560)
        self._showModeless(dialog)
        return dialog

    def shownPage(self):
        """The registered page currently replacing today's panels, or None."""
        return self._shownPage

    def refreshShellMode(self) -> None:
        """WP-20: apply Classic / non-Classic presentation for the active
        category.  Classic: the old toolbar is visible and today's panels show
        (R3).  Otherwise the old toolbar sits hidden (same instances) and a
        registered page for the category (D-3: Display States -> Scenes /
        saved, View Settings -> Scenes / tools) replaces the panels."""
        category = self._activeCategory
        classic = isClassicShell()
        self._toolbar.setVisible(classic)
        self._actionBar.setVisible(not classic)
        self._actionBar.setCategory(category)
        page = None
        tab = None
        if not classic and category is not None:
            target = category
            if category is ResultsCategory.DISPLAY_STATES:
                target, tab = ResultsCategory.SCENES, 'saved'
            elif category is ResultsCategory.VIEW_SETTINGS:
                target, tab = ResultsCategory.SCENES, 'tools'
            item = menuItemForCategory(target)
            if item is not None:
                page = self._pageRegistry.pageFor(item, self)
        if page is not None:
            if self._pageHost.indexOf(page) < 0:
                self._pageHost.addWidget(page)
            self._pageHost.setCurrentWidget(page)
            if tab is not None and hasattr(page, 'showTab'):
                page.showTab(tab)
        self._shownPage = page
        self._pageHost.setVisible(page is not None)
        self._categorySplitter.setVisible(page is None)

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
                (self.tr('Streamlines'), lambda: self._queueNewGraphic('pathlines')),
                (self.tr('Particle tracks'),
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
        task = coroutine if asyncio.isfuture(coroutine) else loop.create_task(coroutine)   # E-05
        self._backgroundTasks.add(task)
        task.add_done_callback(self._backgroundTasks.discard)

        def reportFailure(done):
            if done.cancelled():
                return
            try:
                done.result()
            except Exception as exc:
                logger.exception('Unhandled Results background action')
                from foamflow.view.results.graphics import results_notice
                results_notice.tell(self.tr('The action failed: {0}').format(exc))

        task.add_done_callback(reportFailure)
        return task

    def _updateCategoryToolbar(self, category: ResultsCategory) -> None:
        common = {self._refreshButton, self._applicationDocksButton}   # E-13: never hidden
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

        self._pathlinesButton = QPushButton(self.tr('Streamlines'))
        self._pathlinesButton.setObjectName('pathlinesButton')
        self._pathlinesButton.clicked.connect(lambda: self._queueNewGraphic('pathlines'))
        row.addWidget(self._pathlinesButton)

        self._newGraphicButton = QToolButton()
        self._newGraphicButton.setObjectName('newGraphicButton')
        self._newGraphicButton.setText(self.tr('More graphics'))
        self._newGraphicButton.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextOnly)
        self._newGraphicButton.setPopupMode(
            QToolButton.ToolButtonPopupMode.InstantPopup)
        graphicsMenu = QMenu(self._newGraphicButton)
        for label, preset in (
                (self.tr('Mesh Display'), 'mesh'),
                (self.tr('Particle tracks...'), 'particleTracks'),
                (self.tr('Custom...'), 'custom')):
            graphicsMenu.addAction(label, lambda checked=False, k=preset: self._queueNewGraphic(k)).setData(preset)
        from .graphic_custom import gateDataEntries; gateDataEntries(graphicsMenu)  # OLD-P3-D3 (FA-A47-2 gate)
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
        if hasattr(self._tree, 'renameRequested'):          # UI-E-009 (shell tree)
            self._tree.renameRequested.connect(self._renameRef)
        # FA-A49-2: duplicateRequested reaches _queueDuplicateGraphic through
        # bindActions(duplicateGraphic=...) above; a second connection made two copies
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

    async def refreshReader(self, hard: bool = True):
        from foamflow.services.results.results_service import ResultsService
        await ResultsService.instance().refresh('results page refresh', hard=hard)

    def _scheduleRefreshReader(self):
        self._ensureResultsSubscription()   # W1-B: rebind on resultsInvalidated
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        self._startTask(self.refreshReader(hard=False))

    def _checkDecomposedOnly(self):
        """Warn (never block) when only decomposed (processor*) results exist."""
        from foamflow.services.results import result_files
        try:
            root = result_files.case_root()   # W3-B: via the facade
        except Exception:
            return
        if root is None or not Path(root).is_dir():
            return
        from foamflow.view.results.graphics.results_notice import showCollatedNotice
        showCollatedNotice(self, root)          # FA-A55-8
        from foamflow.services.results.result_readiness_service import ResultReadinessService
        if ResultReadinessService(root).inspect().decomposed_only:
            # W1-B: processor results are read directly now; say so once per
            # case in the status bar instead of a modal on every show.
            from foamflow.view.results.graphics.results_notice import (
                showDecomposedOnlyNotice)
            showDecomposedOnlyNotice(self, root)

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
            from foamflow.view.results.graphics import results_notice
            results_notice.tellOnce('The saved surfaces could not be read.')

        # Graphics: each visual report's display items as editable rows.
        try:
            from foamflow.base.graphic.graphics_db import GraphicsDB
            for graphic in GraphicsDB().getVisualReports().values():
                graphicCount += 1
                self._addGraphicItems(graphic)
        except Exception:
            logger.debug('workspace: graphics population skipped', exc_info=True)
            from foamflow.view.results.graphics import results_notice
            results_notice.tellOnce('The saved graphics could not be read.')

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
            from foamflow.view.results.graphics import results_notice
            results_notice.tellOnce('The saved reports could not be read.')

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
            from foamflow.view.results.graphics import results_notice
            results_notice.tellOnce('The saved plots could not be read.')

        # Moving-body remeshing: the event timeline of the run (WP8.4), when the case has one
        try:
            from foamflow.services.dynamic_mesh.remesh import event_timeline
            from foamflow.services.results import result_files
            caseRoot = result_files.case_root()   # via the facade (GFX-E-21)
            if caseRoot and event_timeline.has_run(caseRoot):
                self._tree.addObject(ResultsObjectRef(
                    category=ResultsCategory.REPORTS,
                    title=self.tr('Remesh events'),
                    kind=REMESH_TIMELINE_KIND,
                    subtitle=self.tr('Event timeline of the remeshing run'),
                    uid=_stableUid('remesh-timeline', str(caseRoot)),
                    checkable=False,
                    payload=str(caseRoot)))
        except Exception:
            logger.debug('workspace: remesh timeline row skipped', exc_info=True)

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
            from foamflow.view.results.graphics import results_notice
            results_notice.tellOnce('The saved scenes and display states could not be read.')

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
            from foamflow.view.results.graphics import results_notice
            results_notice.tellOnce('The saved media could not be read.')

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
        publish = getattr(window, 'publishResultsObjects', None)   # W3-B: public MainWindow API
        if publish is not None:
            publish(self._tree.refs())

    def _updateViewportState(self, surfaceCount: int, graphicCount: int):
        if self._viewport.currentGraphicUid is not None:
            return
        hasMesh, times = self._meshAndResultTimes()   # A-19: `times` now decides a state
        if not hasMesh:
            self._viewport.setState('no-mesh', actions=[
                (self.tr('Refresh'), self._populate),
                (self.tr('Setup'), lambda: self._navigateToMenu('MENU_SETUP_GENERAL')),
            ])
        elif not times:   # E-11: a meshed case with no result time yet
            self._viewport.setState('no-results', actions=[
                (self.tr('Refresh'), self._populate),
                (self.tr('Mesh Display'), lambda: self._queueNewGraphic('mesh')),
                (self.tr('Run'), lambda: self._navigateToMenu('MENU_SOLUTION_RUN')),
            ])
        elif surfaceCount == 0:
            # GUI register 590 (owner yes 2026-12-10): no card and no quick
            # buttons when the case has no surface; it popped up mid-work. The
            # same actions stay on the Results tabs: Add surface (toolbar menu,
            # Surfaces tool, Surfaces row context menu, Results New menu) for
            # Plane and Boundary; More graphics > Mesh Display and the Graphics
            # tool for Mesh Display; Contour / Vectors on mid-plane moved to the
            # New graphic menus (register 591, workspace.graphic.quick_mid_plane).
            # (Comment sized so the cited lines below keep their numbers.)
            #
            self._viewport.setState('empty')
        elif graphicCount == 0:
            from .quick_graphic import createOnFirstSurface   # GH R4A T8
            self._viewport.setState('no-graphics', actions=[
                (self.tr('Contour'), lambda: self._startTask(createOnFirstSurface(self, 'contour'))),
                (self.tr('Vectors'), lambda: self._startTask(createOnFirstSurface(self, 'vectors'))),
                (self.tr('Streamlines'),
                 lambda: self._startTask(createOnFirstSurface(self, 'pathlines'))),
                (self.tr('Mesh Display'), lambda: self._queueNewGraphic('mesh')),
            ])
        else:
            self._viewport.setState('empty')

    @staticmethod
    def _navigateToMenu(menuName: str):
        try:
            window = getattr(app, 'window', None)   # W3-B: the public MainWindow API
            navigate = getattr(window, 'navigateToMenu', None)
            if navigate is None:
                return
            navigate(menuName)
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
        activeGraphic = _statusGraphic(self, activeUids)
        active = getattr(activeGraphic, 'name', '-') if activeGraphic is not None else '-'
        caseTime = _timeOnScreen(self, activeUids)
        field = '-'
        if activeGraphic is not None:
            from .page_layout import shownField
            field = shownField(activeGraphic)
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
            from foamflow.services.results.results_service import ResultsService
            times = ResultsService.instance().times()   # W1-B: one time source
            if times:
                caseTime = times[-1] if caseTime == '-' else caseTime
                timeSummary = self.tr('{0} folders, latest {1}').format(
                    len(times), times[-1])
        except Exception:
            timeSummary = '-'
        text = self.tr('Case time: {0} | Times: {1} | Active: {2} | '
                       'Field: {3} | Cells: {4} | Surfaces: {5} | '
                       'Parts shown: {6}/{7} | Graphics shown: {8}')
        if itemCount == '0':        # RG-173: particles need no surface
            text = self.tr('Case time: {0} | Times: {1} | Active: {2} | '
                           'Field: {3} | Cells: {4} | Surfaces: {5} | Graphics shown: {8}')
        self._statusStrip.setText(
            text.format(
                        caseTime, timeSummary, active, field, cells, surfaceCount,
                        visibleItems, itemCount,
                        sum(1 for uid in activeUids if graphic_eye.isShown(self._resolveGraphic(uid)))) + _fieldAbsentNote(self, activeGraphic))
        self._statusStrip.setToolTip(self._statusStrip.text())

    def _addGraphicItems(self, graphic):
        kind, group, subtitle = self._classifyGraphic(graphic)
        visible = graphic_eye.isShown(graphic)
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
        if any(t == 'particleTracks' for t in itemTypes) or (
                not items and (getattr(graphic, 'renderOptions', None) or {}).get('kind') == 'dpm'):
            # GH RT T3: particle tracks may have no surface at all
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
        from foamflow.base.graphic.graphic_kind import UNDRAWN_ITEM_TYPES
        if primary in UNDRAWN_ITEM_TYPES:   # FA-RR4-4: kept from an old project
            return primary, group, f'{primary} (not drawable)'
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
                if not graphic_eye.isShown(graphic):   # opening a graphic whose eye was off shows it (RG-213)
                    _writeEye(self, graphic, True)
                    _refreshEyes(self)
                self._viewport.showGraphic(graphic)
                self._focusMeshForDisplay()
                self._updateStatusStrip()
        elif ref.category is ResultsCategory.REPORTS:
            if ref.kind == 'newReport':
                self._newReportFromSelector()
                return
            if ref.kind == REMESH_TIMELINE_KIND:
                self.selectOutlineRef(ref)
                return
            kind = 'functionObject' if ref.kind == 'functionObjectInstance' else ref.kind
            if isinstance(ref.payload, ReportDefinition) or (kind != ref.kind and ref.payload is not None):
                self._openReport(kind, ref.payload)   # E-08/D-18: a saved FO instance keeps its payload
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
            self._openViewSettingTool(ref.kind)   # E-09: each row reaches its own tool
        elif ref.category is ResultsCategory.ANIMATIONS:
            self._openAnimationTool(ref.kind)     # E-09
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
            _openTimeToolbarOrExplain(self, view)   # mesh-only: say why, not nothing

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
                _attachSavedReport(self._dialog, definition, attachReportDefinition)   # D-18
            self._showModeless(self._dialog)
        except Exception as exc:
            self._showOpenFailure(self.tr('Report'), kind, exc)   # E-17: logged AND shown

    def _openPlotEditor(self, kind: str, definition=None):
        try:
            from foamflow.view.results.plots.plots_page import PlotEditor
            editor = PlotEditor(self)
            if definition is not None:
                editor.loadDefinition(definition)
            else:
                editor.setKind(kind)
            self._plotEditor = editor
            self._showEditor(editor, self.tr('Plot - {0}').format(kind.upper()))
        except Exception as exc:
            self._showOpenFailure(self.tr('Plot'), kind, exc)

    @staticmethod
    def _resolveGraphic(ownerUid):
        try:
            from foamflow.base.graphic.graphics_db import GraphicsDB
            return GraphicsDB().getVisualReport(ownerUid)
        except Exception:
            logger.debug('workspace: could not resolve graphic', exc_info=True)
            return None

    def _commonActions(self, menu, ref) -> None:
        """UI-E-009: Show/Hide, Rename, Duplicate first in every item menu (the tree
        supplies them; an older tree without them just gets the page's own entries)."""
        add = getattr(self._tree, 'addCommonActions', None)
        if callable(add):
            add(menu, ref)

    def _renameRef(self, ref) -> None:
        """Rename entry of an item menu, routed to the category's own rename."""
        if ref is None:
            return
        if ref.category is ResultsCategory.IMAGES and ref.payload is not None:
            self._renameMedia(ref.payload)
            return
        if ref.category is ResultsCategory.SCENES and isinstance(ref.payload, Scene):
            from foamflow.view.results.workspace.scene_manage import renameScene
            name, ok = QInputDialog.getText(self, self.tr('Rename Scene'),
                                            self.tr('Scene name:'), text=ref.payload.name)
            if ok:
                try:
                    renameScene(ref.payload, name)
                except ValueError as exc:
                    QMessageBox.warning(self, self.tr('Rename Scene'), str(exc))
                    return
                self._populate()
            return
        self._statusStrip.setText(self.tr('This item cannot be renamed here.'))

    def _onContext(self, ref, globalPos):
        if ref is None:
            item = self._tree.itemAt(self._tree.viewport().mapFromGlobal(globalPos))
            if item is not None:
                self._onCategoryContext(item, globalPos)
            return
        if ref.category is ResultsCategory.GRAPHICS and ref.owner_uid is not None:
            menu = QMenu(self)
            chosen = self._tree.selectedGraphicUids()
            if len(chosen) > 1 and ref.owner_uid in chosen:
                from foamflow.view.results.graphics.legends_on_view import addOneScaleAction
                addOneScaleAction(menu, [g for g in map(self._resolveGraphic, chosen) if g is not None])
                menu.exec(globalPos)
                return
            self._commonActions(menu, ref)
            menu.addAction(self.tr('Display'),
                           lambda: self._open(ref))
            menu.addAction(self.tr('Add To > Active Window'),
                           lambda: self._addToActiveWindow(ref))
            menu.addAction(self.tr('Add To > Scene...'),
                           lambda: self._addGraphicToScene(ref.owner_uid))
            menu.addAction(self.tr('Edit graphic...'),
                           lambda: self._editGraphic(ref.owner_uid))
            # Duplicate is in the common block above;
            # one entry, not two
            graphic = self._resolveGraphic(ref.owner_uid)
            if graphic is not None:
                from foamflow.view.results.graphics.legends_on_view import addShareActions
                addShareActions(menu, graphic)
            menu.addAction(self.tr('Delete graphic'),
                           lambda: self._deleteGraphic(ref.owner_uid))
            menu.exec(globalPos)
        elif ref.category is ResultsCategory.SCENES and isinstance(ref.payload, Scene):
            menu = QMenu(self)
            self._commonActions(menu, ref)
            menu.addAction(self.tr('Activate Scene'), lambda: self._open(ref))
            menu.addAction(self.tr('Delete Scene'), lambda: self._deleteScene(ref.payload))
            menu.exec(globalPos)
        elif (ref.category is ResultsCategory.DISPLAY_STATES
              and isinstance(ref.payload, DisplayState)):
            menu = QMenu(self)
            self._commonActions(menu, ref)
            menu.addAction(self.tr('Apply Display State'), lambda: self._open(ref))
            menu.addAction(self.tr('Delete Display State'),
                           lambda: self._deleteDisplayState(ref.payload))
            menu.exec(globalPos)
        elif ref.category is ResultsCategory.PLOTS and isinstance(ref.payload, PlotDefinition):
            menu = QMenu(self)
            self._commonActions(menu, ref)
            menu.addAction(self.tr('Open Plot'), lambda: self._open(ref))
            menu.addAction(self.tr('Delete Plot Definition'),
                           lambda: _deletePlotAndFunctionObject(self, ref.payload))
            menu.exec(globalPos)
        elif (ref.category is ResultsCategory.REPORTS
              and (isinstance(ref.payload, ReportDefinition)
                   or (ref.kind == 'functionObjectInstance'
                       and ref.payload is not None))):
            # A saved FO instance also gets Duplicate (legacy reports_page).
            menu = _reportContextMenu(self, ref)
            # UI-E-009: the common block is added inside _reportContextMenu, so it leads
            menu.exec(globalPos)
        elif ref.category is ResultsCategory.IMAGES and ref.payload is not None:
            menu = QMenu(self)
            self._commonActions(menu, ref)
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
        if self._extraCategoryMenu(item, globalPos):   # E-18: Surfaces / Images / Animations
            return
        elif item is self._tree._categoryItems.get(ResultsCategory.SCENES):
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
                if (category is ResultsCategory.SURFACES and key == 'boundary'
                        and groupItem is item):
                    from .quick_graphic import addPatchMenu   # GH R4A T8
                    menu = QMenu(self)
                    menu.addAction(self.tr('New boundary surface...'),
                                   lambda: self._addSurface('boundary'))
                    addPatchMenu(menu, self)
                    menu.exec(globalPos)
                    return
                if category is ResultsCategory.GRAPHICS and groupItem is item:
                    # E-18: the 'more' group had no menu; it creates a custom graphic
                    preset = {'mesh': 'mesh', 'contours': 'contour',
                              'vectors': 'vectors', 'pathlines': 'pathlines',
                              'particleTracks': 'particleTracks',
                              'more': 'custom'}.get(key)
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
            if not graphic_eye.isShown(graphic):   # RG-213: a hidden graphic is switched on, as Display does
                _writeEye(self, graphic, True)
                _refreshEyes(self)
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
        from foamflow.services.results.results_objects_service import ResultsObjectsService

        element = graphic.toElement()
        newUid = uuid4()
        element.find('{*}uuid').text = str(newUid)  # FF-0398
        kind, _group, _subtitle = self._classifyGraphic(graphic)
        prefix = {
            'particleTracks': 'particle-tracks',
            'mesh': 'mesh-display',
        }.get(kind, kind)
        element.find('{*}name').text = self._nextGraphicName(prefix)  # FF-0398
        clone = Graphic.fromElement(element)
        try:
            # GH R3T T11: a cancellable job; a cancel adds nothing
            await graphic_build.run(clone.updatePolyMesh(), owner=self,
                                    label=self.tr('Creating {}').format(clone.name))
        except graphic_build.GraphicBuildCancelled:
            return None
        except Exception:
            logger.debug('workspace: duplicate graphic mesh refresh skipped',
                         exc_info=True)
            from foamflow.view.results.graphics import results_notice
            results_notice.tell(self.tr('The duplicate was added without its rebuilt mesh; '
                                        'refresh it before use.'))
        await ResultsObjectsService.add_graphic(clone)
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
        for member, graphic in members:
            if not getattr(self, '_sceneForPicture', False):      # a picture batch puts the view back itself
                _writeEye(self, graphic, member.visible)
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
            _deletePlotAndFunctionObject(self, ref.payload)   # FA-A70-5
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

    def _confirmDelete(self, title: str, name: str) -> bool:
        """FA-A49-8: these deletes cannot be undone; ask as the graphic delete does."""
        return QMessageBox.question(
            self, title, self.tr('Remove "{0}"?').format(name)) == QMessageBox.StandardButton.Yes

    def _deleteScene(self, scene: Scene):
        if not self._confirmDelete(self.tr('Delete scene'), scene.name):
            return
        ResultsWorkspaceStateManager.removeScene(scene.uuid)
        self._populate()

    def _deleteDisplayState(self, displayState: DisplayState):
        if not self._confirmDelete(self.tr('Delete display state'), displayState.name):
            return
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
        if not self._confirmDelete(self.tr('Delete plot definition'), plot.name):
            return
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
        if graphic is None or not _confirmGraphicTimeOnEdit(self, graphic):  # A-18
            return
        times = WorkflowAPIFacade.instance().get_times()
        # FF-0020.  The two create paths in this file refuse an empty list; the
        # two edit paths did not check at all, and an existing graphic is the
        # only one that can outlive its results.  Normalised rather than
        # refused: a graphic still has settings worth editing when the results
        # are gone, and refusing to open the dialog loses them.
        times = list(times or ['0'])
        if not isClassicShell():     # WP-25: the inline editor outside Classic
            from .graphic_editor import GraphicEditor
            editor = GraphicEditor(self)
            editor.load(graphic, times)
            editor.saved.connect(lambda *_a: self._populate())
            self._graphicEditor = editor
            self._showEditor(editor, self.tr('Edit Graphic'))
            return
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
        from foamflow.services.results.results_objects_service import ResultsObjectsService
        graphic = self._resolveGraphic(ownerUid)
        if graphic is None:
            return
        if QMessageBox.question(
                self, self.tr('Delete graphic'),
                self.tr('Remove "{0}"?').format(graphic.name)) \
                != QMessageBox.StandardButton.Yes:
            return
        await ResultsObjectsService.remove_graphic(graphic)
        from foamflow.base.graphic.scene_model import ResultsWorkspaceStateManager
        ResultsWorkspaceStateManager.pruneGraphic(graphic.uuid)
        if not self._viewportKeepsAfterDelete(ownerUid):   # AH RV P2-03: overlays leave
            self._viewport.clear()
        self._populate()

    # ---- graphic creation (closes the last gap before nav switch) ---- #
    def _queueNewGraphic(self, preset='custom'):
        self._startTask(self._newGraphic(preset))

    # E-05: a plain coroutine; _queueNewGraphic tracks it (asyncSlot made a Task)
    async def _newGraphic(self, preset='custom'):
        if preset == 'mesh':
            await self._newMeshGraphic()
            return
        from uuid import uuid4

        from foamflow.base.graphic.graphic import Graphic
        from foamflow.base.graphic.graphics_db import GraphicsDB
        from foamflow.services.workflow_api_facade import WorkflowAPIFacade
        from foamflow.view.results.graphics.graphic_dialog import GraphicDialog

        # E-24: the hidden mesh-display scaffold is no surface; GH RT T3:
        # particle tracks are drawn from the cloud and need none
        if preset != 'particleTracks' and self._userSurfaceCount() == 0:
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
        self._stampPresetKind(report, preset)   # GH RT T1: the dialog sees the kind too
        if not isClassicShell():     # GH R4T T9: the same tabbed editor as Edit
            self._createInEditor(report, preset, times)
            return
        dialog = GraphicDialog(self, report, times)
        dialog.creating = True   # GH RT T2: Update with no surface is refused
        dialog.accepted.connect(
            lambda r=report, p=preset:
            self._startTask(self._commitGraphicCreated(r, p)))
        self._showModeless(dialog)

    #: GH R4T T9: the editor kind a New entry opens ('custom' is a plain graphic)
    _PRESET_EDITOR_KIND = {'contour': 'contour', 'vectors': 'vectors',
                           'pathlines': 'pathlines', 'particleTracks': 'dpm',
                           'custom': 'contour'}

    def _createInEditor(self, report, preset='custom', times=None):
        """GH R4T T9: create ``report`` (new, not yet in the project) in the
        tabbed graphic editor Edit uses.  Save builds it through the graphic
        dialog's cancellable Update, then adds it to the project; Cancel, or
        closing the window, adds nothing."""
        from .graphic_editor import GraphicEditor
        editor = GraphicEditor(self)
        editor.loadNew(report, times, kind=self._PRESET_EDITOR_KIND.get(preset, 'contour'),
                       prepareItem=lambda item, p=preset: self._applyItemPreset(item, p)); preselect(self, editor)  # noqa: E702
        editor.saved.connect(
            lambda g, p=preset: self._startTask(self._commitGraphicCreated(g, p, itemsReady=True)))
        self._graphicEditor = editor
        dialog = self._showEditor(editor, self.tr('New graphic'))
        dialog.finished.connect(lambda *_a: editor.discardDraft())
        return editor

    @qasync.asyncSlot()
    async def _newMeshGraphic(self):
        from uuid import uuid4

        from foamflow.base.graphic.graphic_kind import addMeshDisplayItem, markMeshDisplay
        from foamflow.base.graphic.graphic import Graphic
        from foamflow.services.results.results_objects_service import ResultsObjectsService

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
        # GW.7 nsh: one Mesh Display builder (graphic_kind), shared with the routed page
        # path (_newMeshGraphicVF4) and results_api GraphicsAPI.create('mesh').  This
        # Local body runs when the page is not the attached command provider or no
        # project is open (_pageCommands false); with no project the surface step
        # above answers None first.  The graphic is stored below by
        # ResultsObjectsService.add_graphic -> GraphicsDB.addVisualReport ->
        # storeNewReport, the store function workspace.graphic.add runs.
        # (Line-neutral: the lines after this block are cited, FF-H712.)
        markMeshDisplay(report)
        addMeshDisplayItem(report, scaffold.uuid)

        try:
            # GH R3T T11: a cancellable job; a cancel adds nothing
            await graphic_build.run(report.updatePolyMesh(), owner=self,
                                    label=self.tr('Creating {}').format(name))
            await ResultsObjectsService.add_graphic(report)
            self._populate()
            self._viewport.showGraphic(report)
            self._updateStatusStrip()
        except graphic_build.GraphicBuildCancelled:
            return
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
            from foamflow.base.graphic.graphic_kind import findMeshDisplayGraphic
            from foamflow.base.graphic.graphics_db import GraphicsDB
            # GW.7 nsh: one lookup, the one results_api GraphicsAPI.create('mesh') runs
            # (it returns the existing graphic as this shows it); a graphic marked
            # mesh.display, or one with a mesh item
            graphic = findMeshDisplayGraphic(GraphicsDB().getVisualReports().values())
            if graphic is not None:
                return graphic
        except Exception:
            logger.debug('workspace: mesh graphic lookup skipped', exc_info=True)
        return None

    @staticmethod
    async def _ensureMeshDisplayScaffold():
        # GW.7 nsh: the one Mesh Display surface function, objects_vf4.mesh_display_surface,
        # shared with workspace.mesh_display.ensure (the routed page path) and results_api
        # GraphicsAPI.create('mesh').  This Local body runs when coredb is not loaded
        # (_vf4Loaded false): the core then answers None (no project, nothing to display).
        from foamflow.commands.workspace.objects_vf4 import (
            mesh_display_announce,
            mesh_display_surface,
        )

        try:
            scaffold, created, updated = mesh_display_surface()
        except Exception:
            logger.debug('workspace: mesh display surface not made', exc_info=True)
            return None
        if scaffold is None:
            return None
        await mesh_display_announce(scaffold, created, updated)
        # (blank lines below keep the cited lines after this method in place, FF-H712)
        return scaffold














    async def _commitGraphicCreated(self, report, preset='custom', itemsReady=False):
        """Add a new graphic to the project.  ``itemsReady``: the editor already
        set its items up (GH R4T T9) and its edits must stay."""
        from foamflow.services.results.results_objects_service import ResultsObjectsService
        if not itemsReady:
            self._applyGraphicPreset(report, preset)
        self._stampPresetKind(report, preset)   # GH RT T1: before add_graphic infers one
        await ResultsObjectsService.add_graphic(report)
        createdUid = report.uuid
        self._populate(selectUid=createdUid)
        self._viewport.addGraphic(report)
        self._focusMeshForDisplay()
        self._updateStatusStrip()

    @staticmethod
    def _stampPresetKind(graphic, preset='custom'):
        """GH RT T1: persist the kind the New entry named (particleTracks ->
        dpm).  'custom' (and anything unknown) keeps the inferred kind."""
        from foamflow.base.graphic.graphic_kind import normaliseKind, stampKind
        kind = '' if preset == 'custom' else normaliseKind(preset)
        if kind:
            stampKind(graphic, kind)

    @staticmethod
    def _applyGraphicPreset(graphic, preset='custom'):
        if preset == 'vectors':
            graphic.includeVectors = True
        for item in getattr(graphic, 'displayItems', {}).values():
            ResultsWorkspacePage._applyItemPreset(item, preset)

    @staticmethod
    def _applyItemPreset(item, preset='custom'):
        """One display item set up as the New entry ``preset`` makes it."""
        if preset == 'contour':
            item.itemType = 'contour'
        elif preset == 'vectors':
            item.itemType = 'vectors'; item.visibility = False    # RG-56: arrows only  # noqa: E702
            item.vectorsOn = True
        elif preset == 'pathlines':
            item.itemType = 'pathlines'; item.properties.setdefault('stream.style', 'tube')    # RG-57  # noqa: E702
            item.visibility = False
            item.streamlinesOn = True
        elif preset == 'particleTracks':
            item.itemType = 'particleTracks'
            item.visibility = False

    # ---- scaffold (surface) management (increment 7) ----------------- #
    def _addSurface(self, kind: str):
        if not isClassicShell():     # WP-24: the inline editor outside Classic
            self._inlineSurfaceEditor(kind)
            return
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
        if not await self._saveNewScaffold(scaffold):   # W1-E: a failed save is shown
            return
        self._populate(selectUid=scaffold.uuid)

    def _inlineSurfaceEditor(self, target):
        from .surface_editor import SurfaceEditor
        editor = SurfaceEditor(self)
        if not editor.load(target):
            editor.deleteLater()
            return
        editor.saved.connect(
            lambda saved: self._populate(selectUid=getattr(saved, 'uuid', None)))
        self._surfaceEditor = editor
        self._showEditor(editor, self.tr('Surface'))

    def _editScaffold(self, scaffold):
        if not isClassicShell():     # WP-24
            self._inlineSurfaceEditor(scaffold)
            return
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
        await self._saveEditedScaffold(scaffold)   # W1-E: updateScaffold; a failure is shown
        self._populate()

    @qasync.asyncSlot()
    async def _deleteScaffold(self, scaffold):
        db = ScaffoldsDB()
        if db.findScaffold(scaffold.uuid) is None:   # GFX-019: already gone
            self._populate()
            return
        references = db.scaffoldReferences(scaffold.uuid)   # graphics AND saved reports
        if references:
            QMessageBox.warning(self, self.tr('Delete surface'), self._surfaceInUseText(references))
            return
        question = self.tr('Remove "{0}"?').format(scaffold.name)
        if QMessageBox.question(self, self.tr('Delete surface'), question) \
                != QMessageBox.StandardButton.Yes:
            return
        await _removeScaffoldAndFunctionObject(self, scaffold)   # FA-A70-5, FA-A71-2
        self._populate()

    def _onVisibility(self, ref: ResultsObjectRef, visible: bool):
        if isinstance(ref.payload, DisplayItem):
            ref.payload.visibility = visible
            _persist(ref.payload)
        elif ref.category is ResultsCategory.GRAPHICS and ref.owner_uid is not None:
            graphic = self._resolveGraphic(ref.owner_uid)
            _writeEye(self, graphic, visible, ref.kind)

    # ---- W1-B: rebind bound graphics when results are invalidated ------- #
    def _ensureResultsSubscription(self):
        if getattr(self, '_resultsSubscribed', False):
            return
        from foamflow.services.results.results_service import ResultsService
        ResultsService.instance().resultsInvalidated.connect(self._onResultsInvalidated)
        self._resultsSubscribed = True

    def _onResultsInvalidated(self, generation, scope):
        """Coalesce bursts (solver end + refresh) into one rebind."""
        self._resultsInvalidatedAt = (generation, scope)
        if getattr(self, '_resultsRebindPending', False):
            return
        self._resultsRebindPending = True
        QTimer.singleShot(150, self._flushResultsRebind)

    def _flushResultsRebind(self):
        self._resultsRebindPending = False
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        self._startTask(self._rebindGraphics())

    async def _rebindGraphics(self):
        """Re-read every bound graphic at its time and rebind the viewport,
        including a same-uuid graphic whose object was replaced (E-03)."""
        uids = list(self._viewport.activeGraphicUids())
        rebind = self._beginResultsRebind()   # AH RV P2-03
        graphics = [g for g in (self._resolveGraphic(uid) for uid in uids) if g is not None]
        failed = []
        for graphic in graphics:
            try:
                await graphic.updatePolyMesh()
                graphic.notRefreshed = False           # FA-A66-3
            except Exception:
                logger.exception('workspace: re-read of graphic %s after invalidation failed',
                                 getattr(graphic, 'uuid', '?'))
                graphic.notRefreshed = True            # FA-A66-3: it still shows the old results
                failed.append(graphic)
        if failed:
            self._tellNotRefreshed(failed)
        if not graphics or self._resultsRebindIsStale(rebind, uids):
            return
        view = self._viewport.currentView()
        if getattr(view, '_graphic', None) is not graphics[0]:
            self._viewport.showGraphic(graphics[0], force=True)
            for graphic in graphics[1:]:
                self._viewport.addGraphic(graphic)
        self._updateStatusStrip()

    def _tellNotRefreshed(self, graphics) -> None:
        """FA-A66-3: a graphic the refreshed results could not be read into is
        named in a notice; the picture still shows the earlier results."""
        from foamflow.view.results.graphics import results_notice
        names = ', '.join(str(getattr(g, 'name', None) or getattr(g, 'uuid', '?')) for g in graphics)
        results_notice.tell(self.tr('Not refreshed: {0}. The results changed but could not be read '
                                    'into it, so it still shows the earlier results.').format(names), self)

    # ---- W2-D helpers (kept after the cited lines; FF-H712) -------------- #
    @staticmethod
    def _meshAndResultTimes():
        """(hasMesh, result times); a filesystem error reads as no mesh (A-19)."""
        from foamflow.services.results import result_files
        try:
            return bool(result_files.has_poly_mesh()), list(result_files.times() or [])
        except Exception:
            logger.debug('workspace: mesh/time probe failed', exc_info=True)
            return False, []

    @staticmethod
    def _userSurfaceCount() -> int:
        """Surfaces the user made; the hidden mesh-display boundary is not one (E-24)."""
        return sum(1 for scaffold in ScaffoldsDB().getScaffolds().values()
                   if getattr(scaffold, 'name', None) != _MESH_DISPLAY_SCAFFOLD_NAME)

    def _surfaceInUseText(self, references) -> str:
        lines = [self.tr('This surface is used by:')]
        for reference in references:
            kind = (self.tr('report') if reference.kind == 'report'
                    else self.tr('graphic'))
            lines.append('  - {0} "{1}"'.format(kind, reference.name))
        lines.append(self.tr('Remove or edit those first.'))
        return '\n'.join(lines)

    async def _saveNewScaffold(self, scaffold) -> bool:
        """Validate and add; a failure is shown, never swallowed (W1-E)."""
        db = ScaffoldsDB()
        try:
            db.validateScaffold(scaffold)
            await ResultsObjectsService.add_scaffold(scaffold)
        except Exception as exc:
            logger.exception('workspace: surface create failed')
            QMessageBox.warning(self, self.tr('Surface'), str(exc))
            return False
        return True

    async def _saveEditedScaffold(self, scaffold) -> bool:
        """The dialog edited the live object; save it through updateScaffold so a
        rejected edit is reported and the live object returns to what is stored."""
        import copy
        import dataclasses
        db = ScaffoldsDB()
        draft = (dataclasses.replace(scaffold) if dataclasses.is_dataclass(scaffold)
                 else copy.copy(scaffold))
        if hasattr(db, '_restoreFromStore'):
            db._restoreFromStore(scaffold)
        try:
            await ResultsObjectsService.update_scaffold(scaffold, draft)
        except Exception as exc:
            logger.exception('workspace: surface update failed')
            QMessageBox.warning(self, self.tr('Surface'), str(exc))
            return False
        # updateScaffold notifies the per-instance listeners itself (one write,
        # one scaffoldUpdated); a second markUpdated() here doubled both.
        _refreshSurfaceFunctionObject(self, scaffold)   # FA-A71-2
        return True

    def _showOpenFailure(self, title, kind, exc):
        logger.exception('workspace: failed to open %s', kind)
        QMessageBox.warning(self, title,
                            self.tr('Could not open {0}: {1}').format(kind, exc))

    def _activeWorkspaceTime(self):
        view = self._viewport.currentView()
        return getattr(getattr(view, '_graphic', None), 'time', None)

    # Q-LO-1 (owner 2026-11-20): _newPlotWidget is removed; it had no caller
    # since the old _openPlot was deleted (FF-0454). plot_editor_builder reads
    # the workspace time through _activeWorkspaceTime. These lines keep its place:
    # the lines below are cited by the register (FF-H712).
    #

    def _openViewSettingTool(self, kind):
        """E-09: each View Settings row opens its own tool, not the whole scene menu."""
        view = self._currentViewOrWarn()
        if view is None:
            return
        direct = {'lights': '_openLightsDialog', 'annotations': '_openAnnotationsDialog'}
        if kind in direct and hasattr(view, direct[kind]):
            getattr(view, direct[kind])()
            return
        menu = QMenu(self)
        if kind == 'views' and hasattr(view, '_setStandardView'):
            for key in ('+x', '-x', '+y', '-y', '+z', '-z', 'iso'):
                menu.addAction(key.upper(), lambda _c=False, k=key: view._setStandardView(k))
            inner = getattr(view, '_view', None)
            if hasattr(inner, 'fitCamera'):
                menu.addSeparator()
                menu.addAction(self.tr('Fit'), inner.fitCamera)
            if hasattr(view, '_saveNamedView'):
                menu.addSeparator()
                menu.addAction(self.tr('Save View...'), view._saveNamedView)
                menu.addAction(self.tr('Restore View...'), view._restoreNamedView)
        elif kind == 'background' and hasattr(view, '_setBackground'):
            from foamflow.view.results.graphics import scene_tools
            for label, preset in ((self.tr('Default'), 'default'),
                                  (self.tr('White paper'), 'white-paper')):
                menu.addAction(label, lambda _c=False, pr=preset: scene_tools.setBackgroundStyle(view, pr))
        elif kind == 'colormap' and hasattr(view, '_importColormap'):
            menu.addAction(self.tr('Import ParaView Colour Map (.json)...'), view._importColormap)
            graphic = getattr(view, '_graphic', None)
            if graphic is not None and hasattr(view, '_toggleLogColormap'):
                from foamflow.base.graphic import props_xml
                log = menu.addAction(self.tr('Log-scale Colour Map'))
                log.setCheckable(True)
                log.setChecked(props_xml.getBool(
                    getattr(graphic, 'renderOptions', {}) or {}, 'colormap.log'))
                log.toggled.connect(view._toggleLogColormap)
        if menu.actions():
            from PySide6.QtGui import QCursor
            menu.exec(QCursor.pos())
        elif hasattr(view, 'openSceneMenu'):
            view.openSceneMenu()

    def _openAnimationTool(self, kind):
        """E-09: Orbit / Camera path run their own animation, not only the toolbar."""
        if kind not in ('orbit', 'camera'):
            self._openAnimationTools()
            return
        view = self._currentViewOrWarn()
        if view is None or not hasattr(view, 'openTimeToolbar'):
            return
        view.openTimeToolbar()
        toolbar = getattr(view, '_timeToolbar', None)
        run = getattr(toolbar, '_runOrbit' if kind == 'orbit' else '_runCameraAnimation', None)
        if run is None:
            QMessageBox.information(self, self.tr('Animations'),
                                    self.tr('Display a Graphics object first.'))
            return
        run()

    def _extraCategoryMenu(self, item, globalPos) -> bool:
        """E-18: the Surfaces, Images and Animations rows get a context menu."""
        items = self._tree._categoryItems
        menu = QMenu(self)
        if item is items.get(ResultsCategory.SURFACES):
            for label, kind in SCAFFOLD_MENU:
                menu.addAction(self.tr('New {0}...').format(label),
                               lambda _c=False, k=kind: self._addSurface(k))
        elif item is items.get(ResultsCategory.IMAGES):
            menu.addAction(self.tr('Take Screenshot...'), self._takeScreenshot)
            menu.addAction(_recordWord(self, self.tr('Start/Stop Recording')), self._toggleRecording)
        elif item is items.get(ResultsCategory.ANIMATIONS):
            for title, kind in _ANIMATION_TYPES:
                menu.addAction(self.tr(title),
                               lambda _c=False, k=kind: self._openAnimationTool(k))
        else:
            menu.deleteLater()
            return False
        menu.exec(globalPos)
        return True

    # ---- AH RV helpers (kept at the end of the class; FF-H712) ---------- #
    def _beginResultsRebind(self):
        """P2-03: a new rebind; an older one still reading is stale."""
        token = object()
        self._resultsRebindToken = token
        return token

    def _resultsRebindIsStale(self, token, uids) -> bool:
        """P2-03: after the re-reads, a rebind is stale when a newer rebind
        started or the viewport shows other graphics than it read (the user
        picked another graphic); it must not reselect the old ones."""
        return (getattr(self, '_resultsRebindToken', None) is not token
                or list(self._viewport.activeGraphicUids()) != list(uids))

    def _viewportKeepsAfterDelete(self, ownerUid) -> bool:
        """P2-03: after deleting graphic ``ownerUid``.  False when it is the
        shown graphic (the caller clears the viewport).  Otherwise an overlay
        of it leaves the view (controls, actors, legend) and the active list,
        so later Scene saves do not record it; True."""
        viewport = self._viewport
        if viewport.currentGraphicUid == ownerUid:
            return False
        viewport.removeOverlay(ownerUid)
        return True


# ---- W2-D module helpers (after the class; FF-H712) ---------------------- #
_ARROW_SPACING_DEFAULT = 20   # display_control reads stream.arrowSpacing as getInt(.., 20)


def _arrowSpacingOf(props) -> int:
    from foamflow.base.graphic import props_xml
    return max(1, props_xml.getInt(props or {}, 'stream.arrowSpacing', _ARROW_SPACING_DEFAULT))


def _addParticleCloudSelector(panel, form):
    """GFX-014: applyParticleOptions renders nothing without particles.cloud."""
    combo = QComboBox()
    combo.setObjectName('particleCloud')
    form.insertRow(0, panel.tr('Cloud'), combo)
    combo.currentIndexChanged.connect(panel._onParticleChanged)
    panel._particleCloud = combo


def _bindParticleCloud(panel, props):
    from foamflow.services.results import result_files
    combo = panel._particleCloud
    saved = (props or {}).get('particles.cloud') or ''
    try:
        from foamflow.base.render.lagrangian import LagrangianSource
        clouds = list(LagrangianSource.discover(result_files.case_root()) or [])
    except Exception:
        logger.debug('workspace: cloud discovery failed', exc_info=True)
        clouds = []
    if saved and saved not in clouds:
        clouds.append(saved)
    blocked = combo.blockSignals(True)
    try:
        combo.clear()
        for name in clouds:
            combo.addItem(name, name)
        index = combo.findData(saved) if saved else -1
        combo.setCurrentIndex(index if index >= 0 else (0 if clouds else -1))
    finally:
        combo.blockSignals(blocked)
    return props


def _cloudQueuingReapply(panel, graphic) -> str:
    """The selected cloud (GFX-014). Also queues the B-06 re-apply on the view;
    it runs after this edit's save, so the order on the calling line is free."""
    _applyParticleEdit(panel, graphic)
    return panel._particleCloud.currentData() or ''


def _applyParticleEdit(panel, graphic):
    """B-06: queue a re-apply on the view showing ``graphic`` (coalesced)."""
    panel._particleApplyGraphic = graphic
    if getattr(panel, '_particleApplyPending', False):
        return
    panel._particleApplyPending = True
    QTimer.singleShot(0, lambda: _flushParticleEdit(panel))


def _flushParticleEdit(panel):
    panel._particleApplyPending = False
    graphic = getattr(panel, '_particleApplyGraphic', None)
    page = panel.parentWidget()
    while page is not None and not hasattr(page, '_viewport'):
        page = page.parentWidget()
    if graphic is None or page is None:
        return
    view = page._viewport.currentView()
    shown = getattr(view, '_graphic', None)
    if shown is None or (shown is not graphic
                         and getattr(shown, 'uuid', None) != getattr(graphic, 'uuid', None)):
        return
    try:
        from foamflow.services.results import result_files
        from foamflow.view.results.graphics import particles_panel
        particles_panel.applyParticleOptions(graphic, view._sceneManager, result_files.case_root())
        inner = getattr(view, '_view', None)
        if hasattr(inner, 'refresh'):
            inner.refresh()
        panel._particleCloud.setToolTip('')
    except Exception as exc:
        logger.exception('workspace: particle re-apply failed')
        panel._particleCloud.setToolTip(str(exc))


def _attachSavedReport(dialog, definition, attach):
    """D-18: a saved FO instance preselects itself in the dialog's saved list."""
    if isinstance(definition, ReportDefinition):
        attach(dialog, definition)
        return
    combo = getattr(dialog, '_savedReports', None)
    uid = getattr(definition, 'uuid', None)
    if combo is None or uid is None:
        return
    for index in range(combo.count()):
        if getattr(combo.itemData(index), 'uuid', None) == uid:
            combo.setCurrentIndex(index)
            return


# ---- hand2 helpers (after the cited lines; FF-H712) ----------------------- #
_NO_ATTR = object()


def _timeIsAvailable(time, times) -> bool:
    """A-18: ``time`` matches a result time by VALUE ('0.50' is '0.5')."""
    text = str(time)
    if any(str(t) == text for t in times):
        return True
    try:
        value = float(text)
    except (TypeError, ValueError):
        return False
    for t in times:
        try:
            if float(t) == value:
                return True
        except (TypeError, ValueError):
            continue
    return False


def _confirmMissingGraphicTime(page, graphic, times) -> bool:
    """A-18 (port of GraphicWidget.edit): the dialog would silently move a
    graphic whose time folder is gone to another time; ask first.  False only
    on an explicit No.  A graphic with no time configured is not asked about."""
    time = getattr(graphic, 'time', None)
    if time is None or _timeIsAvailable(time, list(times or [])):
        return True
    from PySide6.QtWidgets import QMessageBox as _QtBox   # enums; the box itself is patchable
    buttons = _QtBox.StandardButton.Yes | _QtBox.StandardButton.No
    answer = QMessageBox.question(
        page, page.tr('Warning'),
        page.tr('Configured time folder is not in the file system. '
                'Time will be reconfigured if you proceed. Proceed?'),
        buttons)
    return answer != _QtBox.StandardButton.No


def _reportContextMenu(page, ref):
    """Context menu of a saved report row.  A saved function-object instance
    also offers Duplicate, as the legacy reports_page did."""
    menu = QMenu(page)
    page._commonActions(menu, ref)
    payload = ref.payload
    menu.addAction(page.tr('Open Report'), lambda: page._open(ref))
    if isinstance(payload, ReportDefinition):
        menu.addAction(page.tr('Delete Report Definition'),
                       lambda: page._deleteReport(payload))
    else:
        # The common block already carries a Duplicate (disabled for a ref with no
        # owner); a saved FO instance duplicates through this page, so take that
        # entry over instead of listing a second, working one below a dead one.
        common = [a for a in menu.actions() if a.text() == page.tr('Duplicate')]
        if common:
            common[0].setEnabled(True)
            try:
                common[0].triggered.disconnect()
            except (RuntimeError, TypeError):
                pass
            common[0].triggered.connect(
                lambda _c=False: _duplicateFunctionObjectReport(page, payload))
        else:
            menu.addAction(page.tr('Duplicate'),
                           lambda: _duplicateFunctionObjectReport(page, payload))
        menu.addAction(page.tr('Delete Report'),
                       lambda: page._deleteReport(payload))
    return menu


def _duplicateFunctionObjectReport(page, report):
    """Copy a saved FO report under a new name (legacy reports_page shape)."""
    import copy as _copy
    from foamflow.base.report.report import (FunctionObjectReportConfiguration,
                                             ReportManager)
    try:
        duplicate = FunctionObjectReportConfiguration.new(report.functionObjectKey)
        duplicate.name = ReportManager.newName()
        duplicate.region = report.region
        duplicate.patches = list(report.patches)
        duplicate.fields = list(report.fields)
        duplicate.expressionRefs = list(report.expressionRefs)
        duplicate.direction = _copy.copy(report.direction)
        duplicate.layerCount = report.layerCount
        ReportManager.addFunctionObjectReport(duplicate)
    except Exception as exc:
        logger.exception('workspace: failed to duplicate report')
        QMessageBox.warning(page, page.tr('Duplicate Report'), str(exc))
        return None
    page._populate()
    return duplicate


def _openTimeToolbarOrExplain(page, view):
    """openTimeToolbar returns silently with no Graphic bound (mesh-only case);
    say so instead of doing nothing."""
    if getattr(view, '_graphic', _NO_ATTR) is None:
        QMessageBox.information(
            page, page.tr('Animations'),
            page.tr('Animation and recording tools follow a displayed Graphics '
                    'object. Display a graphic first; the mesh alone has no '
                    'time to animate.'))
        return
    view.openTimeToolbar(); _showTimeBar(view)


def _confirmGraphicTimeOnEdit(page, graphic) -> bool:
    """A-18 on the edit path: asked against the RAW time list (none = folder
    missing), before FF-0020 normalises it for the dialog."""
    from foamflow.services.workflow_api_facade import WorkflowAPIFacade
    return _confirmMissingGraphicTime(
        page, graphic, WorkflowAPIFacade.instance().get_times())


# W3-B batch 2: writes go through ResultsObjectsService, reads through
# CoreDBReader / result_files.  Imported here, after every cited line.
from foamflow.services.results.results_objects_service import ResultsObjectsService  # noqa: E402
from foamflow.coredb.coredb_reader import CoreDBReader  # noqa: E402


def _elidedStatusLabel():
    """The footer status line: one line that ends in '…' when the sheet is
    narrower than the text (it used to be cut mid-word); the tooltip and
    ``text()`` keep the full line."""
    from foamflow.view.results.workspace.status_strip import StatusStrip
    return StatusStrip()


def _narrowPanel(panel):
    """A property panel whose form rows and combos give way to the floating
    sheet's width (the graphics panel's colormap row set it at ~311 px)."""
    from foamflow.view.widgets.narrow_widgets import fitFormsAndCombos
    fitFormsAndCombos(panel)
    return panel


# --------------------------------------------------------------------------- #
# Wave 4 integration (W4-GFX-L1 page call sites + B-06 timer hardening).
# Appended so no register-cited line moves (FF-H712).
#  * __init__ attaches a CustomReapplier: an API edit of a custom kind's options
#    (vortex / oil flow / zones / setsVtk / mesh quality) re-applies it on the
#    viewport that shows the graphic; refusals go to the status strip.
#  * dispose() detaches it (closeEvent calls dispose()).
#  * the coalesced particle re-apply timer is parented to the panel, so it dies
#    with the panel instead of running on a deleted C++ object.
# --------------------------------------------------------------------------- #
_ResultsWorkspacePageInitNoReapplier = ResultsWorkspacePage.__init__
_ResultsWorkspacePageDisposeNoReapplier = ResultsWorkspacePage.dispose


def _resultsWorkspacePageInit(self, parent):  # the real signature, so inspect.signature(__init__) still says (self, parent)
    _ResultsWorkspacePageInitNoReapplier(self, parent)
    from foamflow.view.results.workspace.graphic_custom import CustomReapplier
    self._customReapplier = CustomReapplier(self._viewport, self, self._statusStrip.setText)
    self._customReapplier.attach()


def _resultsWorkspacePageDispose(self) -> None:
    alreadyDisposed = self._disposed
    _ResultsWorkspacePageDisposeNoReapplier(self)
    reapplier = getattr(self, '_customReapplier', None)
    if not alreadyDisposed and reapplier is not None:
        reapplier.detach()


ResultsWorkspacePage.__init__ = _resultsWorkspacePageInit
ResultsWorkspacePage.dispose = _resultsWorkspacePageDispose


def _applyParticleEdit(panel, graphic):  # noqa: F811 -- B-06 hardening of the definition above
    """B-06: queue a re-apply on the view showing ``graphic`` (coalesced); the
    timer is the panel's, so a deleted panel never runs it."""
    panel._particleApplyGraphic = graphic
    if getattr(panel, '_particleApplyPending', False):
        return
    panel._particleApplyPending = True
    QTimer.singleShot(0, panel, lambda: _flushParticleEdit(panel))


# --- Interactive section tool (P1/s4): selection -> viewport + the Section action.
# EOF wrappers: the cited lines of _connectSignalsSlots / dispose stay put.
_ResultsWorkspacePageConnectNoSection = ResultsWorkspacePage._connectSignalsSlots
_ResultsWorkspacePageDisconnectNoSection = ResultsWorkspacePage._disconnectSignalsSlots


def _resultsWorkspacePageConnectWithSection(self):
    _ResultsWorkspacePageConnectNoSection(self)
    _buildSectionAction(self)
    from foamflow.services.results.viewport_service import ResultsViewportService
    service = ResultsViewportService()
    self._tree.objectSelected.connect(service.selectionChanged.emit)
    service.selectionChanged.connect(self._onSectionSelection)


def _resultsWorkspacePageDisconnectWithSection(self):
    from foamflow.services.results.viewport_service import ResultsViewportService
    service = ResultsViewportService()
    for signal, slot in ((self._tree.objectSelected, service.selectionChanged.emit),
                         (service.selectionChanged, self._onSectionSelection)):
        try:
            signal.disconnect(slot)
        except (RuntimeError, TypeError):
            pass
    _ResultsWorkspacePageDisconnectNoSection(self)


def _buildSectionAction(self):
    """Create the Section action and its action-bar button (once the page is a live QObject)."""
    from PySide6.QtGui import QAction, QKeySequence
    from PySide6.QtWidgets import QToolButton
    self._sectionAction = QAction(self.tr('Section'), self)
    self._sectionAction.setObjectName('resultsSectionAction')
    self._sectionAction.setCheckable(True)
    self._sectionAction.setEnabled(False)
    self._sectionAction.setShortcut(QKeySequence('S'))
    self._sectionAction.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
    self._sectionAction.setToolTip(self.tr('Section tool: drag a plane through the results (S)'))
    self.addAction(self._sectionAction)
    button = QToolButton(self._actionBar)
    button.setObjectName('results.sectionButton')
    button.setDefaultAction(self._sectionAction)
    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
    button.setAutoRaise(True)
    self._actionBar.layout().addWidget(button)
    self._sectionButton = button


def _onSectionSelection(self, ref) -> None:
    """Enable the Section action only while the selection resolves to a plane."""
    from foamflow.view.results.workspace.section_panel import resolvePlaneScaffold
    try:
        planeUuid = resolvePlaneScaffold(ref)
    except Exception:   # a half-loaded project must never break selection
        planeUuid = None
    if getattr(self, '_switchingCategory', False):
        return      # R6-SCN-03: a category switch empties the tree selection; the plane stays
    self._sectionPlaneUuid = planeUuid
    enabled = planeUuid is not None
    if not enabled and self._sectionAction.isChecked():
        self._sectionAction.setChecked(False)
    self._sectionAction.setEnabled(enabled)


def _sectionAction(self):
    """The checkable Section QAction (objectName 'resultsSectionAction'); s5 connects ``toggled``."""
    return self._sectionAction


def _sectionPlaneUuid(self):
    """The plane uuid the current selection resolves to, or None."""
    return getattr(self, '_sectionPlaneUuid', None)


ResultsWorkspacePage._connectSignalsSlots = _resultsWorkspacePageConnectWithSection
ResultsWorkspacePage._disconnectSignalsSlots = _resultsWorkspacePageDisconnectWithSection
ResultsWorkspacePage._onSectionSelection = _onSectionSelection
ResultsWorkspacePage.sectionAction = _sectionAction
ResultsWorkspacePage.sectionPlaneUuid = _sectionPlaneUuid


# --- Interactive section tool (P1/s5): the controller owned by the page (EOF seam).
_ResultsWorkspacePageConnectNoTool = ResultsWorkspacePage._connectSignalsSlots
_ResultsWorkspacePageDisposeNoTool = ResultsWorkspacePage.dispose


def _resultsWorkspacePageConnectWithTool(self):
    _ResultsWorkspacePageConnectNoTool(self)
    from foamflow.view.results.workspace.section_tool import SectionToolController
    self._sectionTool = SectionToolController(self)


def _resultsWorkspacePageDisposeWithTool(self):
    tool = getattr(self, '_sectionTool', None)
    if tool is not None:
        tool.dispose()   # gizmo, panel and observers go before the viewport does
    _ResultsWorkspacePageDisposeNoTool(self)


def _sectionTool(self):
    """The SectionToolController owned by this page (None before it is wired)."""
    return getattr(self, '_sectionTool', None)


ResultsWorkspacePage._connectSignalsSlots = _resultsWorkspacePageConnectWithTool
ResultsWorkspacePage.dispose = _resultsWorkspacePageDisposeWithTool
ResultsWorkspacePage.sectionTool = _sectionTool


# --- P3 VT-01: a new media item must not close the section tool (EOF seam).
# A sweep with Export animation announces its file; selecting that media item
# would move the tree selection off the plane and section_tool._onSelection
# would uncheck the tool.  While the tool is open the list is refreshed and the
# selection (the plane) is kept; the toast still names the new file.
_ResultsWorkspacePageMediaCreatedNoTool = ResultsWorkspacePage._mediaCreated


def _mediaCreatedKeepSection(self, path) -> None:
    tool = getattr(self, '_sectionTool', None)
    if tool is not None and tool.isActive():
        self._populate()
        self._mediaToast.notify(path)
        return
    _ResultsWorkspacePageMediaCreatedNoTool(self, path)


ResultsWorkspacePage._mediaCreated = _mediaCreatedKeepSection


# --- P3 VT-07 / VT-08: refused contour input is said, not stored (EOF seam).
def _checkedSpin():
    from foamflow.view.results.workspace.input_feedback import CheckedSpinBox
    return CheckedSpinBox()


def _checkCustomRangeFields(panel, graphic) -> None:
    """Min/Max must pass the Classic ColormapDialog._valid rule (finite numbers;
    Min < Max while the custom range is on).  Refused text is put back to the
    graphic's stored range, with the reason on the field, so nothing invalid is
    stored (Graphic.saveToCoreDB would refuse it silently)."""
    from foamflow.view.results.workspace.input_feedback import (checkedFloat, clearInvalid,
                                                                 markInvalid)
    fields = (panel._rangeMin, panel._rangeMax)
    previous = (str(getattr(graphic, 'customRangeMin', '0.0')),
                str(getattr(graphic, 'customRangeMax', '0.0')))
    values = [checkedFloat(f.text().strip() or '0.0') for f in fields]
    for field in fields:
        clearInvalid(field)
    if None in values:
        refused = [f for f, v in zip(fields, values) if v is None]
        message = panel.tr('Custom Range Min and Max must be numbers: '
                           'the range %s to %s is kept.') % previous
    elif panel._useRange.isChecked() and values[0] >= values[1]:
        refused = list(fields)
        message = panel.tr('Custom Range Max should be greater than Custom Range Min: '
                           'the range %s to %s is kept.') % previous
    else:
        return
    for field, text in zip(fields, previous):
        if field in refused and hasattr(field, 'setText'):
            field.setText(text)
        if field in refused:
            markInvalid(field, message)


_GraphicsObjectPanelContourUnchecked = GraphicsObjectPanel._onContourChanged


def _onContourChangedChecked(self, *args):
    graphic = getattr(self._ref, 'payload', None) if self._ref is not None else None
    if not self._loading and graphic is not None:
        _checkCustomRangeFields(self, graphic)
    _GraphicsObjectPanelContourUnchecked(self, *args)


GraphicsObjectPanel._onContourChanged = _onContourChangedChecked

# ---------------------------------------------------------------------------
# P4 surf: derived surfaces open the inline editor in every shell (they have
# no Classic dialog), and a surface can be duplicated from its context menu
# and the tree's duplicate glyph (SURF-16).  Appended, not moved (FF-H712).
_P4SurfAddSurface = ResultsWorkspacePage._addSurface
_P4SurfEditScaffold = ResultsWorkspacePage._editScaffold
_P4SurfOnContext = ResultsWorkspacePage._onContext


def _p4SurfAddSurface(self, kind: str):
    from foamflow.base.scaffold.derived_scaffold import isDerivedKind
    if isDerivedKind(kind):
        self._inlineSurfaceEditor(kind)
        return
    _P4SurfAddSurface(self, kind)


def _p4SurfEditScaffold(self, scaffold):
    from foamflow.base.scaffold.derived_scaffold import DerivedScaffold
    if isinstance(scaffold, DerivedScaffold):
        self._inlineSurfaceEditor(scaffold)
        return
    _P4SurfEditScaffold(self, scaffold)


def _p4SurfOnContext(self, ref, globalPos):
    if ref is not None and ref.category is ResultsCategory.SURFACES and ref.payload is not None:
        menu = self._surfaceContextMenu(ref.payload, ref)
        menu.exec(globalPos)
        return
    _P4SurfOnContext(self, ref, globalPos)


def _p4SurfContextMenu(self, scaffold, ref=None):
    menu = QMenu(self)
    if ref is not None:
        self._commonActions(menu, ref); _dropCommonDuplicate(self, menu)   # FA-A49-5: Show / Hide like every item menu
    menu.addAction(self.tr('Edit...'), lambda: self._editScaffold(scaffold)) \
        .setObjectName('results.surface.edit')
    menu.addAction(self.tr('Duplicate'), lambda: self._duplicateSurface(scaffold)) \
        .setObjectName('results.surface.duplicate')
    menu.addAction(self.tr('Delete'), lambda: self._deleteScaffold(scaffold)) \
        .setObjectName('results.surface.delete')
    from .quick_graphic import addSurfaceActions   # GH R4A T8: one-action graphics
    addSurfaceActions(menu, self, scaffold)
    return menu


def _p4SurfDuplicateSurface(self, scaffold):
    return self._startTask(self._duplicateSurfaceAsync(scaffold))


async def _p4SurfDuplicateSurfaceAsync(self, scaffold):
    from .surface_editor_derived import duplicateScaffold
    try:
        copy = await duplicateScaffold(scaffold)
    except Exception as exc:
        logger.exception('duplicate surface failed')
        QMessageBox.warning(self, self.tr('Duplicate surface'), str(exc))
        return None
    self._populate(selectUid=copy.uuid)
    return copy


ResultsWorkspacePage._addSurface = _p4SurfAddSurface
ResultsWorkspacePage._editScaffold = _p4SurfEditScaffold
ResultsWorkspacePage._onContext = _p4SurfOnContext
ResultsWorkspacePage._surfaceContextMenu = _p4SurfContextMenu
ResultsWorkspacePage._duplicateSurface = _p4SurfDuplicateSurface
ResultsWorkspacePage._duplicateSurfaceAsync = _p4SurfDuplicateSurfaceAsync


# --- R6-SCN-03: opening another Results page (Animations, Images, ...) must not close the
# section tool.  setActiveCategory clears the tree selection, which reaches the tool and the
# Section action as "selection left the plane"; a section-sweep animation is configured on the
# Animations page, so the tool has to survive the switch.  Only the programmatic clear made by a
# category switch is exempt: a user's selection of another object still closes the tool.
def _clearSelectionForCategory(self) -> None:
    self._switchingCategory = True
    try:
        self._tree.clearSelection()
    finally:
        self._switchingCategory = False


ResultsWorkspacePage._clearSelectionForCategory = _clearSelectionForCategory


def _fieldAbsentNote(page, graphic) -> str:
    """FA-A55-6: ' | <field> is not written at t = <time>' for the active
    graphic when its colour field exists at other times but not at the time it
    shows (drawn without values, legend 0..1); '' otherwise."""
    if graphic is None:
        return ''
    try:
        from foamflow.base.graphic.graphic_fields import fieldNotWritten
        from foamflow.services.results import result_files
        if not result_files.has_case():
            return ''
        time = str(getattr(graphic, 'time', '') or '')
        if not fieldNotWritten(getattr(graphic, 'field', None), result_files.case_root(), time,
                               getattr(graphic, 'region', '') or ''):
            return ''
        name = getattr(graphic, 'fieldDisplayName', '') or getattr(graphic.field, 'text', '')
        return page.tr(' | {0} is not written at t = {1}: shown without values').format(name, time)
    except Exception:   # noqa: BLE001 - the strip keeps its other facts
        logger.debug('workspace: field-at-time check failed', exc_info=True)
        return ''


# --- FA-A56-14 (append): a graphic edit that was not stored is told --------------------
def _graphicNotSaved(graphic, exc) -> None:
    logger.warning('workspace: graphic save failed', exc_info=True)
    from foamflow.view.results.graphics import results_notice
    name = getattr(graphic, 'name', '') or ''
    results_notice.notSaved(f'{name}: {exc}' if name else exc)


# --- FA-A70-5 / FA-A71-2 (append): a deleted or edited plot / surface takes its ----------
# function object along (project and system/controlDict), as the editors' own deletes do
def _deletePlotAndFunctionObject(page, plot) -> None:
    page._deletePlotDefinition(plot)
    from foamflow.base.plot import plot_builder
    try:
        from foamflow.services.results import result_files
        plot_builder.removeFunctionObject(result_files.case_root(), plot.name)
    except Exception as exc:   # noqa: BLE001 - told below
        logger.exception('workspace: the function object of plot %s was not removed', plot.name)
        QMessageBox.warning(page, page.tr('Delete Plot Definition'), page.tr(
            '"{0}" was deleted, but its function object is still in the case: {1}').format(
                plot.name, exc))


async def _removeScaffoldAndFunctionObject(page, scaffold) -> None:
    await ResultsObjectsService.remove_scaffold(scaffold)
    if ScaffoldsDB().findScaffold(scaffold.uuid) is None:
        _removeSurfaceFunctionObject(page, scaffold)


def _removeSurfaceFunctionObject(page, scaffold) -> None:
    from foamflow.view.results.workspace import surface_function_objects as sfo
    try:
        theStore = sfo.store()
        if not theStore.functionObject(scaffold.uuid) and not sfo._storedNames(scaffold.uuid):
            return
        if sfo.removeFunctionObject(scaffold.uuid, theStore=theStore):
            return
        error = page.tr('system/controlDict could not be written')
    except Exception as exc:   # noqa: BLE001 - told below
        logger.exception('workspace: the function object of surface %s was not removed',
                         scaffold.name)
        error = str(exc)
    QMessageBox.warning(page, page.tr('Delete surface'), page.tr(
        '"{0}" was deleted, but its function object is still in the case: {1}').format(
            scaffold.name, error))


def _refreshSurfaceFunctionObject(page, scaffold) -> None:
    from foamflow.view.results.workspace import surface_function_objects as sfo
    try:
        theStore = sfo.store()
        entry = theStore.functionObject(scaffold.uuid)
        if not entry:
            return
        sfo.addFunctionObject(scaffold, bool(entry.get('interpolate')), theStore=theStore,
                              options=entry.get('options') or None)
    except Exception as exc:   # noqa: BLE001 - told below
        logger.exception('workspace: the function object of surface %s was not refreshed',
                         scaffold.name)
        QMessageBox.warning(page, page.tr('Surface'), page.tr(
            '"{0}" was saved, but its function object still samples the earlier surface: '
            '{1}').format(scaffold.name, exc))


# ---------------------------------------------------------------------------
# App API (S6-unlisted part 1): the graphic property panel's value controls
# run as operations of the workspace family (foamflow/commands/workspace:
# workspace.graphic.{contour,vector,pathline,particle}.set). The slots read
# their fields into plain values; the rules (what is written on the graphic)
# and the save are the operation's. A panel built on its own (no page
# provider attached) keeps the bodies it had (``_on...ChangedLocal``).
# Appended at the end of the file: the defect register cites lines above.

class WorkspaceCommandHost:
    """The Results workspace page of one window, for the workspace operations."""

    def __init__(self, page: 'ResultsWorkspacePage'):
        self._page = page

    def _panel(self):
        host = getattr(self._page, '_propertyHost', None)
        return getattr(host, '_graphicObject', None)

    def alive(self) -> bool:
        try:
            import shiboken6
            return shiboken6.isValid(self._page) and not getattr(self._page, '_disposed', False)
        except Exception:  # noqa: BLE001 - not a Qt object: alive while referenced
            return not getattr(self._page, '_disposed', False)

    def owns(self, obj) -> bool:
        return obj is not None and obj is self._panel()

    def afterEdit(self, graphic, group) -> None:
        """A change made through the command layer: the panel follows when it
        shows that graphic (and is not the control that made it)."""
        panel = self._panel()
        if panel is None or getattr(panel, '_commandEditing', False) or panel._ref is None:
            return
        shown = getattr(panel._ref, 'payload', None)
        if shown is None or (shown is not graphic
                             and getattr(shown, 'uuid', None) != getattr(graphic, 'uuid', None)):
            return
        panel.bind(panel._ref)
        if group == 'particles':
            _applyParticleEdit(panel, graphic)


def _workspaceProvider(panel):
    """The page's provider when it owns ``panel`` and the panel shows a stored
    graphic (the operations act on GraphicsDB's graphics); else None."""
    from foamflow.commands.shell import host
    provider = host.attached('workspace')
    if provider is None or not provider.owns(panel):
        return None
    graphic = getattr(getattr(panel, '_ref', None), 'payload', None)
    try:
        from foamflow.base.graphic.graphics_db import GraphicsDB
        known = GraphicsDB().getVisualReports().get(getattr(graphic, 'uuid', None))
    except Exception:  # noqa: BLE001 - no project: the panel's own path
        known = None
    return provider if graphic is not None and known is graphic else None


def _viaWorkspace(panel, group, params, local):
    """Run the panel group's operation (the page's provider owns the panel),
    else ``local()``. A refused save is told, as ``_persistGraphic`` tells it."""
    from foamflow.commands.workspace import ops as workspaceOps
    if _workspaceProvider(panel) is None:
        return local()
    from foamflow.commands import execute
    panel._commandEditing = True
    try:
        res = execute(workspaceOps.OP_OF[group], params)
    finally:
        panel._commandEditing = False
    if res['ok']:
        return res['result']
    error = res['error']
    logger.debug('%s refused: %s', workspaceOps.OP_OF[group], error)
    if error.get('code') == 'persistence_failed':
        _graphicNotSaved(panel._ref.payload, error.get('message', ''))
    return None


def _editedGraphic(panel):
    if panel._loading or panel._ref is None:
        return None
    return panel._ref.payload


def _onContourChangedCommand(self, *args):
    graphic = _editedGraphic(self)
    if graphic is None or _workspaceProvider(self) is None:
        return GraphicsObjectPanel._onContourChangedLocal(self, *args)
    _checkCustomRangeFields(self, graphic)   # P3 VT-07: refused text is put back first
    scheme = self._colormap.currentData()
    params = {'graphic': str(graphic.uuid), 'levels': int(self._levels.value()),
              'mode': self._contourMode.currentData(), 'explicit_levels': self._explicitLevels.text(),
              'colormap': getattr(scheme, 'name', None), 'legend_title': self._legendTitle.text(),
              'legend_labels': int(self._legendLabels.value()), 'legend_format': self._legendFormat.text(),
              'legend_orientation': self._legendOrientation.currentData(),
              'manual_range': bool(self._useRange.isChecked()), 'range_min': self._rangeMin.text(),
              'range_max': self._rangeMax.text(), 'clip': bool(self._clip.isChecked())}
    return _viaWorkspace(self, 'contour', params, lambda: GraphicsObjectPanel._onContourChangedLocal(self, *args))


def _onVectorChangedCommand(self, *args):
    graphic = _editedGraphic(self)
    if graphic is None or _workspaceProvider(self) is None:
        return GraphicsObjectPanel._onVectorChangedLocal(self, *args)
    params = {'graphic': str(graphic.uuid), 'scale': self._vectorScale.text(),
              'style': self._vectorStyle.currentData(), 'max': int(self._vectorMax.value()),
              'sampling': self._vectorSampling.currentData(), 'stride': int(self._vectorStride.value()),
              'fixed_length': bool(self._vectorFixed.isChecked()), 'color_by': self._vectorColorBy.text(),
              'clamp_min': float(self._vectorClampMin.value()), 'clamp_max': float(self._vectorClampMax.value())}
    return _viaWorkspace(self, 'vectors', params, lambda: GraphicsObjectPanel._onVectorChangedLocal(self, *args))


def _onPathlineChangedCommand(self, *args):
    graphic = _editedGraphic(self)
    if graphic is None or _workspaceProvider(self) is None:
        return GraphicsObjectPanel._onPathlineChangedLocal(self, *args)
    style = self._lineStyle.currentData()
    params = {'graphic': str(graphic.uuid), 'step_size': self._stepSize.text(),
              'max_steps': int(self._maxSteps.value()), 'max_length': self._maxLength.text(),
              'accuracy': bool(self._accuracy.isChecked()), 'tolerance': self._tolerance.text(),
              'style': style, 'line_width': self._lineWidth.text(),
              'pattern': self._pathPattern.currentData(), 'arrows': bool(self._pathArrows.isChecked()),
              'arrow_spacing': int(self._pathArrowSpacing.value()), 'direction': self._direction.currentData()}
    out = _viaWorkspace(self, 'pathlines', params, lambda: GraphicsObjectPanel._onPathlineChangedLocal(self, *args))
    self._tolerance.setEnabled(self._accuracy.isChecked())   # the panel's own state
    self._labelPathlineUnits(graphic, style)
    return out


def _onParticleChangedCommand(self, *args):
    graphic = _editedGraphic(self)
    if graphic is None or _workspaceProvider(self) is None:
        return GraphicsObjectPanel._onParticleChangedLocal(self, *args)
    _applyParticleEdit(self, graphic)   # B-06: the view re-applies after this edit's save
    params = {'graphic': str(graphic.uuid), 'cloud': self._particleCloud.currentData() or '',
              'show': bool(self._showParticles.isChecked()), 'spheres': bool(self._particleSpheres.isChecked()),
              'tracks': bool(self._showTracks.isChecked()), 'size_by_d': bool(self._sizeByD.isChecked()),
              'size_scale': float(self._particleSizeScale.value()),
              'fixed_size': float(self._particleFixedSize.value()),
              'every_nth': int(self._particleEveryNth.value()), 'max_count': int(self._particleMaxCount.value()),
              'track_style': self._trackStyle.currentData(),
              'tube_radius': float(self._particleTubeRadius.value()),
              'history_length': int(self._historyLength.value())}
    return _viaWorkspace(self, 'particles', params, lambda: GraphicsObjectPanel._onParticleChangedLocal(self, *args))


for _slot, _new in (('_onContourChanged', _onContourChangedCommand),
                    ('_onVectorChanged', _onVectorChangedCommand),
                    ('_onPathlineChanged', _onPathlineChangedCommand),
                    ('_onParticleChanged', _onParticleChangedCommand)):
    setattr(GraphicsObjectPanel, _slot + 'Local', getattr(GraphicsObjectPanel, _slot))
    _new.__name__ = _slot
    _new.__qualname__ = 'GraphicsObjectPanel.' + _slot
    setattr(GraphicsObjectPanel, _slot, _new)
del _slot, _new

_ResultsWorkspacePageInitNoCommands = ResultsWorkspacePage.__init__
_ResultsWorkspacePageDisposeNoCommands = ResultsWorkspacePage.dispose


def _resultsWorkspacePageInitCommands(self, parent):  # (self, parent): the real signature
    _ResultsWorkspacePageInitNoCommands(self, parent)
    from foamflow.commands.shell import host
    self._workspaceCommandHost = WorkspaceCommandHost(self)
    host.attach('workspace', self._workspaceCommandHost)


def _resultsWorkspacePageDisposeCommands(self) -> None:
    provider = getattr(self, '_workspaceCommandHost', None)
    if provider is not None:
        from foamflow.commands.shell import host
        host.detach('workspace', provider)
    _ResultsWorkspacePageDisposeNoCommands(self)


_resultsWorkspacePageInitCommands.__name__ = '__init__'
_resultsWorkspacePageInitCommands.__qualname__ = 'ResultsWorkspacePage.__init__'
_resultsWorkspacePageInitCommands.__wrapped__ = _ResultsWorkspacePageInitNoCommands
ResultsWorkspacePage.__init__ = _resultsWorkspacePageInitCommands
_resultsWorkspacePageDisposeCommands.__name__ = 'dispose'
_resultsWorkspacePageDisposeCommands.__qualname__ = 'ResultsWorkspacePage.dispose'
_resultsWorkspacePageDisposeCommands.__wrapped__ = _ResultsWorkspacePageDisposeNoCommands
ResultsWorkspacePage.dispose = _resultsWorkspacePageDisposeCommands


# ---------------------------------------------------------------------------
# App API (S6-unlisted part 2a): the page's store-writing object actions run
# as operations of the workspace family (foamflow/commands/workspace/page_ops:
# workspace.scene.*, display_state.*, plot.*, report.*, media.*,
# graphic.delete; a surface delete runs results.surfaces.remove). The window
# keeps its dialogs (a name, a yes) and its messages; the rules and the
# writes are the operations'. The page follows a change made by value
# (``afterChange``). A page whose provider is not attached keeps the bodies
# it had (``...Local``). Appended at the end: the register cites lines above.

def _workspaceHostActiveGraphics(self) -> dict:
    page = self._page
    uids = page._viewport.activeGraphicUids()
    camera = page._viewport.serializeCamera() if uids else None
    return {'graphics': [str(u) for u in uids], 'camera_json': json.dumps(camera) if camera else ''}


def _workspaceHostAfterChange(self, what, **info) -> None:
    """A change of the workspace objects: the tree and panels follow, as the
    window's own slots refreshed them."""
    from uuid import UUID as _UUID
    page = self._page
    if what == 'scene_member':
        scene, index, member = _UUID(info['scene']), info['index'], info['member']
        for ref in page._tree.refs(ResultsCategory.SCENES):
            payload = ref.payload
            if isinstance(payload, Scene) and payload.uuid == scene and 0 <= index < len(payload.members):
                payload.members[index].visible = member['visible']
                payload.members[index].opacity = member['opacity']
                page._tree.updateObject(ref)
        panel = getattr(page._propertyHost, '_scene', None)
        shown = getattr(getattr(panel, '_ref', None), 'payload', None)
        if (panel is not None and not getattr(page, '_workspaceCommandBusy', False)
                and isinstance(shown, Scene) and shown.uuid == scene and 0 <= index < len(shown.members)):
            shown.members[index].visible = member['visible']
            shown.members[index].opacity = member['opacity']
            panel.bind(panel._ref)
        return
    if what == 'graphic_deleted':
        if not page._viewportKeepsAfterDelete(info['graphic']):   # AH RV P2-03: overlays leave
            page._viewport.clear()
        page._populate()
        return
    select = info.get('select')
    if select:
        page._populate(selectUid=_UUID(str(select)))
    else:
        page._populate()


WorkspaceCommandHost.activeGraphics = _workspaceHostActiveGraphics
WorkspaceCommandHost.afterChange = _workspaceHostAfterChange


def _pageCommands(page) -> bool:
    """The page's own provider is the attached one and a project is open
    (else: the old bodies, which act on the managers without asking whether a
    project is open, as before the operations)."""
    from foamflow.commands.shell import host
    from foamflow.coredb import coredb
    provider = getattr(page, '_workspaceCommandHost', None)
    return provider is not None and host.attached('workspace') is provider and coredb.loaded()


def _runWorkspace(page, opId, params, title=None):
    """Run an operation for a window control; a refusal is shown under
    ``title`` (the window's own message text), else logged. Result or None."""
    from foamflow.commands import execute
    page._workspaceCommandBusy = True
    try:
        res = execute(opId, params)
    finally:
        page._workspaceCommandBusy = False
    if res['ok']:
        return res['result']
    logger.warning('workspace: %s refused: %s', opId, res['error'])
    if title is not None:
        _refusalBox(page, title, res['error'].get('message', ''))      # FF-0255: shown, never blocks
    return None


async def _runWorkspaceAsync(page, opId, params, title=None):
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    try:
        return await session().call_async(opId, params)
    except CommandError as exc:
        logger.warning('workspace: %s refused: %s', opId, exc)
        if title is not None:
            _refusalBox(page, title, str(exc))      # FF-0255: shown, never blocks
        return None


def _addGraphicToSceneCommand(self, ownerUid):
    if not _pageCommands(self):
        return ResultsWorkspacePage._addGraphicToSceneLocal(self, ownerUid)
    scenes = ResultsWorkspaceStateManager.scenes()
    if not scenes:
        name, ok = QInputDialog.getText(
            self, self.tr('Add To Scene'), self.tr('Scene name:'), text=self.tr('scene-1'))
        if not ok or not name.strip():
            return
        _runWorkspace(self, 'workspace.scene.add_graphic', {'graphic': str(ownerUid), 'name': name.strip()},
                      self.tr('Add To Scene'))
        return
    labels = [scene.name for scene in scenes]
    label, ok = QInputDialog.getItem(self, self.tr('Add To Scene'), self.tr('Scene:'), labels, 0, False)
    if not ok or not label:
        return
    scene = scenes[labels.index(label)]
    _runWorkspace(self, 'workspace.scene.add_graphic', {'graphic': str(ownerUid), 'scene': str(scene.uuid)},
                  self.tr('Add To Scene'))


def _cameraForCommand(self) -> str:
    """The window's camera as JSON text (the read may fail: the window then
    shows that failure under the action's title, as before)."""
    camera = self._viewport.serializeCamera()
    return json.dumps(camera) if camera else ''


def _saveActiveWindowAsSceneCommand(self):
    if not _pageCommands(self):
        return ResultsWorkspacePage._saveActiveWindowAsSceneLocal(self)
    uids = self._activeGraphicUidsOrWarn()
    if not uids:
        return
    name, ok = QInputDialog.getText(self, self.tr('Save Scene'), self.tr('Scene name:'), text=self.tr('scene-1'))
    if not ok or not name.strip():
        return
    try:
        camera = _cameraForCommand(self)
    except Exception as exc:
        logger.exception('workspace: failed to save scene')
        QMessageBox.warning(self, self.tr('Save Scene'), str(exc))
        return
    _runWorkspace(self, 'workspace.scene.save', {'name': name.strip(), 'graphics': [str(u) for u in uids],
                                                 'camera_json': camera}, self.tr('Save Scene'))


def _saveCurrentDisplayStateCommand(self):
    if not _pageCommands(self):
        return ResultsWorkspacePage._saveCurrentDisplayStateLocal(self)
    uids = self._activeGraphicUidsOrWarn()
    if not uids:
        return
    name, ok = QInputDialog.getText(self, self.tr('Save Display State'), self.tr('Display state name:'),
                                    text=self.tr('display-state-1'))
    if not ok or not name.strip():
        return
    try:
        camera = _cameraForCommand(self)
    except Exception as exc:
        logger.exception('workspace: failed to save display state')
        QMessageBox.warning(self, self.tr('Save Display State'), str(exc))
        return
    _runWorkspace(self, 'workspace.display_state.save', {'name': name.strip(), 'graphics': [str(u) for u in uids],
                                                         'camera_json': camera}, self.tr('Save Display State'))


def _updateRefCommand(self, ref):
    if not _pageCommands(self):
        return ResultsWorkspacePage._updateRefLocal(self, ref)
    if ref.category is ResultsCategory.SCENES and isinstance(ref.payload, Scene):
        # the Scene panel changed the shown scene's members: each changed
        # member is written (an unchanged scene is written once, as before)
        scene = ref.payload
        stored = next((s for s in ResultsWorkspaceStateManager.scenes() if s.uuid == scene.uuid), None)
        calls = []
        for index, member in enumerate(scene.members):
            old = stored.members[index] if stored is not None and index < len(stored.members) else None
            change = {}
            if old is None or bool(old.visible) != bool(member.visible):
                change['visible'] = bool(member.visible)
            if old is None or float(old.opacity) != float(member.opacity):
                change['opacity'] = float(member.opacity)
            if change:
                calls.append(dict(change, index=index))
        if not calls and scene.members:
            calls = [{'index': 0}]
        for call in calls:
            if _runWorkspace(self, 'workspace.scene.member.set', dict(call, scene=str(scene.uuid)),
                             self.tr('Update Scene')) is None:
                return
        self._tree.updateObject(ref)
        return
    if ref.category is not ResultsCategory.DISPLAY_STATES or not isinstance(ref.payload, DisplayState):
        return
    uids = self._activeGraphicUidsOrWarn()
    if not uids:
        return
    try:
        camera = _cameraForCommand(self)
    except Exception as exc:
        logger.exception('workspace: failed to update display state')
        QMessageBox.warning(self, self.tr('Update Display State'), str(exc))
        return
    _runWorkspace(self, 'workspace.display_state.update',
                  {'display_state': str(ref.payload.uuid), 'graphics': [str(u) for u in uids],
                   'camera_json': camera}, self.tr('Update Display State'))


def _deleteSceneCommand(self, scene):
    if not _pageCommands(self):
        return ResultsWorkspacePage._deleteSceneLocal(self, scene)
    if not self._confirmDelete(self.tr('Delete scene'), scene.name):
        return
    _runWorkspace(self, 'workspace.scene.delete', {'scene': str(scene.uuid), 'confirm': True})


def _deleteDisplayStateCommand(self, displayState):
    if not _pageCommands(self):
        return ResultsWorkspacePage._deleteDisplayStateLocal(self, displayState)
    if not self._confirmDelete(self.tr('Delete display state'), displayState.name):
        return
    _runWorkspace(self, 'workspace.display_state.delete',
                  {'display_state': str(displayState.uuid), 'confirm': True})


def _newPlotDefinitionCommand(self, kind):
    if not _pageCommands(self):
        return ResultsWorkspacePage._newPlotDefinitionLocal(self, kind)
    defaultName = PlotDefinitionManager.newName(kind)
    name, ok = QInputDialog.getText(self, self.tr('New Plot Definition'), self.tr('Plot name:'), text=defaultName)
    if not ok or not name.strip():
        return
    _runWorkspace(self, 'workspace.plot.new', {'name': name.strip(), 'kind': kind}, self.tr('New Plot Definition'))


def _newReportDefinitionCommand(self, kind):
    if not _pageCommands(self):
        return ResultsWorkspacePage._newReportDefinitionLocal(self, kind)
    from foamflow.base.report.report import ReportManager
    defaultName = ReportManager.newDefinitionName(kind)
    name, ok = QInputDialog.getText(self, self.tr('New Report Definition'), self.tr('Report name:'),
                                    text=defaultName)
    if not ok or not name.strip():
        return
    _runWorkspace(self, 'workspace.report.new', {'name': name.strip(), 'kind': kind},
                  self.tr('New Report Definition'))


def _deleteReportCommand(self, report):
    if not _pageCommands(self):
        return ResultsWorkspacePage._deleteReportLocal(self, report)
    # no question here today: the menu choice is the window's yes
    _runWorkspace(self, 'workspace.report.delete', {'report': str(report.uuid), 'confirm': True},
                  self.tr('Delete Report'))


def _renameMediaCommand(self, entry):
    if not _pageCommands(self):
        return ResultsWorkspacePage._renameMediaLocal(self, entry)
    name, ok = QInputDialog.getText(self, self.tr('Rename Media'), self.tr('File name:'), text=entry.path.name)
    if not ok or not name.strip() or name.strip() == entry.path.name:
        return
    _runWorkspace(self, 'workspace.media.rename', {'media': str(entry.uid), 'name': name.strip()},
                  self.tr('Rename Media'))


def _deleteMediaCommand(self, entry):
    if not _pageCommands(self):
        return ResultsWorkspacePage._deleteMediaLocal(self, entry)
    if QMessageBox.question(self, self.tr('Delete Media'),
                            self.tr('Permanently delete "{0}"?').format(entry.path.name)) \
            != QMessageBox.StandardButton.Yes:
        return
    _runWorkspace(self, 'workspace.media.delete', {'media': str(entry.uid), 'confirm': True},
                  self.tr('Delete Media'))


async def _deleteGraphicCommandBody(self, ownerUid):
    graphic = self._resolveGraphic(ownerUid)
    if graphic is None:
        return
    if QMessageBox.question(self, self.tr('Delete graphic'), self.tr('Remove "{0}"?').format(graphic.name)) \
            != QMessageBox.StandardButton.Yes:
        return
    await _runWorkspaceAsync(self, 'workspace.graphic.delete', {'graphic': str(graphic.uuid), 'confirm': True})


async def _deleteScaffoldCommandBody(self, scaffold):
    db = ScaffoldsDB()
    if db.findScaffold(scaffold.uuid) is None:   # GFX-019: already gone
        self._populate()
        return
    references = db.scaffoldReferences(scaffold.uuid)   # graphics AND saved reports
    if references:
        QMessageBox.warning(self, self.tr('Delete surface'), self._surfaceInUseText(references))
        return
    if QMessageBox.question(self, self.tr('Delete surface'), self.tr('Remove "{0}"?').format(scaffold.name)) \
            != QMessageBox.StandardButton.Yes:
        return
    removed = await _runWorkspaceAsync(self, 'results.surfaces.remove', {'id': str(scaffold.uuid), 'confirm': True})
    if removed is not None and not removed.get('present'):
        _removeSurfaceFunctionObjectCommand(self, scaffold)
    self._populate()


def _removeSurfaceFunctionObjectCommand(page, scaffold) -> None:
    """FA-A71-2 through results.surfaces.function_object_remove: nothing held
    is silent; a case file not written is told, as before."""
    from foamflow.view.results.workspace import surface_function_objects as sfo
    error = None
    try:
        theStore = sfo.store()
        held = theStore.functionObject(scaffold.uuid) or sfo._storedNames(scaffold.uuid)
    except Exception as exc:   # noqa: BLE001 - told below
        held, error = None, str(exc)
    if held:
        from foamflow.commands import execute
        res = execute('results.surfaces.function_object_remove', {'id': str(scaffold.uuid)})
        if res['ok'] and res['result']:
            return
        error = (page.tr('system/controlDict could not be written') if res['ok']
                 else res['error'].get('message', ''))
    if error is None:
        return
    QMessageBox.warning(page, page.tr('Delete surface'), page.tr(
        '"{0}" was deleted, but its function object is still in the case: {1}').format(scaffold.name, error))


_deleteGraphicAsyncLocal = ResultsWorkspacePage._deleteGraphic.__wrapped__
_deleteScaffoldAsyncLocal = ResultsWorkspacePage._deleteScaffold.__wrapped__


async def _deleteGraphicCommand(self, ownerUid):
    if not _pageCommands(self):
        return await _deleteGraphicAsyncLocal(self, ownerUid)
    return await _deleteGraphicCommandBody(self, ownerUid)


async def _deleteScaffoldCommand(self, scaffold):
    if not _pageCommands(self):
        return await _deleteScaffoldAsyncLocal(self, scaffold)
    return await _deleteScaffoldCommandBody(self, scaffold)


for _slot, _new in (('_addGraphicToScene', _addGraphicToSceneCommand),
                    ('_saveActiveWindowAsScene', _saveActiveWindowAsSceneCommand),
                    ('_saveCurrentDisplayState', _saveCurrentDisplayStateCommand),
                    ('_updateRef', _updateRefCommand),
                    ('_deleteScene', _deleteSceneCommand),
                    ('_deleteDisplayState', _deleteDisplayStateCommand),
                    ('_newPlotDefinition', _newPlotDefinitionCommand),
                    ('_newReportDefinition', _newReportDefinitionCommand),
                    ('_deleteReport', _deleteReportCommand),
                    ('_renameMedia', _renameMediaCommand),
                    ('_deleteMedia', _deleteMediaCommand),
                    ('_deleteGraphic', _deleteGraphicCommand),
                    ('_deleteScaffold', _deleteScaffoldCommand)):
    setattr(ResultsWorkspacePage, _slot + 'Local', getattr(ResultsWorkspacePage, _slot))
    _new.__name__ = _slot
    _new.__qualname__ = 'ResultsWorkspacePage.' + _slot
    if _slot in ('_deleteGraphic', '_deleteScaffold'):
        _new = qasync.asyncSlot()(_new)
    setattr(ResultsWorkspacePage, _slot, _new)
del _slot, _new

_duplicateFunctionObjectReportLocal = _duplicateFunctionObjectReport
_deletePlotAndFunctionObjectLocal = _deletePlotAndFunctionObject


def _duplicateFunctionObjectReportCommand(page, report):
    """Copy a saved FO report under a new name: workspace.report.duplicate."""
    if not _pageCommands(page):
        return _duplicateFunctionObjectReportLocal(page, report)
    out = _runWorkspace(page, 'workspace.report.duplicate', {'report': str(report.uuid)},
                        page.tr('Duplicate Report'))
    if out is None:
        return None
    from foamflow.base.report.report import ReportManager
    return next((r for r in ReportManager.getFunctionObjectReports() if str(r.uuid) == out['report']), None)


def _deletePlotAndFunctionObjectCommand(page, plot) -> None:
    """Delete Plot Definition with its function object (workspace.plot.delete).
    A declined delete still removes the function object, as before (D-S6B-5)."""
    if not _pageCommands(page):
        return _deletePlotAndFunctionObjectLocal(page, plot)
    if page._confirmDelete(page.tr('Delete plot definition'), plot.name):
        out = _runWorkspace(page, 'workspace.plot.delete', {'plot': str(plot.uuid), 'confirm': True})
        error = out.get('function_object_error') if out is not None else None
    else:
        out = _runWorkspace(page, 'workspace.plot.function_object.remove', {'name': plot.name})
        error = out.get('error') if out is not None else None
    if error:
        logger.error('workspace: the function object of plot %s was not removed: %s', plot.name, error)
        QMessageBox.warning(page, page.tr('Delete Plot Definition'), page.tr(
            '"{0}" was deleted, but its function object is still in the case: {1}').format(plot.name, error))


_duplicateFunctionObjectReportCommand.__name__ = '_duplicateFunctionObjectReport'
_deletePlotAndFunctionObjectCommand.__name__ = '_deletePlotAndFunctionObject'
_duplicateFunctionObjectReport = _duplicateFunctionObjectReportCommand
_deletePlotAndFunctionObject = _deletePlotAndFunctionObjectCommand


# ---------------------------------------------------------------------------
# App API (S6-unlisted part 2b-1): the page's window actions run as operations
# of the workspace family (foamflow/commands/workspace/window_ops.py:
# workspace.object.open / .edit, graphic.settings.open, graphic.add_to_window,
# graphic.new, surface.new, tool.open, recording.toggle,
# application_docks.toggle, refresh, media.show_in_folder, page.state); the
# view-setting menu's items and Fit run the viewport family's operations.
# The provider methods call the slots' old bodies (``...Local``); a slot
# called while an operation runs (a body calling another slot) keeps its body.
# Appended at the end: the register cites lines above.

def _windowRefKey(ref):
    """(category, id) of a tree row: the object uuid, or the kind of a tool row."""
    if ref is None or not isinstance(getattr(ref, 'category', None), ResultsCategory):
        return None
    if ref.category is ResultsCategory.GRAPHICS:
        return (ref.category.value, str(ref.owner_uid)) if ref.owner_uid is not None else None
    if ref.payload is None:
        return (ref.category.value, ref.kind) if ref.kind else None
    return (ref.category.value, str(ref.uid))


class _WindowOp:
    """The page runs one of its window operations: its slots keep their bodies."""

    def __init__(self, page):
        self._page = page

    def __enter__(self):
        self._page._windowOpDepth = getattr(self._page, '_windowOpDepth', 0) + 1
        return self._page

    def __exit__(self, *exc):
        self._page._windowOpDepth -= 1
        return False


def _notFound(what, key):
    from foamflow.commands.errors import NotFound
    return NotFound(f'no {what} {key!r} in the Results workspace', id=str(key))


def _hostRef(self, category, id):
    """The row the window control acted on (when it is the one named), else the tree's."""
    page = self._page
    pending = getattr(page, '_windowArg', None)
    if _windowRefKey(pending) == (category, id):
        return pending
    for ref in page._tree.refs(ResultsCategory(category)):
        if _windowRefKey(ref) == (category, id):
            return ref
    raise _notFound(category, id)


def _hostPending(self, key):
    """The object the window control passed (a scaffold, a media entry) when it is ``key``."""
    pending = getattr(self._page, '_windowArg', None)
    if isinstance(pending, ResultsObjectRef):   # Edit Surface... passes the tree row: its scaffold
        pending = pending.payload
    return pending if pending is not None and str(getattr(pending, 'uuid', getattr(pending, 'uid', ''))) == key \
        else None


def _refSummary(ref) -> dict:
    category, id_ = _windowRefKey(ref)
    return {'category': category, 'id': id_, 'kind': ref.kind, 'title': ref.title}


def _hostOpenObject(self, category, id) -> dict:
    ref = self._hostRef(category, id)
    with _WindowOp(self._page) as page:
        ResultsWorkspacePage._openLocal(page, ref)
    return _refSummary(ref)


def _hostEditObject(self, category, id) -> dict:
    page = self._page
    if category == 'graphics':
        graphic = page._resolveGraphic(_uuidOrNotFound(id, 'graphic'))
        if graphic is None:
            raise _notFound('graphic', id)
        with _WindowOp(page):
            ResultsWorkspacePage._editGraphicLocal(page, graphic.uuid)
        return {'category': category, 'id': id, 'kind': 'graphic', 'title': graphic.name}
    scaffold = self._hostPending(id) or ScaffoldsDB().findScaffold(_uuidOrNotFound(id, 'surface'))
    if scaffold is None:
        raise _notFound('surface', id)
    with _WindowOp(page):
        ResultsWorkspacePage._editScaffoldLocal(page, scaffold)
    return {'category': category, 'id': id, 'kind': 'surface', 'title': getattr(scaffold, 'name', '')}


def _uuidOrNotFound(id, what):
    from uuid import UUID as _UUID
    try:
        return _UUID(str(id))
    except ValueError:
        raise _notFound(what, id) from None


def _hostOpenGraphicSettings(self, graphic) -> dict:
    ref = self._hostRef('graphics', graphic)
    page = self._page
    with _WindowOp(page):
        ResultsWorkspacePage._openAdvancedGraphicSettingsLocal(page, ref)
    return {'graphic': graphic, 'kind': ref.kind}


def _hostAddGraphicToWindow(self, graphic) -> dict:
    page = self._page
    found = page._resolveGraphic(_uuidOrNotFound(graphic, 'graphic'))
    if found is None:
        raise _notFound('graphic', graphic)
    from types import SimpleNamespace
    with _WindowOp(page):
        ResultsWorkspacePage._addToActiveWindowLocal(page, SimpleNamespace(owner_uid=found.uuid))
    return {'graphic': graphic, 'shown': [str(u) for u in page._viewport.activeGraphicUids()]}


def _hostNewGraphic(self, preset) -> dict:
    with _WindowOp(self._page) as page:
        ResultsWorkspacePage._queueNewGraphicLocal(page, preset)
    return {'preset': preset, 'started': True}


def _hostNewSurface(self, kind) -> dict:
    with _WindowOp(self._page) as page:
        ResultsWorkspacePage._addSurfaceLocal(page, kind)
    return {'kind': kind, 'opened': True}


def _hostOpenTool(self, tool) -> dict:
    with _WindowOp(self._page) as page:
        if tool == 'scene_tools':
            ResultsWorkspacePage._openSceneToolsLocal(page)
        else:
            ResultsWorkspacePage._openAnimationToolsLocal(page)
    return {'tool': tool, 'opened': True}


def _recording(page) -> bool:
    view = page._viewport.currentView()
    controller = getattr(view, '_videoController', None) if view is not None else None
    return bool(getattr(controller, 'recording', False))


def _hostToggleRecording(self) -> dict:
    with _WindowOp(self._page) as page:
        ResultsWorkspacePage._toggleRecordingLocal(page)
    return {'recording': _recording(self._page)}


def _hostToggleApplicationDocks(self) -> dict:
    with _WindowOp(self._page) as page:
        ResultsWorkspacePage._toggleApplicationDocksLocal(page)
    text = self._page._applicationDocksButton.text()
    return {'visible': text == self._page.tr('Hide Console / Monitor'), 'text': text}


def _hostRefresh(self) -> dict:
    page = self._page
    with _WindowOp(page):
        page._populate()
    return {'objects': len(page._tree.refs())}


def _hostShowMediaInFolder(self, media) -> dict:
    page = self._page
    entry = self._hostPending(media)
    if entry is None:
        from foamflow.services.results.media_service import MediaService
        entry = next((e for e in MediaService().entries() if str(e.uid) == media), None)
    if entry is None:
        raise _notFound('media file', media)
    with _WindowOp(page):
        ResultsWorkspacePage._showMediaInFolderLocal(page, entry)
    return {'media': media, 'folder': str(entry.path.parent)}


def _hostPageState(self) -> dict:
    page = self._page
    vp = page._viewport
    category = page.activeCategory()
    key = _windowRefKey(page._tree.selectedRef())
    selected = {'category': key[0], 'id': key[1]} if key else None
    action = getattr(page, '_sectionAction', None)
    toast = getattr(page, '_mediaToast', None)
    return {
        'category': category.value if category is not None else None,
        'selected': selected,
        'filter': page._treeFilter.text(),
        'shown_graphic': str(vp.currentGraphicUid) if vp.currentGraphicUid else None,
        'graphics': [str(u) for u in vp.activeGraphicUids()],
        'recording': _recording(page),
        'application_docks': page._applicationDocksButton.text() == page.tr('Hide Console / Monitor'),
        'status': page._statusStrip.text(),
        'section': {'enabled': bool(action.isEnabled()), 'on': bool(action.isChecked())} if action else None,
        'toast': ({'shown': bool(toast.isVisible()), 'file': str(toast._path) if toast._path else None}
                  if toast is not None else None),
    }


for _name, _fn in (('_hostRef', _hostRef), ('_hostPending', _hostPending), ('openObject', _hostOpenObject),
                   ('editObject', _hostEditObject), ('openGraphicSettings', _hostOpenGraphicSettings),
                   ('addGraphicToWindow', _hostAddGraphicToWindow), ('newGraphic', _hostNewGraphic),
                   ('newSurface', _hostNewSurface), ('openTool', _hostOpenTool),
                   ('toggleRecording', _hostToggleRecording),
                   ('toggleApplicationDocks', _hostToggleApplicationDocks), ('refresh', _hostRefresh),
                   ('showMediaInFolder', _hostShowMediaInFolder), ('pageState', _hostPageState)):
    setattr(WorkspaceCommandHost, _name, _fn)
del _name, _fn


def _routeWindowSlot(slot, opId, params):
    """``slot`` runs ``opId`` with ``params(page, *args)`` (None: not addressable,
    the old body runs); its old body stays as ``slot + 'Local'``."""
    local = getattr(ResultsWorkspacePage, slot)
    import inspect
    sig = inspect.signature(local).parameters.values()
    width = None if any(p.kind is p.VAR_POSITIONAL for p in sig) else         sum(p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) for p in sig) - 1

    def routed(self, *args, **kwargs):
        if width is not None:   # a signal's extra argument (clicked's checked) is dropped, as Qt did
            args = args[:width]
        if not _pageCommands(self) or getattr(self, '_windowOpDepth', 0):
            return local(self, *args, **kwargs)
        values = params(self, *args, **kwargs)
        if values is None:
            return local(self, *args, **kwargs)
        self._windowArg = args[0] if args else None
        try:
            _runWorkspace(self, opId, values)
        finally:
            self._windowArg = None
        return None
    routed.__name__ = slot
    routed.__qualname__ = 'ResultsWorkspacePage.' + slot
    routed.__wrapped__ = local
    setattr(ResultsWorkspacePage, slot + 'Local', local)
    setattr(ResultsWorkspacePage, slot, routed)


def _refParams(self, ref, *_a, **_k):
    key = _windowRefKey(ref)
    return {'category': key[0], 'id': key[1]} if key else None


def _editRefParams(self, ref, *_a, **_k):
    key = _windowRefKey(ref)
    return {'category': key[0], 'id': key[1]} if key and key[0] in ('graphics', 'surfaces') else None


def _kindRowParams(category, kinds):
    def params(self, kind, definition=None, *_a, **_k):
        return {'category': category, 'id': kind} if definition is None and kind in kinds else None
    return params


def _graphicParams(self, ref, *_a, **_k):
    owner = getattr(ref, 'owner_uid', None)
    return {'graphic': str(owner)} if owner is not None else None


def _choice(name, choices):
    def params(self, value=None, *_a, **_k):
        return {name: value} if value in choices else None
    return params


def _install2b1():
    from foamflow.commands.workspace import window_ops as W
    _routeWindowSlot('_open', 'workspace.object.open', _refParams)
    _routeWindowSlot('_editRef', 'workspace.object.edit', _editRefParams)
    _routeWindowSlot('_editGraphic', 'workspace.object.edit',
                     lambda self, ownerUid, *a, **k: {'category': 'graphics', 'id': str(ownerUid)})
    _routeWindowSlot('_editScaffold', 'workspace.object.edit',
                     lambda self, scaffold, *a, **k: ({'category': 'surfaces', 'id': str(scaffold.uuid)}
                                                      if getattr(scaffold, 'uuid', None) is not None else None))
    _routeWindowSlot('_openAdvancedGraphicSettings', 'workspace.graphic.settings.open', _graphicParams)
    _routeWindowSlot('_addToActiveWindow', 'workspace.graphic.add_to_window', _graphicParams)
    _routeWindowSlot('_queueNewGraphic', 'workspace.graphic.new', _choice('preset', W.GRAPHIC_PRESETS))
    _routeWindowSlot('_addSurface', 'workspace.surface.new', _choice('kind', W.SURFACE_KINDS))
    _routeWindowSlot('_openSceneTools', 'workspace.tool.open', lambda self, *a, **k: {'tool': 'scene_tools'})
    _routeWindowSlot('_openAnimationTools', 'workspace.tool.open',
                     lambda self, *a, **k: {'tool': 'animation_tools'})
    _routeWindowSlot('_openAnimationTool', 'workspace.object.open',
                     _kindRowParams('animations', tuple(k for _t, k in _ANIMATION_TYPES)))
    _routeWindowSlot('_openReport', 'workspace.object.open',
                     _kindRowParams('reports', tuple(k for _t, k in _REPORT_TYPES)))
    _routeWindowSlot('_toggleRecording', 'workspace.recording.toggle', lambda self, *a, **k: {})
    _routeWindowSlot('_toggleApplicationDocks', 'workspace.application_docks.toggle', lambda self, *a, **k: {})
    _routeWindowSlot('_showMediaInFolder', 'workspace.media.show_in_folder',
                     lambda self, entry, *a, **k: ({'media': str(entry.uid)}
                                                   if getattr(entry, 'uid', None) is not None else None))


_install2b1()


def _viaViewport(page, opId, params, local):
    """A view-setting item or Fit: the viewport family's operation when the page's
    Results canvas is the live viewport provider's, else the old call."""
    from foamflow.commands.shell import host
    return host.via('viewport', opId, params, local, owner=page._viewport, log=logger)


def _viaGraphicCanvas(page, view, opId, params, local):
    """The viewport operations that act on the shown graphic's canvas refuse a
    canvas without one; there the old call runs, as today."""
    if getattr(view, '_graphic', None) is None:
        return local()
    return _viaViewport(page, opId, params, local)


_FitViewLocal = ResultsWorkspacePage._fitView


def _fitViewCommand(self):
    if not _pageCommands(self):
        return _FitViewLocal(self)
    return _viaViewport(self, 'viewport.camera.fit', {}, lambda: _FitViewLocal(self))


_fitViewCommand.__name__ = '_fitView'
_fitViewCommand.__qualname__ = 'ResultsWorkspacePage._fitView'
_fitViewCommand.__wrapped__ = _FitViewLocal
ResultsWorkspacePage._fitViewLocal = _FitViewLocal
ResultsWorkspacePage._fitView = _fitViewCommand
_OpenViewSettingToolLocal = ResultsWorkspacePage._openViewSettingTool


def _openViewSettingToolCommand(self, kind):
    """E-09 view-setting tools; the menu items run the viewport operations
    (standard views, Fit, background preset, log-scale colour map). Save View /
    Restore View ask their name in the canvas's own dialogs; Import ParaView
    Colormap opens the canvas's file dialog."""
    if not _pageCommands(self):
        return _OpenViewSettingToolLocal(self, kind)
    view = self._currentViewOrWarn()
    if view is None:
        return
    direct = {'lights': '_openLightsDialog', 'annotations': '_openAnnotationsDialog'}
    if kind in direct and hasattr(view, direct[kind]):
        getattr(view, direct[kind])()
        return
    menu = QMenu(self)
    if kind == 'views' and hasattr(view, '_setStandardView'):
        for key in ('+x', '-x', '+y', '-y', '+z', '-z', 'iso'):
            menu.addAction(key.upper(), lambda _c=False, k=key: _viaGraphicCanvas(
                self, view, 'viewport.camera.standard_view', {'view': k}, lambda: view._setStandardView(k)))
        inner = getattr(view, '_view', None)
        if hasattr(inner, 'fitCamera'):
            menu.addSeparator()
            menu.addAction(self.tr('Fit'), lambda _c=False: _viaViewport(
                self, 'viewport.camera.fit', {}, inner.fitCamera))
        if hasattr(view, '_saveNamedView'):
            menu.addSeparator()
            menu.addAction(self.tr('Save View...'), view._saveNamedView)
            menu.addAction(self.tr('Restore View...'), view._restoreNamedView)
    elif kind == 'background' and hasattr(view, '_setBackground'):
        from foamflow.view.results.graphics import scene_tools
        for label, preset in ((self.tr('Default'), 'default'),
                              (self.tr('White paper'), 'white-paper')):
            menu.addAction(label, lambda _c=False, pr=preset: _viaGraphicCanvas(
                self, view, 'viewport.background.preset.set', {'preset': pr, 'clear_custom_colours': True},
                lambda: scene_tools.setBackgroundStyle(view, pr)))
    elif kind == 'colormap' and hasattr(view, '_importColormap'):
        menu.addAction(self.tr('Import ParaView Colour Map (.json)...'), view._importColormap)
        graphic = getattr(view, '_graphic', None)
        if graphic is not None and hasattr(view, '_toggleLogColormap'):
            from foamflow.base.graphic import props_xml
            log = menu.addAction(self.tr('Log-scale Colour Map'))
            log.setCheckable(True)
            log.setChecked(props_xml.getBool(
                getattr(graphic, 'renderOptions', {}) or {}, 'colormap.log'))
            log.toggled.connect(lambda on: _viaGraphicCanvas(
                self, view, 'viewport.colormap.log.set', {'on': bool(on)}, lambda: view._toggleLogColormap(on)))
    if menu.actions():
        from PySide6.QtGui import QCursor
        menu.exec(QCursor.pos())
    elif hasattr(view, 'openSceneMenu'):
        view.openSceneMenu()


_openViewSettingToolCommand.__name__ = '_openViewSettingTool'
_openViewSettingToolCommand.__qualname__ = 'ResultsWorkspacePage._openViewSettingTool'
_openViewSettingToolCommand.__wrapped__ = _OpenViewSettingToolLocal
ResultsWorkspacePage._openViewSettingToolLocal = _OpenViewSettingToolLocal
ResultsWorkspacePage._openViewSettingTool = _openViewSettingToolCommand
_ResultsWorkspacePageInitNo2b1 = ResultsWorkspacePage.__init__


def _refreshClicked(page) -> None:
    if not _pageCommands(page):
        page._populate()
        return
    _runWorkspace(page, 'workspace.refresh', {})


def _resultsWorkspacePageInit2b1(self, parent):  # (self, parent): the real signature
    _ResultsWorkspacePageInitNo2b1(self, parent)
    try:   # the Refresh button runs workspace.refresh (the other _populate callers keep it)
        self._refreshButton.clicked.disconnect(self._populate)
    except (RuntimeError, TypeError):
        logger.debug('Refresh button: _populate not connected', exc_info=True)
    self._refreshButton.clicked.connect(lambda *_a: _refreshClicked(self))


_resultsWorkspacePageInit2b1.__name__ = '__init__'
_resultsWorkspacePageInit2b1.__qualname__ = 'ResultsWorkspacePage.__init__'
_resultsWorkspacePageInit2b1.__wrapped__ = _ResultsWorkspacePageInitNo2b1
ResultsWorkspacePage.__init__ = _resultsWorkspacePageInit2b1


# ---------------------------------------------------------------------------
# App API (S6-unlisted part 2b-2): the media toast's buttons, the tree filter,
# the Section action and the remesh event timeline panel run as workspace
# operations (window_ops.operations_2b2). The timeline panel's Refresh and
# Save diagnostics bundle... buttons are re-pointed at the tail of
# remesh_timeline_panel.py; its table row and stop guide are the widgets the
# operations set. The Section button and S key toggle the action, as the
# operation does. Appended at the end: the register cites lines above.

def _precondition(message, reason):
    from foamflow.commands.errors import PreconditionFailed
    return PreconditionFailed(message, reason=reason)


def _hostToastAction(self, action) -> dict:
    page = self._page
    toast = page._mediaToast
    if toast.isHidden() or toast._path is None:
        raise _precondition('no "Saved" toast is shown', 'no_toast')
    path = str(toast._path)
    with _WindowOp(page):
        if action == 'open':
            _MediaSavedToast._openPathLocal(toast)
        elif action == 'show_folder':
            _MediaSavedToast._showFolderLocal(toast)
        else:
            toast.hide()
    return {'action': action, 'file': path}


def _visibleTreeRows(tree) -> int:
    count = 0
    stack = [tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]
    while stack:
        item = stack.pop()
        if item.isHidden():
            continue
        count += 1
        stack.extend(item.child(i) for i in range(item.childCount()))
    return count


def _hostSetTreeFilter(self, text) -> dict:
    page = self._page
    with _WindowOp(page):
        if page._treeFilter.text() != text:
            page._treeFilter.setText(text)       # its signal filters the tree (the old slot, inside the op)
        else:
            page._tree.setFilterText(text)       # the window typed it: filter now
    return {'text': text, 'rows': _visibleTreeRows(page._tree)}


def _hostSetSection(self, on) -> dict:
    page = self._page
    action = page._sectionAction
    if not action.isEnabled():
        from foamflow.commands.errors import NotApplicable
        raise NotApplicable('select a plane surface, or a graphic on a plane, first', reason='no_plane')
    if action.isChecked() != bool(on):
        action.setChecked(bool(on))
    tool = getattr(page, '_sectionTool', None)
    return {'on': action.isChecked(), 'active': bool(tool.isActive()) if tool is not None else False}


def _timelinePanel(self, bound=True):
    panel = self._page._propertyHost._remeshTimeline
    if bound and not panel._case:
        raise _precondition('open Reports > Remesh events first', 'no_timeline')
    return panel


def _hostTimelineState(self) -> dict:
    p = _timelinePanel(self, bound=False)
    sel = p._table.selectionModel().selectedRows() if p._table.selectionModel() else []
    return {'case': p._case or None,
            'shown': self._page._propertyHost._stack.currentWidget() is p,
            'run': p._runLabel.text(), 'stop': p._stopLabel.text(),
            'events': [{'event': r.event, 'time': r.time, 'result': r.result} for r in p.rows()],
            'selected': sel[0].row() if sel else None, 'detail': p._detail.text(),
            'stops_guide': p._stopsToggle.isChecked(), 'bundle_enabled': p._bundleButton.isEnabled()}


def _hostTimelineRefresh(self) -> dict:
    p = _timelinePanel(self, bound=False)
    p.reload(force=True)
    return {'events': len(p.rows())}


def _hostTimelineSelect(self, row) -> dict:
    p = _timelinePanel(self)
    rows = p.rows()
    if row >= len(rows):
        from foamflow.commands.shell import kit
        raise kit.bad('row', 'out_of_range', f'0 to {len(rows) - 1}' if rows else 'the timeline has no events')
    p._table.selectRow(row)
    return {'row': row, 'event': rows[row].event, 'detail': p._detail.text()}


def _hostTimelineStopsGuide(self, on) -> dict:
    p = _timelinePanel(self, bound=False)
    if p._stopsToggle.isChecked() != bool(on):
        p._stopsToggle.setChecked(bool(on))    # its toggled signal shows the guide, as a click does
    return {'on': p._stopsToggle.isChecked()}


def _hostTimelineBundle(self, path=None) -> dict:
    p = _timelinePanel(self)
    if not p._bundleButton.isEnabled():
        raise _precondition('the case has no remesh events or run status', 'no_run')
    from foamflow.commands import ExecutionFailed
    from foamflow.services.dynamic_mesh.remesh import diagnostics
    try:
        bundle = diagnostics.write_bundle(p._case)
    except Exception as ex:
        logger.exception('Diagnostics bundle failed')
        raise ExecutionFailed(str(ex)) from ex
    p.bundleWritten.emit(bundle)
    if path:
        import shutil
        shutil.copyfile(bundle, path)
    return {'bundle': bundle, 'path': path or bundle}


for _name, _fn in (('toastAction', _hostToastAction), ('setTreeFilter', _hostSetTreeFilter),
                   ('setSection', _hostSetSection), ('timelineState', _hostTimelineState),
                   ('timelineRefresh', _hostTimelineRefresh), ('timelineSelect', _hostTimelineSelect),
                   ('timelineStopsGuide', _hostTimelineStopsGuide), ('timelineBundle', _hostTimelineBundle)):
    setattr(WorkspaceCommandHost, _name, _fn)
del _name, _fn


def _toastPage(toast):
    page = toast.parentWidget()
    return page if isinstance(page, ResultsWorkspacePage) and _pageCommands(page) else None


def _routeToast(slot, action):
    local = getattr(_MediaSavedToast, slot)

    def routed(self, *_args):
        page = _toastPage(self)
        if page is None or getattr(page, '_windowOpDepth', 0) or self._path is None:
            return local(self)
        _runWorkspace(page, 'workspace.toast.action', {'action': action})
        return None
    routed.__name__ = slot
    routed.__qualname__ = '_MediaSavedToast.' + slot
    routed.__wrapped__ = local
    setattr(_MediaSavedToast, slot + 'Local', local)
    setattr(_MediaSavedToast, slot, routed)


_routeToast('_openPath', 'open')
_routeToast('_showFolder', 'show_folder')


def _toastDismissClicked(toast) -> None:
    page = _toastPage(toast)
    if page is None:
        toast.hide()
        return
    _runWorkspace(page, 'workspace.toast.action', {'action': 'dismiss'})


def _treeFilterChanged(page, text) -> None:
    if not _pageCommands(page) or getattr(page, '_windowOpDepth', 0):
        page._tree.setFilterText(text)
        return
    _runWorkspace(page, 'workspace.tree.filter.set', {'text': text})


_ResultsWorkspacePageInitNo2b2 = ResultsWorkspacePage.__init__


def _resultsWorkspacePageInit2b2(self, parent):  # (self, parent): the real signature
    _ResultsWorkspacePageInitNo2b2(self, parent)
    toast = self._mediaToast
    try:   # x runs workspace.toast.action (the 12 s timer still hides the toast itself)
        toast._dismiss.clicked.disconnect(toast.hide)
    except (RuntimeError, TypeError):
        logger.debug('toast: hide not connected', exc_info=True)
    toast._dismiss.clicked.connect(lambda *_a: _toastDismissClicked(toast))
    try:   # Filter objects... runs workspace.tree.filter.set
        self._treeFilter.textChanged.disconnect(self._tree.setFilterText)
    except (RuntimeError, TypeError):
        logger.debug('tree filter: setFilterText not connected', exc_info=True)
    self._treeFilter.textChanged.connect(lambda text: _treeFilterChanged(self, text))
    self.setProperty('fillsSheet', True)    # the Results lists take the whole sheet height
    # R11.26: the status strip follows the selected object
    self._tree.objectSelected.connect(lambda _ref: None if self._disposed else self._updateStatusStrip())


_resultsWorkspacePageInit2b2.__name__ = '__init__'
_resultsWorkspacePageInit2b2.__qualname__ = 'ResultsWorkspacePage.__init__'
_resultsWorkspacePageInit2b2.__wrapped__ = _ResultsWorkspacePageInitNo2b2
ResultsWorkspacePage.__init__ = _resultsWorkspacePageInit2b2


# ---------------------------------------------------------------------------
# App API (S6-unlisted part 3): the object tree (eye clicks, the "+" column,
# Rename... of a scene), the grouped action bar and the graphic editor's
# property tools run the workspace family's operations
# (foamflow/commands/workspace/tree_ops). Their provider methods live in the
# files of those widgets (results_tree.py, results_action_bar.py,
# property_tools.py); here they join the page's provider. The surface
# duplicate (tree glyph, surface menu) runs workspace.surface.duplicate; the
# old bodies stay as ``...Local``. Appended at the end: the register cites
# lines above.

def _hostDuplicateSurface(self, surface) -> dict:
    page = self._page
    scaffold = self._hostPending(surface) or ScaffoldsDB().findScaffold(_uuidOrNotFound(surface, 'surface'))
    if scaffold is None:
        raise _notFound('surface', surface)
    with _WindowOp(page):
        ResultsWorkspacePage._duplicateSurfaceLocal(page, scaffold)
    return {'surface': surface, 'started': True}


def _install3():
    from . import property_tools as _pt
    from . import results_action_bar as _bar
    from . import results_tree as _tree
    for name, fn in (('treeEyeClick', _tree.hostTreeEyeClick), ('treeNew', _tree.hostTreeNew),
                     ('duplicateSurface', _hostDuplicateSurface),
                     ('actionBarState', _bar.hostActionBarState), ('actionBarTrigger', _bar.hostActionBarTrigger),
                     ('editorToolsState', _pt.hostEditorToolsState), ('editorSearch', _pt.hostEditorSearch),
                     ('editorAdvanced', _pt.hostEditorAdvanced), ('editorSection', _pt.hostEditorSection),
                     ('editorReset', _pt.hostEditorReset), ('editorUndo', _pt.hostEditorUndo)):
        setattr(WorkspaceCommandHost, name, fn)

    def surfaceParams(self, scaffold, *_a, **_k):
        uid = getattr(scaffold, 'uuid', None)
        return {'surface': str(uid)} if uid is not None else None
    _routeWindowSlot('_duplicateSurface', 'workspace.surface.duplicate', surfaceParams)


_install3()
_RenameRefLocal = ResultsWorkspacePage._renameRef


def _renameRefCommand(self, ref) -> None:
    """Rename... of a scene: the window asks the name, the operation renames
    (a refusal is the window's warning, with the same text)."""
    if ref is None or ref.category is not ResultsCategory.SCENES or not isinstance(ref.payload, Scene) \
            or not _pageCommands(self) or getattr(self, '_windowOpDepth', 0):
        return _RenameRefLocal(self, ref)
    name, ok = QInputDialog.getText(self, self.tr('Rename Scene'),
                                    self.tr('Scene name:'), text=ref.payload.name)
    if not ok:
        return None
    from foamflow.commands import execute
    res = execute('workspace.scene.rename', {'scene': str(ref.payload.uuid), 'name': name})
    if not res['ok']:
        QMessageBox.warning(self, self.tr('Rename Scene'), res['error'].get('message', ''))
    return None


_renameRefCommand.__name__ = '_renameRef'
_renameRefCommand.__qualname__ = 'ResultsWorkspacePage._renameRef'
_renameRefCommand.__wrapped__ = _RenameRefLocal
ResultsWorkspacePage._renameRefLocal = _RenameRefLocal
ResultsWorkspacePage._renameRef = _renameRefCommand


# ---------------------------------------------------------------------------
# App API (S6-unlisted, the View Settings rows by value): the rows Views,
# Background and Colormap show a menu of items in the window; by value the
# operation ``workspace.view_setting.apply`` {row, item} runs what the chosen
# item runs and never shows the menu. The window's double click keeps the
# menu (``_openViewSettingTool`` builds it from the same entries). By value,
# ``workspace.object.open`` of those rows is refused (``needs_item``) with
# the items the row offers. Appended at the end: the register cites lines above.

def _viewSettingEntries(page, view, kind) -> list:
    """The row's menu items in menu order: ``(item, label, run, checked)``;
    ``None`` is a separator; ``checked`` is None for a plain item, else the
    state of the checkable item (``run(on)``)."""
    out = []
    if kind == 'views' and hasattr(view, '_setStandardView'):
        for key in ('+x', '-x', '+y', '-y', '+z', '-z', 'iso'):
            out.append((key, key.upper(), lambda k=key: _viaGraphicCanvas(
                page, view, 'viewport.camera.standard_view', {'view': k}, lambda: view._setStandardView(k)), None))
        inner = getattr(view, '_view', None)
        if hasattr(inner, 'fitCamera'):
            out.append(None)
            out.append(('fit', page.tr('Fit'), lambda: _viaViewport(page, 'viewport.camera.fit', {},
                                                                    inner.fitCamera), None))
        if hasattr(view, '_saveNamedView'):
            out.append(None)
            out.append(('save_view', page.tr('Save View...'), view._saveNamedView, None))
            out.append(('restore_view', page.tr('Restore View...'), view._restoreNamedView, None))
    elif kind == 'background' and hasattr(view, '_setBackground'):
        from foamflow.view.results.graphics import scene_tools
        for label, preset in ((page.tr('Default'), 'default'), (page.tr('White paper'), 'white-paper')):
            out.append((preset, label, lambda pr=preset: _viaGraphicCanvas(
                page, view, 'viewport.background.preset.set', {'preset': pr, 'clear_custom_colours': True},
                lambda: scene_tools.setBackgroundStyle(view, pr)), None))
    elif kind == 'colormap' and hasattr(view, '_importColormap'):
        out.append(('import_colormap', page.tr('Import ParaView Colour Map (.json)...'), view._importColormap, None))
        graphic = getattr(view, '_graphic', None)
        if graphic is not None and hasattr(view, '_toggleLogColormap'):
            from foamflow.base.graphic import props_xml
            checked = props_xml.getBool(getattr(graphic, 'renderOptions', {}) or {}, 'colormap.log')
            out.append(('log', page.tr('Log-scale Colour Map'), lambda on: _viaGraphicCanvas(
                page, view, 'viewport.colormap.log.set', {'on': bool(on)}, lambda: view._toggleLogColormap(on)),
                bool(checked)))
    return out


def _viewSettingItemsByValue(entries) -> list:
    """The items ``workspace.view_setting.apply`` takes for these entries (the
    items that ask in a dialog have their own operations)."""
    from foamflow.commands.workspace import window_ops as W
    keys = {e[0] for e in entries if e is not None}
    out = []
    for item in W.VIEW_SETTING_ITEMS_ALL:
        if (item in ('log_on', 'log_off') and 'log' in keys) or item in keys:
            out.append(item)
    return out


def _openViewSettingToolMenu(self, kind):
    """E-09 view-setting tools; the menu items run the viewport operations
    (standard views, Fit, background preset, log-scale colour map). Save View /
    Restore View ask their name in the canvas's own dialogs; Import ParaView
    Colormap opens the canvas's file dialog."""
    if not _pageCommands(self):
        return _OpenViewSettingToolLocal(self, kind)
    view = self._currentViewOrWarn()
    if view is None:
        return
    direct = {'lights': '_openLightsDialog', 'annotations': '_openAnnotationsDialog'}
    if kind in direct and hasattr(view, direct[kind]):
        getattr(view, direct[kind])()
        return
    menu = QMenu(self)
    for entry in _viewSettingEntries(self, view, kind):
        if entry is None:
            menu.addSeparator()
            continue
        _item, label, run, checked = entry
        if checked is None:
            menu.addAction(label, lambda _c=False, r=run: r())
        else:
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(checked)
            action.toggled.connect(lambda on, r=run: r(on))
    if menu.actions():
        from PySide6.QtGui import QCursor
        menu.exec(QCursor.pos())
    elif hasattr(view, 'openSceneMenu'):
        view.openSceneMenu()


_openViewSettingToolMenu.__name__ = '_openViewSettingTool'
_openViewSettingToolMenu.__qualname__ = 'ResultsWorkspacePage._openViewSettingTool'
_openViewSettingToolMenu.__wrapped__ = _OpenViewSettingToolLocal
ResultsWorkspacePage._openViewSettingTool = _openViewSettingToolMenu


def _hostApplyViewSetting(self, row, item) -> dict:
    from foamflow.commands.errors import PreconditionFailed
    page = self._page
    view = page._viewport.currentView()
    if view is None:
        raise PreconditionFailed('The Results viewport is not ready yet. Open a Results category and try again.',
                                 reason='no_view')
    entries = _viewSettingEntries(page, view, row)
    offered = _viewSettingItemsByValue(entries)
    if item not in offered:
        raise PreconditionFailed(f'the {row} row does not offer {item!r} now', reason='not_available',
                                 items=offered)
    key = 'log' if item in ('log_on', 'log_off') else item
    entry = next(e for e in entries if e is not None and e[0] == key)
    if entry[3] is None:
        entry[2]()
    else:
        entry[2](item == 'log_on')
    return {'row': row, 'item': item}


_HostOpenObjectNoViewSetting = WorkspaceCommandHost.openObject


def _hostOpenObjectViewSetting(self, category, id) -> dict:
    from foamflow.commands.workspace import window_ops as W
    page = self._page
    if (category == 'view_settings' and id in W.VIEW_SETTING_ITEMS
            and getattr(page, '_windowArg', None) is None):
        self._hostRef(category, id)
        view = page._viewport.currentView()
        offered = _viewSettingItemsByValue(_viewSettingEntries(page, view, id)) if view is not None else []
        from foamflow.commands.errors import PreconditionFailed
        raise PreconditionFailed(
            f'the {id} row shows a menu of items: run workspace.view_setting.apply with row {id!r} and an item',
            reason='needs_item', operation='workspace.view_setting.apply', items=offered)
    return _HostOpenObjectNoViewSetting(self, category, id)


_hostOpenObjectViewSetting.__wrapped__ = _HostOpenObjectNoViewSetting
WorkspaceCommandHost.openObject = _hostOpenObjectViewSetting
WorkspaceCommandHost.applyViewSetting = _hostApplyViewSetting



# ==== VF4 (D1) tail block: the page's surface and graphic saves are operations ===================
# The page builds a surface or a graphic and the store write is an operation it calls
# (commands/workspace/objects_vf4.py; results.graphic_edit.save for _persistGraphic): the
# store's own exception comes back as the cause, so the page shows the same text. With no
# project open (or the page not the attached provider) the old bodies run, as before.
_LOCAL_D1 = {}


def _vf4Unwrap(err):
    return err.cause if getattr(err, 'cause', None) is not None else err


async def _vf4RunAsync(opId, params):
    from foamflow.commands import CommandError, session
    try:
        return await session().call_async(opId, params, raw=True)
    except CommandError as err:
        raise _vf4Unwrap(err) from None


def _vf4Loaded() -> bool:
    from foamflow.coredb import coredb
    return coredb.loaded()


_persistGraphicLocal = _persistGraphic


def _persistGraphicVF4(graphic) -> None:
    if graphic is None:
        return
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        if _vf4Loaded():
            from foamflow.commands.results_graphics import client
            try:
                client.save(graphic)   # results.graphic_edit.save (ResultsObjectsService.save_graphic)
            except Exception as exc:
                _graphicNotSaved(graphic, exc)   # FA-A56-14: told, not a debug line
            return
    _persistGraphicLocal(graphic)


_persistGraphic = _persistGraphicVF4


async def _saveNewScaffoldVF4(self, scaffold) -> bool:
    """Validate and add; a failure is shown, never swallowed (W1-E)."""
    if not _pageCommands(self):
        return await _LOCAL_D1['_saveNewScaffold'](self, scaffold)
    try:
        await _vf4RunAsync('workspace.surface.add', {'scaffold': scaffold})
    except Exception as exc:
        logger.exception('workspace: surface create failed')
        QMessageBox.warning(self, self.tr('Surface'), str(exc))
        return False
    return True


async def _saveEditedScaffoldVF4(self, scaffold) -> bool:
    if not _pageCommands(self):
        return await _LOCAL_D1['_saveEditedScaffold'](self, scaffold)
    import copy
    import dataclasses
    db = ScaffoldsDB()
    draft = (dataclasses.replace(scaffold) if dataclasses.is_dataclass(scaffold)
             else copy.copy(scaffold))
    if hasattr(db, '_restoreFromStore'):
        db._restoreFromStore(scaffold)
    try:
        await _vf4RunAsync('workspace.surface.update', {'scaffold': scaffold, 'draft': draft})
    except Exception as exc:
        logger.exception('workspace: surface update failed')
        QMessageBox.warning(self, self.tr('Surface'), str(exc))
        return False
    _refreshSurfaceFunctionObject(self, scaffold)   # FA-A71-2
    return True


async def _commitGraphicCreatedVF4(self, report, preset='custom', itemsReady=False):
    if not _pageCommands(self):
        return await _LOCAL_D1['_commitGraphicCreated'](self, report, preset, itemsReady)
    if not itemsReady:
        self._applyGraphicPreset(report, preset)
    self._stampPresetKind(report, preset)   # GH RT T1: before add_graphic infers one
    await _vf4RunAsync('workspace.graphic.add', {'graphic': report})
    createdUid = report.uuid
    self._populate(selectUid=createdUid)
    self._viewport.addGraphic(report)
    self._focusMeshForDisplay()
    self._updateStatusStrip()


async def _duplicateGraphicVF4(self, ownerUid):
    """Duplicate (tree menu, graphic context menu, the Images card): SH-030
    (owner, 2026-11-19) runs results.graphics.duplicate, the copy with a new
    uuid and the next free name; the store's reportAdded brings it to the
    tree and the viewport, its data read after the commit (GraphicsAPI._add_live)."""
    if not _pageCommands(self):
        return await _LOCAL_D1['_duplicateGraphic'](self, ownerUid)
    graphic = self._resolveGraphic(ownerUid)
    if graphic is None:
        return None
    receipt = await _runWorkspaceAsync(self, 'results.graphics.duplicate', {'id': str(graphic.uuid)},
                                       self.tr('Duplicate'))
    return receipt
    self._populate(selectUid=clone.uuid)
    return clone


async def _newMeshGraphicVF4(self):
    if not _pageCommands(self):
        return await _LOCAL_D1['_newMeshGraphic'](self)
    from foamflow.base.graphic.graphic import Graphic
    from foamflow.base.graphic.graphic_kind import addMeshDisplayItem, markMeshDisplay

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
    # GW.7 nsh: one Mesh Display builder (graphic_kind), the one results_api
    # GraphicsAPI.create('mesh') runs; stored by workspace.graphic.add below
    markMeshDisplay(report)
    addMeshDisplayItem(report, scaffold.uuid)
    try:
        await graphic_build.run(report.updatePolyMesh(), owner=self,
                                label=self.tr('Creating {}').format(name))
        await _vf4RunAsync('workspace.graphic.add', {'graphic': report})
        self._populate()
        self._viewport.showGraphic(report)
        self._updateStatusStrip()
    except graphic_build.GraphicBuildCancelled:
        return
    except Exception as exc:
        logger.exception('workspace: failed to create mesh display graphic')
        QMessageBox.warning(self, self.tr('Mesh Display'), str(exc))


async def _ensureMeshDisplayScaffoldVF4():
    if not _vf4Loaded():
        return await _LOCAL_D1['_ensureMeshDisplayScaffold']()
    from foamflow.commands import CommandError, session
    try:
        out = await session().call_async('workspace.mesh_display.ensure', {}, raw=True)
    except CommandError:
        logger.debug('workspace: mesh display surface not made', exc_info=True)
        return None
    if not out or out.get('id') is None:
        return None
    from uuid import UUID
    return ScaffoldsDB().findScaffold(UUID(out['id']))


_removeScaffoldAndFunctionObjectLocal = _removeScaffoldAndFunctionObject


async def _removeScaffoldAndFunctionObjectVF4(page, scaffold) -> None:
    if not _pageCommands(page):
        return await _removeScaffoldAndFunctionObjectLocal(page, scaffold)
    removed = await _runWorkspaceAsync(page, 'results.surfaces.remove', {'id': str(scaffold.uuid), 'confirm': True},
                                       page.tr('Delete surface'))
    if removed is not None and not removed.get('present'):
        _removeSurfaceFunctionObjectCommand(page, scaffold)


_removeScaffoldAndFunctionObject = _removeScaffoldAndFunctionObjectVF4


def _bindObjectSavesVF4():
    import inspect
    for _slot, _new in (('_saveNewScaffold', _saveNewScaffoldVF4),
                        ('_saveEditedScaffold', _saveEditedScaffoldVF4),
                        ('_commitGraphicCreated', _commitGraphicCreatedVF4),
                        ('_duplicateGraphic', _duplicateGraphicVF4),
                        ('_newMeshGraphic', _newMeshGraphicVF4),
                        ('_ensureMeshDisplayScaffold', _ensureMeshDisplayScaffoldVF4)):
        old = inspect.getattr_static(ResultsWorkspacePage, _slot)
        if isinstance(old, staticmethod):
            old = old.__func__
        _LOCAL_D1[_slot] = getattr(old, '__wrapped__', old)
        setattr(ResultsWorkspacePage, _slot + 'Local', inspect.getattr_static(ResultsWorkspacePage, _slot))
        _new.__name__ = _slot
        _new.__qualname__ = 'ResultsWorkspacePage.' + _slot
        if _slot == '_newMeshGraphic':
            _new = qasync.asyncSlot()(_new)
        elif _slot == '_ensureMeshDisplayScaffold':
            _new = staticmethod(_new)
        setattr(ResultsWorkspacePage, _slot, _new)


_bindObjectSavesVF4()
# ==== end of the VF4 (D1) tail block ======================================================================


# FF-0255: the refusal of an operation run for a window control is shown in a box that does not block
# (QMessageBox.open, deleted on close): the user reads it as before, and a headless caller (an offscreen
# run, an API client driving the same path) is never held by a modal loop nobody closes. Appended so no
# register-cited line moves.
def _refusalBox(page, title, text):
    from PySide6.QtCore import Qt
    box = QMessageBox(QMessageBox.Icon.Warning, title, text, QMessageBox.StandardButton.Ok, page)
    box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    box.open()
    return box


# D-PLOT2 (2026-11-18, the owner's yes to plan 1a; FF-0454 one plot generator): New > Plot..., the tree's
# plot rows and the saved xy / history / histogram / fft definitions open in the Plots editor (kinds line,
# time, hist, fft), as curve / wall / scatter already did. A saved definition is loaded by the editor, so
# every option it holds is kept (the editor stores those kinds under the same names). Appended so no
# register-cited line moves; the class body's old ``_openPlot`` is no longer reached.
_PLOT_EDITOR_KIND = {'xy': 'line', 'history': 'time', 'histogram': 'hist', 'fft': 'fft',
                     'curve': 'curve', 'wall': 'wall', 'scatter': 'scatter'}


def _openPlotInEditor(self, kind: str, definition: PlotDefinition | None = None):
    editorKind = _PLOT_EDITOR_KIND.get(kind)
    if editorKind is None:
        return
    self._openPlotEditor(editorKind, definition)


_openPlotInEditor.__name__ = '_openPlot'
_openPlotInEditor.__qualname__ = 'ResultsWorkspacePage._openPlot'
ResultsWorkspacePage._openPlot = _openPlotInEditor
_routeWindowSlot('_openPlot', 'workspace.object.open', _kindRowParams('plots', tuple(k for _t, k in _PLOT_TYPES)))


# D-PLOT2 one code path (2026-11-19, FF-0463): Record (the toolbar button and the images category's
# Start/Stop Recording) runs results.graphic_view.video_record, the operation the time toolbar's Record
# and an API client run, for the graphic the Results canvas shows: the Record settings dialog first, then
# the operation with its values; a running recording is stopped by the same operation (on false). The
# canvas's own extras stay the window's: the first frame grabbed, the button text, the time toolbar opened.
# No project, no graphic on the canvas (mesh only), a view the provider does not hold, or an operation
# running: the slot as before (workspace.recording.toggle). Appended so no register-cited line moves.
_toggleRecordingViaToggle = ResultsWorkspacePage._toggleRecording


def _recordGraphic(page, view):
    """The uuid of the graphic ``view`` shows when Record runs video_record, else None."""
    from foamflow.commands import session
    from foamflow.commands.shell import host
    from foamflow.coredb import coredb
    try:
        if view is None or not coredb.loaded() or session().depth or getattr(page, '_windowOpDepth', 0):
            return None
        g = getattr(view, '_graphic', None)
        provider = host.attached('results_graphic')
        if g is None or provider is None or provider.view(str(g.uuid)) is not view:
            return None
        return str(g.uuid)
    except Exception:       # noqa: BLE001 - no addressable view: the slot as before
        return None


def _syncRecordToolbar(view):
    toolbar = getattr(view, '_timeToolbar', None)
    if toolbar is not None and hasattr(toolbar, 'syncRecordingState'):
        toolbar.syncRecordingState()


def _toggleRecordingVideo(self, *args):
    view = self._viewport.currentView()
    graphic = _recordGraphic(self, view)
    if graphic is None:
        return _toggleRecordingViaToggle(self, *args)
    from foamflow.commands import execute
    try:
        from foamflow.view.results.graphics import scene_tools
        controller = getattr(view, '_videoController', None)
        if controller is None:
            controller = scene_tools.VideoRecordingController(view._view.renderer().GetRenderWindow())
            view._videoController = controller
        if controller.recording:
            res = execute('results.graphic_view.video_record', {'on': False, 'graphic': graphic})
            if not res['ok']:
                logger.debug('results.graphic_view.video_record refused: %s', res['error'])
            self._recordButton.setText(self.tr('Record'))
            _syncRecordToolbar(view)
            return
        options = scene_tools.askVideoSettings(controller, self, 15.0)
        if options is None:
            return
        res = execute('results.graphic_view.video_record', {
            'on': True, 'path': str(options['path']), 'fps': float(options['fps']), 'scale': int(options['scale']),
            'quality': int(options['quality']), 'bitrate': int(options['bitrate']), 'loop': bool(options['loop']),
            'offscreen': bool(options['offscreen']), 'legend': bool(options['includeLegend']),
            'annotations': bool(options['includeAnnotations']), 'frame_range': bool(options.get('recordRange')),
            'frame_start': int(options.get('frameStart', 0)) + 1, 'frame_end': int(options.get('frameEnd', 0)) + 1,
            'graphic': graphic})
        if not res['ok']:
            logger.debug('results.graphic_view.video_record refused: %s', res['error'])
            if res['error'].get('details', {}).get('reason') != 'not_started':   # the recorder told the user
                QMessageBox.warning(self, self.tr('Record Video'), self.tr('Recording could not start:\n{}').format(
                    res['error'].get('message', '')))
            return
        controller.grab()
        self._recordButton.setText(self.tr('Stop Recording'))
        if hasattr(view, 'openTimeToolbar'):
            view.openTimeToolbar()
        _syncRecordToolbar(view)
    except Exception:
        logger.exception('workspace: video recording failed')
        self._recordButton.setText(self.tr('Record'))
        QMessageBox.warning(self, self.tr('Record'), self.tr('Video recording is not available for this view.'))


_toggleRecordingVideo.__name__ = '_toggleRecording'
_toggleRecordingVideo.__qualname__ = 'ResultsWorkspacePage._toggleRecording'
_toggleRecordingVideo.__wrapped__ = ResultsWorkspacePage._toggleRecordingLocal   # the slot's own body, as the other routed slots
ResultsWorkspacePage._toggleRecording = _toggleRecordingVideo


# ---------------------------------------------------------------------------
# Step 4 S4 (defect stage, 2026-11-20). Appended at the end: the lines above are
# register-cited (FF-H712). Each re-binding keeps the old function as __wrapped__.

# FF-0397: a refused panel edit puts the panel back to what the store holds.  The
# operation refuses (validation_failed) or the store refuses the element
# (persistence_failed: Graphic.saveToCoreDB restored the graphic from its stored
# element first); either way the boxes, the free-text ones included, show the
# stored values again, as the Custom Range fields do (VT-07).  Only the vector and
# pathline panels (_onVectorChanged, _onPathlineChanged: the free-text boxes of
# FF-0397) are put back: the contour range is typed field by field (tick, Min, Max),
# and a step refused on the way (the tick with no range yet) must keep the typing.
REVERTING_GROUPS = ('vectors', 'pathlines')
_viaWorkspaceKeepingRefusedText = _viaWorkspace


def _viaWorkspaceReverting(panel, group, params, local):
    from foamflow.commands.workspace import ops as workspaceOps
    if _workspaceProvider(panel) is None:
        return local()
    from foamflow.commands import execute
    panel._commandEditing = True
    try:
        res = execute(workspaceOps.OP_OF[group], params)
    finally:
        panel._commandEditing = False
    if res['ok']:
        return res['result']
    error = res['error']
    logger.debug('%s refused: %s', workspaceOps.OP_OF[group], error)
    if error.get('code') == 'persistence_failed':
        _graphicNotSaved(panel._ref.payload, error.get('message', ''))
    if group in REVERTING_GROUPS:
        _showStoredPanelValues(panel)
    return None


def _showStoredPanelValues(panel) -> None:
    """The panel's controls from the graphic as stored (a refused edit is not kept)."""
    ref = getattr(panel, '_ref', None)
    if ref is None or getattr(ref, 'payload', None) is None:
        return
    try:
        panel.bind(ref)
    except Exception:   # noqa: BLE001 - the refusal was told; the boxes stay as typed
        logger.exception('workspace: the panel was not put back after a refused edit')


_viaWorkspaceReverting.__name__ = '_viaWorkspace'
_viaWorkspaceReverting.__wrapped__ = _viaWorkspaceKeepingRefusedText
_viaWorkspace = _viaWorkspaceReverting


# FF-0399: a declined Delete Plot Definition removes nothing (the function object
# included).  The command path runs workspace.plot.delete only on the yes; the
# local path removes the function object only when the definition was removed.
_deletePlotAndFunctionObjectDeclinedRemoves = _deletePlotAndFunctionObject


def _deletePlotFunctionObjectAfterYes(page, plot) -> None:
    """The local body: the definition (asked by _deletePlotDefinition), then its
    function object, only when the definition is gone."""
    page._deletePlotDefinition(plot)
    if any(p.uuid == plot.uuid for p in PlotDefinitionManager.plots()):
        return   # declined (or not removed): the function object stays
    from foamflow.base.plot import plot_builder
    try:
        from foamflow.services.results import result_files
        plot_builder.removeFunctionObject(result_files.case_root(), plot.name)
    except Exception as exc:   # noqa: BLE001 - told below
        logger.exception('workspace: the function object of plot %s was not removed', plot.name)
        QMessageBox.warning(page, page.tr('Delete Plot Definition'), page.tr(
            '"{0}" was deleted, but its function object is still in the case: {1}').format(
                plot.name, exc))


def _deletePlotAndFunctionObjectAsked(page, plot) -> None:
    """Delete Plot Definition with its function object (workspace.plot.delete),
    only on the yes; a declined delete removes nothing (FF-0399)."""
    if not _pageCommands(page):
        return _deletePlotAndFunctionObjectLocal(page, plot)
    if not page._confirmDelete(page.tr('Delete plot definition'), plot.name):
        return None
    out = _runWorkspace(page, 'workspace.plot.delete', {'plot': str(plot.uuid), 'confirm': True})
    error = out.get('function_object_error') if out is not None else None
    if error:
        logger.error('workspace: the function object of plot %s was not removed: %s', plot.name, error)
        QMessageBox.warning(page, page.tr('Delete Plot Definition'), page.tr(
            '"{0}" was deleted, but its function object is still in the case: {1}').format(plot.name, error))
    return None


_deletePlotAndFunctionObjectAsked.__name__ = '_deletePlotAndFunctionObject'
_deletePlotAndFunctionObjectAsked.__wrapped__ = _deletePlotAndFunctionObjectDeclinedRemoves
_deletePlotAndFunctionObjectLocal = _deletePlotFunctionObjectAfterYes
_deletePlotAndFunctionObject = _deletePlotAndFunctionObjectAsked


# FF-0400: Delete Report asks first, as the scene, display-state and plot deletes
# do (FA-A49-8), on both paths; the operation gets confirm only on the yes.
_deleteReportUnasked = ResultsWorkspacePage._deleteReport
_deleteReportLocalUnasked = ResultsWorkspacePage._deleteReportLocal


def _deleteReportLocalAsked(self, report):
    if not self._confirmDelete(self.tr('Delete report'), getattr(report, 'name', '')):
        return None
    return _deleteReportLocalUnasked(self, report)


def _deleteReportAsked(self, report):
    if not _pageCommands(self):
        return ResultsWorkspacePage._deleteReportLocal(self, report)
    if not self._confirmDelete(self.tr('Delete report'), getattr(report, 'name', '')):
        return None
    _runWorkspace(self, 'workspace.report.delete', {'report': str(report.uuid), 'confirm': True},
                  self.tr('Delete Report'))
    return None


_deleteReportLocalAsked.__name__ = '_deleteReportLocal'
_deleteReportLocalAsked.__qualname__ = 'ResultsWorkspacePage._deleteReportLocal'
_deleteReportLocalAsked.__wrapped__ = _deleteReportLocalUnasked
_deleteReportAsked.__name__ = '_deleteReport'
_deleteReportAsked.__qualname__ = 'ResultsWorkspacePage._deleteReport'
_deleteReportAsked.__wrapped__ = _deleteReportUnasked
ResultsWorkspacePage._deleteReportLocal = _deleteReportLocalAsked
ResultsWorkspacePage._deleteReport = _deleteReportAsked


# FF-0401: Advanced Settings exists for vector, pathline and particle-track
# graphics only (the panel shows its button for those kinds); another kind is told
# so, not "Display the graphics object first".
SETTINGS_KINDS = ('vectors', 'pathlines', 'particleTracks')
_openAdvancedGraphicSettingsAnyKind = ResultsWorkspacePage._openAdvancedGraphicSettingsLocal


def _openAdvancedGraphicSettingsByKind(self, ref: ResultsObjectRef):
    if ref is not None and ref.owner_uid is not None and ref.kind not in SETTINGS_KINDS:
        QMessageBox.information(
            self, self.tr('Advanced Settings'),
            self.tr('Advanced settings are offered for vector, pathline and particle-track graphics; '
                    'this graphic shows {0}, which has none.').format(ref.kind or self.tr('another kind')))
        return None
    return _openAdvancedGraphicSettingsAnyKind(self, ref)


_openAdvancedGraphicSettingsByKind.__name__ = '_openAdvancedGraphicSettings'
_openAdvancedGraphicSettingsByKind.__wrapped__ = _openAdvancedGraphicSettingsAnyKind
ResultsWorkspacePage._openAdvancedGraphicSettings = _openAdvancedGraphicSettingsByKind
_routeWindowSlot('_openAdvancedGraphicSettings', 'workspace.graphic.settings.open', _graphicParams)


# FF-0402: the tree keeps the navigator's category isolation; its filter (an
# empty one included) never shows a category the navigator hid.
_setActiveCategoryNotTellingTree = ResultsWorkspacePage.setActiveCategory


def _setActiveCategoryIsolatingTree(self, category: ResultsCategory) -> None:
    _setActiveCategoryNotTellingTree(self, category)
    isolate = getattr(self._tree, 'isolateCategory', None)
    if isolate is not None:
        isolate(category)


_setActiveCategoryIsolatingTree.__name__ = 'setActiveCategory'
_setActiveCategoryIsolatingTree.__wrapped__ = _setActiveCategoryNotTellingTree
ResultsWorkspacePage.setActiveCategory = _setActiveCategoryIsolatingTree


# ---------------------------------------------------------------------------
# FF-0468 (owner's yes 2026-11-20): a refused panel edit is told in the main
# window's refusal notice (commands.shell.host.refused), as every routed control
# is; it was logged at debug level only.  A refused save (persistence_failed) is
# told by _graphicNotSaved already, so it is not told twice.  The panel is put
# back as before (FF-0397).  Appended: the lines above are register-cited (FF-H712).
_viaWorkspaceNotTelling = _viaWorkspace


def _viaWorkspaceTelling(panel, group, params, local):
    from foamflow.commands.workspace import ops as workspaceOps
    if _workspaceProvider(panel) is None:
        return local()
    from foamflow.commands import execute
    from foamflow.commands.shell import host as _refusalHost
    panel._commandEditing = True
    try:
        res = execute(workspaceOps.OP_OF[group], params)
    finally:
        panel._commandEditing = False
    if res['ok']:
        return res['result']
    error = res['error']
    if error.get('code') == 'persistence_failed':
        logger.debug('%s refused: %s', workspaceOps.OP_OF[group], error)
        _graphicNotSaved(panel._ref.payload, error.get('message', ''))
    else:
        _refusalHost.refused(workspaceOps.OP_OF[group], error, logger)
    if group in REVERTING_GROUPS:
        _showStoredPanelValues(panel)
    return None


_viaWorkspaceTelling.__name__ = '_viaWorkspace'
_viaWorkspaceTelling.__wrapped__ = _viaWorkspaceNotTelling
_viaWorkspace = _viaWorkspaceTelling


# ---- R11.26 RG-53/54/110: every eye and scene Apply write through here ---- #
def _writeEye(page, graphic, shown: bool, kind: str = '', persist: bool = True) -> None:
    """Switch the whole graphic (faces, arrows, lines, particles, legend), save it and draw it so."""
    if graphic is None:
        return
    for changed in graphic_eye.setShown(graphic, shown, kind) if persist else ():
        (_persistGraphic if changed is graphic else _persist)(changed)
    viewport = getattr(page, '_viewport', None)
    view = viewport.currentView() if hasattr(viewport, 'currentView') else None
    if hasattr(view, 'syncGraphicShown'):
        view.syncGraphicShown(graphic.uuid)


# ---- FF-0761: the data range the manual-range boxes start from ------------ #
def _shownDataRange(graphic) -> tuple:
    """``graphic.rangeMin/rangeMax`` (stored units) in the unit the boxes and
    the custom range use (the legend's shown unit, A4-01), so a save of the
    filled boxes does not store a stored-unit number as a shown-unit one."""
    low, high = float(graphic.rangeMin), float(graphic.rangeMax)
    from foamflow.view.results.graphics import legend_units
    return legend_units.shownRange(graphic, low, high)


# ---- GUI register 591 (owner yes 2026-12-10): Contour / Vectors on mid-plane ---- #
# The viewport's no-surfaces card (removed, register 590) was the only place these
# one-click actions lived. They now sit in the New graphic menus (the Classic
# toolbar's More graphics menu here, the Graphics page's New menu through
# graphic_custom.NEW_GRAPHIC_MENU) and are the operation
# workspace.graphic.quick_mid_plane: person and API take the one path,
# quick_graphic.createOnMidPlane.
def _quickOnMidPlane(self, preset='contour'):
    from .quick_graphic import createOnMidPlane
    return self._startTask(createOnMidPlane(self, preset))


ResultsWorkspacePage._quickOnMidPlane = _quickOnMidPlane


def _hostQuickOnMidPlane(self, preset) -> dict:
    with _WindowOp(self._page) as page:
        ResultsWorkspacePage._quickOnMidPlaneLocal(page, preset)
    return {'preset': preset, 'started': True}


WorkspaceCommandHost.quickOnMidPlane = _hostQuickOnMidPlane


def _installMidPlane():
    from foamflow.commands.workspace import window_ops as W
    _routeWindowSlot('_quickOnMidPlane', 'workspace.graphic.quick_mid_plane',
                     _choice('preset', W.MID_PLANE_PRESETS))


_installMidPlane()
_buildToolbarBeforeMidPlane = ResultsWorkspacePage._buildToolbar


def _buildToolbarWithMidPlane(self):
    bar = _buildToolbarBeforeMidPlane(self)
    menu = self._newGraphicButton.menu()
    for label, preset, key in ((self.tr('Contour on mid-plane'), 'contour', 'midContour'),
                               (self.tr('Vectors on mid-plane'), 'vectors', 'midVectors')):
        menu.addAction(label, lambda checked=False, p=preset: self._quickOnMidPlane(p)).setData(key)
    return bar


_buildToolbarWithMidPlane.__wrapped__ = _buildToolbarBeforeMidPlane   # the toolbar's own source (inspect)


ResultsWorkspacePage._buildToolbar = _buildToolbarWithMidPlane


# R11.26 (module tail, FF-H712): the status strip names the graphic on the canvas also when the local API drew it
# (``results.graphics.render`` binds through ResultsViewportService). Queued: the viewport host follows the same
# signal first.
def _followShownGraphic(page):
    from foamflow.services.results.viewport_service import ResultsViewportService
    ResultsViewportService().graphicChanged.connect(page._shownGraphicChanged, Qt.ConnectionType.QueuedConnection)


def _shownGraphicChanged(self, _uid):
    if not self._disposed:
        self._updateStatusStrip()


ResultsWorkspacePage._shownGraphicChanged = _shownGraphicChanged


# R11.26 (owner 2026-12-21; module tail, FF-H712): the object list takes half the page. The remeshing timeline
# panel (485 px at least) sits in the same stack as the other property panels, so the divider could not go below
# 485 px from the bottom on any Results page. Only the panel that is shown now sets that limit.
_PROPERTY_MIN_HEIGHT = 140
_propertyHostInit = _PropertyHost.__init__
_propertyHostShowRef = _PropertyHost.showRef


def _limitToShownPanel(host):
    shown = host._stack.currentWidget()
    host.setMinimumHeight(max(_PROPERTY_MIN_HEIGHT, shown.minimumSizeHint().height() if shown is not None else 0))


def _propertyHostInitShownOnly(self, parent=None):
    _propertyHostInit(self, parent)
    _limitToShownPanel(self)


def _propertyHostShowRefShownOnly(self, ref):
    _propertyHostShowRef(self, ref)
    _limitToShownPanel(self)


_PropertyHost.__init__ = _propertyHostInitShownOnly
_PropertyHost.showRef = _propertyHostShowRefShownOnly


# R11.26 (owner 2026-12-21; module tail, FF-H712): the eyes follow the 3D view, and a click on an object in the 3D
# view selects it and gives its handles.
_connectNoShownObjects = ResultsWorkspacePage._connectSignalsSlots
_disposeNoShownObjects = ResultsWorkspacePage.dispose


def _connectWithShownObjects(self):
    _connectNoShownObjects(self)
    from .pick_to_select import PickToSelect
    from .shown_objects import ShownObjects
    self._shownObjects = ShownObjects(self)
    self._tree.visibilityModel().setCanvas(self._shownObjects)
    self._tree.visibilityModel().changed.connect(lambda _ref: self._updateStatusStrip())
    self._pickToSelect = PickToSelect(self)


def _disposeWithShownObjects(self):
    for name in ('_pickToSelect', '_shownObjects'):
        part = getattr(self, name, None)
        if part is not None:
            part.dispose()
    _disposeNoShownObjects(self)


def _refreshEyes(page) -> None:
    tree = getattr(page, '_tree', None)
    if tree is not None and hasattr(tree, 'visibilityModel'):
        tree.visibilityModel().refresh()


ResultsWorkspacePage._connectSignalsSlots = _connectWithShownObjects
ResultsWorkspacePage.dispose = _disposeWithShownObjects


# ---------------------------------------------------------------------------
# R11.26: menus, details and the status line in the user's words (RESULTS_GUI_DEFECT_REGISTER.md).
def _dropCommonDuplicate(page, menu) -> None:
    """A surface is duplicated by its own entry; the common block's one cannot (a surface has no owner)."""
    for action in list(menu.actions()):
        if action.text() == page.tr('Duplicate') and not action.isEnabled():
            menu.removeAction(action)


_onCategoryContextBefore = ResultsWorkspacePage._onCategoryContext


def _onCategoryContextAll(self, item, globalPos):
    """The group rows of Surfaces (Planes, Spheres...) had no menu: New, and show or hide them all."""
    for (category, key), groupItem in self._tree._groupItems.items():
        if groupItem is item and category is ResultsCategory.SURFACES and key != 'boundary':
            menu = QMenu(self)
            menu.addAction(self.tr('New...'), lambda: self._tree.clickAction(item))
            state = self._tree.eyeState(item)
            if state is not None:
                menu.addAction(self.tr('Hide all') if state == 'on' else self.tr('Show all'),
                               lambda: self._tree.clickEye(item))
            menu.exec(globalPos)
            return
    _onCategoryContextBefore(self, item, globalPos)


ResultsWorkspacePage._onCategoryContext = _onCategoryContextAll


def _readable(value) -> str:
    if isinstance(value, bool):
        return 'Yes' if value else 'No'
    try:
        return f'{float(value):.6g}'
    except (TypeError, ValueError):
        return str(value)


def _surfaceRowsReadable(self, scaffold):
    """One line per property: x, y, z together, numbers short, the box limits only when the box is in use."""
    if not is_dataclass(scaffold):
        return []
    names = [f.name for f in fields(scaffold)
             if f.name not in self._SKIP and not f.name.startswith('_')
             and not callable(getattr(scaffold, f.name, None))]
    bounded = getattr(scaffold, 'bounded', True)
    rows, done = [], set()
    for name in names:
        if name in done or (not bounded and name.lower().startswith('bound')):
            continue
        triple = [name[:-1] + axis for axis in 'XYZ'] if name.endswith('X') else []
        if triple and all(axis in names for axis in triple):
            done.update(triple)
            rows.append((self._label(name[:-1]), ', '.join(_readable(getattr(scaffold, axis)) for axis in triple)))
        else:
            value = getattr(scaffold, name)
            rows.append((self._label(name), self._value(value) if isinstance(value, (list, tuple)) else _readable(value)))
    return rows[:8]


for _panel in [c for c in list(globals().values()) if isinstance(c, type) and '_surfaceRows' in vars(c)]:
    _panel._surfaceRows = _surfaceRowsReadable
_updateStatusStripAll = ResultsWorkspacePage._updateStatusStrip


def _updateStatusStripKnown(self, surfaceCount=None):
    """Only what is known: no "Active: - | Field: - | Visible: -/-"."""
    _updateStatusStripAll(self, surfaceCount)
    text = self._statusStrip.text()
    parts = [part for part in text.split(' | ') if not part.rstrip().endswith((': -', ': -/-', ': '))]
    self._statusStrip.setText(' | '.join(parts))
    self._statusStrip.setToolTip(self._statusStrip.text())


ResultsWorkspacePage._updateStatusStrip = _updateStatusStripKnown


# The page asks for the whole sheet height (fillsSheet): set in _resultsWorkspacePageInit2b2.


# ---- R11.26: the line below the list (RG-60, RG-89), Record / Stop (RG-139), one time bar (RG-88) ----
def _statusGraphic(page, activeUids):
    """The graphic selected in the list, else the one drawn last."""
    ref = getattr(getattr(page, '_tree', None), 'selectedRef', lambda: None)()
    if ref is not None and ref.category is ResultsCategory.GRAPHICS and ref.owner_uid is not None:
        graphic = page._resolveGraphic(ref.owner_uid)
        if graphic is not None:
            return graphic
    return page._resolveGraphic(activeUids[-1]) if activeUids else None


def _timeOnScreen(page, activeUids) -> str:
    """The time of the drawn graphics (they are always drawn at one time); '-' when nothing is drawn."""
    for uid in reversed(list(activeUids)):
        time = getattr(page._resolveGraphic(uid), 'time', None)
        if time not in (None, ''):
            return str(time)
    return '-'


def _recordWord(page, idle: str) -> str:
    """"Stop recording" while the shown view records, else ``idle``."""
    view = page._viewport.currentView() if getattr(page, '_viewport', None) is not None else None
    controller = getattr(view, '_videoController', None)
    return page.tr('Stop recording') if getattr(controller, 'recording', False) is True else idle


def _showTimeBar(view) -> None:
    from foamflow.view.results.graphics.time_strip import revealTimeStrip
    revealTimeStrip(view)


# The status strip follows the selected object: connected in _resultsWorkspacePageInit2b2.


# ---- R11.26 RG-155: the first and last number of the legend, beside its number format ---- #
def _legendNumbers(graphic) -> tuple:
    from foamflow.view.results.graphics import legend_units
    return legend_units.legendNumbers(graphic)


# R11.26 create: plain surface details, a new surface is shown, a new graphic starts on the shown plane.
import sys as _sys  # noqa: E402

from . import surface_details  # noqa: E402
from .quick_graphic import preselect  # noqa: E402

surface_details.install(_sys.modules[__name__])


# R11.26 plan B: the graphic's options sit on the options bar, the editor windows beside the side panel.
def _installPageLayout() -> None:
    import sys
    from . import page_layout
    page_layout.install(sys.modules[__name__])


_installPageLayout()
