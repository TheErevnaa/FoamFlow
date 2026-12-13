#!/usr/bin/env python
# -*- coding: utf-8 -*-

import re

from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QFormLayout,
                               QLineEdit, QCheckBox, QComboBox, QTableWidget,
                               QTableWidgetItem, QPushButton, QDialogButtonBox,
                               QGroupBox, QLabel, QMessageBox)

from foamflow.coredb import coredb


class WaveConditionsDialog(QDialog):
    """Authors constant/waveProperties (Foundation waves library) for marine VoF
    cases (DTCHullWave, floatingObjectWaves, wave3D). The incident-wave list is a
    structured table (theory + length/amplitude/phase/angle per row) that the
    dialog assembles into the `waves` body the writer consumes — no raw-dict typing.
    """

    XPATH = '/regions/region/multiphase/waveConditions'  # MRMP: per region; an instance names its region
    WAVE_MODELS = ['Airy', 'Stokes2', 'Stokes5', 'solitary',
                   'irregular']  # FA-RE-002: v13 src/waves/waveModels; GAP-V05-35 (irregular.C:79-86)
    # `depth` is the finite water depth. Optional in OpenFOAM 13 (Airy.C:
    # `depth_(dict.lookupOrDefault<scalar>("depth", great))`) and it feeds
    # readLength, so leaving it out does not leave the wave unchanged — it
    # makes it a DEEP-WATER wave. floatingObjectWaves states depth 0.5, and
    # the table silently dropped it because the key was not modelled.
    PARAM_KEYS = ['length', 'amplitude', 'depth', 'phase', 'angle', 'offset']  # solitary.C:104

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Wave Conditions (waveProperties)'))
        self.resize(560, 460)

        layout = QVBoxLayout(self)

        self._enable = QCheckBox(self.tr('Enable wave boundary conditions'))
        self._enable.setObjectName('enable')
        layout.addWidget(self._enable)

        form = QFormLayout(); layout.addLayout(form)
        self._origin = QLineEdit('(0 0 0)')
        self._origin.setObjectName('origin')
        self._direction = QLineEdit('(1 0 0)')
        self._direction.setObjectName('direction')
        self._uMean = QLineEdit('(0 0 0)')
        self._uMean.setObjectName('uMean')
        self._scale = QLineEdit()
        self._scale.setObjectName('scale')
        self._scale.setPlaceholderText('table ((4 1) (12 0))'); self._crossScale = QLineEdit()  # noqa: E702
        form.addRow(self.tr('Origin'), self._origin)
        form.addRow(self.tr('Direction'), self._direction)
        form.addRow(self.tr('Mean Velocity (UMean)'), self._uMean)
        form.addRow(self.tr('Scale (optional)'), self._scale); self._buildCrossScale(form)  # noqa: E702
        # GG-319/337/802: setWaves initialises alpha and U from the waves
        # (system/setWavesDict; v13 setWaves.C:89 reads `alpha`).
        self._setWaves = QCheckBox(self.tr('Initialise fields with setWaves'))
        self._setWaves.setObjectName('setWaves')
        self._setWavesAlpha = QLineEdit()
        self._setWavesAlpha.setObjectName('setWavesAlpha')
        from foamflow.openfoam.constant.wave_properties import defaultSetWavesAlpha
        self._setWavesAlpha.setPlaceholderText(defaultSetWavesAlpha())
        self._setWavesAlpha.setEnabled(False)
        self._setWaves.toggled.connect(self._setWavesAlpha.setEnabled)
        form.addRow(self._setWaves)
        form.addRow(self.tr('setWaves alpha field'), self._setWavesAlpha)
        # 'form' joined its layout above, while still empty (layout_items.py)
        self._buildAtmGroup(layout)  # GAP-V05-39

        group = QGroupBox(self.tr('Wave Models'))
        gl = QVBoxLayout(group)
        self._table = QTableWidget(0, 1 + len(self.PARAM_KEYS))
        self._table.setHorizontalHeaderLabels(['Model'] + [k.capitalize() for k in self.PARAM_KEYS])
        gl.addWidget(self._table)
        btnRow = QHBoxLayout()
        addBtn = QPushButton(self.tr('Add'))
        addBtn.setObjectName('initAddBtn')
        removeBtn = QPushButton(self.tr('Remove'))
        removeBtn.setObjectName('initRemoveBtn')
        addBtn.clicked.connect(lambda: self._addRow())
        removeBtn.clicked.connect(self._removeRow)
        btnRow.addWidget(addBtn)
        btnRow.addWidget(removeBtn)
        btnRow.addStretch()
        gl.addLayout(btnRow)
        layout.addWidget(group)
        self._buildIrregularRows(layout)  # GAP-V05-35..38

        hint = QLabel(self.tr('Written to: constant/waveProperties'))
        hint.setStyleSheet('font-size: 11px; font-style: italic;')
        layout.addWidget(hint)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._load()

    ATM_FIELDS = (('UGasRef', 'Gas reference velocity UGasRef [m/s]', '(10 0 0)'),
                  ('hRef', 'Reference height hRef [m]', '10'),
                  ('hWaveMin', 'Minimum wave elevation hWaveMin [m]', '-2'),
                  ('hWaveMax', 'Maximum wave elevation hWaveMax [m]', '2'))

    def _buildAtmGroup(self, layout):
        """GAP-V05-39: waveAtmBoundaryLayer superposition (gas velocity above the waves;
        waveAtmBoundaryLayerSuperposition.H:105). All four entries are required."""
        self._atm = QGroupBox(self.tr('Atmospheric boundary layer above the waves'))
        self._atm.setObjectName('atmBoundaryLayer')
        self._atm.setCheckable(True)
        self._atm.setChecked(False)
        atmForm = QFormLayout(self._atm)
        self._atmEdits = {}
        for key, label, hint in self.ATM_FIELDS:
            edit = QLineEdit()
            edit.setObjectName(key)
            edit.setPlaceholderText(hint)
            atmForm.addRow(self.tr(label), edit)
            self._atmEdits[key] = edit
        layout.addWidget(self._atm)

    def _atmValues(self):
        return {k: e.text().strip() for k, e in self._atmEdits.items()} if self._atm.isChecked() else None

    def _atmError(self):
        """GAP-V05-39: the layer's check as models.wave_conditions.check gives it
        (the check models.wave_conditions.save refuses with): '' or the message.
        All four entries are required. The irregular rows are checked first, so
        a layer message is returned only when the rows pass, as OK showed it."""
        return self._checkMessage(('atm_vector', 'atm_number'))

    def _checkMessage(self, reasons):
        from foamflow.commands import session
        out = session().call('models.wave_conditions.check', self._params())
        return '' if out['ok'] or out['reason'] not in reasons else out['message']

    def _addRow(self, model='Stokes2', vals=None):
        row = self._table.rowCount()
        self._table.insertRow(row)
        combo = QComboBox()
        combo.setObjectName('addRowCombo')
        combo.addItems(self.WAVE_MODELS)
        combo.setCurrentText(model if model in self.WAVE_MODELS else self.WAVE_MODELS[0])
        self._table.setCellWidget(row, 0, combo)
        self._initIrregularRow(combo, vals)  # GAP-V05-35..38
        for i, k in enumerate(self.PARAM_KEYS):
            self._table.setItem(row, i + 1, QTableWidgetItem((vals or {}).get(k, '')))

    # -- GAP-V05-35..38: the irregular wave and its spectrum -------------------
    # irregular.C:79-86 reads depth (default great), spectrum (waveSpectrum.C:146),
    # n (required), span (default (0.01 0.99)); waveSuperposition.C:259 reads angle
    # per wave. The spectrum reads optionalSubDict(<spectrum>Coeffs)
    # (waveSpectrum.C:165), so its keys are written in the wave block itself, which
    # keeps the one-level wave text the table parses. level: waveSpectrum.C:137.
    _IRREGULAR_UNUSED = ('length', 'amplitude', 'phase')
    _IRREGULAR_SPECTRA = {
        # PiersonMoskowitz.C:65-67
        'PiersonMoskowitz': (('U19_5', 'Air speed 19.5 m above the surface [m/s]', '15', True),
                             ('alpha', 'alpha [-]', '', False),
                             ('beta', 'beta [-]', '', False)),
        # JONSWAP.C:65-67
        'JONSWAP': (('U10', 'Air speed 10 m above the surface [m/s]', '10', True),
                    ('F', 'Fetch [m]', '200e3', True),
                    ('gamma', 'Peakedness gamma [-]', '', False)),
        # GodaJONSWAP.C:65-67
        'GodaJONSWAP': (('Hs', 'Significant wave height [m]', '2', True),
                        ('Ts', 'Significant wave period [s]', '6', True),
                        ('gamma', 'Peakedness gamma [-]', '', False)),
    }
    _IRREGULAR_DEFAULTS = {'spectrum': 'PiersonMoskowitz', 'n': '16', 'span': '(0.01 0.99)'}

    def _buildIrregularRows(self, layout):
        box = QGroupBox(self.tr('Irregular Wave Spectrum (selected row)'))
        box.setObjectName('irregular_group')
        f = QFormLayout(box)
        self._irrSpectrum = QComboBox()
        self._irrSpectrum.setObjectName('irregularSpectrum')
        self._irrSpectrum.addItems(list(self._IRREGULAR_SPECTRA))
        f.addRow(self.tr('Spectrum'), self._irrSpectrum)
        self._irrN = QLineEdit()
        self._irrN.setObjectName('irregularN')
        f.addRow(self.tr('Number of samples n'), self._irrN)
        self._irrSpanLo = QLineEdit()
        self._irrSpanLo.setObjectName('irregularSpanLow')
        self._irrSpanHi = QLineEdit()
        self._irrSpanHi.setObjectName('irregularSpanHigh')
        span = QHBoxLayout()
        span.addWidget(self._irrSpanLo)
        span.addWidget(self._irrSpanHi)
        f.addRow(self.tr('Sampled fraction of the spectrum (from, to)'), span)
        self._irrLevel = QLineEdit()
        self._irrLevel.setObjectName('irregularLevel')
        self._irrLevel.setPlaceholderText('16')
        f.addRow(self.tr('Spectrum integration level (blank = 16)'), self._irrLevel)
        self._irrForm = f
        self._irrCoeffEdits = {}
        for spectrum, keys in self._IRREGULAR_SPECTRA.items():
            for key, label, _default, required in keys:
                if (spectrum, key) in self._irrCoeffEdits:
                    continue
                e = QLineEdit()
                e.setObjectName(f'irregular_{spectrum}_{key}')
                if not required:
                    e.setPlaceholderText(self.tr('blank = OpenFOAM default'))
                f.addRow(self.tr(label), e)
                self._irrCoeffEdits[(spectrum, key)] = e
        layout.addWidget(box)
        self._irrBox = box
        self._irrLoading = False
        self._irrSpectrum.currentIndexChanged.connect(self._irregularToRow)
        for e in [self._irrN, self._irrSpanLo, self._irrSpanHi, self._irrLevel, *self._irrCoeffEdits.values()]:
            e.textEdited.connect(self._irregularToRow)
        self._table.currentCellChanged.connect(lambda *_: self._irregularFromRow())
        self._irregularFromRow()

    def _initIrregularRow(self, combo, vals):
        vals = vals or {}
        d = dict(self._IRREGULAR_DEFAULTS)
        d.update({k: str(v) for k, v in vals.items() if k not in self.PARAM_KEYS})
        combo.setProperty('irregular', d)
        combo.currentTextChanged.connect(lambda *_: self._irregularFromRow())

    def _currentIrregularCombo(self):
        row = self._table.currentRow()
        if row < 0 and self._table.rowCount():
            row = self._table.rowCount() - 1
        combo = self._table.cellWidget(row, 0) if row >= 0 else None
        return combo if combo is not None and combo.currentText() == 'irregular' else None

    def _irregularFromRow(self):
        combo = self._currentIrregularCombo()
        self._irrBox.setVisible(combo is not None)
        if combo is None:
            return
        d = combo.property('irregular') or dict(self._IRREGULAR_DEFAULTS)
        self._irrLoading = True
        spectrum = d.get('spectrum', 'PiersonMoskowitz')
        if self._irrSpectrum.findText(spectrum) < 0:
            self._irrSpectrum.addItem(spectrum)
        self._irrSpectrum.setCurrentText(spectrum)
        self._irrN.setText(d.get('n', ''))
        lo, hi = (d.get('span', '(0.01 0.99)').strip('() ').split() + ['', ''])[:2]
        self._irrSpanLo.setText(lo)
        self._irrSpanHi.setText(hi)
        self._irrLevel.setText(d.get('level', ''))
        for (sp, key), e in self._irrCoeffEdits.items():
            default = next(df for k, _l, df, _r in self._IRREGULAR_SPECTRA[sp] if k == key)
            e.setText(d.get(key, default) if sp == spectrum else default)
        self._irrLoading = False
        self._irregularRowsVisible()

    def _irregularRowsVisible(self):
        spectrum = self._irrSpectrum.currentText()
        for (sp, _key), e in self._irrCoeffEdits.items():
            self._irrForm.setRowVisible(e, sp == spectrum)

    def _irregularToRow(self, *_):
        self._irregularRowsVisible()
        if self._irrLoading:
            return
        combo = self._currentIrregularCombo()
        if combo is None:
            return
        spectrum = self._irrSpectrum.currentText()
        d = {'spectrum': spectrum, 'n': self._irrN.text().strip(),
             'span': f'({self._irrSpanLo.text().strip()} {self._irrSpanHi.text().strip()})'}
        if self._irrLevel.text().strip():
            d['level'] = self._irrLevel.text().strip()
        for key, _l, _df, _r in self._IRREGULAR_SPECTRA.get(spectrum, ()):
            v = self._irrCoeffEdits[(spectrum, key)].text().strip()
            if v:
                d[key] = v
        combo.setProperty('irregular', d)

    def _irregularError(self):
        """GAP-V05-35..38: the irregular rows' check (models.wave_conditions.check)."""
        return self._checkMessage(('irregular_n', 'irregular_span', 'irregular_angle'))

    def _removeRow(self):
        row = self._table.currentRow()
        if row >= 0:
            self._table.removeRow(row)

    def _rows(self):
        """The table as the rows models.wave_conditions.save takes."""
        rows = []
        for row in range(self._table.rowCount()):
            combo = self._table.cellWidget(row, 0)
            r = {'model': combo.currentText()}
            for i, k in enumerate(self.PARAM_KEYS):
                item = self._table.item(row, i + 1)
                r[k] = item.text().strip() if item is not None else ''
            r['irregular'] = (combo.property('irregular') or None) if r['model'] == 'irregular' else None
            rows.append(r)
        return rows

    def _assembleWaves(self):
        """The waves body the command stores for these rows."""
        from foamflow.commands.models_multiphase.wave_conditions import assemble_waves
        return assemble_waves(self._rows())

    def _parseWaves(self, text):
        from foamflow.openfoam.constant.wave_properties import v13Waves
        for m in re.finditer(r'(\w+)\s*\{([^}]*)\}', v13Waves(text or '')):  # FA-RE-002
            vals = {km.group(1): km.group(2).strip()
                    for km in re.finditer(r'(\w+)\s+([^;]+);', m.group(2))}
            self._addRow(m.group(1), vals)

    def _load(self):
        db = coredb.CoreDB()
        if not db.exists(self.XPATH):
            return
        self._enable.setChecked(db.getAttribute(self.XPATH, 'disabled') != 'true')
        self._origin.setText(db.getValue(self.XPATH + '/origin'))
        self._direction.setText(db.getValue(self.XPATH + '/direction'))
        self._uMean.setText(db.getValue(self.XPATH + '/UMean')); self._crossScale.setText((db.getValue(self.XPATH + '/crossScale') if db.exists(self.XPATH + '/crossScale') else '') or '')  # noqa: E702
        if db.exists(self.XPATH + '/scale'):
            self._scale.setText(db.getValue(self.XPATH + '/scale') or '')
        if db.exists(self.XPATH + '/waves'):
            self._parseWaves(db.getValue(self.XPATH + '/waves'))
        stored = {k: db.getValue(self.XPATH + '/' + k) for k, _l, _h in self.ATM_FIELDS
                  if db.exists(self.XPATH + '/' + k)}  # GAP-V05-39
        if stored:
            self._atm.setChecked(True)
            for k, v in stored.items():
                self._atmEdits[k].setText(v or '')
        if db.exists(self.XPATH + '/setWavesAlpha'):  # GG-319/337/802
            self._setWaves.setChecked(True)
            self._setWavesAlpha.setText(db.getValue(self.XPATH + '/setWavesAlpha') or '')

    def _params(self):
        """The dialog as the plain dict of models.wave_conditions.save / check."""
        return {'enabled': self._enable.isChecked(), 'origin': self._origin.text(),
                'direction': self._direction.text(), 'u_mean': self._uMean.text(),
                'scale': self._scale.text(), 'cross_scale': self._crossScale.text(), 'waves': self._rows(),
                'atm_boundary_layer': self._atmValues(), 'set_waves': self._setWaves.isChecked(),
                'set_waves_alpha': self._setWavesAlpha.text()}

    def _accept(self):
        """OK: models.wave_conditions.save, which checks (irregular rows,
        atmospheric layer, FA-A02-10 vectors, RV-X3-3 UMean) and writes in one
        transaction; a refusal is shown as the dialog showed it."""
        from foamflow.commands import CommandError, session
        try:
            session().call('models.wave_conditions.save', self._params())
        except CommandError as e:
            QMessageBox.warning(self, self.tr('Wave Conditions'), e.message)
            return
        self.accept()


# ---- MRMP / FF-0841 (lane C): the dialog edits ONE region's wave conditions ----------------------------
# The wave conditions are stored per region (RegionDB.waveConditionsXPath); the Multiphase dialog opens this
# dialog on the region its Region picker shows. Opened on its own it takes the region the Multiphase dialog
# would open on (found by solver module, never by position). In a multi-region case the region goes to
# models.wave_conditions.save / check (one code path). The class XPATH stays the old address
# for the static address tools; the instance's XPATH is the region's. Appended so no cited line moves.
_mrmp_wave_init_before = WaveConditionsDialog.__init__


def _mrmp_wave_init(self, parent=None, region=None):
    if region is None:
        from foamflow.view.setup.models.multiphase_dialog import mrmp_default_region
        region = mrmp_default_region(coredb.CoreDB())
    from foamflow.coredb.region_db import RegionDB
    self._waveRegion = region
    self.XPATH = RegionDB.waveConditionsXPath(region)   # the instance's own address; the class one stays
    _mrmp_wave_init_before(self, parent)
    if len(coredb.CoreDB().getRegions()) > 1:
        self.setWindowTitle(self.tr('Wave Conditions (waveProperties)') + f' - {region}')


_mrmp_wave_init.__wrapped__ = _mrmp_wave_init_before
WaveConditionsDialog.__init__ = _mrmp_wave_init


_mrmp_wave_params_before = WaveConditionsDialog._params


def _mrmp_wave_params(self):
    out = _mrmp_wave_params_before(self)
    if len(coredb.CoreDB().getRegions()) > 1:
        out['region'] = self._waveRegion
    return out


_mrmp_wave_params.__wrapped__ = _mrmp_wave_params_before
WaveConditionsDialog._params = _mrmp_wave_params


# ---- OWNERQ5 E (owner decision 2026-12-04): a film or solid region greys out Enable ------------------------
# A region whose role is film or solid has no VoF free surface, so models.wave_conditions refuses waves there
# (region / not_applicable, commands/models_multiphase/wave_conditions.py _solid_region_refusal). The dialog
# asks the operation module's rule (wave_conditions.enable_refusal, the same refusal save and check raise)
# and greys out Enable with that message as its tooltip: the reason is read from the rule, never copied.
# A stored "on" stays uncheckable so the person can turn it off.
# Appended so no cited line moves (FF-H712).
def wave_enable_refusal(region) -> str:
    """'' or the operation's reason why waves cannot be enabled on ``region`` (multi-region cases only)."""
    if len(coredb.CoreDB().getRegions()) < 2:
        return ''
    from foamflow.commands.models_multiphase.wave_conditions import enable_refusal
    return enable_refusal(region)


_oq5_wave_init_before = WaveConditionsDialog.__init__


def _oq5_wave_init(self, parent=None, region=None):
    _oq5_wave_init_before(self, parent, region=region)
    if self._enable.property('oq5Tip') is None:
        self._enable.setProperty('oq5Tip', self._enable.toolTip() or '')
    try:
        why = wave_enable_refusal(self._waveRegion)
    except Exception:  # noqa: BLE001 - an unreadable role leaves Enable as it was; save still refuses
        import logging
        logging.getLogger(__name__).exception('wave enable check failed for %r', self._waveRegion)
        why = ''
    self._enableRefusal = why
    self._enable.setEnabled(not why or self._enable.isChecked())
    self._enable.setToolTip(why or self._enable.property('oq5Tip'))
    if why:
        self._enable.toggled.connect(lambda on: self._enable.setEnabled(on))


_oq5_wave_init.__wrapped__ = _oq5_wave_init_before
WaveConditionsDialog.__init__ = _oq5_wave_init



# ---- GW.6 (widget decision models/15_wave_conditions, owner-approved 2026-12-07) --------------------------------
# Enable on top; below it, hidden until Enable is ticked: 'Wave frame' (Origin, Direction, Mean velocity UMean,
# Scale) -> Wave Models table (+ Irregular Wave Spectrum of the selected irregular row, directly under it) ->
# 'Initialisation' (setWaves; its alpha field only while setWaves is ticked) -> the atmospheric boundary layer
# as a checkable group whose four fields show only when it is ticked. The 'Written to' note stays last above
# OK / Cancel; about 620 px wide so Angle and Offset show. Widgets are moved, never renamed; _params reads them
# whatever is shown. Appended so no cited line moves (FF-H712).
def _gw6WaveMoveRow(form, field, target, label):
    from PySide6.QtWidgets import QFormLayout as _QFL
    result = form.takeRow(field)
    old = result.labelItem.widget() if result.labelItem is not None else None
    if old is not None:
        old.hide()
        old.deleteLater()
    if label is None:
        target.addRow(field)
    else:
        target.addRow(label, field)


def _gw6WaveRelayout(self):
    from PySide6.QtWidgets import QWidget as _QW, QFormLayout as _QFL
    main = self.layout()
    from foamflow.view.widgets.layout_items import childLayouts  # no bare itemAt
    form = next(s for s in childLayouts(main) if isinstance(s, _QFL))
    models = self._table.parentWidget()
    self._waveBody = _QW(self)
    self._waveBody.setObjectName('waveBody')
    body = QVBoxLayout(self._waveBody)
    body.setContentsMargins(0, 0, 0, 0)

    frame = QGroupBox(self.tr('Wave frame'))
    frame.setObjectName('waveFrameGroup')
    ff = _QFL(frame)
    _gw6WaveMoveRow(form, self._origin, ff, self.tr('Origin'))
    _gw6WaveMoveRow(form, self._direction, ff, self.tr('Direction'))
    _gw6WaveMoveRow(form, self._uMean, ff, self.tr('Mean velocity UMean [m/s]'))
    _gw6WaveMoveRow(form, self._scale, ff, self.tr('Scale (optional)')); _gw6WaveMoveRow(form, self._crossScale, ff, self.tr('Cross scale (optional)'))  # noqa: E702

    init = QGroupBox(self.tr('Initialisation'))
    init.setObjectName('waveInitialisationGroup')
    self._waveInitForm = _QFL(init)
    _gw6WaveMoveRow(form, self._setWaves, self._waveInitForm, None)
    _gw6WaveMoveRow(form, self._setWavesAlpha, self._waveInitForm, self.tr('setWaves alpha field'))
    main.removeItem(form)

    for w in (models, self._irrBox, self._atm):
        main.removeWidget(w)
    body.addWidget(frame)
    body.addWidget(models)
    body.addWidget(self._irrBox)
    body.addWidget(init)
    body.addWidget(self._atm)
    main.insertWidget(main.indexOf(self._enable) + 1, self._waveBody, 1)

    self._setWaves.toggled.connect(self._gw6WaveShow)
    self._enable.toggled.connect(self._gw6WaveShow)
    self._atm.toggled.connect(self._gw6WaveShow)
    self._gw6WaveShow()


def _gw6WaveShow(self, *_):
    self._waveBody.setVisible(self._enable.isChecked())
    self._waveInitForm.setRowVisible(self._setWavesAlpha, self._setWaves.isChecked())
    atmForm = self._atm.layout()
    for edit in self._atmEdits.values():
        atmForm.setRowVisible(edit, self._atm.isChecked())
    on = self._enable.isChecked()
    if getattr(self, '_gw6WaveWasOn', None) is not on:      # size follows Enable only, not every toggle
        self._gw6WaveWasOn = on
        self.layout().activate()
        self.resize(620, max(self.sizeHint().height(), 520) if on else self.minimumSizeHint().height())


_gw6_wave_init_before = WaveConditionsDialog.__init__


def _gw6_wave_init(self, parent=None, region=None):
    _gw6_wave_init_before(self, parent, region=region)
    self._gw6WaveRelayout()


_gw6_wave_init.__wrapped__ = _gw6_wave_init_before
WaveConditionsDialog.__init__ = _gw6_wave_init
WaveConditionsDialog._gw6WaveRelayout = _gw6WaveRelayout
WaveConditionsDialog._gw6WaveShow = _gw6WaveShow


# ---- GW.7 PF-33: the scale across the wave direction -------------------------------------------------------------
# v13 waveSuperposition.C:209-221 reads crossScale as an optional scalar Function1 of the distance perpendicular to
# Direction; it multiplies the wave like Scale does along Direction (:156-163). Blank = not written.
def _buildCrossScale(self, form):
    self._crossScale.setObjectName('crossScale')
    self._crossScale.setPlaceholderText('table ((-1800 0) (-1200 1) (1200 1) (1800 0))')
    self._crossScale.setToolTip(self.tr('Scale factor against the distance perpendicular to Direction: a number or an '
                                        'OpenFOAM Function1. Blank = no scaling across the wave.'))
    form.addRow(self.tr('Cross scale (optional)'), self._crossScale)


WaveConditionsDialog._buildCrossScale = _buildCrossScale
