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
        self.on = QCheckBox(tr('Volume render the internal mesh'), parent)
        self.on.setObjectName('volumeOn')
        self.on.setChecked(cfg.on)
        self.field = QLineEdit(cfg.field, parent)
        self.field.setObjectName('volumeField')
        self.field.setPlaceholderText(tr('empty = the graphic field'))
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


def syncVolume(view) -> bool:
    """Bring the view's volume in line with the graphic; True when it drew one."""
    graphic = getattr(view, '_graphic', None)
    renderer = _renderer(view)
    if graphic is None or renderer is None:
        return False
    cfg = V.VolumeConfig.fromOptions(graphic.renderOptions)
    mesh = getattr(graphic, 'internalMesh', None)
    if not cfg.on or mesh is None:
        removeVolume(view)
        return False
    from foamflow.openfoam.solver_field import getSolverFieldName
    field = cfg.field or getSolverFieldName(graphic.field)
    lut = getattr(view, '_lookupTable', None)
    lo, hi = _shownColourRange(graphic)   # FF-0750: the custom range when it is on
    valueRange = (float(lo), float(hi)) if lo is not None and hi is not None and not cfg.field \
        else None
    signature = (cfg.signature(), field, id(mesh), mesh.GetMTime(), valueRange,
                 lut.GetMTime() if lut is not None else 0)
    if signature == getattr(view, '_p4VolumeSignature', None):
        return getattr(view, '_p4Volume', None) is not None
    removeVolume(view)
    try:
        volume, info = V.buildVolume(mesh, field, cfg, lut, valueRange)
    except Exception:
        logger.exception('volume rendering failed')
        volume, info = None, 'failed'
    if volume is None:
        logger.warning('volume rendering skipped: %s', info)
        from foamflow.view.results.graphics import results_notice
        results_notice.tell(f'Volume rendering was not drawn: {info}', view)
        view._p4VolumeSignature = signature
        return False
    renderer.AddVolume(volume)
    view._p4Volume = volume
    view._p4VolumeInfo = info
    view._p4VolumeSignature = signature
    return True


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
