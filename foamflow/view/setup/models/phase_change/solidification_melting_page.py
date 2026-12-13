# -*- coding: utf-8 -*-
"""Solidification & Melting page (PCM plan s8).

One widget that edits the dedicated entries of a region. It owns no rules: the defaults,
bounds, gates, buoyancy decision, conflict rules and promotion all come from
``foamflow.base.solidification`` and ``foamflow.coredb.solidification_db``. The page never
writes the material's phase-change block (the Material dialog owns it).

Public API (also used by the offscreen tests and the Day 6 harness):
``load(region)``, ``entry()``, ``problems()``, ``save()``, ``gate_lines()``, ``buoyancy_text()``,
``preview_dictionary()``, ``promote(index)``, ``undo(name)``, ``new_entry()``, ``remove_entry()``.
"""
from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)

from foamflow.base.solidification import emission
from foamflow.base.solidification.entry import (
    BOUNDS, OF_DEFAULTS, cu_tooltip, SolidificationEntry, cu_from_damping_time, cu_from_fluent_amush, cu_units,
    from_temperature_refusal, initial_fraction, resolve, validate_entry_values)
from foamflow.base.solidification.gates import buoyancy_decision, evaluate_gates
from foamflow.commands.models.solidification import entry_dict, entry_from_dict, gate_lines, op_dict
from foamflow.coredb import coredb
from foamflow.coredb.solidification_db import SolidificationDB, region_facts
from foamflow.view.widgets.collapsible_group import CollapsibleGroup

logger = logging.getLogger(__name__)

STATES = (('fromTemperature', 'From the initial temperature'), ('liquid', 'Liquid'),
          ('solid', 'Solid'), ('fraction', 'Fraction'))


def _num(edit: QLineEdit) -> Optional[float]:
    t = edit.text().strip()
    if not t:
        return None
    try:
        return float(t)
    except ValueError:
        return float('nan')


def _put(edit: QLineEdit, v) -> None:
    edit.setText('' if v is None else f'{v:g}')


class _Slot:
    """One entry being edited (T3-11, T3-26): nothing reaches the project before OK.

    ``orig`` is the name the entry has in the project (None for an entry added
    in this dialog), ``stored`` the entry as the project holds it."""

    def __init__(self, entry: SolidificationEntry, stored: Optional[SolidificationEntry]):
        self.entry = entry
        self.stored = stored
        self.orig = stored.name if stored is not None else None


class SolidificationMeltingPage(QWidget):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('solidificationMeltingPage')
        self._region = ''
        self._loading = False
        self._facts = None
        self._current: Optional[SolidificationEntry] = None
        self._slots: dict = {}            # region -> [_Slot], the working copy
        self._removed: dict = {}          # region -> {name}, project entries removed here
        self._currentSlot: Optional[_Slot] = None
        self._pending: list = []          # staged Promote / Undo promotion, replayed on OK
        self._build()
        regions = coredb.CoreDB().getRegions()
        self.region.addItems([r or '(default)' for r in regions])
        self.region.setVisible(len(regions) > 1)
        self.load(regions[0] if regions else '')

    # ------------------------------------------------------------------ construction
    def _group(self, title: str, name: str) -> tuple:
        box = QGroupBox(title, self)
        box.setObjectName(name)
        form = QFormLayout(box)
        return box, form

    def _build(self):
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.region = QComboBox(self)
        self.region.setObjectName('region')
        self.entries = QComboBox(self)
        self.entries.setObjectName('entries')
        self.addButton = QPushButton(self.tr('Add'), self)
        self.removeButton = QPushButton(self.tr('Remove'), self)
        for w in (QLabel(self.tr('Region'), self), self.region, QLabel(self.tr('Entry'), self), self.entries,
                  self.addButton, self.removeButton):
            top.addWidget(w)
        root.addLayout(top)

        # 1. enable + migration banner
        box, f = self._group(self.tr('Enable'), 'groupEnable')
        self.enabled = QCheckBox(self.tr('Solidification and melting in this region'), self)
        self.enabled.setObjectName('enabled')
        self.banner = QLabel(self)
        self.banner.setObjectName('promotionBanner')
        self.banner.setWordWrap(True)
        self.promoteBox = QVBoxLayout()
        f.addRow(self.enabled)
        f.addRow(self.banner)
        f.addRow(self.promoteBox)
        root.addWidget(box)

        # 2. zone
        box, f = self._group(self.tr('Zone'), 'groupZone')
        self.scope = QComboBox(self)
        self.scope.setObjectName('scope')
        self.scope.addItem(self.tr('All cells of the region'), 'all')
        self.scope.addItem(self.tr('A cell zone'), 'zones')
        self.zone = QComboBox(self)
        self.zone.setObjectName('zone')
        self.zoneNote = QLabel(self)
        self.zoneNote.setWordWrap(True)
        f.addRow(self.tr('Applies to'), self.scope)
        f.addRow(self.tr('Cell zone'), self.zone)
        f.addRow(self.zoneNote)
        root.addWidget(box)

        # 3. phase-change properties
        box, f = self._group(self.tr('Phase-change properties'), 'groupProperties')
        self.materialLabel = QLabel(self)
        self.materialLabel.setObjectName('materialLabel')
        self.materialLabel.setWordWrap(True)
        self.Tsol, self.Tliq, self.L = QLineEdit(self), QLineEdit(self), QLineEdit(self)
        for n, w in (('Tsol', self.Tsol), ('Tliq', self.Tliq), ('L', self.L)):
            w.setObjectName(n)
        self.halfWidth = QLineEdit(self)
        self.halfWidth.setObjectName('halfWidth')
        self.differs = QLabel(self)
        self.differs.setObjectName('differs')
        self.differs.setWordWrap(True)
        f.addRow(self.materialLabel)
        f.addRow(self.tr('Solidus override [K]'), self.Tsol)
        f.addRow(self.tr('Liquidus override [K]'), self.Tliq)
        f.addRow(self.tr('Latent heat override [J/kg]'), self.L)
        f.addRow(self.tr('Numerical mushy half-width [K]'), self.halfWidth)
        f.addRow(self.differs)
        root.addWidget(box)

        # 4. initial state
        box, f = self._group(self.tr('Initial state'), 'groupInitial')
        self.state = QComboBox(self)
        self.state.setObjectName('state')
        for key, text in STATES:
            self.state.addItem(self.tr(text), key)
        self.fraction = QDoubleSpinBox(self)
        self.fraction.setObjectName('fraction')
        self.fraction.setRange(0.0, 1.0)
        self.fraction.setDecimals(4)
        self.fraction.setSingleStep(0.05)
        self.initialNote = QLabel(self)
        self.initialNote.setObjectName('initialNote')
        self.initialNote.setWordWrap(True)
        f.addRow(self.tr('Initial melt state'), self.state)
        f.addRow(self.tr('Melt fraction'), self.fraction)
        f.addRow(self.initialNote)
        root.addWidget(box)

        # 5. mushy zone
        box, f = self._group(self.tr('Mushy-zone treatment'), 'groupMushy')
        self.Cu, self.q, self.relax = QLineEdit(self), QLineEdit(self), QLineEdit(self)
        for n, w in (('Cu', self.Cu), ('q', self.q), ('relax', self.relax)):
            w.setObjectName(n)
        self.cuUnits = QLabel(self)
        self.amush, self.tau = QLineEdit(self), QLineEdit(self)
        self.amush.setObjectName('amush')
        self.tau.setObjectName('tau')
        self.amushButton = QPushButton(self.tr('Use mushy-zone constant'), self)
        self.tauButton = QPushButton(self.tr('Use damping time'), self)
        f.addRow(self.tr('Damping coefficient Cu'), self.Cu)
        f.addRow(self.cuUnits)
        f.addRow(self.tr('Mushy-zone constant'), self._row(self.amush, self.amushButton))
        f.addRow(self.tr('Damping time [s]'), self._row(self.tau, self.tauButton))
        f.addRow(self.tr('Smoothing q'), self.q)
        f.addRow(self.tr('Relaxation'), self.relax)
        root.addWidget(box)

        # 6. buoyancy
        box, f = self._group(self.tr('Buoyancy'), 'groupBuoyancy')
        self.useBuoyancy = QCheckBox(self.tr('Include thermal buoyancy'), self)
        self.useBuoyancy.setObjectName('useBuoyancy')
        self.carried = QLabel(self)
        self.carried.setObjectName('carriedBy')
        self.carried.setWordWrap(True)
        self.beta, self.rhoRef = QLineEdit(self), QLineEdit(self)
        self.beta.setObjectName('beta')
        self.rhoRef.setObjectName('rhoRef')
        f.addRow(self.useBuoyancy)
        f.addRow(self.carried)
        f.addRow(self.tr('Expansion coefficient beta [1/K]'), self.beta)
        f.addRow(self.tr('Reference density [kg/m3]'), self.rhoRef)
        root.addWidget(box)

        # 7. thermo coupling
        box, f = self._group(self.tr('Thermo coupling'), 'groupThermo')
        self.thermo = QComboBox(self)
        self.thermo.setObjectName('thermo')
        self.thermo.addItem(self.tr('Energy field (thermo)'), 'thermo')
        self.thermo.addItem(self.tr('Temperature field (lookup)'), 'lookup')
        self.CpRef = QLineEdit(self)
        self.CpRef.setObjectName('CpRef')
        f.addRow(self.tr('Latent heat enters through'), self.thermo)
        f.addRow(self.tr('Reference specific heat CpRef [J/(kg K)]'), self.CpRef)
        root.addWidget(box)

        # 8. material state and gates
        box, f = self._group(self.tr('Checks'), 'groupChecks')
        self.gates = QPlainTextEdit(self)
        self.gates.setObjectName('gates')
        self.gates.setReadOnly(True)
        self.gates.setMaximumHeight(110)
        f.addRow(self.gates)
        root.addWidget(box)

        # 9. advanced
        adv = CollapsibleGroup(self.tr('Advanced'), 'solidificationAdvanced', self)
        body = QWidget(adv.body())
        af = QFormLayout(body)
        self.name = QLineEdit(body)
        self.name.setObjectName('name')
        self.alpha1e = QLineEdit(body)
        self.alpha1e.setObjectName('alpha1e')
        self.fieldName = QLabel(body)
        af.addRow(self.tr('Name (also the stored field prefix)'), self.name)
        af.addRow(self.tr('Eutectic melt fraction alpha1e'), self.alpha1e)
        af.addRow(self.tr('Stored field'), self.fieldName)
        adv.setBodyWidget(body)
        self.advanced = adv
        root.addWidget(adv)
        root.addStretch(1)

        self.region.currentIndexChanged.connect(lambda _i: self._on_region())
        self.entries.currentIndexChanged.connect(lambda _i: self._on_entry())
        self.addButton.clicked.connect(self.new_entry)
        self.removeButton.clicked.connect(self.remove_entry)
        self.amushButton.clicked.connect(self._use_amush)
        self.tauButton.clicked.connect(self._use_tau)
        for w in (self.enabled, self.useBuoyancy):
            w.toggled.connect(self._edited)
        for w in (self.scope, self.zone, self.state, self.thermo):
            w.currentIndexChanged.connect(self._edited)
        self.fraction.valueChanged.connect(self._edited)
        for w in (self.Tsol, self.Tliq, self.L, self.halfWidth, self.Cu, self.q, self.relax, self.beta,
                  self.rhoRef, self.CpRef, self.name, self.alpha1e):
            w.textChanged.connect(self._edited)

    @staticmethod
    def _row(*widgets) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        for x in widgets:
            h.addWidget(x)
        return w

    # ------------------------------------------------------------------ loading
    def _regions(self) -> list:
        return list(coredb.CoreDB().getRegions())

    def _on_region(self):
        regions = self._regions()
        i = self.region.currentIndex()
        if 0 <= i < len(regions) and not self._loading:
            self._capture()
            self.load(regions[i])

    def _on_entry(self):
        if self._loading:
            return
        self._capture()     # T3-26: keep the edits of the entry being left
        slots = self._slots.get(self._region, [])
        i = self.entries.currentIndex()
        self._showSlot(slots[i] if 0 <= i < len(slots) else None)

    def _resync(self, region: str, stored=None) -> None:
        """Bring the working copy of a region in line with the project (``stored``: its
        entries, by default as saved), keeping the edits, additions and removals not yet saved."""
        stored = SolidificationDB.entries_in_region(region) if stored is None else stored
        if region not in self._slots:
            self._slots[region] = [_Slot(e, e) for e in stored]
            self._removed[region] = set()
            return
        names = {e.name for e in stored}
        slots = [s for s in self._slots[region] if s.orig is None or s.orig in names]
        removed = self._removed[region] & names
        known = {s.orig for s in slots} | removed
        slots += [_Slot(e, e) for e in stored if e.name not in known]
        self._slots[region] = slots
        self._removed[region] = removed

    def _capture(self) -> None:
        """Store what the widgets show into the working copy of the shown entry."""
        if self._currentSlot is None or self._loading:
            return
        self._currentSlot.entry = self.entry()
        slots = self._slots.get(self._region, [])
        if self._currentSlot in slots:
            i = slots.index(self._currentSlot)
            self.entries.setItemText(i, self._currentSlot.entry.name)
            self.entries.setItemData(i, self._currentSlot.entry.name)

    def _fillEntries(self) -> None:
        self._loading = True
        try:
            self.entries.clear()
            for slot in self._slots.get(self._region, []):
                self.entries.addItem(slot.entry.name, slot.entry.name)
        finally:
            self._loading = False

    def load(self, region: str) -> None:
        self._loading = True
        try:
            self._region = region
            regions = self._regions()
            if region in regions:
                self.region.setCurrentIndex(regions.index(region))
            db = coredb.CoreDB()
            self._facts = region_facts(db, region)
            self._fill_zones(db)
            # the working copy and the banner follow the staged promotions (models.solidification.get)
            state = self._stagedState(region)
            self._resync(region, [entry_from_dict(d) for d in state['entries']])
            self._refresh_banner(state)
        finally:
            self._loading = False
        self._fillEntries()
        slots = self._slots.get(region, [])
        self._showSlot(slots[0] if slots else None)

    def _showSlot(self, slot: Optional[_Slot]) -> None:
        self._currentSlot = slot
        slots = self._slots.get(self._region, [])
        if slot in slots:
            self._loading = True
            try:
                self.entries.setCurrentIndex(slots.index(slot))
            finally:
                self._loading = False
        self._show(slot.entry if slot is not None else None)

    def _fill_zones(self, db):
        self.zone.clear()
        try:
            for _i, n in db.getCellZones(self._region):
                _addRealZone(self.zone, n)  # FA-RL6-6
        except (LookupError, ValueError):
            pass

    def _show(self, e: Optional[SolidificationEntry]) -> None:
        self._loading = True
        try:
            self._current = e
            has = e is not None
            for w in (self.scope, self.zone, self.Tsol, self.Tliq, self.L, self.halfWidth, self.state,
                      self.fraction, self.Cu, self.q, self.relax, self.useBuoyancy, self.beta, self.rhoRef,
                      self.thermo, self.CpRef, self.name, self.alpha1e, self.enabled):
                w.setEnabled(has)
            self.removeButton.setEnabled(has)
            e = e or SolidificationEntry(region=self._region, name=SolidificationDB.unique_name(self._region))
            self.enabled.setChecked(e.enabled)
            self.scope.setCurrentIndex(self.scope.findData(e.cellZoneScope))
            if e.cellZones:
                if self.zone.findData(e.cellZones[0]) < 0:
                    self.zone.addItem(e.cellZones[0], e.cellZones[0])
                self.zone.setCurrentIndex(self.zone.findData(e.cellZones[0]))
            for w, v in ((self.Tsol, e.Tsol), (self.Tliq, e.Tliq), (self.L, e.L), (self.Cu, e.Cu), (self.q, e.q),
                         (self.relax, e.relax), (self.beta, e.beta), (self.rhoRef, e.rhoRef),
                         (self.CpRef, e.CpRef), (self.alpha1e, e.alpha1e),
                         (self.halfWidth, e.numericalMushyHalfWidth or None)):
                _put(w, v)
            self.name.setText(e.name)
            self.state.setCurrentIndex(self.state.findData(e.initialState))
            self.fraction.setValue(e.initialFraction if e.initialFraction is not None else 1.0)
            self.useBuoyancy.setChecked(e.useBuoyancy)
            self.thermo.setCurrentIndex(self.thermo.findData(e.thermoMode))
        finally:
            self._loading = False
        self._refresh()

    # ------------------------------------------------------------------ reading
    def entry(self) -> SolidificationEntry:
        """The entry as the widgets currently describe it."""
        base = self._current or SolidificationEntry(region=self._region)
        zone = self.zone.currentData()
        scope = self.scope.currentData() or 'all'
        return base.copy(
            region=self._region, name=self.name.text().strip(), enabled=self.enabled.isChecked(),
            cellZoneScope=scope, cellZones=[zone] if scope == 'zones' and zone else [],
            initialState=self.state.currentData() or 'fromTemperature',
            initialFraction=self.fraction.value() if self.state.currentData() == 'fraction' else None,
            Tsol=_num(self.Tsol), Tliq=_num(self.Tliq), L=_num(self.L),
            numericalMushyHalfWidth=_num(self.halfWidth) or 0.0,
            Cu=_num(self.Cu), q=_num(self.q), relax=_num(self.relax), alpha1e=_num(self.alpha1e),
            thermoMode=self.thermo.currentData() or 'thermo', CpRef=_num(self.CpRef),
            rhoRef=_num(self.rhoRef), beta=_num(self.beta), useBuoyancy=self.useBuoyancy.isChecked())

    def problems(self) -> list:
        e = self.entry()
        out = validate_entry_values(e, self._facts.material if self._facts else None,
                                    self._facts.solver_module if self._facts else None)
        taken = [s.entry.name for s in self._slots.get(self._region, []) if s is not self._currentSlot]
        if e.name in taken:
            out.append(f"The name '{e.name}' is already used in this region.")
        return out

    # ------------------------------------------------------------------ editing
    def _edited(self, *_a):
        if self._loading:
            return
        self._refresh()
        self.changed.emit()

    def _offerThermoModes(self, module) -> None:
        """FA-RL2-15: only the thermoMode the module can take (gates.py check 3): the energy field for the modules
        that solve h or e, the temperature field for the module that solves T; both stay for any other module."""
        from foamflow.base.solidification.gates import T_EQUATION_MODULES, THERMO_ENERGY_MODULES
        modes = [m for m in ('thermo', 'lookup')
                 if not ((module in THERMO_ENERGY_MODULES and m == 'lookup')
                         or (module in T_EQUATION_MODULES and m == 'thermo'))]
        if [self.thermo.itemData(i) for i in range(self.thermo.count())] == modes:
            return
        keep = self.thermo.currentData()
        labels = {'thermo': self.tr('Energy field (thermo)'), 'lookup': self.tr('Temperature field (lookup)')}
        self.thermo.blockSignals(True)
        self.thermo.clear()
        for m in modes:
            self.thermo.addItem(labels[m], m)
        self.thermo.setCurrentIndex(max(self.thermo.findData(keep), 0))
        self.thermo.blockSignals(False)

    def _refresh(self):
        if self._loading and self._current is None and not self._facts:
            return
        db = coredb.CoreDB()
        self._facts = region_facts(db, self._region)
        f = self._facts
        e = self.entry()
        mat = f.material
        res = resolve(e, mat)
        self._offerThermoModes(f.solver_module)
        self.zone.setEnabled(self._current is not None and self.scope.currentData() == 'zones')
        self.fraction.setEnabled(self._current is not None and self.state.currentData() == 'fraction')
        self.CpRef.setEnabled(self._current is not None and self.thermo.currentData() == 'lookup')
        self.cuUnits.setText(self.tr('Units: %1 (solver module %2)')
                             .replace('%1', cu_units(f.solver_module)).replace('%2', f.solver_module))
        self.Cu.setPlaceholderText(f'{OF_DEFAULTS["Cu"]:g}')
        self.Cu.setToolTip(cu_tooltip(f.solver_module))
        self.q.setPlaceholderText(f'{OF_DEFAULTS["q"]:g}')
        self.relax.setPlaceholderText(f'{OF_DEFAULTS["relax"]:g}')
        self.alpha1e.setPlaceholderText(f'{OF_DEFAULTS["alpha1e"]:g}')
        for w, v in ((self.Tsol, res.Tsol), (self.Tliq, res.Tliq), (self.L, res.L), (self.beta, res.beta),
                     (self.rhoRef, res.rhoRef), (self.CpRef, res.CpRef)):
            w.setPlaceholderText('' if v is None else f'{v:g}')
        self.fieldName.setText(e.alpha1_field)
        if mat is None:
            self.materialLabel.setText(self.tr('The region has no material.'))
        elif mat.has_phase_change:
            self.materialLabel.setText(self.tr(
                'Region material %1: solidus %2 K, liquidus %3 K, latent heat %4 J/kg. Edit these in the Material '
                'dialog; the fields below only override them for this entry.')
                .replace('%1', mat.name).replace('%2', f'{mat.Tsolidus:g}').replace('%3', f'{mat.Tliquidus:g}')
                .replace('%4', f'{mat.latentHeatFusion:g}'))
        else:
            self.materialLabel.setText(self.tr('Region material %1 has no solid-liquid phase-change block (missing: %2).')
                                       .replace('%1', mat.name).replace('%2', ', '.join(mat.missing_phase_change)))
        diff = [k for k in ('Tsol', 'Tliq', 'L') if res.differs_from_material(k)]
        self.differs.setText(self.tr('Differs from the region\'s material: %1.').replace('%1', ', '.join(diff))
                             if diff else '')
        self.initialNote.setText(self._initial_note(e, res, f))
        dec = buoyancy_decision(e, f, res)
        self.carried.setText(self.tr('Thermal buoyancy is carried by: %1.').replace('%1', dec.text)
                             + (' ' + ' '.join(dec.warnings) if dec.warnings else '')
                             + (' ' + dec.reason if not dec.ok else ''))
        self.zoneNote.setText(self._zone_note(db, e))
        self.gates.setPlainText('\n'.join(self.gate_lines()))

    def _initial_note(self, e, res, f) -> str:
        refusal = from_temperature_refusal(e, res, f.T_initial)
        if refusal:
            return refusal
        try:
            a = initial_fraction(e, res, f.T_initial)
        except ValueError as ex:
            return str(ex)
        return self.tr('Stored melt fraction at the start: %1 (consistent with the initial temperature when '
                       'taken from it).').replace('%1', f'{a:g}')

    def _zone_note(self, db, e) -> str:
        try:
            found = SolidificationDB.conflicts(db)
        except Exception:
            return ''
        mine = [c for c in found if c.region == e.region and e.name in (c.a.name, c.b.name)]
        return ' '.join(c.message for c in mine)

    def gate_lines(self) -> list:
        """The Checks lines (the rule of models.solidification.check)."""
        return gate_lines(self.entry(), self._facts)

    def buoyancy_text(self) -> str:
        return self.carried.text()

    def preview_dictionary(self) -> dict:
        e = self.entry()
        return emission.dedicated_dictionary(e, self._facts)

    # ------------------------------------------------------------------ helpers
    def _use_amush(self):
        v = _num(self.amush)
        rho = resolve(self.entry(), self._facts.material).rhoRef
        if v and rho:
            _put(self.Cu, cu_from_fluent_amush(v, rho, self._facts.solver_module))

    def _use_tau(self):
        v = _num(self.tau)
        rho = resolve(self.entry(), self._facts.material).rhoRef
        if v and rho:
            _put(self.Cu, cu_from_damping_time(v, rho, self._facts.solver_module))

    # ------------------------------------------------------------------ actions
    def new_entry(self) -> SolidificationEntry:
        """Add an entry to the working copy; it reaches the project on OK (T3-11)."""
        self._capture()
        slots = self._slots.setdefault(self._region, [])
        self._removed.setdefault(self._region, set())
        taken = {s.entry.name for s in slots}
        name = SolidificationDB.unique_name(self._region)
        stem, i = name, 2
        while name in taken:
            name = f'{stem}_{i}'
            i += 1
        e = SolidificationEntry(region=self._region, name=name, enabled=False, initialState='fromTemperature')
        slot = _Slot(e, None)
        slots.append(slot)
        self._fillEntries()
        self._showSlot(slot)
        return e

    def remove_entry(self) -> None:
        """Remove the shown entry from the working copy; the project follows on OK (T3-11)."""
        slot = self._currentSlot
        slots = self._slots.get(self._region, [])
        if slot is None or slot not in slots:
            return
        if slot.orig is not None:
            self._removed[self._region].add(slot.orig)
        slots.remove(slot)
        self._currentSlot = None
        self._fillEntries()
        self._showSlot(slots[0] if slots else None)

    def _all_problems(self) -> list:
        """The shown entry's problems, then those of every other edited entry, named."""
        out = list(self.problems()) if self._current is not None else []
        material = self._facts.material if self._facts else None
        module = self._facts.solver_module if self._facts else None
        for region, slots in self._slots.items():
            names = [s.entry.name for s in slots]
            for slot in slots:
                if slot is self._currentSlot:
                    continue
                here = region == self._region
                bad = list(validate_entry_values(slot.entry, material if here else None,
                                                 module if here else None))
                if names.count(slot.entry.name) > 1:
                    bad.append(f"The name '{slot.entry.name}' is already used in this region.")
                out += [f'{slot.entry.name}: {p}' for p in bad]
        return out

    def save(self) -> list:
        """Store every edit, addition and removal at once; returns the problems
        (nothing is stored when there are any)."""
        self._capture()
        bad = self._all_problems()
        if bad:
            return bad
        changes = []
        for region, slots in self._slots.items():
            gone = set(self._removed.get(region, set()))
            gone |= {s.orig for s in slots if s.orig is not None and s.orig != s.entry.name}
            changed = [s.entry for s in slots if s.stored is None or s.entry != s.stored]
            if gone or changed:
                changes.append((region, gone, changed))
        if changes or self._pending:
            # one transaction: the staged promotions first, then per region the removals
            # (a rename moves the entry, never copies it) and the changed entries
            from foamflow.commands import CommandError, session
            try:
                session().call('models.solidification.save', {
                    'changes': [{'region': region, 'removed': sorted(gone),
                                 'entries': [entry_dict(e) for e in changed]} for region, gone, changed in changes],
                    'pending': [op_dict(op) for op in self._pending]})
            except CommandError as err:
                return [str(err.cause) if err.cause is not None else err.message]
        self._pending = []
        shown = self._currentSlot.entry.name if self._currentSlot is not None else None
        self._slots, self._removed = {}, {}
        self._resync(self._region)
        slots = self._slots[self._region]
        self._currentSlot = next((s for s in slots if s.entry.name == shown), None)
        self._current = self._currentSlot.entry if self._currentSlot is not None else None
        return []

    # ------------------------------------------------------------------ migration banner
    def _refresh_banner(self, state: dict):
        """The offers and the undo buttons of ``state`` (models.solidification.get)."""
        while self.promoteBox.count():
            w = self.promoteBox.takeAt(0).widget()
            if w:
                w.deleteLater()
        lines = []
        for o in state['offers']:
            lines.append(o['text'])
            if o['promotable']:
                b = QPushButton((self.tr('Promote %1 for every region') if o['needs_region_choice']
                                 else self.tr('Promote %1')).replace('%1', o['name']), self)
                b.setObjectName(f'promote_{o["index"]}')
                b.clicked.connect(lambda _c=False, i=o['index']: self.promote(i))
                self.promoteBox.addWidget(b)
        for name in state['undo']:
            b = QPushButton(self.tr('Undo promotion of %1').replace('%1', name), self)
            b.setObjectName(f'undo_{name}')
            b.clicked.connect(lambda _c=False, n=name: self.undo(n))
            self.promoteBox.addWidget(b)
        self.banner.setText('\n'.join(lines))
        self.banner.setVisible(bool(lines))

    def promote(self, index: int) -> list:
        """Stage the promotion of YAML entry ``index``; the YAML entry and the dedicated
        entries reach the project together on OK / Apply (T3-11)."""
        self._capture()
        op = ('promote', index, len(self._regions()) > 0)
        from foamflow.commands import CommandError
        try:
            created = [entry_from_dict(d) for d in self._stagedState(self._region, self._pending + [op])['created']]
        except CommandError as err:
            self.banner.setText(str(err.cause) if err.cause is not None else err.message)
            return []
        self._pending.append(op)
        self.load(self._region)
        return created

    def undo(self, name: str) -> None:
        """Stage the undo of a promotion; it reaches the project on OK / Apply (T3-11)."""
        self._capture()
        op = ('undo', self._region, name)
        from foamflow.commands import CommandError
        try:
            self._stagedState(self._region, self._pending + [op])     # refuses as the project would
        except CommandError as err:
            raise err.cause if err.cause is not None else err
        self._pending.append(op)
        self.load(self._region)

    def _stagedState(self, region: str, ops=None) -> dict:
        """The region as the project would hold it after the staged promotions
        (models.solidification.get; the look is rolled back)."""
        from foamflow.commands import session
        ops = self._pending if ops is None else ops
        return session().call('models.solidification.get', {'region': region,
                                                              'pending': [op_dict(op) for op in ops]})


def _addRealZone(combo, name):
    """FA-RL6-6: FoamFlow's whole-region placeholder zone ('All', region_db.CELL_ZONE_NAME_FOR_REGION) is
    not a mesh cellZone; v13 reserves only lowercase all (ZoneList.C:146). The whole region is the
    'All cells of the region' scope."""
    from foamflow.coredb.region_db import CELL_ZONE_NAME_FOR_REGION
    if name != CELL_ZONE_NAME_FOR_REGION:
        combo.addItem(name, name)


# FF-0435 / FF-0436: every edited entry is checked with the facts of its own
# region (region_facts per region; other regions were checked with material and
# solver module None), and a name used twice in a region is reported once (the
# shown entry's problems() and the other slot both reported it).
def _all_problems_per_region(self) -> list:
    """The shown entry's problems, then those of every other edited entry, named."""
    out = list(self.problems()) if self._current is not None else []
    shown = self.entry() if self._current is not None else None
    db = None
    for region, slots in self._slots.items():
        if region == self._region:
            facts = self._facts
        else:
            try:
                db = db or coredb.CoreDB()
                facts = region_facts(db, region)
            except Exception:                          # noqa: BLE001 - a region the store cannot describe
                logger.debug('region facts of %r', region, exc_info=True)
                facts = None
        material = facts.material if facts else None
        module = facts.solver_module if facts else None
        names = [s.entry.name for s in slots]
        reported = set()
        if region == self._region and shown is not None and \
                shown.name in [s.entry.name for s in slots if s is not self._currentSlot]:
            reported.add(shown.name)                   # problems() named it already
        for slot in slots:
            if slot is self._currentSlot:
                continue
            bad = list(validate_entry_values(slot.entry, material, module))
            if names.count(slot.entry.name) > 1 and slot.entry.name not in reported:
                reported.add(slot.entry.name)
                bad.append(f"The name '{slot.entry.name}' is already used in this region.")
            out += [f'{slot.entry.name}: {p}' for p in bad]
    return out


_all_problems_per_region.__wrapped__ = SolidificationMeltingPage._all_problems
SolidificationMeltingPage._all_problems = _all_problems_per_region


# FF-0437: an undo the project refuses is shown in the banner, as promote() shows
# a refused promotion, instead of leaving the button slot with the store's error.
def _undo_showing_refusal(self, name: str) -> None:
    """Stage the undo of a promotion; it reaches the project on OK / Apply (T3-11)."""
    self._capture()
    op = ('undo', self._region, name)
    from foamflow.commands import CommandError
    try:
        self._stagedState(self._region, self._pending + [op])     # refuses as the project would
    except CommandError as err:
        self.banner.setText(str(err.cause) if err.cause is not None else err.message)
        self.banner.setVisible(True)
        return
    self._pending.append(op)
    self.load(self._region)


_undo_showing_refusal.__wrapped__ = SolidificationMeltingPage.undo
SolidificationMeltingPage.undo = _undo_showing_refusal


# FF-0438: "Use mushy-zone constant" / "Use damping time" say why nothing was
# filled: no value, no reference density, or a value that is not positive
# (cu_from_fluent_amush / cu_from_damping_time, base/solidification/entry.py:363-374).
def _use_cu_from(self, edit, convert, what: str) -> None:
    v = _num(edit)
    rho = resolve(self.entry(), self._facts.material).rhoRef if self._facts else None
    message = ''
    if v is None:
        message = self.tr('Enter the %1 first.').replace('%1', what)
    elif v != v:
        message = self.tr('The %1 is not a number.').replace('%1', what)
    elif not rho:
        message = self.tr('Cu from the %1 needs the reference density rhoRef: enter rhoRef or give '
                          'the material a density.').replace('%1', what)
    else:
        try:
            _put(self.Cu, convert(v, rho, self._facts.solver_module))
        except ValueError:
            message = self.tr('The %1 and rhoRef must be positive.').replace('%1', what)
    if message:
        self.banner.setText(message)
        self.banner.setVisible(True)


def _use_amush_explained(self):
    _use_cu_from(self, self.amush, cu_from_fluent_amush, self.tr('mushy-zone constant'))


def _use_tau_explained(self):
    _use_cu_from(self, self.tau, cu_from_damping_time, self.tr('damping time'))


_use_amush_explained.__wrapped__ = SolidificationMeltingPage._use_amush
_use_tau_explained.__wrapped__ = SolidificationMeltingPage._use_tau
SolidificationMeltingPage._use_amush = _use_amush_explained
SolidificationMeltingPage._use_tau = _use_tau_explained



# ---- GW.6 (widget decision models/12_solidification_melting, owner-approved 2026-12-07) -------------------------
# One column: the entry row carries the Enable box; a one-line Checks status sits right under it with the full
# check list in a collapsed 'Details' expander; every group below is hidden until Enable is ticked (the same
# box entry() reads for SolidificationEntry.enabled). Cell zone shows only for 'A cell zone', Melt fraction only
# for 'Fraction', CpRef only for the lookup coupling (the same combos entry() reads). Cu carries its unit after
# the field, then 'Or derive Cu from one of:'. Hidden rows still load, save and round-trip: entry() reads the
# widgets, never their visibility. Widgets are moved, never renamed. Appended so no cited line moves (FF-H712).
_GW6_SOLID_GROUPS = ('groupZone', 'groupProperties', 'groupInitial', 'groupMushy', 'groupBuoyancy', 'groupThermo')
_gw6_solid_build_before = SolidificationMeltingPage._build


def _gw6_solid_build(self):
    _gw6_solid_build_before(self)
    root = self.layout()
    from foamflow.view.widgets.layout_items import layoutAt, widgetAt; top = layoutAt(root, 0)  # noqa: E702 (layout_items, no bare itemAt)
    self._regionLabel = widgetAt(top, 0)          # the 'Region' label goes with its selector
    enable_box = self.findChild(QGroupBox, 'groupEnable')
    enable_box.layout().takeRow(self.enabled)
    top.addWidget(self.enabled)
    enable_box.setTitle('')
    enable_box.setFlat(True)                              # keeps only the promotion banner and its buttons
    enable_box.setStyleSheet('QGroupBox#groupEnable { border: 0; margin: 0; padding: 0; }')
    enable_box.layout().setContentsMargins(0, 0, 0, 0)    # no empty frame while there is no banner

    checks_box = self.findChild(QGroupBox, 'groupChecks')
    checks_box.layout().takeRow(self.gates)
    checks_box.hide()
    self.checksStatus = QLabel(self)
    self.checksStatus.setObjectName('checksStatus')
    self.checksStatus.setWordWrap(True)
    details = CollapsibleGroup(self.tr('Details'), 'solidificationChecksDetails', self)
    body = QWidget(details.body())
    QVBoxLayout(body).addWidget(self.gates)
    details.setBodyWidget(body)
    self.checksDetails = details
    root.insertWidget(1, self.checksStatus)
    root.insertWidget(2, details)

    mushy = self.findChild(QGroupBox, 'groupMushy').layout()
    row, _role = mushy.getWidgetPosition(self.Cu)
    taken = mushy.takeRow(row)
    if taken.labelItem is not None and taken.labelItem.widget() is not None:
        taken.labelItem.widget().deleteLater()
    self.cuUnit = QLabel(self)
    self.cuUnit.setObjectName('cuUnit')
    mushy.insertRow(row, self.tr('Damping coefficient Cu'), self._row(self.Cu, self.cuUnit))
    mushy.setRowVisible(self.cuUnits, False)              # the separate units line goes; its text stays read
    derive = QLabel(self.tr('Or derive Cu from one of:'), self)
    derive.setObjectName('cuDeriveNote')
    mushy.insertRow(row + 1, derive)


def _gw6_solid_buoyancy_note(self) -> str:
    e = self.entry()
    dec = buoyancy_decision(e, self._facts, resolve(e, self._facts.material))
    if dec.carrier == 'none' and not e.useBuoyancy:
        text = self.tr('Thermal buoyancy off.')
    elif dec.carrier == 'none':
        text = self.tr('Thermal buoyancy is on, but gravity is zero (Setup > General): the model is written '
                       'with beta = 0.')
        return text + (' ' + dec.reason if not dec.ok else '')
    else:
        text = self.tr('Thermal buoyancy is carried by: %1.').replace('%1', dec.text)
    return text + (' ' + ' '.join(dec.warnings) if dec.warnings else '') + (' ' + dec.reason if not dec.ok else '')


_gw6_solid_refresh_before = SolidificationMeltingPage._refresh


def _gw6_solid_refresh(self):
    _gw6_solid_refresh_before(self)
    if not hasattr(self, 'checksStatus'):
        return
    on = self.enabled.isChecked()
    for name in _GW6_SOLID_GROUPS:
        self.findChild(QGroupBox, name).setVisible(on)
    self.advanced.setVisible(on)
    for box, w, show in (('groupZone', self.zone, self.scope.currentData() == 'zones'),
                         ('groupInitial', self.fraction, self.state.currentData() == 'fraction'),
                         ('groupThermo', self.CpRef, self.thermo.currentData() == 'lookup')):
        self.findChild(QGroupBox, box).layout().setRowVisible(w, show)
    if self._facts is not None:
        self.cuUnit.setText(cu_units(self._facts.solver_module))
        self.carried.setText(_gw6_solid_buoyancy_note(self))
    lines = self.gates.toPlainText().splitlines()
    ok = sum(1 for x in lines if x.startswith('[ok]'))
    refused = [x[len('[REFUSED] '):].split(':')[0] for x in lines if x.startswith('[REFUSED]')]
    if not lines:
        self.checksStatus.setText(self.tr('Checks: none yet.'))
    elif refused:
        self.checksStatus.setText(self.tr('Checks: %1 ok, %2 refused: %3')
                                  .replace('%1', str(ok)).replace('%2', str(len(refused)))
                                  .replace('%3', ', '.join(refused)))
    else:
        self.checksStatus.setText(self.tr('Checks: %1 ok.').replace('%1', str(ok)))


_gw6_solid_init_before = SolidificationMeltingPage.__init__


def _gw6_solid_init(self, *args, **kwargs):
    _gw6_solid_init_before(self, *args, **kwargs)
    self._regionLabel.setVisible(not self.region.isHidden())   # Region shows only in a multi-region case
    self._refresh()


_gw6_solid_build.__wrapped__ = _gw6_solid_build_before
_gw6_solid_refresh.__wrapped__ = _gw6_solid_refresh_before
_gw6_solid_init.__wrapped__ = _gw6_solid_init_before
SolidificationMeltingPage._build = _gw6_solid_build
SolidificationMeltingPage._refresh = _gw6_solid_refresh
SolidificationMeltingPage.__init__ = _gw6_solid_init
