#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Volume rendering controls (P4 GFX-25) and the view-side sync.

``VolumeControls`` builds the named widgets once; the Classic path shows them
in ``VolumeDialog`` (graphic context menu "Volume Rendering..."), the
workspace path lays them out as rows of the graphics editor's Display tab.
Both write ``Graphic.renderOptions`` ``volume.*`` (see
``foamflow.base.render.volume_render``).  ``syncVolume(view)`` adds, rebuilds
or removes the vtkVolume of a graphic view; the view calls it after every
graphic update and on restore.
"""
from __future__ import annotations

import asyncio
import logging

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QLineEdit, QMessageBox, QSpinBox)

from foamflow.base.graphic import props_xml as P
from foamflow.base.render import volume_render as V
from foamflow.base.render.representation import setNonDefault

logger = logging.getLogger(__name__)


class VolumeControls:
    """The volume widgets, parented to ``parent`` (not laid out)."""

    def __init__(self, parent, renderOptions):
        cfg = V.VolumeConfig.fromOptions(renderOptions)
        tr = parent.tr
        # R11.26 RG-116: say which quantity is drawn
        quantity = getattr(getattr(parent, '_graphic', None), 'fieldDisplayName', '') or ''
        self.on = QCheckBox(tr('Show {0} inside the whole model').format(quantity) if quantity
                            else tr('Volume render the internal mesh'), parent)
        self.on.setObjectName('volumeOn')
        self.on.setChecked(cfg.on)
        self.field = QLineEdit(cfg.field, parent)
        self.field.setObjectName('volumeField')
        self.field.setPlaceholderText(tr('{0} (the field of this graphic)').format(quantity) if quantity
                                      else tr('empty = the graphic field'))
        self.resolution = QSpinBox(parent, minimum=16, maximum=512)
        self.resolution.setObjectName('volumeResolution')
        self.resolution.setValue(cfg.resolution)
        self.preset = QComboBox(parent)
        self.preset.setObjectName('volumeOpacityPreset')
        self.preset.addItem(tr('Custom'), '')
        for label, points in V.OPACITY_PRESETS:
            self.preset.addItem(tr(label), points)
        self.opacity = QLineEdit(cfg.opacity, parent)
        self.opacity.setObjectName('volumeOpacity')
        self.opacity.setToolTip(tr('Opacity transfer function: value:opacity pairs, both on a '
                                   '0..1 scale of the colour range, e.g. 0:0, 0.5:0.2, 1:0.8'))
        self._syncing = False
        self._syncPreset()
        self.preset.currentIndexChanged.connect(self._presetChosen)
        self.opacity.textEdited.connect(lambda _t: self._syncPreset())
        self.shade = QCheckBox(tr('Shade with the scene lights'), parent)
        self.shade.setObjectName('volumeShade')
        self.shade.setChecked(cfg.shade)

    def _presetChosen(self, index):
        points = self.preset.itemData(index)
        if points and not self._syncing:
            self.opacity.setText(points)

    def _syncPreset(self):
        text = self.opacity.text().replace(' ', '')
        index = 0
        for i in range(1, self.preset.count()):
            if self.preset.itemData(i).replace(' ', '') == text:
                index = i
        self._syncing = True
        try:
            self.preset.setCurrentIndex(index)
        finally:
            self._syncing = False

    def rows(self):
        """(label, widget) in display order."""
        return (('Volume', self.on), ('Field', self.field), ('Resolution', self.resolution),
                ('Opacity preset', self.preset), ('Opacity function', self.opacity),
                ('Shading', self.shade))

    def problems(self) -> list[str]:
        try:
            V.parseOpacityPoints(self.opacity.text())
        except V.OpacityError as exc:
            return [f'Volume opacity function: {exc}']
        return []

    def write(self, renderOptions) -> bool:
        """Store the controls; True when anything changed."""
        before = {k: renderOptions.get(k) for k in (V.ON, V.FIELD, V.RESOLUTION, V.OPACITY, V.SHADE)}
        setNonDefault(renderOptions, V.ON, self.on.isChecked(), False)
        setNonDefault(renderOptions, V.FIELD, self.field.text().strip(), '')
        setNonDefault(renderOptions, V.RESOLUTION, self.resolution.value(), V.DEFAULT_RESOLUTION)
        setNonDefault(renderOptions, V.OPACITY, self.opacity.text().strip() or V.DEFAULT_OPACITY,
                      V.DEFAULT_OPACITY)
        setNonDefault(renderOptions, V.SHADE, self.shade.isChecked(), False)
        return any(renderOptions.get(k) != v for k, v in before.items())


class VolumeDialog(QDialog):
    """Classic path: graphic view context menu > Volume Rendering..."""

    def __init__(self, parent, graphic):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Volume Rendering'))
        self._graphic = graphic
        form = QFormLayout(self)
        self.controls = VolumeControls(self, graphic.renderOptions)
        for label, widget in self.controls.rows():
            form.addRow(self.tr(label), widget)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def accept(self):
        problems = self.controls.problems()
        if problems:
            QMessageBox.warning(self, self.tr('Volume Rendering'), '\n'.join(problems))
            return
        self.controls.write(self._graphic.renderOptions)
        super().accept()


def openVolumeDialog(view) -> bool:
    graphic = getattr(view, '_graphic', None)
    if graphic is None:
        return False
    dialog = VolumeDialog(view, graphic)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return False
    # S6A: persisted through the command layer (results.graphic_edit.save)
    _gfx.save(graphic)
    syncVolume(view)
    return True


# ------------------------------------------------------------------ view sync
def _renderer(view):
    renderer = getattr(getattr(view, '_view', None), 'renderer', None)
    return renderer() if callable(renderer) else None


def removeVolume(view) -> None:
    volume = getattr(view, '_p4Volume', None)
    renderer = _renderer(view)
    if volume is not None and renderer is not None:
        renderer.RemoveVolume(volume)
    view._p4Volume = None
    view._p4VolumeSignature = None


# FF-0750: the opacity ramp spans the range the colours span -- the custom
# range when it is on (typed in the shown unit, converted to stored values as
# the lookup table is, graphic_view GH U-2), else the data range.
def _shownColourRange(graphic):
    lo, hi = getattr(graphic, 'rangeMin', None), getattr(graphic, 'rangeMax', None)
    if getattr(graphic, 'useCustomRange', False):
        from foamflow.view.results.graphics import legend_units
        try:
            lo, hi = legend_units.storedRange(graphic, float(graphic.customRangeMin),
                                              float(graphic.customRangeMax))
        except (TypeError, ValueError):
            pass                         # an unusable custom range: the data range
    return lo, hi


def _volumeWanted(view):
    """What the view's volume must be: ``None`` (no graphic or renderer),
    ``'off'`` (nothing to draw), ``'same'`` (the drawn one is current) or the
    request ``(mesh, field, cfg, lut, valueRange, signature)``."""
    graphic = getattr(view, '_graphic', None)
    renderer = _renderer(view)
    if graphic is None or renderer is None:
        return None
    cfg = V.VolumeConfig.fromOptions(graphic.renderOptions)
    mesh = getattr(graphic, 'internalMesh', None)
    if not cfg.on or mesh is None:
        return 'off'
    from foamflow.openfoam.solver_field import getSolverFieldName
    field = cfg.field or getSolverFieldName(graphic.field)
    lut = getattr(view, '_lookupTable', None)
    lo, hi = _shownColourRange(graphic)   # FF-0750: the custom range when it is on
    valueRange = (float(lo), float(hi)) if lo is not None and hi is not None and not cfg.field \
        else None
    # R11.14 A2.4 P3: the voxel grid is the volume operation ``volume.image``;
    # in the enforce phase ``mesh`` is the graphic's VolumeRef (named by its key)
    from foamflow.base.render.vector_volume import _meshKey
    signature = (cfg.signature(), field) + _meshKey(mesh) + (valueRange,
                 lut.GetMTime() if lut is not None else 0)
    if signature == getattr(view, '_p4VolumeSignature', None):
        return 'same'
    return mesh, field, cfg, lut, valueRange, signature


def _placeVolume(view, signature, volume, info) -> bool:
    removeVolume(view)
    if volume is None:
        logger.warning('volume rendering skipped: %s', info)
        from foamflow.view.results.graphics import results_notice
        results_notice.tell(f'Volume rendering was not drawn: {info}', view)
        view._p4VolumeSignature = signature
        return False
    renderer = _renderer(view)
    if renderer is None:
        return False
    renderer.AddVolume(volume)
    view._p4Volume = volume
    view._p4VolumeInfo = info
    view._p4VolumeSignature = signature
    return True


def syncVolume(view) -> bool:
    """Bring the view's volume in line with the graphic; True when it drew one.

    R11.14 A2 switch (FF-1116f): a volume held by the data server (server
    mode) is never resampled on the window loop.  Then this returns the
    running task of ``syncVolumeAsync`` (an awaitable giving the same bool;
    graphic_view awaits or spawns it): it draws the volume and refreshes the
    view when the answer is in; the old volume stays until then.  The newest
    request wins (an older task is cancelled: the server's soft cancel)."""
    wanted = _volumeWanted(view)
    if wanted is None:
        return False
    if wanted == 'off':
        _cancelPending(view)
        removeVolume(view)
        return False
    if wanted == 'same':
        return getattr(view, '_p4Volume', None) is not None
    mesh = wanted[0]
    from foamflow.volume_ops import flow_ops
    if flow_ops.isRemote(mesh):
        task = _startAsync(view)
        return task if task is not None else getattr(view, '_p4Volume', None) is not None
    _, field, cfg, lut, valueRange, signature = wanted
    _cancelPending(view)
    removeVolume(view)
    try:
        volume, info = V.buildVolume(mesh, field, cfg, lut, valueRange)
    except Exception:
        logger.exception('volume rendering failed')
        volume, info = None, 'failed'
    return _placeVolume(view, signature, volume, info)


async def syncVolumeAsync(view) -> bool:
    """``syncVolume`` with the voxel grid awaited (``volume.image`` where the
    volume is: the VTK worker in local mode, the data server in server mode);
    the window loop runs while it is computed.  True when it drew one."""
    wanted = _volumeWanted(view)
    if wanted is None:
        return False
    if wanted == 'off':
        _cancelPending(view)
        removeVolume(view)
        return False
    if wanted == 'same':
        return getattr(view, '_p4Volume', None) is not None
    mesh, field, cfg, lut, valueRange, signature = wanted
    view._p4VolumeWanted = signature
    try:
        image = None
        if mesh.GetNumberOfCells() > 0:
            image = await V.resampleAsync(mesh, cfg.resolution)
        if getattr(view, '_p4VolumeWanted', None) != signature:
            return getattr(view, '_p4Volume', None) is not None     # a newer request won
        volume, info = V.buildVolume(mesh, field, cfg, lut, valueRange, image=image)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception('volume rendering failed')
        volume, info = None, 'failed'
    if getattr(view, '_p4VolumeWanted', None) != signature:
        return getattr(view, '_p4Volume', None) is not None
    view._p4VolumeWanted = None
    return _placeVolume(view, signature, volume, info)


def _cancelPending(view) -> None:
    view._p4VolumeWanted = None
    task = getattr(view, '_p4VolumeTask', None)
    if task is not None and not task.done():
        task.cancel()           # the data server's soft cancel of the image request
    view._p4VolumeTask = None


def _startAsync(view):
    """Server mode: ``syncVolumeAsync`` as a task (the newest request wins),
    the view refreshed when it changed the drawn volume; the task (None
    without an event loop)."""
    from foamflow.core_utils import tasks
    _cancelPending(view)

    async def run():
        before = getattr(view, '_p4Volume', None)
        drawn = await syncVolumeAsync(view)
        if getattr(view, '_p4Volume', None) is not before:
            inner = getattr(view, '_view', None)
            if inner is not None and hasattr(inner, 'refresh'):
                inner.refresh()
        return drawn

    try:
        view._p4VolumeTask = tasks.spawn(run(), owner=tasks.PROJECT, name='volume rendering',
                                         report=False)
    except RuntimeError:        # no event loop (scripts): nothing can await the server
        logger.warning('volume rendering needs the window event loop in server mode')
        return None
    return view._p4VolumeTask


def volumeChecked(graphic) -> bool:
    return P.getBool(graphic.renderOptions, V.ON)


# S6A (S6-3): the graphic's persists go through the command layer
# (results.graphic_edit.*).
from foamflow.commands.results_graphics import client as _gfx  # noqa: E402


# ==== GW.6 lane E tail block (results/27, widget decision 2026-12-07) ====
# The master tick sits alone on top (no 'Volume' row label); a 'Settings' box
# holds Field, Resolution, Opacity preset / function (inline hints) and Shade,
# shown only while the tick is on.  VolumeControls.rows() is unchanged (the
# graphic editor shares it); the dialog re-houses the widgets after building.

def _gw6RegroupVolume(self):
    from foamflow.view.results.graphics.panel_layout import box, caption, dropLabel, moveRow
    form = self.layout()
    c = self.controls
    dropLabel(c.on)
    form.removeWidget(c.on)
    form.insertRow(0, c.on)
    settings, inner = box(self.tr('Settings'), 'volumeSettingsGroup', self)
    moveRow(inner, self.tr('Field'), c.field)
    moveRow(inner, self.tr('Resolution'), c.resolution)
    inner.addRow('', caption(self.tr('samples along the longest box edge'), 'volumeResolutionHint'))
    moveRow(inner, self.tr('Opacity preset'), c.preset)
    moveRow(inner, self.tr('Opacity function'), c.opacity)
    inner.addRow('', caption(self.tr('value:opacity pairs, both 0..1 of the colour range, '
                                     'e.g. 0:0, 0.5:0.2, 1:0.8'), 'volumeOpacityHint'))
    moveRow(inner, None, c.shade)
    form.insertRow(1, settings)
    settings.setVisible(c.on.isChecked())
    c.on.toggled.connect(settings.setVisible)
    self._gw6Settings = settings
    self.setMinimumWidth(400)


from foamflow.view.results.graphics.panel_layout import wrapInit as _gw6WrapInit  # noqa: E402
_gw6WrapInit(VolumeDialog, _gw6RegroupVolume)
