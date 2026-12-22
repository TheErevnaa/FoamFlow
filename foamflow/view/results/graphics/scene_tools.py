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
import math
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QInputDialog,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QProgressDialog, QPushButton,
                               QSpinBox, QTableWidget, QTableWidgetItem,
                               QVBoxLayout)

from foamflow.base.graphic import props_xml as P
from foamflow.base.render.scene import RepeatConfig, repeatVector
from foamflow.view.theming import status_colors

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# Vortex-core presets (R3-T7, G-F4)
# ---------------------------------------------------------------------- #
async def createVortexIsoSurface(parent, graphic, kind: str = 'Q', value=None):
    """One-click Q-criterion / lambda2 iso-surface scaffold with a sensible
    default value. Ensures the collateral field exists first.

    lambda2 (W4-GFX-D9): the field is OpenFOAM 13's ``Lambda2`` (= -lambda2,
    positive in vortex cores), made at the graphic's time by
    ``vortex_fields.ensure_lambda2`` (v13 foamPostProcess) when absent.  The
    iso-value (``value``, else ``vortex_fields.default_iso``) is checked with
    ``vortex_fields.check_iso``; a surface that cannot draw raises
    ``vortex_fields.Lambda2Error`` (uniform field / value out of range / run
    failure) instead of adding an empty scaffold."""
    from foamflow.base.constants import FieldCategory, VectorComponent
    from foamflow.base.field import getFieldInstance
    from foamflow.base.scaffold.iso_surface import IsoSurface
    from foamflow.commands.results_graphics import client as _gclient

    codeName = 'Q' if kind == 'Q' else 'lambda2'
    try:
        field = getFieldInstance(FieldCategory.COLLATERAL, codeName)
    except Exception:
        QMessageBox.warning(parent, 'Vortex preset',
                            parent.tr('Field "{0}" is not available. '
                                      'Generate it under Collateral Fields first.').format(codeName))
        return None

    isoValue = '1000'
    if kind != 'Q':
        isoValue = await _lambda2IsoValue(graphic, value)
    else:       # FA-RR3-4: 10% of the largest Q, so a weak field still gets a surface
        isoValue = await _qIsoValue(graphic, field, value) or isoValue

    # W4-GFX-D14: a second preset used to reuse the name and fail validation
    # ("Surface Name already exists"); the next free <name>-<n> is taken instead.
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    name = f'{codeName}-iso'
    if ScaffoldsDB().nameDuplicates(None, name):
        name = ScaffoldsDB()._getNewScaffoldName(name)

    scaffold = IsoSurface(uuid=uuid4(),
                          name=name,
                          field=field,
                          fieldComponent=VectorComponent.MAGNITUDE,
                          isoValues=isoValue,
                          surfacePerValue=1,
                          spacing='1')
    await _gclient.surface_add(scaffold)
    return scaffold


async def _qIsoValue(graphic, field, value=None):
    """R11.26 RG-179: Q is computed at the graphic's time when the results do not have it; the iso-value is one the
    field has (10 % of the largest Q, or ``value``). Raises ``vortex_fields.Lambda2Error`` with the reason instead of
    leaving an empty surface; None when there is no case to read."""
    from pathlib import Path

    from foamflow.services.results import result_files, vortex_fields
    root, time = Path(result_files.case_root() or '.'), str(getattr(graphic, 'time', ''))
    exists, written = result_files.written_at(root, time, 'Q')
    if exists:
        if not written:
            from foamflow.core_utils.collateral_fields import calculateCollateralField
            from foamflow.openfoam.openfoam_reader import OpenFOAMReader
            if await calculateCollateralField([field], [time]) != 0:
                raise vortex_fields.Lambda2Error(f'Q could not be computed at time {time}; it needs the velocity U')
            async with OpenFOAMReader():
                pass
            await graphic.updatePolyMesh()
    iso = vortex_fields.q_default_iso(root, time)
    try:
        from foamflow.view.results.scaffolds.iso_surface_dialog import _fieldPointRange
        lo, hi = await _fieldPointRange(float(time), field, None)
    except Exception:       # noqa: BLE001 - no volume to ask: the value read from the field file stands
        logger.debug('Q range not available', exc_info=True)
        return str(value or '').strip() or iso
    text = str(value or '').strip()
    if text and not lo <= float(text) <= hi:
        raise vortex_fields.Lambda2NoSurface(f'{text} is outside the values of Q ({lo:.4g} to {hi:.4g})')
    return text or repr(vortex_fields.default_iso(lo, hi)) if hi > 0 or text else iso


async def _lambda2IsoValue(graphic, value) -> str:
    """Make v13 ``Lambda2`` at the graphic's time and return a drawable iso-value
    (raises ``vortex_fields.Lambda2Error``)."""
    from foamflow.services.results import result_files, vortex_fields
    from foamflow.commands.results_graphics import client as _gclient
    caseRoot, time = result_files.case_root(), graphic.time
    made = await vortex_fields.ensure_lambda2(caseRoot, time)
    if made.get('written'):
        _gclient.fields_announce([time], vortex_fields.SOURCE)
        await graphic.updatePolyMesh()
    lo, hi = vortex_fields.field_range(caseRoot, time)
    text = '' if value is None else str(value).strip()
    iso = float(text) if text else vortex_fields.default_iso(lo, hi)
    vortex_fields.check_iso(lo, hi, iso)
    return text or repr(iso)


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
        self._axisOrigin = QLineEdit(','.join(
            str(x) for x in P.getFloats(props, 'repeats.axisOrigin', (0, 0, 0))))
        self._axisOrigin.setObjectName('axisOrigin')
        form.addRow(self.tr('Axis point'), self._axisOrigin)
        self._angle = QDoubleSpinBox(decimals=2, minimum=0.0, maximum=360.0)
        self._angle.setObjectName('angle')
        self._angle.setValue(P.getFloat(props, 'repeats.angle', 60.0))
        form.addRow(self.tr('Sector angle (deg)'), self._angle)
        layout.addWidget(periodicBox)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        self._error = QLabel()
        self._error.setObjectName('repeatsError')
        self._error.setStyleSheet('color: #d32f2f;')
        self._error.setWordWrap(True)
        self._error.hide()
        layout.addWidget(self._error)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _readVectors(self):
        """({key: 3-tuple}, [messages]) for Origin / Normal / Axis (SCN-06/07).

        Each field must hold exactly three finite numbers separated by commas;
        Normal and Axis must not be the zero vector.  Bad fields get a red
        frame and a tooltip.
        """
        values, errors = {}, []
        for key, edit, label, nonZero in (
                ('repeats.mirrorOrigin', self._mirrorOrigin, self.tr('Origin'), False),
                ('repeats.mirrorNormal', self._mirrorNormal, self.tr('Normal'), True),
                ('repeats.axis', self._axis, self.tr('Axis'), True),
                ('repeats.axisOrigin', self._axisOrigin, self.tr('Axis point'), False)):
            vec = repeatVector(edit.text().replace(';', ',').split(','), nonZero)
            if vec is None:
                text = self.tr('{0}: enter three finite numbers "x, y, z"{1}.').format(
                    label, self.tr(', not all zero') if nonZero else '')
                errors.append(text)
                edit.setStyleSheet('border: 2px solid #d32f2f;')
                edit.setToolTip(text)
            else:
                values[key] = vec
                edit.setStyleSheet('')
                edit.setToolTip('')
        return values, errors

    def accept(self):
        _values, errors = self._readVectors()
        if errors:          # keep the dialog open and say why
            self._error.setText('\n'.join(errors))
            self._error.show()
            return
        self._error.hide()
        super().accept()

    def applyRepeats(self):
        props = self._graphic.renderOptions
        props['repeats.mirror'] = 'true' if self._mirrorOn.isChecked() else 'false'
        values, errors = self._readVectors()
        for key, vec in values.items():     # an invalid field keeps its old value
            P.setFloats(props, key, list(vec))
        if errors:
            logger.warning('repeats: %s', ' '.join(errors))
        props['repeats.count'] = str(self._count.value())
        props['repeats.angle'] = str(self._angle.value())
        _gclient.save(self._graphic)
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
                       periodicOrigin=P.getFloats(props, 'repeats.axisOrigin', (0, 0, 0)),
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
            self._table.setItem(row, 0, QTableWidgetItem(partName(self._graphic, control.displayItem)))   # RG-116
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
    _gclient.save(graphic)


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
        self._views = cameraPathViews(graphic)   # WP-G: Scenes key views first

        layout = QVBoxLayout(self)
        self._list = QListWidget()
        self._list.setObjectName('list')
        self._list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        for name in self._views:
            item = QListWidgetItem(name)
            item.setSelected(True)
            self._list.addItem(item)
        layout.addWidget(self._list)

        row = QHBoxLayout(); layout.addLayout(row)
        up = QPushButton(self.tr('Up'))
        up.setObjectName('initUp')
        down = QPushButton(self.tr('Down'))
        down.setObjectName('initDown')
        up.clicked.connect(lambda: self._move(-1))
        down.clicked.connect(lambda: self._move(1))
        row.addWidget(up)
        row.addWidget(down)
        row.addStretch()
        # 'row' joined its layout above, while still empty (layout_items.py)

        form = QFormLayout(); layout.addLayout(form)
        self._duration = QDoubleSpinBox(decimals=2, minimum=0.1, maximum=3600.0)
        self._duration.setObjectName('duration')
        self._duration.setValue(P.getFloat(graphic.renderOptions, 'camera.duration', 4.0))
        form.addRow(self.tr('Duration (s)'), self._duration)
        self._fps = QDoubleSpinBox(decimals=1, minimum=1.0, maximum=120.0)
        self._fps.setObjectName('cameraAnimationFps')
        self._fps.setValue(P.getFloat(graphic.renderOptions, 'camera.fps', 24.0))
        form.addRow(self.tr('fps'), self._fps)
        # 'form' joined its layout above, while still empty (layout_items.py)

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


def framePause(started: float, now: float, fps: float) -> float:
    """Seconds to wait so a frame that began at ``started`` lasts 1/fps in all."""
    return max(0.0, 1.0 / max(float(fps), 1.0) - (now - started))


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
    _gclient.save(graphic)

    renderer = sceneManager.renderer()
    camera = renderer.GetActiveCamera()
    import time
    for frame in range(animator.frameCount()):
        began = time.perf_counter()
        animator.applyFrame(camera, frame)
        renderer.ResetCameraClippingRange()
        refresh()
        if videoController is not None and videoController.recording:
            videoController.grab()
        import asyncio
        recording = videoController is not None and videoController.recording
        # paced to fps so Duration is honoured on screen (a recording is not played live)
        await asyncio.sleep(0 if recording else framePause(began, time.perf_counter(), dialog.fps()))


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

        row = QHBoxLayout(); layout.addLayout(row)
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
        # 'row' joined its layout above, while still empty (layout_items.py)

        form = QFormLayout(); layout.addLayout(form)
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
        # 'form' joined its layout above, while still empty (layout_items.py)

        self._error = QLabel()
        self._error.setObjectName('annotationsError')
        self._error.setStyleSheet('color: #d32f2f;')
        self._error.setWordWrap(True)
        self._error.hide()
        layout.addWidget(self._error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _cellValues(self, row):
        """(x, y, size, [messages]) for one text row (SCN-25).

        A bad cell keeps only its own default; the others are kept.
        """
        values, errors = [], []
        for col, default in ((1, 20.0), (2, 40.0), (3, 18)):
            item = self._table.item(row, col)
            text = item.text() if item is not None else str(default)
            lo, hi, integer = ANNOTATION_LIMITS[col]
            value = annotationNumber(text, lo, hi, integer)
            message = ''
            if value is None:
                message = self.tr('Row {0}, {1}: {2!r} is not a number from {3} to {4}.').format(
                    row + 1, ANNOTATION_COLUMNS[col], text, lo, hi)
                errors.append(message)
                value = default
            if item is not None:
                item.setBackground(QColor(status_colors.token('status.danger.bg')) if message else QColor(0, 0, 0, 0))
                item.setToolTip(message)
            values.append(value)
        return values[0], values[1], values[2], errors

    def validationErrors(self):
        errors = []
        for row in range(self._table.rowCount()):
            item = self._table.item(row, 0)
            if item is None or not item.text().strip():
                continue
            errors.extend(self._cellValues(row)[3])
        logo = self._logo.text().strip()
        if logo:
            import os
            from vtkmodules.vtkIOImage import vtkImageReader2Factory
            if not os.path.isfile(logo):
                errors.append(self.tr('Logo: the file {0!r} does not exist.').format(logo))
            elif vtkImageReader2Factory.CreateImageReader2(logo) is None:
                errors.append(self.tr('Logo: {0!r} is not an image file that can be read.').format(logo))
        return errors

    def accept(self):
        errors = self.validationErrors()
        if errors:          # keep the dialog open, the bad cells are marked
            self._error.setText('\n'.join(errors))
            self._error.show()
            return
        self._error.hide()
        super().accept()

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
            x, y, size, _errors = self._cellValues(row)
            texts.append({'text': text, 'x': x, 'y': y, 'size': size})
        return {
            'texts': texts,
            'ruler': self._ruler.isChecked(),
            'logo': self._logo.text().strip(),
            'logoCorner': self._corner.currentData(),
        }


ANNOTATION_COLUMNS = {1: 'X', 2: 'Y', 3: 'Size'}
# (min, max, integer) per column: x / y are display pixels (up to an 8x
# magnified 2560-px export), the font size is in points.
ANNOTATION_LIMITS = {1: (0, 20480, False), 2: (0, 20480, False), 3: (1, 500, True)}


def annotationNumber(text, lo, hi, integer=False):
    """``text`` as a finite number in [lo, hi] (an int when ``integer``), else None."""
    try:
        value = float(str(text).strip())
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or not lo <= value <= hi:
        return None
    return int(round(value)) if integer else value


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
    _applyAnnotationExtras(graphic, sceneManager, data); _applyCallouts(sceneManager, data)  # P4 SCN-12


def editAnnotations(parent, graphic, sceneManager, refresh):
    dialog = AnnotationsDialog(parent, graphic)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return
    graphic.renderOptions['annotations'] = json.dumps(_keepUnedited(dialog._load(), dialog.annotations()))  # P4 SCN-12: keep arrows/font
    _gclient.save(graphic)
    applyAnnotations(graphic, sceneManager)
    refresh()


# ---------------------------------------------------------------------- #
# Screenshot / video (R4-T3 / R4-T4)
# ---------------------------------------------------------------------- #
def _inventory():
    """The one media-format inventory (GFX-E-10)."""
    from foamflow.services.results import capability_inventory
    return capability_inventory


# Wave 4 GFX S-MOVE: the export-state helpers live in the Qt-free
# foamflow.base.render.export_overlays; these module names stay (callers and
# tests patch them).
from foamflow.base.render import export_overlays as _export_overlays  # noqa: E402

_backgroundRenderers = _export_overlays.backgroundRenderers
_snapshotBackground = _export_overlays.snapshotBackground
_restoreBackground = _export_overlays.restoreBackground
_temporarilyApplyExportOverlays = _export_overlays.temporarilyApplyExportOverlays


class ScreenshotDialog(QDialog):
    def __init__(self, parent, baseSize=(0, 0), defaultPath: str = '',
                 previewPixmap=None, previewFor=None):
        super().__init__(parent)
        self._previewFor = previewFor   # RG-209: options -> pixmap, so the preview follows the ticks
        self.setWindowTitle(self.tr('Screenshot'))
        self._baseSize = baseSize
        layout = QVBoxLayout(self)
        form = QFormLayout(); layout.addLayout(form)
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
        # GFX-E-10: formats come from the capability inventory only.
        self._specs = _inventory().imageExportFormats()
        for spec in self._specs:
            self._format.addItem(spec.label, spec.suffix)
        current = _inventory().imageFormatForSuffix(Path(defaultPath).suffix)
        if current is not None and current in self._specs:
            self._format.setCurrentIndex(self._specs.index(current))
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
        self._legend = QCheckBox(self.tr('Include colour legend'))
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
        if previewFor is not None:
            for box in (self._whitePaper, self._legend, self._annotations):
                box.toggled.connect(self._refreshPreview)
        # 'form' joined its layout above, while still empty (layout_items.py)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._updateResolution()
        self._formatChanged()

    def _refreshPreview(self, *_args):
        """RG-209: the preview shows what the ticked options will save."""
        try:
            pixmap = self._previewFor(self.options())
        except Exception:   # noqa: BLE001 - a preview never stops the dialog
            logger.debug('screenshot preview not refreshed', exc_info=True)
            return
        if pixmap is not None:
            self._preview.setPixmap(pixmap)

    def _browse(self):
        suffix = self._format.currentData() or '.png'
        fileName, _ = QFileDialog.getSaveFileName(
            self, self.tr('Save Screenshot'), self._path.text(),
            ';;'.join(spec.fileFilter for spec in self._specs))
        if fileName:
            self._path.setText(str(Path(fileName).with_suffix(suffix)))

    def _formatChanged(self):
        text = self._path.text().strip()
        suffix = self._format.currentData() or '.png'
        if text:
            self._path.setText(str(Path(text).with_suffix(suffix)))
        spec = _inventory().imageFormatForSuffix(suffix)
        self._quality.setEnabled(spec is not None and spec.id == 'jpeg')
        self._transparent.setEnabled(spec is None or spec.id != 'jpeg')   # JPEG has no alpha (exporters.py:86)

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
        if path is not None and (_inventory().imageFormatForSuffix(path.suffix)
                                 is None):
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
    from foamflow.base.render.exporters import (defaultMediaDir, suggestedFileName)
    from foamflow.services.results import result_files

    size = _shownSize(renderWindow)
    mediaDir = defaultMediaDir(result_files.case_root())
    default = str(mediaDir / suggestedFileName('view', 'png')) if mediaDir else ''
    dialog = ScreenshotDialog(parent, baseSize=size, defaultPath=default,
                              previewPixmap=_previewPixmap(renderWindow),
                              previewFor=lambda options: _previewWith(renderWindow, sceneManager, refresh, options))
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return
    options = dialog.options()
    if options['path'] is None:
        return
    return captureWithOptions(parent, renderWindow, sceneManager, refresh, options)


def captureWithOptions(parent, renderWindow, sceneManager, refresh, options):
    """Save one screenshot with `ScreenshotDialog.options()`-shaped options
    (the dialog's flow and the Scenes page's inline form both end here)."""
    from foamflow.base.render import exporters
    path = options['path']
    if path is None:
        return None
    # GFX-E-23: the shared export snapshots the exact background and restores
    # it (and the overlays) before it returns; a save failure is shown here.
    try:
        savedPath = _export_overlays.exportScreenshot(
            renderWindow, sceneManager, refresh, options,
            save=exporters.saveScreenshot,
            snapshot=lambda sm: _snapshotBackground(sm),
            restore=lambda state: _restoreBackground(state),
            overlays=lambda *a, **k: _temporarilyApplyExportOverlays(*a, **k))
    except Exception as exc:
        logger.exception('screenshot save failed: %s', path)
        QMessageBox.warning(parent, parent.tr('Screenshot'),
                            parent.tr('Could not save the screenshot:\n{}')
                            .format(exc))
        return None
    from foamflow.services.results.media_service import MediaService
    MediaService().announce(savedPath)
    window = parent.window()
    if hasattr(window, 'statusBar'):
        window.statusBar().showMessage(
            parent.tr('Saved {}').format(savedPath), 8000)
    return savedPath


def _shownSize(renderWindow) -> tuple:
    """The size of a picture or a film of the window: its part between the panels (RG-164)."""
    from foamflow.base.render.capture_area import shownSize
    return shownSize(renderWindow.GetSize()) if renderWindow is not None else (0, 0)


def _previewWith(renderWindow, sceneManager, refresh, options):
    """RG-209: a preview with the export's white paper, legend and annotations, then the view as it was."""
    background = _snapshotBackground(sceneManager)
    restoreOverlays = lambda: None  # noqa: E731
    try:
        if options.get('whitePaper'):
            sceneManager.applyBackgroundPreset('white-paper')
        restoreOverlays = _temporarilyApplyExportOverlays(
            sceneManager, includeLegend=options.get('includeLegend', True),
            includeAnnotations=options.get('includeAnnotations', True))
        refresh()
        return _previewPixmap(renderWindow)
    finally:
        try:
            restoreOverlays()
        finally:
            _restoreBackground(background)
            refresh()


def _previewPixmap(renderWindow, maxWidth: int = 240):
    if renderWindow is None:
        return None
    try:
        import numpy as np
        from vtkmodules.util.numpy_support import vtk_to_numpy
        from vtkmodules.vtkRenderingCore import vtkWindowToImageFilter
        from foamflow.base.render.capture_settle import settleBeforeCapture

        settleBeforeCapture()          # GH S11: off-thread overlays in place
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
        from foamflow.base.render import capture_area
        arr = np.ascontiguousarray(capture_area.cut(
            np.flipud(arr), capture_area.shownPart((width, height))))
        height, width = arr.shape[:2]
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
        form = QFormLayout(); layout.addLayout(form)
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
        # GFX-E-10: formats come from the capability inventory only.
        # GFX-E-16: a format this installation cannot write is shown disabled
        # with the reason, never silently swapped for another one.
        from foamflow.base.render.exporters import videoFormatUnavailableReason
        self._specs = _inventory().videoExportFormats()
        enabled = []
        for index, spec in enumerate(self._specs):
            self._format.addItem(spec.label, spec.suffix)
            reason = videoFormatUnavailableReason(spec.id)
            if reason:
                from foamflow.view.widgets.combo_items import disableComboItem
                disableComboItem(self._format, index, self.tr(reason))
                # wrapper-free: no QStandardItem (stale-wrapper crash)
                self._format.setItemData(
                    index, self.tr(reason), Qt.ItemDataRole.ToolTipRole)
            else:
                enabled.append(index)
        current = _inventory().videoFormatForSuffix(Path(defaultPath).suffix)
        index = (self._specs.index(current)
                 if current is not None and current in self._specs else -1)
        if index not in enabled:
            index = enabled[0] if enabled else -1
        if index >= 0:
            self._format.setCurrentIndex(index)
        self._unavailable = QLabel('')
        self._unavailable.setObjectName('videoFormatUnavailable')
        self._unavailable.setWordWrap(True)
        notes = [f'{spec.label}: {self.tr(videoFormatUnavailableReason(spec.id))}'
                 for spec in self._specs
                 if videoFormatUnavailableReason(spec.id)]
        self._unavailable.setText('\n'.join(notes))
        self._unavailable.setVisible(bool(notes))
        self._format.currentIndexChanged.connect(self._formatChanged)
        form.addRow(self.tr('Format'), self._format)
        form.addRow('', self._unavailable)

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
        self._legend = QCheckBox(self.tr('Include colour legend'))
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
        # 'form' joined its layout above, while still empty (layout_items.py)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._updateResolution()
        self._rangeToggled(False)
        self._formatChanged()

    def _browse(self):
        suffix = self._format.currentData() or '.gif'
        filterText = ';;'.join(spec.fileFilter for spec in self._specs)
        fileName, _ = QFileDialog.getSaveFileName(
            self, self.tr('Record Video'), self._path.text(), filterText)
        if fileName:
            self._path.setText(str(Path(fileName).with_suffix(suffix)))

    def _currentSpec(self):
        index = self._format.currentIndex()
        return self._specs[index] if 0 <= index < len(self._specs) else None

    def _formatChanged(self):
        spec = self._currentSpec()
        text = self._path.text().strip()
        if text and spec is not None:
            self._path.setText(str(Path(text).with_suffix(spec.suffix)))
        formatId = spec.id if spec is not None else ''
        self._bitrate.setEnabled(formatId == 'mp4')
        self._loop.setEnabled(formatId == 'gif')
        self._quality.setEnabled(formatId in ('mp4', 'webm', 'avi'))   # GIF writer ignores quality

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
        spec = self._currentSpec()
        if spec is None:
            path = None
        elif path is not None and path.suffix.lower() not in spec.suffixes:
            # the (enabled) Format choice is authoritative over a typed suffix
            path = path.with_suffix(spec.suffix)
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
    """Records the 3D view into MP4, GIF or a PNG sequence (R4-T4).

    Frame policy (GFX-E-15):
      * Every animation step (time play / range, orbit, sweep) calls
        :meth:`grab` and always yields exactly one frame.
      * In manual recording, any other render of the window (mouse orbit,
        zoom, a settings change) is also captured, from the render window's
        ``EndEvent``.  Those event captures are throttled to the recording
        fps: the first render after a quiet interval is captured at once and
        a burst collapses into one trailing frame showing the last pose.
        A range recording captures only its steps, so its frame count is
        exactly the range length.
      * Output is constant-rate: every frame lasts ``1 / fps`` seconds.
      * Pending event captures are coalesced into one timer, the grab's own
        render is ignored (recursion guard), and the observer and timer are
        removed on stop, on a failed start and on :meth:`dispose`.
      * The recorder bounds the buffered frame count (inventory maxFrames);
        a truncated recording is reported when it is saved.
    """

    def __init__(self, renderWindow):
        self._renderWindow = renderWindow
        self._job = None                 # foamflow.base.render.video_job.VideoJob
        self.settings = {}
        self._progress = None
        self._frameCount = 0
        self._observerTag = None
        self._pending = False
        self._timer = None
        self.frameTimes = []

    # Wave 4 GFX S-MOVE: the recording (recorder, overlay restore, capture
    # guard, frame clock, finish/abort) is a Qt-free VideoJob; this class
    # keeps the dialogs, the render observer, the throttle timer and progress.
    @property
    def _recorder(self):
        return self._job.recorder if self._job is not None else None

    @property
    def _grabbing(self) -> bool:
        return bool(self._job is not None and self._job.grabbing)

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
        from foamflow.base.render import exporters
        from foamflow.base.render.video_job import VideoJob
        from foamflow.services.results import result_files

        size = _shownSize(self._renderWindow)
        mediaDir = exporters.defaultMediaDir(result_files.case_root())
        default = (str(mediaDir / exporters.suggestedFileName('animation', 'mp4'))
                   if mediaDir else '')
        dialog = VideoSettingsDialog(parent, fps=fps, baseSize=size,
                                     defaultPath=default,
                                     frameCount=frameCount,
                                     currentFrame=currentFrame)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        self.settings = dialog.options()
        if self.settings.get('path') is None:
            self.settings = {}
            return False
        restoreOverlays = _temporarilyApplyExportOverlays(
            sceneManager,
            includeLegend=self.settings.get('includeLegend', True),
            includeAnnotations=self.settings.get('includeAnnotations', True))
        job = VideoJob(self._renderWindow, self.settings, exporters.VideoRecorder,
                       restoreOverlays=restoreOverlays, refresh=refresh)
        try:
            job.start()
        except Exception as exc:
            logger.exception('video recorder could not start')
            self._reset()
            QMessageBox.warning(parent, parent.tr('Record Video'),
                                parent.tr('Recording could not start:\n{}')
                                .format(exc))
            return False
        self._job = job
        self._pending = False
        self.frameTimes = job.frameTimes
        if not self.settings.get('recordRange'):
            self._addObserver()
        self._openProgress(parent)
        return True

    # ---- render-event capture ---------------------------------------- #
    def _addObserver(self):
        window = self._renderWindow
        if window is None or self._observerTag is not None:
            return
        try:
            self._observerTag = window.AddObserver('EndEvent', self._onRenderEnd)
        except Exception:
            logger.debug('could not observe render EndEvent', exc_info=True)
            self._observerTag = None

    def _removeObserver(self):
        tag, self._observerTag = self._observerTag, None
        if tag is not None and self._renderWindow is not None:
            try:
                self._renderWindow.RemoveObserver(tag)
            except Exception:
                logger.debug('could not remove render observer', exc_info=True)
        if self._timer is not None:
            self._timer.stop()
        self._pending = False

    def _onRenderEnd(self, _caller=None, _event=None):
        if self._grabbing or self._recorder is None:
            return              # our own grab rendered the window
        self._pending = True
        if self._timer is None:
            from PySide6.QtCore import QTimer
            self._timer = QTimer()
            self._timer.setSingleShot(True)
            self._timer.timeout.connect(self._flushPending)
        if self._timer.isActive():
            return              # coalesce: one capture already queued
        self._timer.start(int(round(self._job.throttleDelay() * 1000)))

    def _flushPending(self):
        if self._pending and self._recorder is not None:
            self._capture()

    # ---- frames ------------------------------------------------------- #
    def _capture(self) -> bool:
        if self._job is None:
            return False
        self._pending = False
        if not self._job.capture():
            return False
        if self._progress is not None:
            self._progress.setValue(min(self._progress.value() + 1,
                                        self._progress.maximum()))
        return True

    def grab(self):
        """One animation step: always one frame (not throttled)."""
        if self._timer is not None:
            self._timer.stop()      # this frame already shows the pending render
        return self._capture()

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

    def stop(self, parent):
        if self._recorder is None:
            return None
        self._removeObserver()
        path = None
        job = self._job
        try:
            path, truncated, maxFrames = job.finish()
            from foamflow.services.results.media_service import MediaService
            MediaService().announce(path)
            if truncated:
                QMessageBox.warning(
                    parent, parent.tr('Record Video'),
                    parent.tr('The recording reached its {0}-frame limit; '
                              'later frames were not saved.\nSaved {1}')
                    .format(maxFrames, path))
            window = parent.window()
            if hasattr(window, 'statusBar'):
                window.statusBar().showMessage(
                    parent.tr('Saved {}').format(path), 8000)
        except Exception as exc:
            path = None
            QMessageBox.warning(parent, parent.tr('Record Video'), str(exc))
        finally:
            self._reset()
        return path

    def dispose(self):
        """Release the observer, timer and any unfinished recording.

        Safe to call repeatedly; an unfinished recording is discarded.
        """
        self._removeObserver()
        if self._job is not None:
            self._job.abort()
        self._reset()
        timer, self._timer = self._timer, None
        if timer is not None:
            timer.stop()
            timer.deleteLater()

    def _reset(self):
        self._removeObserver()
        job, self._job = self._job, None
        try:
            if job is not None:
                job.close()
        finally:
            self.settings = {}
            self._pending = False
            if self._progress is not None:
                self._progress.setValue(self._progress.maximum())
                self._progress.close()
            self._progress = None
            self._frameCount = 0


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


from foamflow.commands.results_graphics import client as _gclient  # noqa: E402  W3-B


# ---------------------------------------------------------------------- #
# Scenes page backends (WP-G, Results overhaul): what a scene saves, how it
# comes back, and the inline Scene tools.  Everything still lives where the
# dialogs keep it (Graphic.renderOptions, the SceneManager's renderers).
# ---------------------------------------------------------------------- #
SCENE_LOOK_KEY = 'foamflowScene'
SCENE_ATTRIBUTES = (
    ('gfx', 'Graphics shown'),
    ('op', 'Opacity'),
    ('cam', 'Camera'),
    ('cmap', 'Colour scale and range'),
    ('bg', 'Background'),
    ('light', 'Lights'),
    ('ann', 'Annotations'),
    ('legend', 'Legend shown'),
)
CORNERS = (('top-left', 'Top left'), ('top-right', 'Top right'),
           ('bottom-left', 'Bottom left'), ('bottom-right', 'Bottom right'))
CORNER_KEYS = tuple(key for key, _label in CORNERS)
BACKGROUND_COLORS_KEY = 'scene.background.colors'
KEY_VIEWS_KEY = 'camera.keyViews'
STAMP_KEYS = ('scene.stamp', 'scene.stamp.case', 'scene.stamp.time',
              'scene.stamp.corner')
ANNOTATION_KEYS = ('annotations',) + STAMP_KEYS
_COLORMAP_FIELDS = ('numberOfLevels', 'useCustomRange', 'customRangeMin',
                    'customRangeMax', 'clipToRange', 'useCustomColorScheme')
STANDARD_VIEW_KEYS = ('+x', '-x', '+y', '-y', '+z', '-z', 'iso')


# -- stored form -------------------------------------------------------- #
def splitSceneCamera(text):
    """``(camera, look)`` from a stored ``cameraJson``.  The look rides in the
    same JSON object under SCENE_LOOK_KEY; ``SceneManager.restoreCamera``
    reads only the camera keys, so older code ignores it and older saves
    (camera only) give an empty look."""
    if not text:
        return None, {}
    try:
        data = json.loads(text) if isinstance(text, str) else dict(text)
    except (TypeError, ValueError):
        return None, {}
    if not isinstance(data, dict):
        return None, {}
    look = data.pop(SCENE_LOOK_KEY, None)
    return (data or None), (look if isinstance(look, dict) else {})


def joinSceneCamera(camera, look=None) -> str:
    data = dict(camera or {})
    if look:
        data[SCENE_LOOK_KEY] = look
    return json.dumps(data) if data else ''


def savedAttributes(kind: str, graphics=(), camera=None, look=None) -> dict:
    """attribute key -> saved?  ``kind`` is 'scene', 'state' or 'view'.  A
    display state holds its graphics and camera; a named view its camera."""
    look = look or {}
    shown = bool(graphics) and kind in ('scene', 'state')
    return {
        'gfx': shown,
        'op': shown and kind == 'scene',
        'cam': bool(camera),
        'cmap': kind == 'scene' and 'colormap' in look,
        'bg': kind == 'scene' and 'background' in look,
        'light': kind == 'scene' and 'lights' in look,
        'ann': kind == 'scene' and 'annotations' in look,
        'legend': kind == 'scene' and 'legend' in look,
    }


# -- capture -------------------------------------------------------------- #
def _viewControls(view) -> list:
    controls = getattr(view, '_controls', None)
    return list(controls.values()) if isinstance(controls, dict) else []


def captureMembers(view, uids):
    """SceneMembers with the LIVE visibility and opacity of each graphic."""
    from foamflow.base.graphic.scene_model import SceneMember
    live = {}
    for control in _viewControls(view):
        try:
            uid = control.graphicUuid
            actor = control._scaffoldActor
            if uid in live or actor is None:
                continue
            drawn = [getattr(control, n, None) for n in ('_scaffoldActor', '_vectorActor', '_streamActor')]
            live[uid] = (any(a is not None and a.GetVisibility() for a in drawn),     # arrows or lines alone count
                         float(actor.GetProperty().GetOpacity()))
        except Exception:
            continue
    return [SceneMember(uid, *live.get(uid, (True, 1.0))) for uid in uids]


def _sceneRenderer(view):
    sceneManager = getattr(view, '_sceneManager', None)
    renderer = getattr(sceneManager, 'renderer', None)
    if callable(renderer):
        try:
            return renderer()
        except Exception:
            return None
    return getattr(sceneManager, '_renderer', None)


def _firstLight(renderer):
    lights = renderer.GetLights()
    lights.InitTraversal()
    return lights.GetNextItem()


def captureColormap(graphic) -> dict:
    out = {'graphic': str(graphic.uuid)}
    for name in _COLORMAP_FIELDS:
        if hasattr(graphic, name):
            out[name] = getattr(graphic, name)
    scheme = getattr(graphic, 'colorScheme', None)
    if scheme is not None:
        out['colorScheme'] = getattr(scheme, 'value', scheme)
    for name in ('customMinColor', 'customMaxColor'):
        color = getattr(graphic, name, None)
        if color is not None and hasattr(color, 'name'):
            out[name] = color.name()
    out['options'] = {k: v for k, v in graphic.renderOptions.items()
                      if k.startswith('colormap.')}
    from foamflow.base.units import field_units
    unit = graphic.renderOptions.get(field_units.RANGE_UNIT_KEY)
    if unit:
        out['rangeUnit'] = unit         # A4-01: the unit customRangeMin/Max are in
    return out


def captureLook(view) -> dict:
    """Colour scale, background, lights and annotations of the view now."""
    look = {}
    graphic = getattr(view, '_graphic', None)
    renderer = _sceneRenderer(view)
    if graphic is not None:
        try:
            look['colormap'] = captureColormap(graphic)
        except Exception:
            logger.debug('scene look: colour scale unreadable', exc_info=True)
            from foamflow.view.results.graphics import results_notice
            results_notice.tell('The colour scale could not be read, so the scene look does not hold it.')
        look['annotations'] = {k: graphic.renderOptions[k] for k in ANNOTATION_KEYS
                               if k in graphic.renderOptions}
    button = getattr(view, '_legendButton', None)
    if button is not None:          # R5-SCN-02: the Legends toggle is part of the look
        look['legend'] = {'visible': bool(button.isChecked())}
    if renderer is not None:
        try:
            look['background'] = {
                'color1': list(renderer.GetBackground()),
                'color2': list(renderer.GetBackground2()),
                'gradient': bool(renderer.GetGradientBackground()),
                'preset': (graphic.renderOptions.get('scene.background', '')
                           if graphic is not None else ''),
            }
        except Exception:
            logger.debug('scene look: background unreadable', exc_info=True)
        try:
            light = _firstLight(renderer)
            look['lights'] = {
                'headlight': float(light.GetIntensity()) if light is not None else 1.0,
                'ambient': float(renderer.GetAmbient()[0]),
            }
        except Exception:
            logger.debug('scene look: lights unreadable', exc_info=True)
    return look


# -- apply ---------------------------------------------------------------- #
def _refreshView(view):
    inner = getattr(view, '_view', None)
    if inner is not None and hasattr(inner, 'refresh'):
        inner.refresh()


def _persist(graphic):
    if graphic is not None:
        _gclient.save(graphic)


def applyColormapState(view, data) -> bool:
    """Put a captured colour scale back on the SAME graphic (by uuid)."""
    graphic = getattr(view, '_graphic', None)
    if graphic is None or not data or data.get('graphic') != str(graphic.uuid):
        return False
    for name in _COLORMAP_FIELDS:
        if name in data:
            setattr(graphic, name, data[name])
    if 'colorScheme' in data and getattr(graphic, 'colorScheme', None) is not None:
        try:
            graphic.colorScheme = type(graphic.colorScheme)(data['colorScheme'])
        except (ValueError, TypeError):
            logger.debug('scene look: unknown colour scheme %r', data['colorScheme'])
    from PySide6.QtGui import QColor
    for name in ('customMinColor', 'customMaxColor'):
        if name in data:
            setattr(graphic, name, QColor.fromString(data[name]))
    for key in [k for k in graphic.renderOptions if k.startswith('colormap.')]:
        del graphic.renderOptions[key]
    graphic.renderOptions.update(dict(data.get('options') or {}))
    if data.get('rangeUnit') and any(name in data for name in ('customRangeMin', 'customRangeMax')):
        # A4-01: the captured range is in the unit it was captured in; bring it
        # to the unit shown now (a capture without the flag is restored as is)
        from foamflow.base.units import field_units
        graphic.renderOptions[field_units.RANGE_UNIT_KEY] = data['rangeUnit']
        field_units.convertSavedRange(graphic)
    if hasattr(view, '_updateLookupTable'):
        view._updateLookupTable()
    return True


def applyBackgroundState(view, data, persist=True) -> None:
    """Exact background colours on every scene renderer; with a graphic the
    preset and the colours are stored so a re-display gets them back."""
    if not data:
        return
    sceneManager = getattr(view, '_sceneManager', None)
    color1 = tuple(float(c) for c in data.get('color1', (0.32, 0.34, 0.43)))
    color2 = tuple(float(c) for c in data.get('color2', color1))
    gradient = bool(data.get('gradient'))
    _restoreBackground([(r, color1, color2, gradient)
                        for r in _backgroundRenderers(sceneManager)])
    graphic = getattr(view, '_graphic', None)
    if graphic is not None:
        preset = data.get('preset') or graphic.renderOptions.get('scene.background', '')
        if preset:
            graphic.renderOptions['scene.background'] = preset
        graphic.renderOptions[BACKGROUND_COLORS_KEY] = json.dumps(
            {'preset': preset, 'color1': list(color1), 'color2': list(color2),
             'gradient': gradient})
        if persist:
            _persist(graphic)
    _refreshView(view)


def setBackgroundStyle(view, preset: str) -> None:
    """Background > Style.  A preset drops any custom colours first so the
    original ``_setBackground`` slot decides the colours."""
    graphic = getattr(view, '_graphic', None)
    if graphic is not None:
        graphic.renderOptions.pop(BACKGROUND_COLORS_KEY, None)
        view._setBackground(preset)
        return
    sceneManager = getattr(view, '_sceneManager', None)
    if sceneManager is not None:
        sceneManager.applyBackgroundPreset(preset)
    _refreshView(view)


def setBackgroundColours(view, color1, color2) -> None:
    """Background > Colours (Gradient): bottom / top colours, 0-1 RGB."""
    applyBackgroundState(view, {'color1': list(color1), 'color2': list(color2),
                                'gradient': True, 'preset': 'gradient'})


def setLights(view, headlight: float, ambient: float, persist=True) -> None:
    """Lights: the same keys the Lights dialog writes, applied through the
    view's own ``_applyLights``; live-only when no graphic is bound."""
    graphic = getattr(view, '_graphic', None)
    if graphic is not None and hasattr(view, '_applyLights'):
        graphic.renderOptions['lights.headlight'] = str(float(headlight))
        graphic.renderOptions['lights.ambient'] = str(float(ambient))
        if persist:
            _persist(graphic)
        view._applyLights()
    else:
        renderer = _sceneRenderer(view)
        if renderer is not None:
            light = _firstLight(renderer)
            if light is not None:
                light.SetIntensity(float(headlight))
            renderer.SetAmbient(*([float(ambient)] * 3))
    _refreshView(view)


def applyAnnotationState(view, data, persist=True) -> bool:
    graphic = getattr(view, '_graphic', None)
    sceneManager = getattr(view, '_sceneManager', None)
    if graphic is None or sceneManager is None:
        return False
    for key in ANNOTATION_KEYS:
        graphic.renderOptions.pop(key, None)
    graphic.renderOptions.update({k: v for k, v in (data or {}).items()
                                  if k in ANNOTATION_KEYS})
    if persist:
        _persist(graphic)
    if hasattr(view, '_updateStamp'):
        view._updateStamp()
    applyAnnotations(graphic, sceneManager)
    _refreshView(view)
    return True


def applyLook(view, look) -> list:
    """Apply a captured look; returns the attribute keys that were applied."""
    applied = []
    if not look or view is None:
        return applied
    graphic = getattr(view, '_graphic', None)
    if 'colormap' in look and applyColormapState(view, look['colormap']):
        applied.append('cmap')
    if 'background' in look:
        applyBackgroundState(view, look['background'], persist=False)
        applied.append('bg')
    if 'lights' in look:
        lights = look['lights'] or {}
        setLights(view, lights.get('headlight', 1.0), lights.get('ambient', 0.0),
                  persist=False)
        applied.append('light')
    if 'annotations' in look and applyAnnotationState(view, look['annotations'],
                                                      persist=False):
        applied.append('ann')
    button = getattr(view, '_legendButton', None)
    if 'legend' in look and button is not None:
        want = bool((look['legend'] or {}).get('visible', True))
        if button.isChecked() != want:
            button.setChecked(want)         # toggled -> GraphicView.setLegendsVisible
        applied.append('legend')
    if applied:
        _persist(graphic)
        _refreshView(view)
    return applied


# -- annotations: text lines, corners, stamp ------------------------------ #
def _cornerKey(text: str) -> str:
    key = (text or '').strip().lower().replace(' ', '-')
    for corner, label in CORNERS:
        if key in (corner, label.lower().replace(' ', '-')):
            return corner
    return ''


def parseAnnotationLines(text: str, previous=()) -> list:
    """'text | corner | size' per line -> AnnotationsDialog 'texts' items.
    A line without a corner keeps the x / y it had (dialog-placed text)."""
    old = {str(i.get('text', '')): i for i in previous or () if isinstance(i, dict)}
    items = []
    for raw in (text or '').splitlines():
        parts = [p.strip() for p in raw.split('|')]
        if not parts or not parts[0]:
            continue
        before = old.get(parts[0], {})
        item = {'text': parts[0]}
        corner = _cornerKey(parts[1]) if len(parts) > 1 else ''
        if corner:
            item['corner'] = corner
        elif 'at' in before:
            item['at'] = before['at']
        elif 'x' in before:
            item['x'], item['y'] = before['x'], before.get('y', 40)
        size = before.get('size', 18)
        if len(parts) > 2 and parts[2]:
            try:
                size = int(float(parts[2]))
            except ValueError:
                pass
        item['size'] = int(size)
        items.append(item)
    return items


def formatAnnotationLines(items) -> str:
    lines = []
    for item in items or ():
        if not isinstance(item, dict) or not item.get('text'):
            continue
        lines.append(' | '.join([str(item['text']), item.get('corner', ''),
                                 str(int(item.get('size', 18)))]))
    return '\n'.join(lines)


def placeInCorner(actor, corner: str, slot: int = 0, step: float = 0.05) -> None:
    """Anchor a vtkTextActor in a viewport corner (normalised coordinates)."""
    from foamflow.view.results.graphics import view_corners
    # R11.26, RG-115: the corners of the part no panel covers. In the corner of the
    # whole view the text stood behind the settings panel. It follows when a
    # panel opens, closes or is resized.
    view_corners.place(actor, corner, slot, step)


def _caseName() -> str:
    try:
        from foamflow.coredb.project import Project
        return getattr(Project.instance(), 'name', '') or ''
    except Exception:
        return ''


def stampText(graphic, caseName: str, case: bool = True, time: bool = True) -> str:
    parts = []
    if case and caseName:
        parts.append(caseName)
    if time:
        parts.append(f't = {getattr(graphic, "time", "")}')
    return '  '.join(parts)


def _applyAnnotationExtras(graphic, sceneManager, data) -> None:
    """Corners for texts and stamp, stamp parts, and custom background
    colours; called at the end of applyAnnotations (dialog and restore)."""
    try:
        props = graphic.renderOptions
        slots = {}
        stamp = getattr(sceneManager, '_timeStamp', None)
        if stamp is not None and P.getBool(props, 'scene.stamp'):
            if 'scene.stamp.case' in props or 'scene.stamp.time' in props:
                stamp.SetInput(stampText(graphic, _caseName(),
                                         P.getBool(props, 'scene.stamp.case', True),
                                         P.getBool(props, 'scene.stamp.time', True)))
            corner = props.get('scene.stamp.corner')
            if corner in CORNER_KEYS:
                placeInCorner(stamp, corner, 0)
                slots[corner] = 1
        actors = getattr(sceneManager, '_textAnnotations', {}) or {}
        for i, item in enumerate(data.get('texts', []) if isinstance(data, dict) else []):
            corner = item.get('corner') if isinstance(item, dict) else None
            actor = actors.get(f'text-{i}')
            at = item.get('at') if isinstance(item, dict) else None
            if actor is not None and corner not in CORNER_KEYS and isinstance(at, (list, tuple)) and len(at) == 2:
                actor.GetPositionCoordinate().SetCoordinateSystemToNormalizedViewport()   # RG-106: the clicked place
                actor.SetPosition(float(at[0]), float(at[1]))
            elif actor is not None and (corner in CORNER_KEYS or 'x' not in item):
                corner = corner if corner in CORNER_KEYS else 'top-left'    # no place given: never behind the panel
                placeInCorner(actor, corner, slots.get(corner, 0))
                slots[corner] = slots.get(corner, 0) + 1
        raw = props.get(BACKGROUND_COLORS_KEY)
        if raw:
            stored = json.loads(raw)
            if stored.get('preset', '') == props.get('scene.background', ''):
                _restoreBackground([
                    (r, tuple(stored['color1']), tuple(stored['color2']),
                     bool(stored.get('gradient')))
                    for r in _backgroundRenderers(sceneManager)])
    except Exception:
        logger.debug('annotation extras not applied', exc_info=True)


def setStamp(view, case: bool, time: bool, corner: str = '') -> None:
    """Stamp: Case name / Time / corner.  Either part on turns the original
    stamp toggle on; the parts and corner are applied by applyAnnotations."""
    graphic = getattr(view, '_graphic', None)
    if graphic is None:
        return
    props = graphic.renderOptions
    props['scene.stamp.case'] = 'true' if case else 'false'
    props['scene.stamp.time'] = 'true' if time else 'false'
    if corner in CORNER_KEYS:
        props['scene.stamp.corner'] = corner
    view._toggleStamp(bool(case or time))          # saves + _updateStamp
    applyAnnotations(graphic, view._sceneManager)
    _refreshView(view)


def annotationData(graphic) -> dict:
    try:
        data = json.loads(graphic.renderOptions.get('annotations', '{}') or '{}')
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def setAnnotationData(view, data: dict) -> None:
    """Write the AnnotationsDialog JSON and apply it (same as editAnnotations)."""
    graphic = getattr(view, '_graphic', None)
    if graphic is None:
        return
    graphic.renderOptions['annotations'] = json.dumps(data)
    _persist(graphic)
    applyAnnotations(graphic, view._sceneManager)
    _refreshView(view)


# -- repeats / viewports -------------------------------------------------- #
AXIS_VECTORS = {'X': (1.0, 0.0, 0.0), 'Y': (0.0, 1.0, 0.0), 'Z': (0.0, 0.0, 1.0)}


def axisName(vector) -> str:
    for name, axis in AXIS_VECTORS.items():
        if tuple(float(v) for v in vector) == axis:
            return name
    return 'Z'


def setRepeats(view, mirror: bool, origin, normal, periodic: bool, copies: int,
               axis: str, angle: float) -> None:
    """The keys RepeatsDialog.applyRepeats writes, then applyRepeatOptions."""
    graphic = getattr(view, '_graphic', None)
    if graphic is None:
        return
    props = graphic.renderOptions
    props['repeats.mirror'] = 'true' if mirror else 'false'
    P.setFloats(props, 'repeats.mirrorOrigin', [float(v) for v in origin])
    P.setFloats(props, 'repeats.mirrorNormal', [float(v) for v in normal])
    props['repeats.count'] = str(int(copies) if periodic else 0)
    P.setFloats(props, 'repeats.axis', list(AXIS_VECTORS.get(axis, AXIS_VECTORS['Z'])))
    props['repeats.angle'] = str(float(angle))
    _persist(graphic)
    applyRepeatOptions(graphic, view._sceneManager)
    _refreshView(view)


VIEWPORT_LAYOUTS = (('1', 'Single'), ('2h', 'Two side by side'),
                    ('2v', 'Two stacked'), ('4', 'Four'))


def setViewports(view, layout: str, linked: bool) -> None:
    """Layout + Link cameras through the view's applyViewportState; the
    per-item matrix stays what the Viewports dialog stored."""
    graphic = getattr(view, '_graphic', None)
    if graphic is None or not hasattr(view, 'applyViewportState'):
        return
    try:
        matrix = json.loads(graphic.renderOptions.get('viewports.matrix', '{}'))
    except ValueError:
        matrix = {}
    view.applyViewportState(layout, bool(linked), matrix if isinstance(matrix, dict) else {})


# -- camera path ---------------------------------------------------------- #
def standardViewCamera(sceneManager, key: str) -> dict:
    """The camera a standard view gives, without leaving the view moved."""
    before = sceneManager.serializeCamera()
    try:
        sceneManager.setStandardView(key)
        return sceneManager.serializeCamera()
    finally:
        sceneManager.restoreCamera(before)


def cameraPathViews(graphic) -> dict:
    """name -> camera for the camera animation: the Scenes page's key views
    (in their order) first, then the graphic's named views by name."""
    views = {}
    try:
        for name, camera in json.loads(graphic.renderOptions.get(KEY_VIEWS_KEY, '[]')):
            if isinstance(camera, dict):
                views[str(name)] = camera
    except (ValueError, TypeError, AttributeError):
        pass
    try:
        named = json.loads(graphic.renderOptions.get('views.named', '{}') or '{}')
    except (ValueError, TypeError, AttributeError):
        named = {}
    for name in sorted(named if isinstance(named, dict) else {}):
        camera = named[name]
        if isinstance(camera, str):
            try:
                camera = json.loads(camera)
            except ValueError:
                continue
        if isinstance(camera, dict) and name not in views:
            views[name] = camera
    return views


def resolveKeyViews(sceneManager, names, namedViews) -> list:
    """[(name, camera)] for the chosen key views (standard or named)."""
    out = []
    for name in names:
        key = name.lower()
        if key in STANDARD_VIEW_KEYS:
            out.append((name, standardViewCamera(sceneManager, key)))
        elif name in namedViews:
            out.append((name, namedViews[name]))
    return out


def cameraPathFrames(renderer, keyViews, duration: float, fps: float):
    """Generator: moves the camera one frame along the key views per step."""
    from foamflow.base.render.animation import CameraAnimator, CameraKeyframe
    animator = CameraAnimator([CameraKeyframe(n, c) for n, c in keyViews],
                              duration, fps)
    camera = renderer.GetActiveCamera()
    for frame in range(animator.frameCount()):
        animator.applyFrame(camera, frame)
        renderer.ResetCameraClippingRange()
        yield frame


def storeCameraPath(graphic, keyViews, duration: float, fps: float) -> None:
    """Persist a camera path where runCameraAnimation reads it."""
    graphic.renderOptions[KEY_VIEWS_KEY] = json.dumps([[n, c] for n, c in keyViews])
    graphic.renderOptions['camera.duration'] = str(float(duration))
    graphic.renderOptions['camera.fps'] = str(float(fps))
    _persist(graphic)


def sweepOrigins(bounds, axis: str, steps: int):
    """Plane origins across the bounds along an axis (SweepController)."""
    from foamflow.base.render.animation import SweepController
    unit = AXIS_VECTORS.get(axis, AXIS_VECTORS['X'])
    center = tuple((bounds[2 * i] + bounds[2 * i + 1]) * 0.5 for i in range(3))
    span = max(1.0e-30, abs(sum((bounds[2 * i + 1] - bounds[2 * i]) * unit[i]
                                for i in range(3))))
    origin0 = tuple(center[i] - unit[i] * span * 0.5 for i in range(3))
    origin1 = tuple(center[i] + unit[i] * span * 0.5 for i in range(3))
    return list(SweepController(origin0, origin1, max(2, int(steps))).origins())


def _grabIfRecording(view):
    video = getattr(view, '_videoController', None)
    if video is not None and getattr(video, 'recording', False):
        video.grab()


async def runOrbit(view, framesPerTurn: int = 120):
    """Time toolbar > Orbit with the page's frames per turn; every frame is
    grabbed while the view's recorder is recording (as the toolbar does)."""
    from foamflow.view.results.graphics.time_playback import orbitFrames
    renderer = _sceneRenderer(view)
    if renderer is None:
        return 0
    return await orbitFrames(renderer, framesPerTurn, lambda: _refreshView(view),
                             getattr(view, '_videoController', None), view)


def planeClipControls(view) -> list:
    return [c for c in _viewControls(view)
            if c.displayItem.properties.get('clip.shape') == 'plane']


async def runSweep(view, axis: str = 'X', steps: int = 60):
    """Time toolbar > Sweep: move the first plane clip across the domain
    along X / Y / Z; the clip's normal and origin are put back afterwards."""
    import asyncio
    controls = planeClipControls(view)
    if not controls:
        return 0
    control = controls[0]
    props = control.displayItem.properties
    try:
        bounds = view._graphic.internalMesh.GetBounds()
    except Exception:
        bounds = control.displayItem.dataSet.GetBounds()
    savedOrigin, savedNormal = props.get('clip.origin'), props.get('clip.normal')
    count = 0
    try:
        P.setFloats(props, 'clip.normal', list(AXIS_VECTORS.get(axis, AXIS_VECTORS['X'])))
        for origin in sweepOrigins(bounds, axis, steps):
            P.setFloats(props, 'clip.origin', origin)
            await _gclient.item_apply(control.displayItem)
            await control.executePipeline()
            _refreshView(view)
            _grabIfRecording(view)
            count += 1
            await asyncio.sleep(0)
    finally:
        for key, value in (('clip.origin', savedOrigin), ('clip.normal', savedNormal)):
            if value is None:
                props.pop(key, None)
            else:
                props[key] = value
        try:
            await _gclient.item_apply(control.displayItem)
            await control.executePipeline()
            _refreshView(view)
        except Exception:
            logger.exception('clip restore after sweep failed')
            from foamflow.view.results.graphics import results_notice
            results_notice.tell('The clip plane could not be put back after the sweep; the view may show the last sweep position.')
    return count


# -- screenshot: folder + numbered file, clipboard ------------------------ #
def nextScreenshotPath(folder, suffix: str = '.png', stem: str = 'screenshot') -> Path:
    """``<folder>/screenshot-NNNN<suffix>``, the first number not on disk."""
    folder = Path(folder)
    suffix = suffix if suffix.startswith('.') else '.' + suffix
    taken = set()
    if folder.is_dir():
        for path in folder.glob(f'{stem}-*'):
            tail = path.stem[len(stem) + 1:]
            if tail.isdigit():
                taken.add(int(tail))
    number = 1
    while number in taken:
        number += 1
    return folder / f'{stem}-{number:04d}{suffix}'


def copyWithOptions(parent, renderWindow, sceneManager, refresh, options) -> bool:
    """Render with the Screenshot options and put the image on the
    clipboard (no file is announced; a temporary PNG carries the pixels)."""
    import os
    import tempfile
    from PySide6.QtWidgets import QApplication
    from foamflow.base.render.exporters import saveScreenshot
    handle, temp = tempfile.mkstemp(suffix='.png', prefix='foamflow-clip-')
    os.close(handle)
    background = _snapshotBackground(sceneManager)
    restoreOverlays = lambda: None  # noqa: E731
    try:
        if options.get('whitePaper'):
            sceneManager.applyBackgroundPreset('white-paper')
        restoreOverlays = _temporarilyApplyExportOverlays(
            sceneManager, includeLegend=options.get('includeLegend', True),
            includeAnnotations=options.get('includeAnnotations', True))
        refresh()
        saved = saveScreenshot(renderWindow, Path(temp),
                               magnification=options.get('scale', 1),
                               transparentBackground=options.get('transparent', False),
                               samples=options.get('samples', 0))
        image = QImage(str(saved))
        if image.isNull():
            raise RuntimeError(parent.tr('the rendered image could not be read'))
        QApplication.clipboard().setImage(image)
    except Exception as exc:
        logger.exception('copy to clipboard failed')
        QMessageBox.warning(parent, parent.tr('Copy to clipboard'),
                            parent.tr('Could not copy the view:\n{}').format(exc))
        return False
    finally:
        try:
            restoreOverlays()
        finally:
            _restoreBackground(background)
            refresh()
            try:
                os.remove(temp)
            except OSError:
                pass
    window = parent.window()
    if hasattr(window, 'statusBar'):
        window.statusBar().showMessage(parent.tr('View copied to the clipboard'), 6000)
    return True


#: renderOptions key of the Scenes page's "frames per turn" (the Orbit of
#: both the Scenes page and the time toolbar)
ORBIT_FRAMES_KEY = 'camera.orbitFrames'


def orbitFramesOf(graphic, default: int = 120) -> int:
    from foamflow.base.graphic import props_xml as P
    props = getattr(graphic, 'renderOptions', None) or {}
    return max(1, P.getInt(props, ORBIT_FRAMES_KEY, default))


def _applyCallouts(sceneManager, data) -> None:
    """P4 SCN-12: arrows/callouts and font control (scene_callouts)."""
    from foamflow.view.results.workspace import scene_callouts
    scene_callouts.applySafely(sceneManager, data if isinstance(data, dict) else {})


def _keepUnedited(old, new):
    """P4 SCN-12: the Annotations dialog edits only some keys; keep the rest (arrows, font)."""
    return {**(old if isinstance(old, dict) else {}), **new}


# S6Bc: with a project open, three dialogs end in an operation. Screenshot's
# OK runs viewport.snapshot when the view is the window's canvas; Camera
# Animation's OK runs results.graphic_view.camera_animation (path) for the
# view showing the graphic; Record's dialog (askVideoSettings, used by the time
# toolbar) hands its values to results.graphic_view.video_record. Elsewhere
# (no project, a view the providers do not hold, an operation running) the
# functions below run as before (``*Local``).
def _commandsReady() -> bool:
    from foamflow.commands import session
    from foamflow.coredb import coredb
    try:
        return bool(coredb.loaded()) and not session().depth
    except Exception:       # noqa: BLE001
        return False


def _snapshotCanvas(parent) -> bool:
    """``parent`` is the canvas of the window whose viewport provider is attached."""
    from foamflow.commands.shell import host
    if not _commandsReady():
        return False
    provider = host.attached('viewport')
    try:
        return provider is not None and provider._canvas() is parent
    except Exception:       # noqa: BLE001 - the window has no canvas
        return False


def _cameraGraphic(graphic, sceneManager, refresh, videoController):
    """The uuid of ``graphic`` when the view showing it plays with these parts."""
    from foamflow.commands.shell import host
    if graphic is None or not _commandsReady():
        return None
    provider = host.attached('results_graphic')
    try:
        view = provider.view(str(graphic.uuid))
        if (view._sceneManager is not sceneManager or getattr(view, '_videoController', None) is not videoController
                or view._view.refresh != refresh):
            return None
        return str(graphic.uuid)
    except Exception:       # noqa: BLE001 - no view shows the graphic
        return None


takeScreenshotLocal = takeScreenshot


def takeScreenshot(parent, renderWindow, sceneManager, refresh):
    if not _snapshotCanvas(parent):
        return takeScreenshotLocal(parent, renderWindow, sceneManager, refresh)
    from foamflow.base.render.exporters import (defaultMediaDir, suggestedFileName)
    from foamflow.services.results import result_files
    size = _shownSize(renderWindow)
    mediaDir = defaultMediaDir(result_files.case_root())
    default = str(mediaDir / suggestedFileName('view', 'png')) if mediaDir else ''
    dialog = ScreenshotDialog(parent, baseSize=size, defaultPath=default,
                              previewPixmap=_previewPixmap(renderWindow),
                              previewFor=lambda options: _previewWith(renderWindow, sceneManager, refresh, options))
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return
    options = dialog.options()
    if options['path'] is None:
        return
    from foamflow.commands import execute
    res = execute('viewport.snapshot', {
        'path': str(options['path']), 'scale': int(options['scale']), 'transparent': bool(options['transparent']),
        'white_paper': bool(options['whitePaper']), 'quality': int(options['quality']), 'dpi': int(options['dpi']),
        'samples': int(options['samples']), 'include_legend': bool(options['includeLegend']),
        'include_annotations': bool(options['includeAnnotations'])})
    if not res['ok']:
        message = str(res['error'].get('message', ''))
        prefix = 'the picture was not saved: '
        if message.startswith(prefix):
            message = message[len(prefix):]
        logger.warning('screenshot save failed: %s: %s', options['path'], message)
        QMessageBox.warning(parent, parent.tr('Screenshot'),
                            parent.tr('Could not save the screenshot:\n{}').format(message))
        return None
    savedPath = Path(res['result']['path'])
    window = parent.window()
    if hasattr(window, 'statusBar'):
        window.statusBar().showMessage(parent.tr('Saved {}').format(savedPath), 8000)
    return savedPath


takeScreenshot.__wrapped__ = takeScreenshotLocal
runCameraAnimationLocal = runCameraAnimation


async def runCameraAnimation(parent, graphic, sceneManager, refresh, videoController=None):
    graphicId = _cameraGraphic(graphic, sceneManager, refresh, videoController)
    if graphicId is None:
        return await runCameraAnimationLocal(parent, graphic, sceneManager, refresh, videoController)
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
    from foamflow.commands import session
    res = await session().execute_async('results.graphic_view.camera_animation', {
        'kind': 'path', 'views': [k.name for k in keyframes], 'duration': float(dialog.duration()),
        'fps': float(dialog.fps()), 'graphic': graphicId})
    if not res['ok']:
        logger.warning('results.graphic_view.camera_animation refused: %s', res['error'])


runCameraAnimation.__wrapped__ = runCameraAnimationLocal


def askVideoSettings(controller, parent, fps: float = 15.0, frameCount: int = 0, currentFrame: int = 0):
    """The Record settings dialog as VideoRecordingController.start shows it;
    its options, or None when cancelled or without a file."""
    from foamflow.base.render import exporters
    from foamflow.services.results import result_files
    renderWindow = getattr(controller, '_renderWindow', None)
    size = _shownSize(renderWindow)
    mediaDir = exporters.defaultMediaDir(result_files.case_root())
    default = str(mediaDir / exporters.suggestedFileName('animation', 'mp4')) if mediaDir else ''
    dialog = VideoSettingsDialog(parent, fps=fps, baseSize=size, defaultPath=default, frameCount=frameCount,
                                 currentFrame=currentFrame)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    options = dialog.options()
    return options if options.get('path') is not None else None


# ==== step 4 S5 tail block (FF-0420) ======================================================================
# Appended so no register-cited line above moves. The dialog selected each named view before adding
# it to the list (an item outside a list keeps no selection), so it opened with none selected and OK
# said "Select at least two named views."; every named view is now selected once it is in the list.
_cameraAnimationInitUnselected = CameraAnimationDialog.__init__


def _cameraAnimationInit(self, parent, graphic):
    _cameraAnimationInitUnselected(self, parent, graphic)
    for row in range(self._list.count()):
        self._list.item(row).setSelected(True)


_cameraAnimationInit.__name__ = '__init__'
_cameraAnimationInit.__qualname__ = 'CameraAnimationDialog.__init__'
_cameraAnimationInit.__wrapped__ = _cameraAnimationInitUnselected
CameraAnimationDialog.__init__ = _cameraAnimationInit
# ==== end of the step 4 S5 tail block ====================================================================


# ==== GW.6 lane E tail block (results/13-18, widget decisions 2026-12-07) ====
# Appended so no register-cited line above moves: each scene-tool dialog is
# re-laid out after it is built (scene_tools_layout); widgets, values and
# options() are unchanged.  Camera animation plays the views ticked Use.
def _gw6WrapSceneTools():
    from foamflow.view.results.graphics import scene_tools_layout as _L
    from foamflow.view.results.graphics.panel_layout import wrapInit
    for cls, after in ((RepeatsDialog, _L.repeats), (ViewportsDialog, _L.viewports),
                       (CameraAnimationDialog, _L.cameraAnimation), (AnnotationsDialog, _L.annotations),
                       (ScreenshotDialog, _L.screenshot), (VideoSettingsDialog, _L.videoSettings)):
        wrapInit(cls, after)
    CameraAnimationDialog.selectedKeyframes = _L.cameraKeyframes


_gw6WrapSceneTools()


# ---- RG-139 (R11.26): the time bars are told when a recording starts or ends ---- #
import weakref as _weakref

recordingStrips = _weakref.WeakSet()


def _setRecordingJob(self, job) -> None:
    before = self.__dict__.get('_job')
    self.__dict__['_job'] = job
    if job is before:
        return
    import shiboken6
    for strip in list(recordingStrips):
        if shiboken6.isValid(strip):
            strip._syncRecording()


VideoRecordingController._job = property(lambda self: self.__dict__.get('_job'), _setRecordingJob)


def _freeAreaOfView() -> tuple:
    """RG-109: the part of the view no panel covers, for the scale bar (parts of the view, y up)."""
    from foamflow.base.render import scale_ruler
    from foamflow.view.results.graphics import viewport_framing
    try:
        from foamflow.view.results.graphics import view_corners      # the view lane's one place for the corners
        left, bottom, right, top = view_corners.freeArea()
        middle, half = 0.5 * (left + right), 0.5 * scale_ruler.SHARE * (right - left)
        legend = view_corners.edgeBesideLegends(middle - half, middle + half, False)
        if legend is not None:                  # RG-201: the bar stands above a legend at the bottom
            bottom = max(bottom, legend + 2 * scale_ruler.TICK - scale_ruler.LIFT)
        return left, bottom, right, top
    except ImportError:
        rects = viewport_framing.clearRects()
    if rects is None:
        return 0.0, 0.0, 1.0, 1.0
    clear, view = rects
    edges = ((clear.x - view.x) / view.w, 1.0 - (clear.bottom - view.y) / view.h,
             (clear.right - view.x) / view.w, 1.0 - (clear.y - view.y) / view.h)
    return tuple(min(1.0, max(0.0, v)) for v in edges)


def _bindScaleRuler() -> None:
    from foamflow.base.render import scale_ruler
    scale_ruler.freeArea = _freeAreaOfView


_bindScaleRuler()


def tintStamp(view, colour) -> None:
    """The case/time stamp reads on the background behind it, as the legend text does."""
    stamp = getattr(getattr(view, '_sceneManager', None), '_timeStamp', None)
    if stamp is not None and colour is not None and tuple(stamp.GetTextProperty().GetColor()) != tuple(colour):
        stamp.GetTextProperty().SetColor(*colour)


def partName(graphic, item) -> str:
    """A part of a graphic as the user knows it: "contour-1 on plane-2", not the cut's name alone (RG-116)."""
    name, surface = getattr(graphic, 'name', '') or '', item.name
    return f'{name} on {surface}' if name and surface != name else surface or name
