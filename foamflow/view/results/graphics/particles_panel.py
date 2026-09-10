#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Fluent-style Particle Tracks panel (R2-T11..T14).

Creates/updates LagrangianSource (points/spheres) and ParticleTracksSource
items in the view's SceneManager. Settings persist in
Graphic.renderOptions ('particles.*') via schema v24.
"""
import logging

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFormLayout, QGroupBox, QLabel,
                               QLineEdit, QSpinBox, QVBoxLayout)

from foamflow.base.graphic import props_xml as P
from foamflow.openfoam.file_system import FileSystem

logger = logging.getLogger(__name__)

ITEM_KEY = 'particles'
TRACKS_KEY = 'particleTracks'


class ParticlesPanel(QDialog):
    def __init__(self, parent, graphic, sceneManager):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Particle Tracks'))
        self._graphic = graphic
        self._scene = sceneManager
        self._caseDir = FileSystem.caseRoot()
        props = graphic.renderOptions

        from foamflow.base.render.lagrangian import LagrangianSource
        clouds = LagrangianSource.discover(self._caseDir)

        layout = QVBoxLayout(self)

        cloudBox = QGroupBox(self.tr('Cloud'))
        form = QFormLayout(cloudBox)
        self._cloud = QComboBox()
        self._cloud.setObjectName('cloud')
        self._cloud.addItems(clouds)
        current = P.getStr(props, 'particles.cloud', clouds[0] if clouds else '')
        if current in clouds:
            self._cloud.setCurrentText(current)
        form.addRow(self.tr('Cloud'), self._cloud)
        self._statsLabel = QLabel(self.tr('No data loaded yet.'))
        self._statsLabel.setWordWrap(True)
        form.addRow(self.tr('Stats'), self._statsLabel)
        layout.addWidget(cloudBox)

        showBox = QGroupBox(self.tr('Show'))
        form = QFormLayout(showBox)
        self._showParticles = QCheckBox(self.tr('Particles'))
        self._showParticles.setObjectName('showParticles')
        self._showParticles.setChecked(P.getBool(props, 'particles.show', True))
        form.addRow(self._showParticles)
        self._asSpheres = QCheckBox(self.tr('As spheres (else points)'))
        self._asSpheres.setObjectName('asSpheres')
        self._asSpheres.setChecked(P.getBool(props, 'particles.spheres', True))
        form.addRow(self._asSpheres)
        self._showTracks = QCheckBox(self.tr('Tracks (history across time)'))
        self._showTracks.setObjectName('showTracks')
        self._showTracks.setChecked(P.getBool(props, 'particles.tracks', False))
        form.addRow(self._showTracks)
        layout.addWidget(showBox)

        sizeBox = QGroupBox(self.tr('Size'))
        form = QFormLayout(sizeBox)
        self._sizeByD = QCheckBox(self.tr('Scale by diameter (d)'))
        self._sizeByD.setObjectName('sizeByD')
        self._sizeByD.setChecked(P.getBool(props, 'particles.sizeByD', True))
        form.addRow(self._sizeByD)
        self._sizeScale = QDoubleSpinBox(decimals=4, minimum=0.0001, maximum=1e6)
        self._sizeScale.setObjectName('sizeScale')
        self._sizeScale.setValue(P.getFloat(props, 'particles.sizeScale', 1.0))
        form.addRow(self.tr('Scale factor'), self._sizeScale)
        self._fixedSize = QDoubleSpinBox(decimals=6, minimum=1e-9, maximum=1e9)
        self._fixedSize.setObjectName('fixedSize')
        self._fixedSize.setValue(P.getFloat(props, 'particles.fixedSize', 0.001))
        form.addRow(self.tr('Fixed size'), self._fixedSize)
        layout.addWidget(sizeBox)

        colorBox = QGroupBox(self.tr('Color'))
        form = QFormLayout(colorBox)
        self._colorBy = QLineEdit(P.getStr(props, 'particles.colorBy', 'd'))
        self._colorBy.setObjectName('colorBy')
        self._colorBy.setPlaceholderText(self.tr('d, mag(U), T, age, origId ...'))
        form.addRow(self.tr('Color by'), self._colorBy)
        layout.addWidget(colorBox)

        filterBox = QGroupBox(self.tr('Filter'))
        form = QFormLayout(filterBox)
        self._filterField = QLineEdit(P.getStr(props, 'particles.filterField', ''))
        self._filterField.setObjectName('filterField')
        self._filterField.setPlaceholderText(self.tr('field name (empty = off)'))
        form.addRow(self.tr('Field'), self._filterField)
        self._filterMin = QLineEdit(P.getStr(props, 'particles.filterMin', ''))
        self._filterMin.setObjectName('filterMin')
        self._filterMax = QLineEdit(P.getStr(props, 'particles.filterMax', ''))
        self._filterMax.setObjectName('filterMax')
        form.addRow(self.tr('Min'), self._filterMin)
        form.addRow(self.tr('Max'), self._filterMax)
        self._everyNth = QSpinBox(minimum=1, maximum=100000)
        self._everyNth.setObjectName('everyNth')
        self._everyNth.setValue(P.getInt(props, 'particles.everyNth', 1))
        form.addRow(self.tr('Every Nth'), self._everyNth)
        self._maxCount = QSpinBox(minimum=1, maximum=10000000)
        self._maxCount.setObjectName('maxCount')
        self._maxCount.setValue(P.getInt(props, 'particles.maxCount', 50000))
        form.addRow(self.tr('Max count'), self._maxCount)
        layout.addWidget(filterBox)

        tracksBox = QGroupBox(self.tr('Tracks'))
        form = QFormLayout(tracksBox)
        self._trackStyle = QComboBox()
        self._trackStyle.setObjectName('trackStyle')
        for label, value in ((self.tr('Line'), 'line'), (self.tr('Tube'), 'tube')):
            self._trackStyle.addItem(label, value)
        self._trackStyle.setCurrentIndex(max(0, self._trackStyle.findData(
            P.getStr(props, 'particles.trackStyle', 'line'))))
        form.addRow(self.tr('Style'), self._trackStyle)
        self._tubeRadius = QDoubleSpinBox(decimals=6, minimum=1e-9, maximum=1e9)
        self._tubeRadius.setObjectName('tubeRadius')
        self._tubeRadius.setValue(P.getFloat(props, 'particles.tubeRadius', 0.002))
        form.addRow(self.tr('Tube radius'), self._tubeRadius)
        self._historyLen = QSpinBox(minimum=0, maximum=100000)
        self._historyLen.setObjectName('historyLen')
        self._historyLen.setValue(P.getInt(props, 'particles.historyLength', 0))
        form.addRow(self.tr('History length (0 = full)'), self._historyLen)
        layout.addWidget(tracksBox)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Apply
                                   | QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self._apply)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        if not clouds:
            self._statsLabel.setText(self.tr(
                'No lagrangian clouds found in this case.'))

    # ------------------------------------------------------------------ #
    def _saveOptions(self):
        props = self._graphic.renderOptions
        props['particles.cloud'] = self._cloud.currentText()
        props['particles.show'] = 'true' if self._showParticles.isChecked() else 'false'
        props['particles.spheres'] = 'true' if self._asSpheres.isChecked() else 'false'
        props['particles.tracks'] = 'true' if self._showTracks.isChecked() else 'false'
        props['particles.sizeByD'] = 'true' if self._sizeByD.isChecked() else 'false'
        props['particles.sizeScale'] = str(self._sizeScale.value())
        props['particles.fixedSize'] = str(self._fixedSize.value())
        props['particles.colorBy'] = self._colorBy.text().strip()
        props['particles.filterField'] = self._filterField.text().strip()
        props['particles.filterMin'] = self._filterMin.text().strip()
        props['particles.filterMax'] = self._filterMax.text().strip()
        props['particles.everyNth'] = str(self._everyNth.value())
        props['particles.maxCount'] = str(self._maxCount.value())
        props['particles.trackStyle'] = self._trackStyle.currentData()
        props['particles.tubeRadius'] = str(self._tubeRadius.value())
        props['particles.historyLength'] = str(self._historyLen.value())
        self._graphic.saveToCoreDB()

    def _apply(self):
        from PySide6.QtWidgets import QMessageBox
        self._saveOptions()
        try:
            applyParticleOptions(self._graphic, self._scene, self._caseDir)
        except ValueError as exc:           # e.g. binary lagrangian data
            QMessageBox.warning(self, self.tr('Particles'), str(exc))
            return
        item = self._scene.item(ITEM_KEY)
        if item is not None and item.stats is not None:
            st = item.stats
            parts = [self.tr('count: {}').format(st.count)]
            if st.dMean is not None:
                parts.append(self.tr('d: {:.3g} / {:.3g} / {:.3g} (min/mean/max)')
                             .format(st.dMin, st.dMean, st.dMax))
            if st.totalMass is not None:
                parts.append(self.tr('total mass: {:.4g} kg').format(st.totalMass))
            self._statsLabel.setText('\n'.join(parts))


def applyParticleOptions(graphic, sceneManager, caseDir):
    """(Re)build particle/track items from graphic.renderOptions.
    Also used on project load to restore the scene (R2-T14 persistence)."""
    from foamflow.base.render.lagrangian import LagrangianSource, ParticleTracksSource

    props = graphic.renderOptions
    cloud = P.getStr(props, 'particles.cloud', '')
    if not cloud:
        return

    sceneManager.removeItem(ITEM_KEY)
    sceneManager.removeItem(TRACKS_KEY)

    if P.getBool(props, 'particles.show', True):
        src = LagrangianSource(caseDir, cloud)
        src.asSpheres = P.getBool(props, 'particles.spheres', True)
        src.sizeByDiameter = P.getBool(props, 'particles.sizeByD', True)
        src.sizeScale = P.getFloat(props, 'particles.sizeScale', 1.0)
        src.fixedSize = P.getFloat(props, 'particles.fixedSize', 0.001)
        src.maxCount = P.getInt(props, 'particles.maxCount', 50000)
        src.everyNth = P.getInt(props, 'particles.everyNth', 1)
        ff = P.getStr(props, 'particles.filterField', '')
        src.filterField = ff or None
        src.filterMin = (P.getFloat(props, 'particles.filterMin')
                         if props.get('particles.filterMin') else None)
        src.filterMax = (P.getFloat(props, 'particles.filterMax')
                         if props.get('particles.filterMax') else None)
        sceneManager.addItem(ITEM_KEY, src)
        colorBy = P.getStr(props, 'particles.colorBy', 'd')
        if colorBy:
            src.setColorField(colorBy)

    if P.getBool(props, 'particles.tracks', False):
        tracks = ParticleTracksSource(caseDir, cloud)
        tracks.style = P.getStr(props, 'particles.trackStyle', 'line')
        tracks.tubeRadius = P.getFloat(props, 'particles.tubeRadius', 0.002)
        tracks.historyLength = P.getInt(props, 'particles.historyLength', 0)
        sceneManager.addItem(TRACKS_KEY, tracks)
        tracks.setColorField('residenceTime')
