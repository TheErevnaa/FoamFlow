# -*- coding: utf-8 -*-
"""Add to case: the operating-window inputs and the Add action of MaterialAddDialog
(06_INTEGRATION_PLAN.md section 3).

``AddToCaseController(dialog)`` puts a "Operating window" group under the library browser, keeps a
live preview (warnings, fit errors, refusals), and connects ``browser.entryChosen`` so the dialog's
Add button adds the library material:

    window + entry -> addcase.build_spec -> material_library_add (through the materials.library.add command)
    -> dialog.acceptLibraryAdd(mids, materialType)
"""
from __future__ import annotations

import logging

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget)

from foamflow.base.material.library import addcase
from foamflow.base.material.material import MaterialType
from foamflow.commands import session

log = logging.getLogger(__name__)


class AddToCaseController(QObject):
    def __init__(self, dialog):
        super().__init__(dialog)
        self._dialog = dialog
        self._browser = dialog.libraryBrowser()
        self.lastError: str | None = None
        self.lastWarnings: list = []
        self._build()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self.refreshPreview)
        self._browser.entryChosen.connect(self.addSelection)
        self._browser.currentItemChanged.connect(lambda *_: self._entryChanged())
        self._browser.selectionChanged.connect(self._schedule)

    # ----------------------------------------------------------------------------- widgets
    def _build(self):
        box = QGroupBox(self._dialog.tr('Operating window (the default model is chosen over this range)'),
                        self._dialog)
        box.setObjectName('operatingWindowBox')
        outer = QVBoxLayout(box)
        outer.setContentsMargins(6, 6, 6, 6)
        row = QHBoxLayout()
        self.Tmin = self._spin(1.0, 6000.0, 280.0, ' K', 'Tmin')
        self.Tmax = self._spin(1.0, 6000.0, 350.0, ' K', 'Tmax')
        self.pressure = self._spin(1.0, 1e10, 101325.0, ' Pa', 'pressure', decimals=1)
        self.phase = QComboBox()
        self.phase.setObjectName('phase')
        self.phase.addItem(self._dialog.tr('Phase: automatic'), None)
        self.phase.addItem('gas', 'gas')
        self.phase.addItem('liquid', 'liquid')
        for label, w in (('T min', self.Tmin), ('T max', self.Tmax), ('p', self.pressure)):
            row.addWidget(QLabel(self._dialog.tr(label)))
            row.addWidget(w)
        row.addWidget(self.phase)
        row.addStretch(1)
        outer.addLayout(row)
        self._extra = QWidget()
        form = QFormLayout(self._extra)
        form.setContentsMargins(0, 0, 0, 0)
        self.humidity = self._spin(0.0, 100.0, 50.0, ' %', 'humidity', decimals=1)
        self.density = self._spin(0.0, 1e6, 0.0, ' kg/m³', 'density', decimals=2)
        self._humidityRow = (QLabel(self._dialog.tr('Relative humidity (at mid temperature)')), self.humidity)
        self._densityRow = (QLabel(self._dialog.tr('Density (not in the library)')), self.density)
        form.addRow(*self._humidityRow)
        form.addRow(*self._densityRow)
        outer.addWidget(self._extra)
        self.forPcm = QCheckBox(self._dialog.tr('For solidification / melting (liquid phase, lowest to highest case temperature)'))
        self.forPcm.setObjectName('forPcm')
        self.forPcm.setToolTip(self._dialog.tr('Uses the liquid phase over the case temperature range. Below the '
                                               'liquid data the properties are held at the lowest tabulated value '
                                               'and the clamp is reported; nothing is extrapolated.'))
        self.forPcm.setVisible(False)
        outer.addWidget(self.forPcm)
        self.message = QLabel()
        self.message.setObjectName('addCaseMessage')
        self.message.setWordWrap(True)
        outer.addWidget(self.message)
        self._box = box
        layout = self._dialog._ui.verticalLayout
        layout.insertWidget(2, box)
        self._setExtra(False, False)
        for w in (self.Tmin, self.Tmax, self.pressure, self.humidity, self.density):
            w.valueChanged.connect(self._windowEdited)
        self.phase.currentIndexChanged.connect(self._windowEdited)
        self.forPcm.toggled.connect(self._windowEdited)

    @staticmethod
    def _spin(lo, hi, value, suffix, name, decimals=2):
        s = QDoubleSpinBox()
        s.setObjectName(name)
        s.setRange(lo, hi)
        s.setDecimals(decimals)
        s.setSuffix(suffix)
        s.setValue(value)
        s.setKeyboardTracking(False)
        return s

    def _setExtra(self, humid, density):
        for w in self._humidityRow:
            w.setVisible(humid)
        for w in self._densityRow:
            w.setVisible(density)
        self._extra.setVisible(humid or density)

    # ------------------------------------------------------------------------------ events
    def _currentEntry(self):
        sel = self._browser.selection()
        return None if sel is None else sel.entry

    def _entryChanged(self):
        entry = self._currentEntry()
        if entry is None:
            self.message.setText('')
            return
        window = addcase.default_window(entry)
        for w, v in ((self.Tmin, window.Tmin), (self.Tmax, window.Tmax)):
            w.blockSignals(True)
            w.setValue(v)
            w.blockSignals(False)
        humid = entry.category == 'fluid/humid-air'
        solid = entry.category in ('solid', 'solid/layer')
        needsRho = solid and entry.constants.get('rho') in (None, 0)
        self._setExtra(humid, needsRho)
        self.forPcm.setVisible(self._isPcm(entry))
        self.phase.setEnabled(entry.category not in ('fluid/humid-air', 'solid', 'solid/layer', 'species/gas')
                              and len([p for p in entry.phases if p in ('gas', 'liquid')]) > 1)
        self._windowEdited()

    @staticmethod
    def _isPcm(entry) -> bool:
        from foamflow.base.material.library import phase_change as PC
        sl = PC.solid_liquid(entry)
        return sl is not None and sl.complete and 'liquid' in entry.phases

    def _windowEdited(self, *_):
        from foamflow.view.setup.materials.material_library_browser import setOperatingWindow
        setOperatingWindow(self._browser, (self.Tmin.value(), self.Tmax.value()))
        self._schedule()

    def _schedule(self):
        self._timer.start()

    # ------------------------------------------------------------------------------ build
    def window(self) -> addcase.OperatingWindow:
        return addcase.OperatingWindow(self.Tmin.value(), self.Tmax.value(), self.pressure.value())

    def _context(self):
        try:
            from foamflow.openfoam.feature_availability import solver_family
            return addcase.CaseContext(constantOnly=(solver_family() == 'incompressible'))
        except Exception:                              # noqa: BLE001 - no case open
            return addcase.CaseContext()

    def buildSpec(self, selection):
        """The CaseMaterialSpec for ``selection`` over the window; raises LibraryAddError."""
        entry = selection.entry
        phase = self.phase.currentData() if self.phase.isEnabled() else None
        prefer = {}
        for (ph, category), model in selection.models.items():
            if category in ('eos', 'thermo', 'transport') and (phase is None or ph == phase):
                prefer.setdefault(category, model)
        density = self.density.value() if self.density.isVisible() and self.density.value() > 0 else None
        from foamflow.base.material.library import default_catalog
        try:
            version = default_catalog().library_version
        except Exception:                              # noqa: BLE001
            version = None
        return addcase.build_spec(
            entry, self.window(), phase=phase, fraction=selection.fraction,
            humidity=self.humidity.value() / 100.0, density=density, context=self._context(),
            catalog_version=version, prefer=prefer,
            for_pcm=not self.forPcm.isHidden() and self.forPcm.isChecked())

    def refreshPreview(self):
        selection = self._browser.selection()
        if selection is None:
            self.message.setText('')
            return None
        try:
            spec = self.buildSpec(selection)
        except addcase.LibraryAddError as exc:
            self.lastError, self.lastWarnings = str(exc), []
            self.message.setText(f'<span style="color:#c0392b">{self._esc(str(exc))}</span>')
            return None
        except Exception as exc:                       # noqa: BLE001 - a preview never crashes the dialog
            log.debug('preview failed', exc_info=True)
            self.lastError, self.lastWarnings = str(exc), []
            self.message.setText(self._esc(str(exc)))
            return None
        self.lastError, self.lastWarnings = None, list(spec.warnings)
        forms = ', '.join(f'{k} {c.form}' for k, c in (('rho', spec.density), ('Cp', spec.Cp), ('mu', spec.mu),
                                                       ('kappa', spec.kappa)) if c is not None)
        text = self._esc(f'{spec.name} ({spec.phase}): {forms}')
        for w in spec.warnings:
            text += '<br>' + self._esc(w)
        self.message.setText(text)
        return spec

    @staticmethod
    def _esc(text):
        return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')

    # -------------------------------------------------------------------------------- add
    def addSelection(self, selection):
        """Slot of ``entryChosen``: build, write inside the transaction, accept the dialog."""
        phase, models = (self.phase.currentData() if self.phase.isEnabled() else None), {}
        try:
            spec = self.buildSpec(selection)
        except addcase.LibraryAddError as exc:
            self.lastError = str(exc)
            self.message.setText(f'<span style="color:#c0392b">{self._esc(str(exc))}</span>')
            return False
        mixture = self._dialog._mixture
        if mixture is not None and spec.mtype != 'specie':
            self.lastError = 'Only NASA gas species can be added to a mixture.'
            self.message.setText(f'<span style="color:#c0392b">{self.lastError}</span>')
            return False
        for (ph, c), m in selection.models.items():   # S3-2: the window's choices, as buildSpec takes them
            if c in ('eos', 'thermo', 'transport') and (phase is None or ph == phase):
                models.setdefault(c, m.key)
        params = {'key': list(selection.item.key), 'tmin': self.Tmin.value(), 'tmax': self.Tmax.value(), 'pressure': self.pressure.value(),
                  'phase': phase, 'humidity': self.humidity.value(), 'fraction': selection.fraction, 'models': models, 'mixture': mixture,
                  'for_pcm': not self.forPcm.isHidden() and self.forPcm.isChecked(), 'density': self.density.value() if self.density.isVisible() and self.density.value() > 0 else None}
        result = session().call('materials.library.add', {k: v for k, v in params.items() if v is not None})
        self.lastError, self.lastWarnings = None, list(result['warnings'])
        self._dialog.acceptLibraryAdd(result['mids'], MaterialType(result['type']))
        return True


# FF-0349: the shipped CarbonDioxide (fluid/pure, phases liquid + supercritical)
# has no phase the automatic choice finds over the default window (280..350 K at
# 101325 Pa: addcase.build_spec "has no phase covering"), and the phase combo was
# disabled (it needs two of gas/liquid in entry.phases), so the add was refused
# while materials.library.add with phase gas adds it. When the automatic phase
# finds nothing over the window, the combo offers the phases that build over it,
# the first of them chosen; the add then passes that phase, as the command takes it.
_entryChangedPhaseAutomatic = AddToCaseController._entryChanged
_AUTOMATIC_ONLY = ('fluid/humid-air', 'fluid/generic', 'solid', 'solid/layer', 'species/gas', 'classic')


def _phasesBuildingOverWindow(self, entry) -> list:
    """[] when the automatic phase works over the window, else the phases that build over it."""
    window = self.window()
    if [p for p in addcase.phases_for_window(entry, window) if p in ('gas', 'liquid')]:
        return []
    out = []
    for phase in ('gas', 'liquid'):
        try:
            addcase.build_spec(entry, window, phase=phase, context=self._context())
        except Exception:                              # noqa: BLE001 - that phase does not build here
            continue
        out.append(phase)
    return out


def _entryChangedOfferingBuildablePhases(self):
    _entryChangedPhaseAutomatic(self)
    entry = self._currentEntry()
    offered = []
    if entry is not None and entry.category not in _AUTOMATIC_ONLY and entry.isobars \
            and not self.phase.isEnabled():
        offered = _phasesBuildingOverWindow(self, entry)
    model = self.phase.model()
    for i in range(self.phase.count()):
        item = model.item(i) if hasattr(model, 'item') else None
        if item is not None:
            item.setEnabled(not offered or self.phase.itemData(i) in offered)
    if offered:
        self.phase.setEnabled(True)
        if self.phase.currentData() not in offered:
            self.phase.setCurrentIndex(self.phase.findData(offered[0]))   # schedules the preview
    elif getattr(self, '_phaseChosenForWindow', False):
        self.phase.setCurrentIndex(0)            # the next entry starts on "automatic" again
    self._phaseChosenForWindow = bool(offered)


_entryChangedOfferingBuildablePhases.__wrapped__ = _entryChangedPhaseAutomatic
AddToCaseController._entryChanged = _entryChangedOfferingBuildablePhases
