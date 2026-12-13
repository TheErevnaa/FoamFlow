#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""FF-0769: the structural constraint of a thermo-coupled wall or region interface of a structural region.

The thermal side of the interface is unchanged (coupledTemperature). OpenFOAM 13 has no mechanical coupling across
a region interface for solidDisplacement, so the structural side is a plain D patch condition: Clamped (fixedValue
0), Traction / pressure (tractionDisplacement) or Free (zero-traction tractionDisplacement, the default there; a
plain wall defaults to Clamped). The group is shown only when the boundary's region runs solidDisplacement.

One code path: it reads boundary.structural.get and writes boundary.structural.set (commands/boundary/
thermo_coupled_wall.py), the operations an API client calls.
"""

from PySide6.QtWidgets import QGroupBox, QFormLayout, QComboBox, QLineEdit, QLabel

CLAMPED, TRACTION, FREE, HYDROSTATIC = 'clamped', 'traction', 'free', 'hydrostatic'
_LABELS = {CLAMPED: 'Clamped (fixed)', TRACTION: 'Traction / pressure', FREE: 'Free (traction-free)',
           HYDROSTATIC: 'Hydrostatic (hydrostaticDisplacement)'}
#: hydrostaticDisplacement reads these with lookup and no default (hydrostaticDisplacementFvPatchVectorField.C:41-46):
#: (key, objectName, label, tooltip, initial text).
HYDROSTATIC_ROWS = (
    ('rho_liquid', 'structuralRhoLiquid', 'Liquid Density (kg/m3)',
     'rhoLiquid: the density of the liquid that loads this surface (kg/m3).', ''),
    ('liquid_surface_pressure', 'structuralLiquidSurfacePressure', 'Liquid Surface Pressure (Pa)',
     'liquidSurfacePressure: the pressure at the liquid surface (Pa).', ''),
    ('liquid_surface_point', 'structuralLiquidSurfacePoint', 'Liquid Surface Point (x y z)',
     'liquidSurfacePoint: a point on the liquid surface "x y z" (m); the load grows with depth below it.', ''),
)
HYDROSTATIC_NOTE = ('Hydrostatic: FoamFlow writes gravity (constant/<region>/g) and a buoyancyForce entry that only '
                    'registers g for this boundary; it adds no force to the displacement equation.')


def add_hydrostatic_rows(owner, form):
    """The three hydrostaticDisplacement inputs and the note, added to ``form``; returns ({key: edit}, note)."""
    edits = {}
    for key, name, label, tip, text in HYDROSTATIC_ROWS:
        edit = QLineEdit(text, owner)
        edit.setObjectName(name)
        edit.setToolTip(owner.tr(tip))
        form.addRow(owner.tr(label), edit)
        edits[key] = edit
    note = QLabel(owner.tr(HYDROSTATIC_NOTE), owner)
    note.setObjectName('structuralHydrostaticNote')
    note.setWordWrap(True)
    form.addRow(note)
    return edits, note


def show_hydrostatic_rows(form, edits, note, shown):
    for edit in edits.values():
        form.setRowVisible(edit, shown)
    form.setRowVisible(note, shown)


def point_text(value) -> str:
    """A stored or answered point (a dict x/y/z, a list or a text) as "x y z"."""
    if isinstance(value, dict):
        return ' '.join(str(value.get(k, '')) for k in ('x', 'y', 'z')).strip()
    if isinstance(value, (list, tuple)):
        return ' '.join(str(v) for v in value)
    return '' if value is None else str(value)
#: The note every structural constraint group shows (owner Q1, PLAN.md section 8).
DEFAULTS_NOTE = ('Default: a plain wall is Clamped; a thermo-coupled wall or region interface is Free '
                 '(traction-free). OpenFOAM 13 does not pass the fluid pressure to the solid.')


def _call(op_id, params):
    from foamflow.commands import session
    return session().call(op_id, params)


def region_is_structural(rname) -> bool:
    """The boundary's region runs solidDisplacement (a single region: the case's structural analysis)."""
    try:
        from foamflow.coredb.structural_db import StructuralDB
        return bool(StructuralDB.isStructuralRegion(rname))
    except Exception:                                    # noqa: BLE001 - no case open: not structural
        return False


class StructuralConstraintGroup(QGroupBox):
    def __init__(self, parent, choices=(CLAMPED, TRACTION, FREE, HYDROSTATIC), default=FREE):
        super().__init__(parent)
        self.setTitle(self.tr('Structural Constraint'))
        self.setObjectName('structuralConstraintGroup')
        self._default = default
        form = QFormLayout(self)
        self._constraint = QComboBox(self)
        self._constraint.setObjectName('structuralConstraint')
        for value in choices:
            self._constraint.addItem(self.tr(_LABELS[value]), value)
        self._constraint.setToolTip(self.tr(
            'The displacement condition of this boundary in the structural (solidDisplacement) region: Clamped fixes '
            'D to zero, Traction / pressure applies a surface load, Free is a traction-free surface, Hydrostatic '
            'applies the pressure of a liquid column (hydrostaticDisplacement).'))
        self._traction = QLineEdit('0 0 0', self)
        self._traction.setObjectName('structuralTraction')
        self._traction.setToolTip(self.tr('Traction vector "x y z" (Pa).'))
        self._pressure = QLineEdit('0', self)
        self._pressure.setObjectName('structuralPressure')
        self._pressure.setToolTip(self.tr('Normal pressure load (Pa).'))
        form.addRow(self.tr('Constraint'), self._constraint)
        form.addRow(self.tr('Traction (x y z)'), self._traction)
        form.addRow(self.tr('Pressure'), self._pressure)
        self._hydrostatic, self._hydrostaticNote = add_hydrostatic_rows(self, form)
        self._note = QLabel(self.tr(DEFAULTS_NOTE), self)
        self._note.setObjectName('structuralConstraintNote')
        self._note.setWordWrap(True)
        form.addRow(self._note)
        self._notices = QLabel(self)
        self._notices.setObjectName('structuralConstraintNotices')
        self._notices.setWordWrap(True)
        form.addRow(self._notices)
        self._notices.hide()
        self._constraint.currentIndexChanged.connect(self._updateRows)
        self.setConstraint(None)

    def _updateRows(self, *_):
        traction = self._constraint.currentData() == TRACTION
        layout = self.layout()
        layout.setRowVisible(self._traction, traction)
        layout.setRowVisible(self._pressure, traction)
        show_hydrostatic_rows(layout, self._hydrostatic, self._hydrostaticNote,
                              self._constraint.currentData() == HYDROSTATIC)

    def setConstraint(self, value):
        index = self._constraint.findData(value or self._default)
        if index < 0:
            index = self._constraint.findData(self._default)
        self._constraint.setCurrentIndex(max(0, index))
        self._updateRows()

    def setNotices(self, notices):
        self._notices.setText('\n'.join(notices or []))
        self._notices.setVisible(bool(notices))

    def loadValues(self, values: dict):
        self.setConstraint(values.get('constraint'))
        if values.get('traction') not in (None, ''):
            self._traction.setText(str(values['traction']))
        if values.get('pressure') not in (None, ''):
            self._pressure.setText(str(values['pressure']))
        for key, edit in self._hydrostatic.items():
            if values.get(key) not in (None, ''):
                edit.setText(point_text(values[key]) if key == 'liquid_surface_point' else str(values[key]))
        self.setNotices(values.get('notices'))
        self._updateRows()

    def values(self) -> dict:
        out = {'constraint': self._constraint.currentData()}
        if out['constraint'] == TRACTION:
            out['traction'] = self._traction.text()
            out['pressure'] = self._pressure.text()
        elif out['constraint'] == HYDROSTATIC:
            out.update({key: edit.text() for key, edit in self._hydrostatic.items()})
        return out

    # ---- the coupled dialogs: boundary.structural.get / .set -------------------------------------------------
    def loadBoundary(self, bcid):
        self.loadValues(_call('boundary.structural.get', {'bcid': int(bcid)}) or {})

    def saveBoundary(self, bcid):
        """boundary.structural.set; a refusal raises the ValueError whose text the dialog's box shows."""
        from . import one_path
        return one_path.call('boundary.structural.set', {'bcid': int(bcid), **self.values()})


def attach_to_coupled_dialog(dialog, layout, bcid, any_mode=False):
    """Add the group to a thermo-coupled wall / interface dialog when boundary.structural.get offers it (the
    boundary's region runs solidDisplacement). any_mode (the interface dialog): also when the operation does not
    offer it only because the stored interface mode is not Region Interface yet; the dialog shows the group once
    Region Interface is picked. group.offeredAtOpen says whether the stored boundary was offered."""
    dialog._structuralGroup = None
    try:
        row = _call('boundary.structural.get', {'bcid': int(bcid)}) or {}
    except Exception:                                    # noqa: BLE001 - no case open / not coupled: no group
        return None
    if not row.get('offered') and not (any_mode and region_is_structural(row.get('region'))):
        return None
    offered = row.get('choices') or (CLAMPED, TRACTION, FREE)
    group = StructuralConstraintGroup(dialog, choices=tuple(c for c in offered if c in _LABELS),
                                      default=row.get('default_constraint') or FREE)
    layout.addWidget(group)
    dialog._structuralGroup = group
    group.offeredAtOpen = bool(row.get('offered'))
    group.loadValues(row)
    return group


# ------------------------------------------------- GW.6 B3 (widget audit out_D2 bc/29-31 + bc/19_wall, owner
# approved 2026-12-07; module tail). One layout for every structural constraint group (the coupled dialogs' group
# and the plain wall's own): the defaults note muted directly under the Constraint combo; Traction as three X / Y / Z
# cells and 'Pa'; Pressure with 'Pa' and a muted hint under it (tractionDisplacement reads both); a 'Liquid column'
# sub-heading over Liquid density (kg/m³), Liquid surface pressure (Pa) and Liquid surface point (X Y Z, m); the
# gravity / buoyancyForce note last, muted. Units sit after the fields. The text editors the save path reads
# (structuralTraction, structuralLiquidSurfacePoint) stay, hidden, and follow the cells both ways, so values(),
# the loads and every objectName are unchanged.
TRACTION_HINT = 'The traction vector and the normal pressure act together: tractionDisplacement reads both.'
_HYDRO_GW6 = {'rho_liquid': ('Liquid density', 'kg/m³'), 'liquid_surface_pressure': ('Liquid surface pressure', 'Pa'),
              'liquid_surface_point': ('Liquid surface point', 'm')}


def _gw6_muted(label):
    from .bc_dialog_base import themedStyle
    from foamflow.view.theming import status_colors
    label.setWordWrap(True)
    themedStyle(label, lambda: f'color: {status_colors.muted()};')
    return label


def xyz_cells(carrier, parent, unit=None):
    """Three X / Y / Z cells for the "x y z" text editor ``carrier`` (kept, hidden, as the value the save reads).

    The cells and the carrier follow each other both ways: a load that sets the carrier fills the cells, an edit
    in a cell rewrites the carrier. Returns the row widget; the cells are ``carrier.objectName() + '_x'`` etc."""
    from PySide6.QtWidgets import QHBoxLayout, QWidget
    row = QWidget(parent)
    row.setObjectName(f'{carrier.objectName()}_row')
    lay = QHBoxLayout(row)
    lay.setContentsMargins(0, 0, 0, 0)
    cells = []
    for axis in 'xyz':
        cell = QLineEdit(row)
        cell.setObjectName(f'{carrier.objectName()}_{axis}')
        cell.setPlaceholderText(axis.upper())
        cell.setToolTip(carrier.toolTip())
        cell.setMinimumWidth(50)
        lay.addWidget(cell, 1)
        cells.append(cell)
    if unit:
        lay.addWidget(QLabel(unit, row))
    carrier.setParent(row)
    carrier.hide()
    busy = [False]

    def toCells(text):
        if busy[0]:
            return
        busy[0] = True
        parts = str(text or '').replace('(', ' ').replace(')', ' ').split()
        if len(parts) != 3:
            parts = [str(text or '').strip(), '', ''] if str(text or '').strip() else ['', '', '']
        for cell, part in zip(cells, parts):
            cell.setText(part)
        busy[0] = False

    def toCarrier(*_):
        if busy[0]:
            return
        busy[0] = True
        carrier.setText(' '.join(c.text().strip() for c in cells).strip())
        busy[0] = False

    for cell in cells:
        cell.textChanged.connect(toCarrier)
    carrier.textChanged.connect(toCells)
    toCells(carrier.text())
    row.cells = cells
    return row


def _unit_row(field, unit, parent):
    from PySide6.QtWidgets import QHBoxLayout, QWidget
    row = QWidget(parent)
    row.setObjectName(f'{field.objectName()}_row')
    lay = QHBoxLayout(row)
    lay.setContentsMargins(0, 0, 0, 0)
    field.setParent(row)
    field.setVisible(True)
    lay.addWidget(field, 1)
    u = QLabel(unit, row)
    u.setObjectName(f'{field.objectName()}_unit')
    lay.addWidget(u)
    return row


def lay_out_structural(group, form, combo, traction, pressure, hydrostatic=None, hydro_note=None, note=None,
                       notices=None):
    """Re-lay ``form`` (the group's QFormLayout) in the approved order; the controls move, none is replaced."""
    while form.rowCount():
        taken = form.takeRow(0)
        lab = taken.labelItem.widget() if taken.labelItem is not None else None
        if lab is not None and lab not in (note, hydro_note, notices):
            lab.hide()
            lab.setParent(None)
            lab.deleteLater()
    form.addRow(group.tr('Constraint'), combo)
    if note is not None:
        form.addRow(_gw6_muted(note))
    trow = xyz_cells(traction, group, 'Pa')
    form.addRow(group.tr('Traction'), trow)
    prow = _unit_row(pressure, 'Pa', group)
    form.addRow(group.tr('Pressure'), prow)
    hint = _gw6_muted(QLabel(group.tr(TRACTION_HINT), group))
    hint.setObjectName('structuralTractionHint')
    form.addRow(hint)
    group._gw6Traction = [trow, prow, hint]
    group._gw6Hydro = []
    if hydrostatic:
        heading = QLabel(group.tr('Liquid column'), group)
        heading.setObjectName('structuralLiquidColumnHeading')
        heading.setStyleSheet('font-weight: bold;')
        form.addRow(heading)
        group._gw6Hydro.append(heading)
        for key, edit in hydrostatic.items():
            label, unit = _HYDRO_GW6.get(key, (key, ''))
            row = xyz_cells(edit, group, unit) if key == 'liquid_surface_point' else _unit_row(edit, unit, group)
            form.addRow(group.tr(label), row)
            group._gw6Hydro.append(row)
        if hydro_note is not None:
            form.addRow(_gw6_muted(hydro_note))
            group._gw6Hydro.append(hydro_note)
    if notices is not None:
        form.addRow(notices)
    for w in (traction, pressure, *(hydrostatic or {}).values()):
        w.setVisible(True)      # a row hidden before the re-lay left its control hidden inside the new cell
    group._gw6Form = form
    return group


def show_structural_rows(group, constraint):
    """Show the Traction rows for Traction / pressure and the Liquid column rows for Hydrostatic only."""
    form = group._gw6Form
    for w in group._gw6Traction:
        form.setRowVisible(w, constraint == TRACTION)
    for w in group._gw6Hydro:
        form.setRowVisible(w, constraint == HYDROSTATIC)


_show_hydrostatic_rows_before_gw6 = show_hydrostatic_rows


def show_hydrostatic_rows(form, edits, note, shown):      # noqa: F811 - the GW.6 layout knows its own rows
    group = form.parentWidget()
    if getattr(group, '_gw6Form', None) is form:
        for w in group._gw6Hydro:
            form.setRowVisible(w, shown)
        return
    _show_hydrostatic_rows_before_gw6(form, edits, note, shown)


_StructuralConstraintGroup_init_before_gw6 = StructuralConstraintGroup.__init__
_StructuralConstraintGroup_updateRows_before_gw6 = StructuralConstraintGroup._updateRows


def _StructuralConstraintGroup_init_gw6(self, parent, *args, **kwargs):
    _StructuralConstraintGroup_init_before_gw6(self, parent, *args, **kwargs)
    lay_out_structural(self, self.layout(), self._constraint, self._traction, self._pressure, self._hydrostatic,
                       self._hydrostaticNote, self._note, self._notices)
    self._updateRows()


def _StructuralConstraintGroup_updateRows_gw6(self, *_):
    if getattr(self, '_gw6Form', None) is None:
        return _StructuralConstraintGroup_updateRows_before_gw6(self)
    show_structural_rows(self, self._constraint.currentData())


_StructuralConstraintGroup_init_gw6.__wrapped__ = _StructuralConstraintGroup_init_before_gw6
StructuralConstraintGroup.__init__ = _StructuralConstraintGroup_init_gw6
StructuralConstraintGroup._updateRows = _StructuralConstraintGroup_updateRows_gw6
