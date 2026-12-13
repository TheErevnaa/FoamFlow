#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Per-region numerics overrides (GG-208, GG-209).

One row per region: its own ddtSchemes default and its own energy relaxation
factor. "Case setting" / an empty factor means the region follows the
case-wide Numerical page, which is what every region did before; such a region
carries no `<numerics>` element at all. See
foamflow/openfoam/system/region_numerics.py for the v13 tutorial shapes
(multiRegion/CHT/reverseBurner: gas Euler, solid steadyState + `e 0.7`).

The rules (rows as opened, OK's checks and writes) are
foamflow/commands/numerics/region_rules.py; the commands
numerics.region_numerics.get / .set call the same functions.
"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QDoubleValidator, QIntValidator
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from foamflow.commands.inputs import _steps
from foamflow.commands.numerics import region_rules as rules
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter


class RegionNumericsDialog(QDialog):
    _DDT_LABELS = rules.DDT_LABELS
    # GG-249: the film region's labels (laplacian `Gauss linear <c>` + snGrad `<c>`).
    _CORRECTION_LABELS = rules.CORRECTION_LABELS

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('regionNumericsDialog')
        self.setWindowTitle(self.tr('Per-Region Numerics'))
        self.resize(640, 300)

        note = QLabel(self.tr(
            'Override the time scheme, the energy relaxation factor and the '
            'non-orthogonal correction of individual regions. "Case setting" and an empty factor follow the '
            'Numerical Conditions page. An Advanced Schemes row for one field '
            'wins over the non-orthogonal correction.'), self)
        note.setWordWrap(True)

        self._validator = QDoubleValidator(0.0, 1.0, 10, self)
        self._validator.setNotation(QDoubleValidator.Notation.StandardNotation)

        self._table = QTableWidget(0, 5, self)
        self._table.setObjectName('regionNumericsTable')
        self._table.setHorizontalHeaderLabels([
            self.tr('Region'), self.tr('Time Scheme (ddt)'), self.tr('Energy Relaxation (h/e)'),
            self.tr('Non-orthogonal Correction'),
            self.tr('Non-orthogonal Correctors')])
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._table.horizontalHeader().setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self._table.verticalHeader().setVisible(False)
        # UI2 UI-B-006: the table is the stretch item and shows a few rows
        self._table.setMinimumHeight(120)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(note)
        layout.addWidget(self._table)
        layout.addWidget(buttons)

        self._rows = {}
        self._nonOrth = {}
        for row in rules.read(coredb.CoreDB()):
            rname = row['region']
            self._addRow(rname, row['ddt'], row['energy_relaxation'], row['sn_grad'])
            self.setNonOrthogonalCorrectors(rname, row['non_orthogonal_correctors'])
        self._sizeColumns()

    def _sizeColumns(self):
        """Each column takes the width of its header or its cell widget (a combo
        box is not measured by ResizeToContents), the last one stretches; the
        dialog never opens smaller than its size hint (UI-B-006, UI-B-035)."""
        from foamflow.view.solution.panel_fit import sizeColumnsToWidgets
        total = sizeColumnsToWidgets(self._table)
        self._table.setWordWrap(True)
        self.layout().activate()
        hint = self.sizeHint()
        self.setMinimumSize(max(hint.width(), min(total + 60, 1100)), hint.height())
        self.resize(max(self.width(), self.minimumWidth()), max(self.height(), self.minimumHeight()))

    def _addRow(self, rname, ddt, relax, correction=''):
        row = self._table.rowCount()
        self._table.insertRow(row)
        item = QTableWidgetItem(rname or self.tr('(single region)'))
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self._table.setItem(row, 0, item)

        combo = QComboBox(self._table)
        combo.setObjectName(f'regionDdt_{rname}')
        for value, label in self._DDT_LABELS.items():
            combo.addItem(self.tr(label), value)
        self._table.setCellWidget(row, 1, combo)

        edit = QLineEdit(self._table)
        edit.setObjectName(f'regionEnergyRelaxation_{rname}')
        edit.setPlaceholderText(self.tr('Case setting'))
        edit.setValidator(self._validator)
        edit.setEnabled(rules.solves_energy(rname))   # FA-A07-9: no energy equation, nothing to relax
        self._table.setCellWidget(row, 2, edit)

        correctionCombo = QComboBox(self._table)
        correctionCombo.setObjectName(f'regionSnGrad_{rname}')
        for value, label in rules.correction_labels(rname).items():
            correctionCombo.addItem(self.tr(label), value)
        correctionCombo.setToolTip(self.tr(rules.FILM_CORRECTION_TIP if rules.is_film_region(rname) else rules.CORRECTION_TIP))
        self._table.setCellWidget(row, 3, correctionCombo)

        # GG-313: this region's nNonOrthogonalCorrectors; empty follows the page.
        nonOrth = QLineEdit(self._table)
        nonOrth.setObjectName(f'regionNonOrthogonalCorrectors_{rname}')
        nonOrth.setPlaceholderText(self.tr('Case setting'))
        nonOrth.setValidator(QIntValidator(nonOrth))     # any whole number: v13 has no bound
        self._table.setCellWidget(row, 4, nonOrth)
        self._nonOrth[rname] = nonOrth

        self._rows[rname] = (combo, edit, correctionCombo)
        self.setRow(rname, ddt, relax)
        self.setCorrection(rname, correction)

    def regionNames(self):
        return list(self._rows)

    def correctionCombo(self, rname):
        return self._rows[rname][2]

    def setNonOrthogonalCorrectors(self, rname, text):
        """Show ``text``; a value OK would refuse (region_rules.non_orth_count) is flagged at
        once with the reason and what to enter (FF-0371), and the flag goes with the next edit."""
        edit = self._nonOrth[rname]
        edit.setText(text or '')
        from foamflow.view.results.workspace.input_feedback import clearInvalid, markInvalid
        clearInvalid(edit)
        if rules.non_orth_count(text) is None:
            markInvalid(edit, self.tr(
                'The stored value "{0}" is not a whole number, so OK refuses it. '
                'Enter a whole number, or clear the box to follow the case setting.').format(text))
            edit.textEdited.connect(lambda _t, e=edit: clearInvalid(e))

    def nonOrthogonalCorrectorsEdit(self, rname):
        return self._nonOrth[rname]

    def setCorrection(self, rname, correction):
        combo = self._rows[rname][2]
        index = combo.findData(correction or '')
        combo.setCurrentIndex(index if index >= 0 else 0)

    def setRow(self, rname, ddt, relax):
        combo, edit, _ = self._rows[rname]
        index = combo.findData(ddt or '')
        combo.setCurrentIndex(index if index >= 0 else 0)
        edit.setText(relax or '')

    def save(self) -> bool:
        """OK: every region's row goes to numerics.region_numerics.set, run by the command session (VF1).
        The operation asks the dialog's checks (region_rules.refusal, in the table's order: an energy
        relaxation factor outside [0, 1], non-orthogonal correctors not a whole number (blank follows
        the case)) with the dialog's texts, then writes every region in one transaction."""
        from foamflow.commands import CommandError, ValidationFailed
        from foamflow.commands.numerics import window_vf1 as route
        if not route.routed():          # no project open: there is no store to save to
            return False
        rows = []
        for rname, (combo, edit, correctionCombo) in self._rows.items():
            row = {'region': rname, 'ddt': combo.currentData() or '', 'energy_relaxation': edit.text(),
                   'non_orthogonal_correctors': self._nonOrth[rname].text()}
            if correctionCombo.isEnabled():   # GW.7 PF-39: every region stores its correction
                row['sn_grad'] = correctionCombo.currentData() or ''
            rows.append(row)
        try:
            saved = route.call('numerics.region_numerics.set', {'rows': rows})
        except ValidationFailed as e:
            refused = e.errors[0] if e.errors else None
            text = refused['message'] if refused is not None and refused['code'] == 'out_of_range' \
                else route.writer_text(e)
            QMessageBox.critical(self, self.tr('Input Error'), text)
            return False
        except CommandError as e:
            QMessageBox.critical(self, self.tr('Input Error'), e.message)
            return False
        warnings = saved.get('warnings') if isinstance(saved, dict) else None
        if warnings:    # saved; the consequence is named
            QMessageBox.warning(self, self.tr('Per-Region Numerics'), NEWLINE.join(warnings))
        return True

    def accept(self):
        if self.save():
            super().accept()


# The helpers live with the rules; these names stay for the callers that use them.
_solvesEnergy = rules.solves_energy
_isFilmRegion = rules.is_film_region
_storedNonOrth = rules.stored_non_orth
_nonOrthCount = rules.non_orth_count

NEWLINE = chr(10)


# ---- GW.6 (widget decision solution/08, 2026-12-07) ------------------------------------------------
# * A column that applies to no region of the case is left out: the film correction column when no
#   region is a film, the energy relaxation column when no region solves energy. The cells still
#   exist and OK sends what it sent before (a hidden column's cells are disabled and OK sends the
#   relaxation text and stores the correction only for the film region, as before).
# * A disabled cell says why in its tooltip (not a film region / no energy equation).
# * The dialog is sized to its visible columns instead of up to 1100 px, so the intro note wraps.
# Not done (v13 wins over the decision): the 'Non-orthogonal Correctors' column stays editable on
# every region: v13 reads nNonOrthogonalCorrectors per region for any region
# (nonOrthogonalSolutionControl.C:47-48), not only for a film. Code added at the module tail so no
# line the register cites moves.
def _RegionNumericsDialog_init_gw6(self, parent=None):
    _RegionNumericsDialog_init_gw6.__wrapped__(self, parent)
    anyFilm = anyEnergy = False
    for rname, (_, edit, correctionCombo) in self._rows.items():
        if correctionCombo.isEnabled():
            anyFilm = True
        else:
            correctionCombo.setToolTip(self.tr(
                'The non-orthogonal correction (laplacian Gauss linear <c>, snGrad <c>) is set for '
                'the film region only; this region is not a film.'))
        if edit.isEnabled():
            anyEnergy = True
        else:
            edit.setToolTip(self.tr('This region solves no energy equation, so there is no energy '
                                    'relaxation factor to set.'))
    self._sizeVisibleColumns({2: not anyEnergy, 3: not anyFilm})


def _RegionNumericsDialog_sizeVisibleColumns(self, hide):
    from foamflow.view.solution.panel_fit import sizeColumnsToWidgets
    for column in hide:
        self._table.setColumnHidden(column, False)
    total = sizeColumnsToWidgets(self._table)       # every column as wide as it asks
    header = self._table.horizontalHeader()
    for column, hidden in hide.items():
        if hidden:
            total -= header.sectionSize(column)
            self._table.setColumnHidden(column, True)
    self.setMinimumSize(0, 0)
    self.layout().activate()
    width = min(max(total + 60, 420), 1100)
    self.setMinimumSize(width, self.sizeHint().height())
    self.resize(width, max(self.height(), self.minimumHeight()))


def _installRegionColumns(cls):
    import functools
    functools.update_wrapper(_RegionNumericsDialog_init_gw6, cls.__init__, assigned=(), updated=())
    cls.__init__ = _RegionNumericsDialog_init_gw6
    cls._sizeVisibleColumns = _RegionNumericsDialog_sizeVisibleColumns


_installRegionColumns(RegionNumericsDialog)
