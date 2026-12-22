#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Fluent-style Particle Tracks panel (R2-T11..T14).

Creates/updates LagrangianSource (points/spheres) and ParticleTracksSource
items in the view's SceneManager. Settings persist in
Graphic.renderOptions ('particles.*') via schema v24.
"""
import logging
import math

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFormLayout, QGroupBox, QLabel,
                               QLineEdit, QSpinBox, QVBoxLayout)

from foamflow.view.widgets.length_spin_box import LengthSpinBox
from foamflow.base.graphic import props_xml as P
from foamflow.base.units import field_units
from foamflow.services.results import result_files

logger = logging.getLogger(__name__)

ITEM_KEY = 'particles'
TRACKS_KEY = 'particleTracks'


def _boundValue(text):
    try:
        value = float(str(text).strip())
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def shownBound(field: str, text: str) -> str:
    """A stored filter bound (the cloud's unit) as the user reads it (A4-02):
    d 4e-05 (m) -> '40' (µm).  Empty or malformed text is returned as is."""
    factor = field_units.particleDisplay(field).factor
    value = _boundValue(text)
    if value is None or factor == 1.0:
        return text
    return f'{value * factor:.10g}'


def storedBound(field: str, text: str) -> str:
    """A typed filter bound (the shown unit) as stored: d '40' (µm) -> '4e-05' (m)."""
    factor = field_units.particleDisplay(field).factor
    value = _boundValue(text)
    if value is None or factor == 1.0:
        return text
    return f'{value / factor:.10g}'


class ParticlesPanel(QDialog):
    def __init__(self, parent, graphic, sceneManager):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Particle tracks'))
        self._graphic = graphic
        self._scene = sceneManager
        self._caseDir = result_files.case_root()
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
        self._fixedSize = LengthSpinBox()
        self._fixedSize.setObjectName('fixedSize')
        self._fixedSize.setValue(P.getFloat(props, 'particles.fixedSize', 0.001))
        form.addRow(self.tr('Fixed size'), self._fixedSize)
        layout.addWidget(sizeBox)
        sizeBox.setEnabled(self._asSpheres.isChecked())      # points are drawn at a fixed pixel size
        self._asSpheres.toggled.connect(sizeBox.setEnabled)

        colorBox = QGroupBox(self.tr('Colour'))
        form = QFormLayout(colorBox)
        self._colorBy = QLineEdit(P.getStr(props, 'particles.colorBy', 'd'))
        self._colorBy.setObjectName('colorBy')
        self._colorBy.setPlaceholderText(self.tr('d, mag(U), T, age, origId ...'))
        form.addRow(self.tr('Colour by'), self._colorBy)
        layout.addWidget(colorBox)

        filterBox = QGroupBox(self.tr('Filter'))
        form = QFormLayout(filterBox)
        filterField = P.getStr(props, 'particles.filterField', '')
        self._filterField = QLineEdit(filterField)
        self._filterField.setObjectName('filterField')
        self._filterField.setPlaceholderText(self.tr('field name (empty = off)'))
        form.addRow(self.tr('Field'), self._filterField)
        # A4-02: the bounds are typed in the unit the field is shown in (d in µm);
        # they are stored as the cloud writes them (d in m)
        self._filterMin = QLineEdit(shownBound(filterField, P.getStr(props, 'particles.filterMin', '')))
        self._filterMin.setObjectName('filterMin')
        self._filterMax = QLineEdit(shownBound(filterField, P.getStr(props, 'particles.filterMax', '')))
        self._filterMax.setObjectName('filterMax')
        self._filterMinLabel = QLabel(self.tr('Min'))
        self._filterMaxLabel = QLabel(self.tr('Max'))
        form.addRow(self._filterMinLabel, self._filterMin)
        form.addRow(self._filterMaxLabel, self._filterMax)
        self._filterField.textChanged.connect(self._filterUnitChanged)
        self._filterUnitChanged()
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
        self._tubeRadius = LengthSpinBox()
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
                'No particle clouds found in this case (searched lagrangian/ and '
                'Lagrangian/ in every time directory, including processor*/).'))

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
        field = self._filterField.text().strip()
        props['particles.filterMin'] = storedBound(field, self._filterMin.text().strip())
        props['particles.filterMax'] = storedBound(field, self._filterMax.text().strip())
        props['particles.everyNth'] = str(self._everyNth.value())
        props['particles.maxCount'] = str(self._maxCount.value())
        props['particles.trackStyle'] = self._trackStyle.currentData()
        props['particles.tubeRadius'] = str(self._tubeRadius.value())
        props['particles.historyLength'] = str(self._historyLen.value())
        _gfx.save(self._graphic)

    def _filterUnitChanged(self, *_):
        """A4-02: the Min / Max rows carry the unit of the filter field."""
        unit = field_units.particleDisplay(self._filterField.text().strip()).unit
        suffix = f' [{unit}]' if unit else ''
        self._filterMinLabel.setText(self.tr('Min') + suffix)
        self._filterMaxLabel.setText(self.tr('Max') + suffix)
        for edit in (self._filterMin, self._filterMax):
            edit.setPlaceholderText(unit)

    def inputProblems(self):
        """Malformed filter bounds, as display lines; empty when all valid (B-20).
        An empty bound means "no bound"; anything else must be a finite number."""
        problems, bounds = [], []
        for label, edit in ((self.tr('Filter Min'), self._filterMin),
                            (self.tr('Filter Max'), self._filterMax)):
            text = edit.text().strip()
            value = None
            if text:
                try:
                    value = float(text)
                    if not math.isfinite(value):
                        raise ValueError
                except ValueError:
                    problems.append(self.tr('{}: "{}" -- expected a number, or empty '
                                            'for no bound').format(label, text))
                    value = None
            bounds.append(value)
        if None not in bounds and bounds[0] > bounds[1]:
            problems.append(self.tr('Filter: Min is greater than Max'))
        return problems

    def _apply(self):
        from PySide6.QtWidgets import QMessageBox
        problems = self.inputProblems()
        if problems:
            # nothing is saved: a malformed bound used to persist and read back as 0.0
            QMessageBox.warning(self, self.tr('Particles'),
                                self.tr('These values are not valid and were not applied:')
                                + '\n\n' + '\n'.join(problems))
            return
        self._saveOptions()
        try:
            applyParticleOptions(self._graphic, self._scene, self._caseDir)
        except ValueError as exc:           # e.g. binary lagrangian data
            QMessageBox.warning(self, self.tr('Particles'), str(exc))
            return
        item = self._scene.item(ITEM_KEY)
        if item is not None and getattr(item, 'loading', False):
            # D-P4: the particles are read off the GUI thread; the stats follow
            self._statsLabel.setText(self.tr('Loading particles...'))
            item.onDataApplied = _thenShowStats(item.onDataApplied, self)
            return
        self._showStats()

    def _showStats(self):
        item = self._scene.item(ITEM_KEY)
        parts = []
        if item is not None and item.stats is not None:
            st = item.stats
            if item.currentTime is not None:
                parts.append(self.tr('time: {:g}').format(item.currentTime))
            parts.append(self.tr('count: {}').format(st.count))
            if st.dMean is not None:
                # GH U-2: in µm, as the Quantities particle report shows d
                parts.append(self.tr('d [µm]: {:.3g} / {:.3g} / {:.3g} (min/mean/max)')
                             .format(st.dMin * 1e6, st.dMean * 1e6, st.dMax * 1e6))
            if st.totalMass is not None:
                parts.append(self.tr('total mass: {:.4g} kg').format(st.totalMass))
            rng = item.colorRange()
            if rng is not None:
                colorName = self._colorBy.text().strip()
                shown = field_units.particleDisplay(colorName)
                parts.append(self.tr('{}: {:.4g} .. {:.4g}').format(
                    field_units.particleLabel(colorName), shown.value(rng[0]), shown.value(rng[1])))
        parts.extend(particleNotes(self._scene))
        if parts:
            self._statsLabel.setText('\n'.join(parts))


def _thenShowStats(render, panel):
    """``render`` then refresh ``panel``'s stats (D-P4: after an off-thread load)."""
    def done():
        if render is not None:
            render()
        try:
            panel._showStats()
        except RuntimeError:            # the panel was closed meanwhile
            logger.debug('particle stats not shown: panel closed', exc_info=True)
    return done


def _particleLoader(sceneManager, src):
    """D-P4: the off-thread load job of ``src``, or None without an event loop
    (scripts and tests read at once)."""
    import asyncio
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return None
    from foamflow.view.results.graphics import offthread_jobs
    return offthread_jobs.LatestJob(
        lambda: not src._released and sceneManager.item(ITEM_KEY) is src, 'particles')


def _renderScene(sceneManager):
    window = sceneManager.renderer().GetRenderWindow()
    if window is not None:
        window.Render()


def _graphicTime(graphic):
    """The Graphic's time as a float, or None (GFX-013: build at the Graphic's time)."""
    try:
        return float(getattr(graphic, 'time', None))
    except (TypeError, ValueError):
        return None


def _detachBars(sceneManager, *items):
    for item in items:
        bar = getattr(item, 'scalarBarActor', None) if item is not None else None
        if bar is None:
            continue
        for renderer in sceneManager.renderers():
            renderer.RemoveActor2D(bar)


def detachLegends(sceneManager) -> None:
    """Take the particle and track legends (and the notice) off the canvas; before their items go."""
    items = [sceneManager.item(key) for key in (ITEM_KEY, TRACKS_KEY)]
    _detachBars(sceneManager, *items)
    for item in items:
        _detachNotice(sceneManager, item)


def _attachBar(sceneManager, item, slot, colorName: str = ''):
    """Legend for ``item``'s colour field (B-10); ``slot`` offsets a second bar.
    The bar stays hidden while no data has ranged the field (tracks before
    their second frame) and shows once the clock reaches data.  GH U-2: the
    title carries the particle field's unit; d is shown in µm ('d [µm]') as in
    the panel and the reports."""
    if not item.hasLegend():
        return None
    bar = item.scalarBar()
    if colorName:
        item.setLegendFactor(field_units.particleDisplay(colorName).factor)
        bar.SetTitle(field_units.particleLabel(colorName))
    bar.SetPosition(0.02 + 0.10 * slot, 0.15)
    sceneManager.renderers()[0].AddActor2D(bar)
    return bar


def applyParticleOptions(graphic, sceneManager, caseDir):
    """(Re)build particle/track items from graphic.renderOptions.
    Also used on project load to restore the scene (R2-T14 persistence).

    Items are built at the Graphic's time (GFX-013); later clock changes reach
    them through ``sceneManager.updateTime``. Each coloured item gets a lookup
    table ranged from its data and a scalar bar (B-10).
    """
    from foamflow.base.render.lagrangian import LagrangianSource, ParticleTracksSource, roundPoints

    props = graphic.renderOptions
    cloud = P.getStr(props, 'particles.cloud', '')
    if not cloud:
        return

    old = sceneManager.item(ITEM_KEY)
    if old is not None and hasattr(old, 'release'):
        old.release()                   # D-P4: drop its load in flight
    _detachBars(sceneManager, old, sceneManager.item(TRACKS_KEY))
    sceneManager.removeItem(ITEM_KEY)
    sceneManager.removeItem(TRACKS_KEY)

    timeValue = _graphicTime(graphic)
    colorBy = P.getStr(props, 'particles.colorBy', 'd')
    slot = 0

    if P.getBool(props, 'particles.show', True):
        src = LagrangianSource(caseDir, cloud)
        src.initialTime = timeValue
        src.asSpheres = P.getBool(props, 'particles.spheres', True)
        src.sizeByDiameter = P.getBool(props, 'particles.sizeByD', True)
        src.sizeScale = P.getFloat(props, 'particles.sizeScale', 1.0)
        src.fixedSize = P.getFloat(props, 'particles.fixedSize', 0.001)
        src.maxCount = P.getInt(props, 'particles.maxCount', 50000)
        src.everyNth = P.getInt(props, 'particles.everyNth', 1)
        ff = P.getStr(props, 'particles.filterField', '')
        src.filterField = ff or None
        # B-20: an unparseable stored bound is no bound, never a silent 0.0
        src.filterMin = P.getFloat(props, 'particles.filterMin', None)
        src.filterMax = P.getFloat(props, 'particles.filterMax', None)
        src.loader = _particleLoader(sceneManager, src)
        src.onDataApplied = lambda: _renderScene(sceneManager)
        sceneManager.addItem(ITEM_KEY, src)
        for actor in src.actors() if hasattr(sceneManager, 'renderers') else ():
            roundPoints(actor, sceneManager.renderers()[0])
        if colorBy:
            src.setColorField(colorBy)
            if _attachBar(sceneManager, src, slot, colorBy) is not None:
                slot += 1

    if P.getBool(props, 'particles.tracks', False):
        tracks = ParticleTracksSource(caseDir, cloud)
        tracks.currentTime = timeValue
        tracks.style = P.getStr(props, 'particles.trackStyle', 'line')
        tracks.tubeRadius = P.getFloat(props, 'particles.tubeRadius', 0.002)
        tracks.historyLength = P.getInt(props, 'particles.historyLength', 0)
        sceneManager.addItem(TRACKS_KEY, tracks)
        hasField = bool(colorBy) and colorBy in tracks.availableArrays()
        tracks.colorBy = colorBy if hasField else 'residenceTime'
        tracks.setColorField(tracks.colorBy)
        _attachBar(sceneManager, tracks, slot, tracks.colorBy)


def particleNotes(sceneManager):
    """Limitation / provenance lines of the particle items on display."""
    out = []
    for key in (ITEM_KEY, TRACKS_KEY):
        item = sceneManager.item(key)
        if item is None:
            continue
        for note in getattr(item, 'notes', None) or []:
            if note not in out:
                out.append(note)
    return out


from foamflow.services.results.results_objects_service import ResultsObjectsService  # noqa: E402  W3-B


# Wave 4 GFX (API_CONTRACTS §3 "ParticlesPanel option-persistence split").
# S-COPY: _saveOptions above keeps its literal key writes (the Phase 7 address
# census reads them); foamflow.base.graphic.particle_options holds the same
# keys, types and spelling for the results API, pinned equal by
# tests/test_w4gfx_particle_options.py.  S-OVR: the validation rules are the
# shared ones (same messages), and optionValues() exposes the control values.
def _particlesOptionValues(self) -> dict:
    """The control values keyed by ``particle_options`` option name."""
    return {
        'cloud': self._cloud.currentText(),
        'show': self._showParticles.isChecked(),
        'spheres': self._asSpheres.isChecked(),
        'tracks': self._showTracks.isChecked(),
        'sizeByD': self._sizeByD.isChecked(),
        'sizeScale': self._sizeScale.value(),
        'fixedSize': self._fixedSize.value(),
        'colorBy': self._colorBy.text(),
        'filterField': self._filterField.text(),
        'filterMin': storedBound(self._filterField.text().strip(), self._filterMin.text()),
        'filterMax': storedBound(self._filterField.text().strip(), self._filterMax.text()),
        'everyNth': self._everyNth.value(),
        'maxCount': self._maxCount.value(),
        'trackStyle': self._trackStyle.currentData(),
        'tubeRadius': self._tubeRadius.value(),
        'historyLength': self._historyLen.value(),
    }


def _particlesInputProblems(self):
    """Malformed filter bounds etc., as display lines (B-20); the rules are
    ``particle_options.particleOptionProblems``."""
    from foamflow.base.graphic.particle_options import particleOptionProblems
    labels = ('Filter Min', 'Filter Max')
    return [self.tr(p.template).format(*(self.tr(a) if a in labels else a for a in p.args))
            for p in particleOptionProblems(self.optionValues())]


ParticlesPanel.optionValues = _particlesOptionValues
ParticlesPanel.inputProblems = _particlesInputProblems

# fx3 (P-A5C-5): a clock time with no written cloud data draws no particles
# and says so in the viewport.  The particle item owns the notice text actor
# (``LagrangianSource.noticeActor``); it is attached with the item and detached
# when the item is replaced, like the scalar bars.  Module-level rebinding:
# every caller (ParticlesPanel._apply, graphic_view, graphic_editor, the
# workspace page) looks ``applyParticleOptions`` up after this module ran.
_applyParticleOptionsBase = applyParticleOptions


def _detachNotice(sceneManager, item):
    actor = getattr(item, '_notice', None) if item is not None else None
    if actor is None:
        return
    for renderer in sceneManager.renderers():
        renderer.RemoveViewProp(actor)


def applyParticleOptions(graphic, sceneManager, caseDir):  # noqa: F811  (fx3 seam)
    _detachNotice(sceneManager, sceneManager.item(ITEM_KEY))
    _applyParticleOptionsBase(graphic, sceneManager, caseDir)
    item = sceneManager.item(ITEM_KEY)
    if item is not None and hasattr(item, 'noticeActor'):
        item.onNotice = _ParticleNotice()       # RG-103: the app's own notice, no yellow text in the view
        item._syncNotice()


applyParticleOptions.__doc__ = _applyParticleOptionsBase.__doc__


def seedParticleDefaults(graphic, caseDir) -> bool:
    """G-05: a new Particle-tracks graphic had no 'particles.cloud', so nothing
    was drawn until the first editor Save.  Seed the editor's own defaults
    (first discovered cloud, show particles, colour by d) on a dpm graphic
    without a cloud.  True when the graphic has a cloud to draw."""
    props = graphic.renderOptions
    if P.getStr(props, 'particles.cloud', ''):
        return True
    from foamflow.base.graphic.graphic_kind import kindOf
    if kindOf(graphic) != 'dpm':
        return False
    from foamflow.base.render.lagrangian import LagrangianSource
    try:
        clouds = LagrangianSource.discover(caseDir) if caseDir else []
    except Exception:   # noqa: BLE001 - an unreadable case has no cloud to seed
        logger.exception('particle cloud discovery failed')
        clouds = []
    if not clouds:
        return False
    props['particles.cloud'] = clouds[0]
    props.setdefault('particles.show', 'true')
    props.setdefault('particles.colorBy', 'd')
    return True


# P4 gfxb GFX-44: the cloud's injectors (positions, cone directions, injection
# patches / zones) drawn with the particles.  "Injectors" in the Show group;
# stored as particles.injectors; drawn as scene item 'particleInjectors'
# (foamflow.base.render.injectors.InjectorSource).
INJECTORS_KEY = 'particleInjectors'
_particlesPanelInit = ParticlesPanel.__init__
_particlesSaveOptions = ParticlesPanel._saveOptions
_particlesOptionValuesBase = ParticlesPanel.optionValues
_applyParticleOptionsFx3 = applyParticleOptions
_particleNotesBase = particleNotes


def _panelInitWithInjectors(self, parent, graphic, sceneManager):
    _particlesPanelInit(self, parent, graphic, sceneManager)
    self._showInjectors = QCheckBox(self.tr('Injectors (release points, directions, patches)'))
    self._showInjectors.setObjectName('showInjectors')
    self._showInjectors.setChecked(P.getBool(graphic.renderOptions, 'particles.injectors', False))
    form = self._showTracks.parentWidget().layout()
    if isinstance(form, QFormLayout):
        form.addRow(self._showInjectors)


def _saveOptionsWithInjectors(self):
    self._graphic.renderOptions['particles.injectors'] = \
        'true' if self._showInjectors.isChecked() else 'false'
    _particlesSaveOptions(self)


def _optionValuesWithInjectors(self) -> dict:
    values = _particlesOptionValuesBase(self)
    values['injectors'] = self._showInjectors.isChecked()
    return values


def _sceneBounds(sceneManager):
    try:
        b = sceneManager.renderer().ComputeVisiblePropBounds()
    except Exception:   # noqa: BLE001
        return None
    return b if b and b[0] <= b[1] and b[2] <= b[3] and b[4] <= b[5] else None


def applyInjectors(graphic, sceneManager, caseDir):
    """Add / remove the injector item from ``particles.injectors``."""
    sceneManager.removeItem(INJECTORS_KEY)
    props = graphic.renderOptions
    cloud = P.getStr(props, 'particles.cloud', '')
    if not cloud or not P.getBool(props, 'particles.injectors', False) or not caseDir:
        return None
    from foamflow.base.render.injectors import InjectorSource, markerSize
    item = InjectorSource(caseDir, cloud, markerSize(_sceneBounds(sceneManager)),
                          getattr(graphic, 'polyMesh', None))
    sceneManager.addItem(INJECTORS_KEY, item)
    return item


def applyParticleOptions(graphic, sceneManager, caseDir):  # noqa: F811  (GFX-44 seam)
    _applyParticleOptionsFx3(graphic, sceneManager, caseDir)
    applyInjectors(graphic, sceneManager, caseDir)


applyParticleOptions.__doc__ = _applyParticleOptionsBase.__doc__


def particleNotes(sceneManager):  # noqa: F811
    out = _particleNotesBase(sceneManager)
    item = sceneManager.item(INJECTORS_KEY)
    for note in (getattr(item, 'notes', None) or []) if item is not None else []:
        if note not in out:
            out.append(note)
    return out


ParticlesPanel.__init__ = _panelInitWithInjectors
ParticlesPanel._saveOptions = _saveOptionsWithInjectors
ParticlesPanel.optionValues = _optionValuesWithInjectors


# S6A (S6-3): the graphic's persists go through the command layer
# (results.graphic_edit.*).
from foamflow.commands.results_graphics import client as _gfx  # noqa: E402


# FF-0805: the colour-map block of the dpm editor (log, levels, banded, reverse,
# control points, lock, clip, below / above colours, range labels, legend box)
# reaches the particle and track colouring through
# colormap_scalar_rules.dressParticleItem, the rules the surfaces use.
_applyParticleOptionsGfx44 = applyParticleOptions


def applyParticleOptions(graphic, sceneManager, caseDir):  # noqa: F811  (FF-0805 seam)
    _applyParticleOptionsGfx44(graphic, sceneManager, caseDir)
    from foamflow.view.results.graphics.colormap_scalar_rules import dressSceneItems
    dressSceneItems(graphic, sceneManager, (ITEM_KEY, TRACKS_KEY))


applyParticleOptions.__doc__ = _applyParticleOptionsBase.__doc__


# ==== GW.6 lane E tail block (results/26, widget decision 2026-12-07) ====
# Boxes by what is drawn: Cloud (stats as a note line), Particles (Show, As
# spheres, the size rows only with As spheres, Colour by with its hint),
# Filter and thinning (Min / Max on one row once a filter field is set),
# Tracks (the Show tick on top, its settings only once ticked), then the
# Injectors tick; Apply first and the default button.  Widgets are moved,
# never renamed; every value saves exactly as before (_saveOptions).

def _gw6SyncParticleRows(self, *unused):
    from foamflow.view.results.disclosure import setRowVisible
    spheres = self._asSpheres.isChecked()
    setRowVisible(self._sizeByD, spheres)
    setRowVisible(self._sizeScale, spheres)
    setRowVisible(self._fixedSize, spheres and not self._sizeByD.isChecked())
    self._gw6FilterRange.setVisible(bool(self._filterField.text().strip()))
    tracks = self._showTracks.isChecked()
    setRowVisible(self._trackStyle, tracks)
    setRowVisible(self._historyLen, tracks)
    setRowVisible(self._tubeRadius, tracks and self._trackStyle.currentData() == 'tube')


def _gw6RegroupParticles(self):
    from PySide6.QtWidgets import QDialogButtonBox as _Box, QHBoxLayout as _H, QWidget as _W
    from foamflow.view.results.graphics.panel_layout import applyFirst, caption, moveRow
    root = self.layout()

    # ---- Cloud: the stats read-out is a note line under the combo ----
    cloudForm = self._cloud.parentWidget().layout()
    moveRow(cloudForm, None, self._statsLabel)
    self._statsLabel.setProperty('role', 'caption')

    # ---- Particles: Show, As spheres, size rows, Colour by + hint ----
    particlesBox = self._showParticles.parentWidget()
    particlesBox.setTitle(self.tr('Particles'))
    particlesBox.setObjectName('particlesParticlesGroup')
    form = particlesBox.layout()
    sizeBox = self._sizeByD.parentWidget()
    colourBox = self._colorBy.parentWidget()
    moveRow(form, None, self._sizeByD)
    moveRow(form, self.tr('Scale factor'), self._sizeScale)
    moveRow(form, self.tr('Fixed size'), self._fixedSize)
    moveRow(form, self.tr('Colour by'), self._colorBy)
    form.addRow('', caption(self.tr('d, mag(U), T, age, origId ...'), 'colorByHint'))
    sizeBox.hide()
    colourBox.hide()

    # ---- Filter and thinning: Min / Max on one row under the field ----
    filterBox = self._filterField.parentWidget()
    filterBox.setTitle(self.tr('Filter and thinning'))
    filterBox.setObjectName('particlesFilterGroup')
    filterForm = filterBox.layout()
    holder = _W(filterBox)
    holder.setObjectName('filterRange')
    lay = _H(holder)
    lay.setContentsMargins(0, 0, 0, 0)
    for widget in (self._filterMinLabel, self._filterMin, self._filterMaxLabel, self._filterMax):
        lay.addWidget(widget)
    filterForm.insertRow(1, holder)
    self._gw6FilterRange = holder

    # ---- Tracks: the Show tick heads the box it switches ----
    tracksBox = self._trackStyle.parentWidget()
    tracksBox.setObjectName('particlesTracksGroup')
    tracksBox.layout().insertRow(0, self._showTracks)
    self._showTracks.setText(self.tr('Show tracks (history across time)'))

    # ---- Injectors tick after Tracks ----
    injectors = getattr(self, '_showInjectors', None)
    if injectors is not None:
        root.insertWidget(root.indexOf(tracksBox) + 1, injectors)

    buttons = self.findChild(_Box)
    if buttons is not None:
        applyFirst(buttons)

    for signal in (self._asSpheres.toggled, self._sizeByD.toggled, self._showTracks.toggled,
                   self._filterField.textChanged, self._trackStyle.currentIndexChanged):
        signal.connect(lambda *a: _gw6SyncParticleRows(self))
    _gw6SyncParticleRows(self)


from foamflow.view.results.graphics.panel_layout import wrapInit as _gw6WrapInit  # noqa: E402
_gw6WrapInit(ParticlesPanel, _gw6RegroupParticles)


class _ParticleNotice:
    """RG-103: says a particle item's note once with the window's own notices. Stepping through
    times without particles repeats nothing until particles were drawn again."""

    def __init__(self):
        self._said = ''

    def __call__(self, text, loading=False):
        if not text:
            self._said = ''
            return
        if loading:             # over in a moment
            return
        reason = text.split(' at t=')[0]
        if reason != self._said:
            self._said = reason
            from foamflow.view.results.graphics import results_notice
            results_notice.tellFromAnyThread(text)
