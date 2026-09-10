#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Scene-level tools for the Results 3D view (R3-T7/T10, R4-T3/T4/T6, R5-T3/T4).

Dialogs and helpers driven from the view's scene context menu:
  - vortex-core presets (Q-criterion / lambda2 iso-surface)
  - mirror / periodic repeats
  - background presets
  - standard views, saved (named) views, parallel projection
  - screenshot and video recording

All persisted settings live in Graphic.renderOptions (schema v24).
"""
import json
import logging
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QInputDialog,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QProgressDialog, QPushButton,
                               QSpinBox, QTableWidget, QTableWidgetItem,
                               QVBoxLayout)

from foamflow.base.graphic import props_xml as P
from foamflow.base.render.scene import RepeatConfig

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# Vortex-core presets (R3-T7, G-F4)
# ---------------------------------------------------------------------- #
async def createVortexIsoSurface(parent, graphic, kind: str = 'Q'):
    """One-click Q-criterion / lambda2 iso-surface scaffold with a sensible
    default value. Ensures the collateral field exists first."""
    from foamflow.base.constants import FieldCategory, VectorComponent
    from foamflow.base.field import getFieldInstance
    from foamflow.base.scaffold.iso_surface import IsoSurface
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB

    codeName = 'Q' if kind == 'Q' else 'lambda2'
    try:
        field = getFieldInstance(FieldCategory.COLLATERAL, codeName)
    except Exception:
        QMessageBox.warning(parent, 'Vortex preset',
                            parent.tr(f'Field "{codeName}" is not available. '
                                      'Generate it under Collateral Fields first.'))
        return None

    scaffold = IsoSurface(uuid=uuid4(),
                          name=f'{codeName}-iso',
                          field=field,
                          fieldComponent=VectorComponent.MAGNITUDE,
                          isoValues='1000' if kind == 'Q' else '-1000',
                          surfacePerValue=1,
                          spacing='1')
    await ScaffoldsDB().addScaffold(scaffold)
    return scaffold


# ---------------------------------------------------------------------- #
# Mirror / periodic repeats (R3-T10, G-F5)
# ---------------------------------------------------------------------- #
class RepeatsDialog(QDialog):
    def __init__(self, parent, graphic, sceneManager):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Mirror / Periodic Repeats'))
        self._graphic = graphic
        self._scene = sceneManager
        props = graphic.renderOptions

        layout = QVBoxLayout(self)

        mirrorBox = QGroupBox(self.tr('Mirror plane'))
        form = QFormLayout(mirrorBox)
        self._mirrorOn = QCheckBox(self.tr('Enabled'))
        self._mirrorOn.setObjectName('mirrorOn')
        self._mirrorOn.setChecked(P.getBool(props, 'repeats.mirror'))
        form.addRow(self._mirrorOn)
        self._mirrorOrigin = QLineEdit(','.join(
            str(x) for x in P.getFloats(props, 'repeats.mirrorOrigin', (0, 0, 0))))
        self._mirrorOrigin.setObjectName('mirrorOrigin')
        form.addRow(self.tr('Origin'), self._mirrorOrigin)
        self._mirrorNormal = QLineEdit(','.join(
            str(x) for x in P.getFloats(props, 'repeats.mirrorNormal', (0, 1, 0))))
        self._mirrorNormal.setObjectName('mirrorNormal')
        form.addRow(self.tr('Normal'), self._mirrorNormal)
        layout.addWidget(mirrorBox)

        periodicBox = QGroupBox(self.tr('Periodic repeats'))
        form = QFormLayout(periodicBox)
        self._count = QSpinBox(minimum=0, maximum=360)
        self._count.setObjectName('count')
        self._count.setValue(P.getInt(props, 'repeats.count', 0))
        form.addRow(self.tr('Copies (0 = off)'), self._count)
        self._axis = QLineEdit(','.join(
            str(x) for x in P.getFloats(props, 'repeats.axis', (0, 0, 1))))
        self._axis.setObjectName('axis')
        form.addRow(self.tr('Axis'), self._axis)
        self._angle = QDoubleSpinBox(decimals=2, minimum=0.0, maximum=360.0)
        self._angle.setObjectName('angle')
        self._angle.setValue(P.getFloat(props, 'repeats.angle', 60.0))
        form.addRow(self.tr('Sector angle (deg)'), self._angle)
        layout.addWidget(periodicBox)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def applyRepeats(self):
        props = self._graphic.renderOptions
        props['repeats.mirror'] = 'true' if self._mirrorOn.isChecked() else 'false'
        for key, edit in (('repeats.mirrorOrigin', self._mirrorOrigin),
                          ('repeats.mirrorNormal', self._mirrorNormal),
                          ('repeats.axis', self._axis)):
            try:
                P.setFloats(props, key, [float(x) for x in edit.text().split(',')])
            except ValueError:
                pass
        props['repeats.count'] = str(self._count.value())
        props['repeats.angle'] = str(self._angle.value())
        self._graphic.saveToCoreDB()
        applyRepeatOptions(self._graphic, self._scene)


def applyRepeatOptions(graphic, sceneManager):
    """Build RepeatConfig from renderOptions and apply (also on restore)."""
    props = graphic.renderOptions
    mirrors = []
    if P.getBool(props, 'repeats.mirror'):
        mirrors.append((P.getFloats(props, 'repeats.mirrorOrigin', (0, 0, 0)),
                        P.getFloats(props, 'repeats.mirrorNormal', (0, 1, 0))))
    cfg = RepeatConfig(mirrorPlanes=mirrors,
                       periodicCount=P.getInt(props, 'repeats.count', 0),
                       periodicAxis=P.getFloats(props, 'repeats.axis', (0, 0, 1)),
                       periodicAngleDeg=P.getFloat(props, 'repeats.angle', 60.0))
    sceneManager.setRepeats(cfg)


# ---------------------------------------------------------------------- #
# Viewports (G3-T5)
# ---------------------------------------------------------------------- #
class ViewportsDialog(QDialog):
    def __init__(self, parent, graphic, controls):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Viewports'))
        self._graphic = graphic
        self._controls = list(controls)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        self._layout = QComboBox()
        self._layout.setObjectName('layout')
        for label, value in ((self.tr('Single'), '1'),
                             (self.tr('Two horizontal'), '2h'),
                             (self.tr('Two vertical'), '2v'),
                             (self.tr('Four'), '4')):
            self._layout.addItem(label, value)
        self._layout.setCurrentIndex(max(0, self._layout.findData(
            graphic.renderOptions.get('viewports.layout', '1'))))
        form.addRow(self.tr('Layout'), self._layout)
        self._linked = QCheckBox(self.tr('Linked cameras'))
        self._linked.setObjectName('linked')
        self._linked.setChecked(P.getBool(graphic.renderOptions,
                                          'viewports.linked', True))
        form.addRow(self._linked)
        layout.addLayout(form)

        self._table = QTableWidget(len(self._controls), 5)
        self._table.setHorizontalHeaderLabels(
            [self.tr('Item'), '1', '2', '3', '4'])
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        matrix = self._readMatrix()
        for row, control in enumerate(self._controls):
            self._table.setItem(row, 0, QTableWidgetItem(control.displayItem.name))
            key = str(control.displayItem.scaffoldUuid)
            flags = matrix.get(key, [True, True, True, True])
            for col in range(1, 5):
                item = QTableWidgetItem('')
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable
                              | Qt.ItemFlag.ItemIsEnabled)
                checked = flags[col - 1] if col - 1 < len(flags) else True
                item.setCheckState(Qt.CheckState.Checked if checked
                                   else Qt.CheckState.Unchecked)
                self._table.setItem(row, col, item)
        layout.addWidget(self._table)
        self._layout.currentIndexChanged.connect(self._updateColumns)
        self._updateColumns()

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _readMatrix(self):
        try:
            data = json.loads(self._graphic.renderOptions.get('viewports.matrix', '{}'))
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}

    def _viewportCount(self):
        return {'1': 1, '2h': 2, '2v': 2, '4': 4}.get(
            self._layout.currentData(), 1)

    def _updateColumns(self):
        count = self._viewportCount()
        for col in range(1, 5):
            self._table.setColumnHidden(col, col > count)

    def state(self):
        count = self._viewportCount()
        matrix = {}
        for row, control in enumerate(self._controls):
            key = str(control.displayItem.scaffoldUuid)
            flags = []
            for col in range(1, count + 1):
                item = self._table.item(row, col)
                flags.append(item.checkState() == Qt.CheckState.Checked)
            matrix[key] = flags
        return self._layout.currentData(), self._linked.isChecked(), matrix


# ---------------------------------------------------------------------- #
# Views (R5-T4, V-1/V-2)
# ---------------------------------------------------------------------- #
def saveNamedView(parent, graphic, sceneManager):
    name, ok = QInputDialog.getText(parent, parent.tr('Save View'),
                                    parent.tr('View name:'))
    if not ok or not name.strip():
        return
    views = json.loads(graphic.renderOptions.get('views.named', '{}'))
    views[name.strip()] = sceneManager.serializeCamera()
    graphic.renderOptions['views.named'] = json.dumps(views)
    graphic.saveToCoreDB()


def restoreNamedView(parent, graphic, sceneManager, refresh):
    views = json.loads(graphic.renderOptions.get('views.named', '{}'))
    if not views:
        QMessageBox.information(parent, parent.tr('Views'),
                                parent.tr('No saved views in this report.'))
        return
    name, ok = QInputDialog.getItem(parent, parent.tr('Restore View'),
                                    parent.tr('View:'), sorted(views), 0, False)
    if ok and name in views:
        sceneManager.restoreCamera(views[name])
        refresh()


class CameraAnimationDialog(QDialog):
    def __init__(self, parent, graphic):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Camera Animation'))
        self._views = json.loads(graphic.renderOptions.get('views.named', '{}'))

        layout = QVBoxLayout(self)
        self._list = QListWidget()
        self._list.setObjectName('list')
        self._list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        for name in sorted(self._views):
            item = QListWidgetItem(name)
            item.setSelected(True)
            self._list.addItem(item)
        layout.addWidget(self._list)

        row = QHBoxLayout()
        up = QPushButton(self.tr('Up'))
        up.setObjectName('initUp')
        down = QPushButton(self.tr('Down'))
        down.setObjectName('initDown')
        up.clicked.connect(lambda: self._move(-1))
        down.clicked.connect(lambda: self._move(1))
        row.addWidget(up)
        row.addWidget(down)
        row.addStretch()
        layout.addLayout(row)

        form = QFormLayout()
        self._duration = QDoubleSpinBox(decimals=2, minimum=0.1, maximum=3600.0)
        self._duration.setObjectName('duration')
        self._duration.setValue(P.getFloat(graphic.renderOptions, 'camera.duration', 4.0))
        form.addRow(self.tr('Duration (s)'), self._duration)
        self._fps = QDoubleSpinBox(decimals=1, minimum=1.0, maximum=120.0)
        self._fps.setObjectName('cameraAnimationFps')
        self._fps.setValue(P.getFloat(graphic.renderOptions, 'camera.fps', 24.0))
        form.addRow(self.tr('fps'), self._fps)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _move(self, direction: int):
        row = self._list.currentRow()
        newRow = row + direction
        if row < 0 or newRow < 0 or newRow >= self._list.count():
            return
        item = self._list.takeItem(row)
        self._list.insertItem(newRow, item)
        self._list.setCurrentRow(newRow)

    def selectedKeyframes(self):
        from foamflow.base.render.animation import CameraKeyframe
        frames = []
        selected = {i.text() for i in self._list.selectedItems()}
        for i in range(self._list.count()):
            name = self._list.item(i).text()
            if name in selected:
                frames.append(CameraKeyframe(name, self._views[name]))
        return frames

    def duration(self):
        return self._duration.value()

    def fps(self):
        return self._fps.value()


async def runCameraAnimation(parent, graphic, sceneManager, refresh,
                             videoController=None):
    dialog = CameraAnimationDialog(parent, graphic)
    if not dialog._views:
        QMessageBox.information(parent, parent.tr('Camera Animation'),
                                parent.tr('Save at least two named views first.'))
        return
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return
    keyframes = dialog.selectedKeyframes()
    if len(keyframes) < 2:
        QMessageBox.information(parent, parent.tr('Camera Animation'),
                                parent.tr('Select at least two named views.'))
        return

    from foamflow.base.render.animation import CameraAnimator
    animator = CameraAnimator(keyframes, dialog.duration(), dialog.fps())
    graphic.renderOptions['camera.duration'] = str(dialog.duration())
    graphic.renderOptions['camera.fps'] = str(dialog.fps())
    graphic.saveToCoreDB()

    renderer = sceneManager.renderer()
    camera = renderer.GetActiveCamera()
    for frame in range(animator.frameCount()):
        animator.applyFrame(camera, frame)
        renderer.ResetCameraClippingRange()
        refresh()
        if videoController is not None and videoController.recording:
            videoController.grab()
        import asyncio
        await asyncio.sleep(0)


# ---------------------------------------------------------------------- #
# Annotations (R5-T2)
# ---------------------------------------------------------------------- #
class AnnotationsDialog(QDialog):
    def __init__(self, parent, graphic):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Annotations'))
        self._graphic = graphic
        data = self._load()

        layout = QVBoxLayout(self)
        self._table = QTableWidget(0, 4)
        self._table.setHorizontalHeaderLabels(
            [self.tr('Text'), self.tr('X'), self.tr('Y'), self.tr('Size')])
        self._table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self._table)

        for item in data.get('texts', []):
            self._appendTextRow(item)

        row = QHBoxLayout()
        add = QPushButton(self.tr('Add Text'))
        add.setObjectName('initAdd')
        remove = QPushButton(self.tr('Remove Selected'))
        remove.setObjectName('initRemove')
        add.clicked.connect(lambda: self._appendTextRow(
            {'text': '', 'x': 20, 'y': 40, 'size': 18}))
        remove.clicked.connect(self._removeSelected)
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch()
        layout.addLayout(row)

        form = QFormLayout()
        self._ruler = QCheckBox(self.tr('Scale ruler'))
        self._ruler.setObjectName('ruler')
        self._ruler.setChecked(bool(data.get('ruler')))
        form.addRow(self._ruler)
        self._logo = QLineEdit(str(data.get('logo', '')))
        self._logo.setObjectName('logo')
        browse = QPushButton(self.tr('Browse...'))
        browse.setObjectName('annotationLogoBrowse')
        browse.clicked.connect(self._browseLogo)
        logoRow = QHBoxLayout()
        logoRow.addWidget(self._logo)
        logoRow.addWidget(browse)
        form.addRow(self.tr('Logo'), logoRow)
        self._corner = QComboBox()
        self._corner.setObjectName('corner')
        for name in ('bottom-right', 'bottom-left', 'top-right', 'top-left'):
            self._corner.addItem(name, name)
        self._corner.setCurrentIndex(max(0, self._corner.findData(
            data.get('logoCorner', 'bottom-right'))))
        form.addRow(self.tr('Logo corner'), self._corner)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _load(self):
        raw = self._graphic.renderOptions.get('annotations', '{}')
        try:
            return json.loads(raw)
        except ValueError:
            return {}

    def _appendTextRow(self, item):
        row = self._table.rowCount()
        self._table.insertRow(row)
        values = [item.get('text', ''), item.get('x', 20),
                  item.get('y', 40), item.get('size', 18)]
        for col, value in enumerate(values):
            self._table.setItem(row, col, QTableWidgetItem(str(value)))

    def _removeSelected(self):
        rows = sorted({i.row() for i in self._table.selectedIndexes()},
                      reverse=True)
        for row in rows:
            self._table.removeRow(row)

    def _browseLogo(self):
        fileName, _ = QFileDialog.getOpenFileName(
            self, self.tr('Logo'), '', 'Images (*.png *.jpg *.jpeg *.bmp);;All (*)')
        if fileName:
            self._logo.setText(fileName)

    def annotations(self):
        texts = []
        for row in range(self._table.rowCount()):
            def cell(col, default=''):
                item = self._table.item(row, col)
                return item.text() if item is not None else default
            text = cell(0).strip()
            if not text:
                continue
            try:
                x = float(cell(1, '20'))
                y = float(cell(2, '40'))
                size = int(float(cell(3, '18')))
            except ValueError:
                x, y, size = 20.0, 40.0, 18
            texts.append({'text': text, 'x': x, 'y': y, 'size': size})
        return {
            'texts': texts,
            'ruler': self._ruler.isChecked(),
            'logo': self._logo.text().strip(),
            'logoCorner': self._corner.currentData(),
        }


def applyAnnotations(graphic, sceneManager):
    raw = graphic.renderOptions.get('annotations', '{}')
    try:
        data = json.loads(raw)
    except ValueError:
        data = {}
    sceneManager.clearTextAnnotations()
    for i, item in enumerate(data.get('texts', [])):
        sceneManager.addTextAnnotation(
            f'text-{i}', item.get('text', ''),
            (float(item.get('x', 20)), float(item.get('y', 40))),
            int(item.get('size', 18)))
    sceneManager.showScaleRuler(bool(data.get('ruler')))
    sceneManager.setLogoOverlay(data.get('logo') or None,
                                data.get('logoCorner', 'bottom-right'))


def editAnnotations(parent, graphic, sceneManager, refresh):
    dialog = AnnotationsDialog(parent, graphic)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return
    graphic.renderOptions['annotations'] = json.dumps(dialog.annotations())
    graphic.saveToCoreDB()
    applyAnnotations(graphic, sceneManager)
    refresh()


# ---------------------------------------------------------------------- #
# Screenshot / video (R4-T3 / R4-T4)
# ---------------------------------------------------------------------- #
class ScreenshotDialog(QDialog):
    def __init__(self, parent, baseSize=(0, 0), defaultPath: str = '',
                 previewPixmap=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Screenshot'))
        self._baseSize = baseSize
        layout = QVBoxLayout(self)
        form = QFormLayout()
        pathRow = QHBoxLayout()
        self._path = QLineEdit(defaultPath)
        self._path.setObjectName('screenshotPath')
        pathRow.addWidget(self._path, 1)
        browse = QPushButton(self.tr('Browse...'))
        browse.setObjectName('screenshotBrowse')
        browse.clicked.connect(self._browse)
        pathRow.addWidget(browse)
        form.addRow(self.tr('Output file'), pathRow)

        self._format = QComboBox()
        self._format.setObjectName('screenshotFormat')
        self._format.addItem('PNG', '.png')
        self._format.addItem('JPEG', '.jpg')
        self._format.addItem('TIFF', '.tiff')
        suffix = Path(defaultPath).suffix.lower()
        if suffix in ('.jpg', '.jpeg'):
            self._format.setCurrentIndex(1)
        elif suffix in ('.tif', '.tiff'):
            self._format.setCurrentIndex(2)
        self._format.currentIndexChanged.connect(self._formatChanged)
        form.addRow(self.tr('Format'), self._format)
        self._scale = QSpinBox(minimum=1, maximum=8)
        self._scale.setObjectName('screenshotScale')
        self._scale.setValue(1)
        self._scale.valueChanged.connect(self._updateResolution)
        form.addRow(self.tr('Size multiplier'), self._scale)
        self._quality = QSpinBox(minimum=1, maximum=100)
        self._quality.setObjectName('screenshotQuality')
        self._quality.setValue(95)
        form.addRow(self.tr('JPEG quality'), self._quality)
        self._dpi = QSpinBox(minimum=0, maximum=2400)
        self._dpi.setObjectName('dpi')
        self._dpi.setValue(300)
        self._dpi.setSpecialValueText(self.tr('not written'))
        form.addRow(self.tr('DPI metadata'), self._dpi)
        self._samples = QSpinBox(minimum=0, maximum=64)
        self._samples.setObjectName('samples')
        self._samples.setValue(8)
        self._samples.setSpecialValueText(self.tr('current view setting'))
        form.addRow(self.tr('Anti-alias samples'), self._samples)
        self._resolution = QLabel('')
        form.addRow(self.tr('Output resolution'), self._resolution)
        self._transparent = QCheckBox(self.tr('Transparent background'))
        self._transparent.setObjectName('transparent')
        form.addRow(self._transparent)
        self._whitePaper = QCheckBox(self.tr('White-paper preset (white bg)'))
        self._whitePaper.setObjectName('whitePaper')
        form.addRow(self._whitePaper)
        self._legend = QCheckBox(self.tr('Include color legend'))
        self._legend.setObjectName('screenshotLegend')
        self._legend.setChecked(True)
        form.addRow(self._legend)
        self._annotations = QCheckBox(self.tr('Include annotations'))
        self._annotations.setObjectName('screenshotAnnotations')
        self._annotations.setChecked(True)
        form.addRow(self._annotations)
        self._preview = QLabel(self.tr('Preview unavailable'))
        self._preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview.setMinimumSize(180, 100)
        if previewPixmap is not None:
            self._preview.setPixmap(previewPixmap)
        else:
            self._preview.setEnabled(False)
        form.addRow(self.tr('Preview'), self._preview)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._updateResolution()
        self._formatChanged()

    def _browse(self):
        suffix = self._format.currentData() or '.png'
        fileName, _ = QFileDialog.getSaveFileName(
            self, self.tr('Save Screenshot'), self._path.text(),
            'PNG (*.png);;JPEG (*.jpg);;TIFF (*.tif *.tiff)')
        if fileName:
            self._path.setText(str(Path(fileName).with_suffix(suffix)))

    def _formatChanged(self):
        text = self._path.text().strip()
        suffix = self._format.currentData() or '.png'
        if text:
            self._path.setText(str(Path(text).with_suffix(suffix)))
        self._quality.setEnabled(suffix in ('.jpg', '.jpeg'))

    def _updateResolution(self):
        w, h = self._baseSize
        if w and h:
            s = self._scale.value()
            self._resolution.setText(f'{w * s} x {h * s} px')
        else:
            self._resolution.setText(self.tr('matches the view'))

    def options(self):
        text = self._path.text().strip()
        path = Path(text) if text else None
        suffix = self._format.currentData() or '.png'
        if path is not None and path.suffix.lower() not in (
                '.png', '.jpg', '.jpeg', '.tif', '.tiff'):
            path = path.with_suffix(suffix)
        return {
            'path': path,
            'scale': self._scale.value(),
            'transparent': self._transparent.isChecked(),
            'whitePaper': self._whitePaper.isChecked(),
            'quality': self._quality.value(),
            'dpi': self._dpi.value(),
            'samples': self._samples.value(),
            'includeLegend': self._legend.isChecked(),
            'includeAnnotations': self._annotations.isChecked(),
        }


def takeScreenshot(parent, renderWindow, sceneManager, refresh):
    from foamflow.base.render.exporters import (defaultMediaDir, saveScreenshot,
                                                suggestedFileName)
    from foamflow.openfoam.file_system import FileSystem

    size = tuple(renderWindow.GetSize()) if renderWindow is not None else (0, 0)
    mediaDir = defaultMediaDir(FileSystem.caseRoot())
    default = str(mediaDir / suggestedFileName('view', 'png')) if mediaDir else ''
    dialog = ScreenshotDialog(parent, baseSize=size, defaultPath=default,
                              previewPixmap=_previewPixmap(renderWindow))
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return
    options = dialog.options()
    path = options['path']
    if path is None:
        return
    if options['whitePaper']:
        sceneManager.applyBackgroundPreset('white-paper')
        refresh()
    restoreOverlays = _temporarilyApplyExportOverlays(
        sceneManager,
        includeLegend=options['includeLegend'],
        includeAnnotations=options['includeAnnotations'])
    try:
        refresh()
        savedPath = saveScreenshot(renderWindow, path,
                                   magnification=options['scale'],
                                   transparentBackground=options['transparent'],
                                   quality=options['quality'],
                                   samples=options['samples'],
                                   dpi=options['dpi'])
        from foamflow.services.results.media_service import MediaService
        MediaService().announce(savedPath)
        window = parent.window()
        if hasattr(window, 'statusBar'):
            window.statusBar().showMessage(
                parent.tr('Saved {}').format(savedPath), 8000)
        return savedPath
    finally:
        restoreOverlays()
        if options['whitePaper']:
            sceneManager.applyBackgroundPreset('default')
        refresh()


def _temporarilyApplyExportOverlays(sceneManager, includeLegend: bool = True,
                                    includeAnnotations: bool = True):
    renderer = getattr(sceneManager, '_renderer', None)
    removedScalarBar = None
    removedAnnotations = None
    removedTimeStamp = None

    if renderer is not None and not includeLegend:
        removedScalarBar = getattr(sceneManager, '_scalarBar', None)
        if removedScalarBar is not None:
            renderer.RemoveActor2D(removedScalarBar)
            sceneManager._scalarBar = None

    if renderer is not None and not includeAnnotations:
        annotations = getattr(sceneManager, '_textAnnotations', None)
        if annotations:
            removedAnnotations = dict(annotations)
            for actor in removedAnnotations.values():
                renderer.RemoveActor2D(actor)
            annotations.clear()
        removedTimeStamp = getattr(sceneManager, '_timeStamp', None)
        if removedTimeStamp is not None:
            renderer.RemoveActor2D(removedTimeStamp)
            sceneManager._timeStamp = None

    def restore():
        if renderer is None:
            return
        if removedScalarBar is not None:
            renderer.AddActor2D(removedScalarBar)
            sceneManager._scalarBar = removedScalarBar
        if removedAnnotations:
            for key, actor in removedAnnotations.items():
                renderer.AddActor2D(actor)
                sceneManager._textAnnotations[key] = actor
        if removedTimeStamp is not None:
            renderer.AddActor2D(removedTimeStamp)
            sceneManager._timeStamp = removedTimeStamp

    return restore


def _previewPixmap(renderWindow, maxWidth: int = 240):
    if renderWindow is None:
        return None
    try:
        import numpy as np
        from vtkmodules.util.numpy_support import vtk_to_numpy
        from vtkmodules.vtkRenderingCore import vtkWindowToImageFilter

        renderWindow.Render()
        w2i = vtkWindowToImageFilter()
        w2i.SetInput(renderWindow)
        w2i.SetInputBufferTypeToRGB()
        w2i.ReadFrontBufferOff()
        w2i.Update()
        image = w2i.GetOutput()
        width, height, _depth = image.GetDimensions()
        if width <= 0 or height <= 0:
            return None
        scalars = image.GetPointData().GetScalars()
        if scalars is None:
            return None
        arr = vtk_to_numpy(scalars).reshape(height, width, 3)
        arr = np.ascontiguousarray(np.flipud(arr))
        qimage = QImage(arr.data, width, height, width * 3,
                        QImage.Format.Format_RGB888).copy()
        return QPixmap.fromImage(qimage).scaledToWidth(
            maxWidth, Qt.TransformationMode.SmoothTransformation)
    except Exception:
        logger.debug('screenshot preview generation failed', exc_info=True)
        return None


class VideoSettingsDialog(QDialog):
    """Video output, quality, resolution and optional time-frame range."""

    def __init__(self, parent, fps: float = 15.0, baseSize=(0, 0),
                 defaultPath: str = '', frameCount: int = 0,
                 currentFrame: int = 0):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Recording settings'))
        self._baseSize = baseSize
        self._frameCount = max(0, int(frameCount))
        layout = QVBoxLayout(self)
        form = QFormLayout()
        pathRow = QHBoxLayout()
        self._path = QLineEdit(defaultPath)
        self._path.setObjectName('videoPath')
        pathRow.addWidget(self._path, 1)
        browse = QPushButton(self.tr('Browse...'))
        browse.setObjectName('videoBrowse')
        browse.clicked.connect(self._browse)
        pathRow.addWidget(browse)
        form.addRow(self.tr('Output file'), pathRow)

        self._format = QComboBox()
        self._format.setObjectName('videoFormat')
        self._format.addItem('MP4', '.mp4')
        self._format.addItem('GIF', '.gif')
        self._format.addItem('PNG Sequence', '.png')
        suffix = Path(defaultPath).suffix.lower()
        if suffix == '.gif':
            self._format.setCurrentIndex(1)
        elif suffix == '.png':
            self._format.setCurrentIndex(2)
        self._format.currentIndexChanged.connect(self._formatChanged)
        form.addRow(self.tr('Format'), self._format)

        self._fps = QDoubleSpinBox(decimals=1, minimum=1.0, maximum=120.0)
        self._fps.setObjectName('videoFps')
        self._fps.setValue(max(1.0, float(fps)))
        self._fps.valueChanged.connect(lambda _value: self._rangeToggled(
            self._range.isChecked()))
        form.addRow(self.tr('Frame rate (fps)'), self._fps)
        self._duration = QLabel('')
        form.addRow(self.tr('Duration'), self._duration)
        self._scale = QSpinBox(minimum=1, maximum=4)
        self._scale.setObjectName('videoScale')
        self._scale.setValue(1)
        self._scale.valueChanged.connect(self._updateResolution)
        form.addRow(self.tr('Size multiplier'), self._scale)
        self._quality = QSpinBox(minimum=1, maximum=100)
        self._quality.setObjectName('videoQuality')
        self._quality.setValue(85)
        form.addRow(self.tr('Quality'), self._quality)
        self._bitrate = QSpinBox(minimum=0, maximum=200000)
        self._bitrate.setObjectName('bitrate')
        self._bitrate.setValue(0)
        self._bitrate.setSpecialValueText(self.tr('automatic'))
        form.addRow(self.tr('Bitrate (kbps)'), self._bitrate)
        self._resolution = QLabel('')
        form.addRow(self.tr('Output resolution'), self._resolution)
        self._loop = QCheckBox(self.tr('Loop GIF'))
        self._loop.setObjectName('loop')
        self._loop.setChecked(True)
        form.addRow('', self._loop)
        self._offscreen = QCheckBox(self.tr('Use off-screen rendering when available'))
        self._offscreen.setObjectName('offscreen')
        form.addRow('', self._offscreen)
        self._legend = QCheckBox(self.tr('Include color legend'))
        self._legend.setObjectName('videoLegend')
        self._legend.setChecked(True)
        form.addRow('', self._legend)
        self._annotations = QCheckBox(self.tr('Include annotations'))
        self._annotations.setObjectName('videoAnnotations')
        self._annotations.setChecked(True)
        form.addRow('', self._annotations)
        self._range = QCheckBox(self.tr('Record time-frame range now'))
        self._range.setObjectName('range')
        self._range.setEnabled(self._frameCount > 1)
        self._range.toggled.connect(self._rangeToggled)
        form.addRow('', self._range)
        self._start = QSpinBox(minimum=1, maximum=max(1, self._frameCount))
        self._start.setObjectName('start')
        self._start.setValue(min(max(1, currentFrame + 1), max(1, self._frameCount)))
        self._start.valueChanged.connect(lambda _value: self._rangeToggled(
            self._range.isChecked()))
        self._end = QSpinBox(minimum=1, maximum=max(1, self._frameCount))
        self._end.setObjectName('end')
        self._end.setValue(max(1, self._frameCount))
        self._end.valueChanged.connect(lambda _value: self._rangeToggled(
            self._range.isChecked()))
        form.addRow(self.tr('Start frame'), self._start)
        form.addRow(self.tr('End frame'), self._end)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._updateResolution()
        self._rangeToggled(False)
        self._formatChanged()

    def _browse(self):
        suffix = self._format.currentData() or '.mp4'
        filterText = 'MP4 (*.mp4);;GIF (*.gif);;PNG Sequence (*.png)'
        fileName, _ = QFileDialog.getSaveFileName(
            self, self.tr('Record Video'), self._path.text(), filterText)
        if fileName:
            self._path.setText(str(Path(fileName).with_suffix(suffix)))

    def _formatChanged(self):
        text = self._path.text().strip()
        if text:
            self._path.setText(str(Path(text).with_suffix(self._format.currentData())))
        suffix = self._format.currentData() or '.mp4'
        self._bitrate.setEnabled(suffix == '.mp4')
        self._loop.setEnabled(suffix == '.gif')
        self._quality.setEnabled(suffix in ('.mp4', '.gif'))

    def _rangeToggled(self, enabled):
        self._start.setEnabled(enabled and self._frameCount > 1)
        self._end.setEnabled(enabled and self._frameCount > 1)
        frames = (max(self._start.value(), self._end.value())
                  - min(self._start.value(), self._end.value()) + 1
                  if enabled and self._frameCount > 1 else 0)
        if frames:
            self._duration.setText(self.tr('{0} frames, {1:.2f} s').format(
                frames, frames / max(1.0, self._fps.value())))
        else:
            self._duration.setText(self.tr('manual recording'))

    def _updateResolution(self):
        w, h = self._baseSize
        if w and h:
            s = self._scale.value()
            self._resolution.setText(f'{w * s} x {h * s} px')
        else:
            self._resolution.setText(self.tr('matches the view'))

    def options(self):
        text = self._path.text().strip()
        path = Path(text) if text else None
        suffix = self._format.currentData() or '.mp4'
        if path is not None and path.suffix.lower() not in ('.mp4', '.gif', '.png'):
            path = path.with_suffix(suffix)
        start = min(self._start.value(), self._end.value()) - 1
        end = max(self._start.value(), self._end.value()) - 1
        return {
            'path': path,
            'fps': self._fps.value(),
            'scale': self._scale.value(),
            'quality': self._quality.value(),
            'bitrate': self._bitrate.value(),
            'loop': self._loop.isChecked(),
            'offscreen': self._offscreen.isChecked(),
            'includeLegend': self._legend.isChecked(),
            'includeAnnotations': self._annotations.isChecked(),
            'recordRange': self._range.isChecked() and self._frameCount > 1,
            'frameStart': start,
            'frameEnd': end,
        }


class VideoRecordingController:
    """Records every refresh into MP4 (imageio-ffmpeg) or GIF fallback (R4-T4)."""

    def __init__(self, renderWindow):
        self._renderWindow = renderWindow
        self._recorder = None
        self.settings = {}
        self._restoreOverlays = lambda: None
        self._refresh = None
        self._progress = None
        self._frameCount = 0

    @property
    def recording(self) -> bool:
        return self._recorder is not None

    @property
    def cancelRequested(self) -> bool:
        return bool(self._progress is not None and self._progress.wasCanceled())

    def start(self, parent, fps: float = 15.0, frameCount: int = 0,
              currentFrame: int = 0, sceneManager=None, refresh=None):
        if self.recording:
            return True
        from foamflow.base.render.exporters import (VideoRecorder,
                                                    defaultMediaDir,
                                                    suggestedFileName)
        from foamflow.openfoam.file_system import FileSystem

        size = (tuple(self._renderWindow.GetSize())
                if self._renderWindow is not None else (0, 0))
        mediaDir = defaultMediaDir(FileSystem.caseRoot())
        default = (str(mediaDir / suggestedFileName('animation', 'mp4'))
                   if mediaDir else '')
        dialog = VideoSettingsDialog(parent, fps=fps, baseSize=size,
                                     defaultPath=default,
                                     frameCount=frameCount,
                                     currentFrame=currentFrame)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        self.settings = dialog.options()
        if self.settings.get('path') is None:
            return False
        self._restoreOverlays = _temporarilyApplyExportOverlays(
            sceneManager,
            includeLegend=self.settings.get('includeLegend', True),
            includeAnnotations=self.settings.get('includeAnnotations', True))
        self._refresh = refresh
        if self._refresh is not None:
            self._refresh()
        try:
            self._recorder = VideoRecorder(
                self.settings['path'],
                fps=self.settings['fps'],
                scale=self.settings['scale'],
                quality=self.settings['quality'],
                bitrate=self.settings.get('bitrate', 0),
                loop=self.settings.get('loop', True),
                offscreen=self.settings.get('offscreen', False))
        except Exception:
            self._restoreOverlays()
            if self._refresh is not None:
                self._refresh()
            self._restoreOverlays = lambda: None
            self._refresh = None
            raise
        self._openProgress(parent)
        return True

    def _openProgress(self, parent):
        if not self.settings.get('recordRange'):
            self._progress = None
            self._frameCount = 0
            return
        start = int(self.settings.get('frameStart', 0))
        end = int(self.settings.get('frameEnd', start))
        self._frameCount = abs(end - start) + 1
        self._progress = QProgressDialog(
            parent.tr('Recording frames...'), parent.tr('Cancel'),
            0, max(1, self._frameCount), parent)
        self._progress.setWindowTitle(parent.tr('Record Video'))
        # Recording is a viewport workflow; keep orbit/pan and cancellation
        # available while the range is captured.
        self._progress.setWindowModality(Qt.WindowModality.NonModal)
        self._progress.setMinimumDuration(0)
        self._progress.setValue(0)
        self._progress.show()

    def grab(self):
        if self._recorder is not None:
            try:
                self._recorder.addFrame(self._renderWindow)
                if self._progress is not None:
                    self._progress.setValue(min(
                        self._progress.value() + 1,
                        self._progress.maximum()))
            except Exception:
                logger.exception('video frame grab failed')

    def stop(self, parent):
        if self._recorder is None:
            return None
        path = None
        try:
            path = self._recorder.finish()
            from foamflow.services.results.media_service import MediaService
            MediaService().announce(path)
            window = parent.window()
            if hasattr(window, 'statusBar'):
                window.statusBar().showMessage(
                    parent.tr('Saved {}').format(path), 8000)
        except Exception as exc:
            QMessageBox.warning(parent, parent.tr('Record Video'), str(exc))
        finally:
            self._restoreOverlays()
            if self._refresh is not None:
                self._refresh()
            self._recorder = None
            self.settings = {}
            self._restoreOverlays = lambda: None
            self._refresh = None
            if self._progress is not None:
                self._progress.setValue(self._progress.maximum())
                self._progress.close()
            self._progress = None
            self._frameCount = 0
        return path


# ---------------------------------------------------------------------- #
# Camera keyframes / orbit (R4-T6)
# ---------------------------------------------------------------------- #
def makeOrbitFrames(renderer, nFrames: int = 120):
    """Generator that yields after each azimuth step of a 360-degree orbit."""
    camera = renderer.GetActiveCamera()
    step = 360.0 / max(1, nFrames)
    for _ in range(nFrames):
        camera.Azimuth(step)
        renderer.ResetCameraClippingRange()
        yield
