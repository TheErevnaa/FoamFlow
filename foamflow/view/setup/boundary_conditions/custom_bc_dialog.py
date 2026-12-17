#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging
from pathlib import Path

from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QDialogButtonBox

from foamflow.openfoam.boundary_conditions.custom_bc_model import CustomBCModel
from foamflow.view.setup.boundary_conditions.field_bc_override_widget import FieldBCOverrideWidget
from foamflow.view.theming import status_colors

logger = logging.getLogger(__name__)


class CustomBCDialog(QDialog):
    """Per-patch custom Field BC editor for one boundary.

    Hosts the *same* :class:`FieldBCOverrideWidget` embedded inside the physical
    type dialogs, so there is **one consistent per-field surface** everywhere
    (D13). This standalone entry point remains available for boundary types that
    have no type dialog of their own (symmetry/empty/outflow/…). Per-field state
    is backed by :class:`CustomBCModel`; editing a field of a preset-linked patch
    detaches it into a local copy (fork-on-edit, D9.B).
    """

    def __init__(self, parent, bcid, case_root: Path):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Edit Custom Boundary Conditions'))
        self.resize(560, 480)
        self.setMinimumSize(440, 340)

        self._bcid = bcid
        self._model = CustomBCModel(case_root, include_library=True) if case_root is not None else None

        layout = QVBoxLayout(self)

        # Instance summary (preset link / detached state), if any.
        self._summary = QLabel('')
        self._summary.setWordWrap(True)
        self._summary.setStyleSheet(f'color: {status_colors.muted()}; font-size: 11px;')
        layout.addWidget(self._summary)
        self._refreshSummary()

        # The shared per-field override widget (Standard / saved Field BC /
        # New Custom…). It owns its own model + save path.
        self._override = FieldBCOverrideWidget(bcid, case_root, self)
        layout.addWidget(self._override, 1)

        # Structured per-phase-field overrides (Euler): YAML {field: {type,...}}
        # persisted as phaseFieldBC elements consumed by the Euler BC writer
        # (kept separate from raw dicts, which bypass phase-BC integration).
        from PySide6.QtWidgets import QGroupBox, QVBoxLayout as _QVBox, QPlainTextEdit
        self._phaseFieldGroup = QGroupBox(self.tr('Phase-Field Overrides (YAML)'), self)
        _pf_lay = _QVBox(self._phaseFieldGroup)
        self._phaseFieldEditor = QPlainTextEdit(self._phaseFieldGroup)
        self._phaseFieldEditor.setObjectName('phaseFieldOverrides')
        self._phaseFieldEditor.setPlaceholderText(
            'YAML: one field per key, e.g.\n'
            'U.water:\n  type: fixedValue\n  value: uniform (0 0.5 0)')
        self._phaseFieldEditor.setMaximumHeight(120)
        _pf_lay.addWidget(self._phaseFieldEditor)
        # T3-27: a YAML parse error is shown here and keeps the dialog open.
        self._phaseFieldError = QLabel('', self._phaseFieldGroup)
        self._phaseFieldError.setObjectName('phaseFieldOverridesError')
        self._phaseFieldError.setWordWrap(True)
        self._phaseFieldError.setStyleSheet(f'color: {status_colors.danger()};')
        self._phaseFieldError.hide()
        _pf_lay.addWidget(self._phaseFieldError)
        layout.addWidget(self._phaseFieldGroup)
        self._loadPhaseFieldOverrides()
        self._phaseFieldTextLoaded = self._phaseFieldEditor.toPlainText()

        # Structured (typed table) per-phase field BC editor — the compliant
        # replacement for the raw YAML editor above. When it has rows they take
        # precedence on save; the YAML editor remains for advanced/long-tail use.
        from foamflow.view.setup.boundary_conditions.per_phase_field_bc_widget import PerPhaseFieldBCWidget
        self._perPhaseWidget = PerPhaseFieldBCWidget(self)
        layout.addWidget(self._perPhaseWidget)
        try:
            from foamflow.coredb import coredb as _coredb
            self._perPhaseWidget.load(_coredb.CoreDB(), self._bcid)
        except Exception:
            logger.debug('Unable to load per-phase boundary overrides for %s',
                         self._bcid, exc_info=True)
        # T3-10: what the table showed at open, so OK writes only real edits.
        self._perPhaseLoaded = self._perPhaseWidget.getOverrides()

        self._buttonBox = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        self._buttonBox.accepted.connect(self._onAccept)
        self._buttonBox.rejected.connect(self.reject)
        layout.addWidget(self._buttonBox)

    def _refreshSummary(self):
        if self._model is None:
            self._summary.setText('')
            return
        info = self._model.instance_summary(self._bcid)
        preset = info.get('preset')
        if preset and info.get('detached'):
            self._summary.setText(self.tr('Custom (detached from preset "{0}")').format(preset))
        elif preset:
            self._summary.setText(self.tr('Using preset "{0}" — editing a field detaches a local copy').format(preset))
        elif info.get('custom_fields'):
            self._summary.setText(self.tr('Custom fields: ') + ', '.join(info['custom_fields']))
        else:
            self._summary.setText(self.tr('No custom fields set — all fields use standard BCs'))

    def _loadPhaseFieldOverrides(self):
        import yaml
        from foamflow.coredb import coredb
        from foamflow.coredb.boundary_db import BoundaryDB
        try:
            db = coredb.CoreDB()
            bc_xpath = BoundaryDB.getXPath(self._bcid)
            data = {}
            # R2-fix C (GG-679): read the phaseFieldBC CHILDREN, not the
            # boundaryCondition element itself.
            from foamflow.view.setup.boundary_conditions.per_phase_field_bc_widget import (
                _phaseFieldElements)
            for el in _phaseFieldElements(db, bc_xpath):
                if True:
                    try:
                        data[el.get('field')] = yaml.safe_load(el.text or '')
                    except Exception:
                        data[el.get('field')] = el.text
            self._phaseFieldEditor.setPlainText(
                yaml.safe_dump(data, sort_keys=False) if data else '')
        except Exception:
            self._phaseFieldEditor.setPlainText('')

    def _readPhaseFieldOverrides(self) -> dict:
        """The YAML editor as {field: {type, ...}}; ValueError says why it cannot be read."""
        import yaml
        text = self._phaseFieldEditor.toPlainText().strip()
        try:
            data = yaml.safe_load(text) if text else {}
        except yaml.YAMLError as exc:
            raise ValueError(str(exc)) from exc
        if data is None:
            data = {}
        if not isinstance(data, dict):
            raise ValueError(self.tr('expected one field per key, for example "U.water:"'))
        for field_name, bc in data.items():
            if not isinstance(bc, dict):
                raise ValueError(self.tr('the entry for {0} is not a key: value block').format(field_name))
        return data

    def _savePhaseFieldOverrides(self, data: dict):
        """Write the YAML editor's overrides. The editor was loaded with every
        saved override, so it is authoritative: a field removed there is removed.
        The saving rule is the family's (``boundary.phase_fields.plan``)."""
        from foamflow.commands.boundary import _bsteps, phase_fields
        from foamflow.coredb import coredb
        from foamflow.coredb.boundary_db import BoundaryDB
        bc_xpath = BoundaryDB.getXPath(self._bcid)
        stored = phase_fields.stored_fields(coredb.CoreDB(), bc_xpath)
        _bsteps.apply_now(phase_fields.plan(bc_xpath, data, stored))  # one transaction

    def _onAccept(self):
        # Read and check everything first; write only when all of it is usable.
        table = self._perPhaseWidget.getOverrides()
        tableEdited = table != self._perPhaseLoaded
        tableError = self._perPhaseWidget.validate() if tableEdited else ''  # GAP-V03-11/47
        if tableError:
            self._phaseFieldError.setText(tableError)
            self._phaseFieldError.show()
            return
        yamlEdited = self._phaseFieldEditor.toPlainText() != self._phaseFieldTextLoaded
        yamlData = None
        if yamlEdited:
            try:
                yamlData = self._readPhaseFieldOverrides()
            except ValueError as exc:
                # T3-27: keep the dialog open and say why.
                self._phaseFieldError.setText(
                    self.tr('Could not read the phase-field overrides: {0}').format(exc))
                self._phaseFieldError.show()
                self._phaseFieldEditor.setFocus()
                return
        self._phaseFieldError.hide()

        # The structured table takes precedence when it has rows. Both editors
        # are loaded with every saved override, so the one that is written is
        # authoritative (T3-10: removing the last row removes the override).
        # FF-0843: written first, so a refusal (raised here) leaves the field overrides unsaved too.
        if tableEdited and (table or not yamlEdited):
            # the table's rows, saved by the same rule (PerPhaseFieldBCWidget.save's plan)
            self._savePhaseFieldOverrides(table)
        elif yamlEdited:
            self._savePhaseFieldOverrides(yamlData)
        # The override widget persists the model and resets the generator's
        # cached store so the next case generation reflects these edits.
        self._override.save()
        self.accept()


# ------------------------------------------------------- FF-0329 (module tail)
# The YAML editor runs the size-group check the table runs (the rule is the
# command layer's: boundary.phase_fields.refusal); a refused entry keeps the
# dialog open with the reason, as a YAML read error does. Installed at the
# tail so no cited line moves (FF-H712).
_readPhaseFieldOverridesUnchecked = CustomBCDialog._readPhaseFieldOverrides


def _readPhaseFieldOverridesChecked(self) -> dict:
    from foamflow.commands.boundary import phase_fields as _phase_fields
    data = _readPhaseFieldOverridesUnchecked(self)
    try:
        refused = _phase_fields.refusal(data)
    except (AttributeError, TypeError):
        # a block where the check expects a key: value block (distribution: {value: d})
        refused = next(((f, 'distribution') for f, e in data.items()
                        if e.get('type') == 'distributionSizeGroup'), None)
    if refused is not None:
        texts = {'distribution': self.tr('{0}: distributionSizeGroup needs diameter=<d> with a positive '
                                         'diameter in m.'),
                 'index': self.tr("{0}: singleSizeGroup needs index=<i>, the whole-number index "
                                  "of the phase's size group.")}
        raise ValueError(texts[refused[1]].format(refused[0]))
    return data


_readPhaseFieldOverridesChecked.__wrapped__ = _readPhaseFieldOverridesUnchecked
CustomBCDialog._readPhaseFieldOverrides = _readPhaseFieldOverridesChecked


# ------------------------------------------------- BND2 Q5 (owner, 2026-11-19; module tail)
# The YAML editor's refusal is worded in YAML terms (the keys the person
# writes in the editor), in the form "<field> is refused: <reason>; accepted
# when ...". The check is unchanged (boundary.phase_fields.refusal, the
# table's rule).
YAML_REFUSALS = {
    'distribution': '{0} is refused: a distributionSizeGroup entry needs the diameter of its size group in m, '
                    'and it is missing or not a positive number; accepted when the entry has '
                    'distribution: {{value: <d>}} with d a positive number.',
    'index': "{0} is refused: a singleSizeGroup entry needs the index of the phase's size group, and it is "
             'missing or not a whole number; accepted when the entry has index: <i> with i a whole number '
             '(0, 1, 2, ...).',
}


def _readPhaseFieldOverridesYaml(self) -> dict:
    from foamflow.commands.boundary import phase_fields as _phase_fields
    data = _readPhaseFieldOverridesUnchecked(self)
    try:
        refused = _phase_fields.refusal(data)
    except (AttributeError, TypeError):
        # a block where the check expects a key: value block (distribution: {value: d})
        refused = next(((f, 'distribution') for f, e in data.items()
                        if e.get('type') == 'distributionSizeGroup'), None)
    if refused is not None:
        raise ValueError(self.tr(YAML_REFUSALS[refused[1]]).format(refused[0]))
    return data


_readPhaseFieldOverridesYaml.__wrapped__ = _readPhaseFieldOverridesUnchecked
CustomBCDialog._readPhaseFieldOverrides = _readPhaseFieldOverridesYaml


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# One code path: the phase-field overrides (the table's rows or the YAML editor's entries) are saved
# by boundary.phase_fields.set, the operation an API client calls (the same plan, in one
# transaction); its refusal keeps the dialog open with the text under the editor. The former body
# stays for a store the operation does not take (no project open).
_savePhaseFieldOverridesLocal = CustomBCDialog._savePhaseFieldOverrides


def _savePhaseFieldOverridesByOperation(self, data: dict):
    from . import one_operation as _one, one_path
    if not _one.routable():
        return _savePhaseFieldOverridesLocal(self, data)
    one_path.call('boundary.phase_fields.set', {'bcid': int(self._bcid), 'overrides': data})


_savePhaseFieldOverridesByOperation.__wrapped__ = _savePhaseFieldOverridesLocal
CustomBCDialog._savePhaseFieldOverrides = _savePhaseFieldOverridesByOperation
_onAcceptBeforeOperation = CustomBCDialog._onAccept


def _onAcceptShowingRefusal(self):
    from . import one_operation as _one
    try:
        _onAcceptBeforeOperation(self)
    except ValueError as e:
        self._phaseFieldError.setText(_one.say(e))
        self._phaseFieldError.show()


_onAcceptShowingRefusal.__wrapped__ = _onAcceptBeforeOperation
CustomBCDialog._onAccept = _onAcceptShowingRefusal


# ---- NEW-L11-4 (AB1.C2-FIX L11; module tail, FF-H712) -------------------------------------------------------------
# A per-phase override v13 cannot run for want of ph_rgh (prghTotalHydrostaticPressure on a module without it) is
# refused at Save by the operation's own check (boundary.phase_fields.hydrostatic_refusal), before anything is
# written, for the table rows and the YAML entries alike; the dialog stays open with the reason and keeps the input.
_savePhaseFieldOverridesUnrefused = CustomBCDialog._savePhaseFieldOverrides


def _savePhaseFieldOverridesRefusingHydrostatic(self, data: dict):
    from foamflow.commands.boundary import phase_fields as _phase_fields
    refused = _phase_fields.hydrostatic_refusal(data)
    if refused:
        raise ValueError(refused[1])
    from . import one_operation as _one, one_path
    if not _one.routable():
        return _savePhaseFieldOverridesLocal(self, data)
    one_path.call('boundary.phase_fields.set', {'bcid': int(self._bcid), 'overrides': data})


_savePhaseFieldOverridesRefusingHydrostatic.__wrapped__ = _savePhaseFieldOverridesUnrefused
CustomBCDialog._savePhaseFieldOverrides = _savePhaseFieldOverridesRefusingHydrostatic


# ------------------------------------------------------- GW.6 lane B (widget audit bc/27, owner 2026-12-07; module tail)
# Summary line and Field overrides on top; the per-phase table is the primary 'Per-phase field overrides' box,
# with a note that its rows win on save over the raw YAML; the YAML editor moves into a closed
# 'Advanced: raw YAML overrides' section that opens by itself when it holds text; the read / refusal line sits
# under that section (visible whether the section is open or not). Save, load and the operations are unchanged.
_CustomBCDialog_init_before_gw6 = CustomBCDialog.__init__


def _CustomBCDialog_init_gw6(self, parent, bcid, case_root):
    from .bc_layout import AdvancedSection, mutedHint
    _CustomBCDialog_init_before_gw6(self, parent, bcid, case_root)
    layout = self.layout()
    layout.removeWidget(self._phaseFieldGroup)
    layout.removeWidget(self._perPhaseWidget)
    pos = layout.indexOf(self._override) + 1
    self._perPhaseWidget.setTitle(self.tr('Per-phase field overrides'))
    layout.insertWidget(pos, self._perPhaseWidget)
    self._perPhaseNote = mutedHint(self.tr('Rows here take precedence on save over the raw YAML overrides below.'),
                                   self, 'perPhaseNote')
    layout.insertWidget(pos + 1, self._perPhaseNote)
    sec = AdvancedSection(self, 'rawYamlOverridesSection', self.tr('Advanced: raw YAML overrides'))
    self._phaseFieldGroup.setTitle('')
    self._phaseFieldGroup.setFlat(True)
    self._phaseFieldGroup.setStyleSheet('QGroupBox { border: none; margin: 0px; padding: 0px; }')
    sec.addWidget(self._phaseFieldGroup)
    layout.insertWidget(pos + 2, sec)
    self._phaseFieldGroup.layout().removeWidget(self._phaseFieldError)
    self._phaseFieldError.setParent(self)
    layout.insertWidget(pos + 3, self._phaseFieldError)
    self._phaseFieldError.hide()
    self._rawYamlSection = sec
    sec.openIf(bool(self._phaseFieldEditor.toPlainText().strip()))


_CustomBCDialog_init_gw6.__wrapped__ = _CustomBCDialog_init_before_gw6
CustomBCDialog.__init__ = _CustomBCDialog_init_gw6


# ------------------------------------------------------- FF-1119j (R11.17 lane v4, owner YES 2026-12-16; module tail)
# After a save, a multiphaseEuler override whose type reads U / phi / rho by name but names some of them not gets a
# NOTE (boundary.phase_fields.notes_for, the rule the operation answers with): the missing keys and the v13 default
# each falls back to. Not a refusal: the overrides are saved as typed and the dialog closes; the note opens in a
# non-blocking message box over the page.
_savePhaseFieldOverridesBeforeNote = CustomBCDialog._savePhaseFieldOverrides


def _savePhaseFieldOverridesRemembering(self, data: dict):
    _savePhaseFieldOverridesBeforeNote(self, data)
    self._savedPhaseFieldOverrides = dict(data or {})


_savePhaseFieldOverridesRemembering.__wrapped__ = _savePhaseFieldOverridesBeforeNote
CustomBCDialog._savePhaseFieldOverrides = _savePhaseFieldOverridesRemembering
_onAcceptBeforeNote = CustomBCDialog._onAccept


def _onAcceptWithNote(self):
    from PySide6.QtWidgets import QDialog, QMessageBox
    from foamflow.commands.boundary import phase_fields as _phase_fields
    self._savedPhaseFieldOverrides = None
    _onAcceptBeforeNote(self)
    saved = self._savedPhaseFieldOverrides
    if saved is None or self.result() != QDialog.DialogCode.Accepted:
        return
    notes = _phase_fields.notes_for(self._bcid, saved)
    if not notes:
        return
    logger.info('phase-field override notes for boundary %s: %s', self._bcid, notes)
    box = QMessageBox(QMessageBox.Icon.Information, self.tr('Phase-field overrides saved'),
                      '\n\n'.join(notes), QMessageBox.StandardButton.Ok, self.parentWidget())
    box.setObjectName('phaseFieldOverridesNote')
    box.open()
    self._phaseFieldNoteBox = box


_onAcceptWithNote.__wrapped__ = _onAcceptBeforeNote
CustomBCDialog._onAccept = _onAcceptWithNote
