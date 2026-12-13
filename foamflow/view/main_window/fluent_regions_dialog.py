#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtCore import Qt, QObject, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QDialog, QLabel, QWidget, QComboBox, QRadioButton, QButtonGroup, QFrame
from PySide6.QtWidgets import QVBoxLayout, QGridLayout

from widgets.async_message_box import AsyncMessageBox
from widgets.flat_push_button import FlatPushButton
from widgets.typed_edit import IdentifierEdit

from foamflow.openfoam.constant.cell_zones_to_regions import CellZonesToRegions

from .fluent_regions_dialog_ui import Ui_FlluentRegionsDialog

removeIcon = QIcon(':/icons/trash-outline.svg')

HEADER_ROW = 0
COLUMN_HEADER_ROW = 0
CELL_ZONE_START_ROW = 1

RESERVED_NAMES = ['region0']

def regionNameProblem(names):
    """The first problem of the region names of the visible columns, or None."""
    seen = set()
    for name in names:
        if not name:
            return 'A region name is empty'
        if name in seen:
            return f'{name} is used for more than one region'
        seen.add(name)
    return None

class RegionHeader(QWidget):
    def __init__(self, index, name, phase):
        super().__init__()

        self._name = IdentifierEdit(name)
        self._name.setObjectName(f'region_{index}_name')
        self._phase = QComboBox()
        self._phase.setObjectName(f'region_{index}_phase')

        self._phase.addItems(['Fluid', 'Solid'])
        if phase == 'solid':
            self._phase.setCurrentText('Solid')

        layout = QVBoxLayout(self)
        layout.addWidget(self._name)
        layout.addWidget(self._phase)

    def name(self):
        return self._name.text().strip()

    def phase(self):
        return 'solid' if self._phase.currentText() == 'Solid' else 'fluid'


class CellZones:
    def __init__(self):
        self._cznames = []
        self._buttonGroups = []

        for i in range(CELL_ZONE_START_ROW):
            self._cznames.append(None)
            self._buttonGroups.append(None)

    def append(self, czname):
        self._cznames.append(czname)
        self._buttonGroups.append(QButtonGroup())

    def addRadio(self, row, radio):
        self._buttonGroups[row].addButton(radio)

    def czname(self, row):
        return self._cznames[row]

    def cznames(self):
        return self._cznames[CELL_ZONE_START_ROW:]

    def rowsRange(self):
        return range(CELL_ZONE_START_ROW, len(self._cznames))


class RegionColumn(QObject):
    removeClicked = Signal(int)

    def __init__(self, index, name, phase, rowCount):
        super().__init__()

        self._index = index
        self._rows = [RegionHeader(index, name, phase)]
        self._hidden = False

        for i in range(CELL_ZONE_START_ROW, rowCount):
            radio = QRadioButton()
            radio.setObjectName(f'regionCellZone_{index}_{i}')
            self._rows.append(radio)

        button = FlatPushButton(removeIcon, '')
        button.setObjectName(f'region_{index}_removeButton')
        button.clicked.connect(lambda: self.removeClicked.emit(self._index))
        self._rows.append(button)

    def header(self):
        return self._rows[0]

    def radio(self, row):
        return self._rows[row]

    def removeButton(self):
        return self._rows[-1]

    def check(self, row):
        self._rows[row].setChecked(True)

    def isChecked(self, row):
        return self._rows[row].isChecked()

    def name(self):
        return None if self._hidden else self.header().name()

    def phase(self):
        return self.header().phase()

    def hide(self):
        for widget in self._rows:
            widget.hide()
            self._hidden = True

    def isHidden(self):
        return self._hidden


def toLinedWidget(widget, alignment=Qt.AlignmentFlag.AlignLeft):
    line = QFrame()
    line.setFrameShape(QFrame.Shape.HLine)

    linedWidget = QWidget()
    layout = QGridLayout(linedWidget)
    layout.setContentsMargins(0, 6, 0, 0)
    layout.addWidget(widget, 0, 0, alignment)
    layout.addWidget(line, 1, 0)

    return linedWidget


class FluentRegionsDialog(QDialog):
    def __init__(self, parent, cellZones):
        super().__init__(parent)
        self._ui = Ui_FlluentRegionsDialog()
        self._ui.setupUi(self)

        # Start with layout index of first cell zone, will be increased as count of cell zones
        self._rowCount = CELL_ZONE_START_ROW
        self._cellZones = CellZones()
        # Add a dummy column to match the index to the layout index.
        self._columns = [RegionColumn(0, None, None, 0)]

        self._table: QGridLayout = self._ui.table.layout()
        self._table.setSpacing(0)
        self._table.setContentsMargins(0, 0, 0, 0)

        self._connectSignalsSlots()

        regions = {'fluid': [], 'solid': []}

        for czname, phase in cellZones.items():
            self._table.addWidget(toLinedWidget(QLabel(czname)), self._rowCount, COLUMN_HEADER_ROW)
            regions[phase].append(self._rowCount)
            self._cellZones.append(czname)
            self._rowCount += 1

        for phase, rows in regions.items():
            column = self._addColumn(phase)
            for r in rows:
                column.check(r)

        self._columns[1].removeButton().hide()

    def _connectSignalsSlots(self):
        self._ui.addRegion.clicked.connect(lambda: self._addColumn())
        self._ui.ok.clicked.connect(self._accept)

    def _addColumn(self, phase='fluid'):
        def nameExists(name):
            for col in self._columns:
                if name == col.name():
                    return True

            return False

        seq = 1
        rname = 'region1'
        while nameExists(rname):
            seq += 1
            rname = f'region{seq}'


        index = self._table.columnCount()
        column = RegionColumn(index, rname, phase, self._rowCount)
        column.removeClicked.connect(self._removeColumn)
        self._columns.append(column)

        self._table.addWidget(column.header(), 0, index)
        for i in range(1, self._rowCount):
            radio = column.radio(i)
            self._table.addWidget(toLinedWidget(radio, Qt.AlignmentFlag.AlignCenter), i, index)
            self._cellZones.addRadio(i, radio)

        self._table.addWidget(column.removeButton(), self._rowCount, index, Qt.AlignmentFlag.AlignCenter)

        return column

    def _removeColumn(self, index):
        target = self._columns[index]
        index -= 1
        while self._columns[index].isHidden():
            index -= 1

        substitute = self._columns[index]
        for i in self._cellZones.rowsRange():
            if target.isChecked(i):
                substitute.check(i)

        target.hide()

    @qasync.asyncSlot()
    async def _accept(self):
        cellZones = {self._cellZones.czname(i): 'fluid' for i in self._cellZones.rowsRange()}
        regions = {}

        problem = regionNameProblem([c.name() for c in self._columns[1:] if not c.isHidden()])
        if problem:
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr(problem))
            return

        for col in self._columns[1:]:
            rname = col.name()
            if rname in RESERVED_NAMES:
                await AsyncMessageBox().information(self, self.tr('Input Error'),
                                                    self.tr('{} is an unavailable region name').format(rname))
                return
        values = self.values()
        try:
            # the zones' phases and the regions with at least one zone (importing.fluent_regions)
            cellZones, regions = importing.fluent_regions(values['cell_zones'], values['regions'])
        except importing.ImportInputError as ex:
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr(str(ex)))
            return

        _fluentRegionsWriteStep(values)  # FF-0462: mesh.import.fluent_regions.write

        self.accept()

    def values(self):
        """The dialog as a plain dict: the cell zones in the file's order and the visible
        columns (name, phase, the zones checked in it), as mesh.import.run takes them."""
        return {'cell_zones': self._cellZones.cznames(),
                'regions': [{'name': col.name(), 'phase': col.phase(),
                             'cell_zones': [self._cellZones.czname(i) for i in self._cellZones.rowsRange()
                                            if col.isChecked(i)]}
                            for col in self._columns[1:] if not col.isHidden()]}


# The region-name rules are the mesh family's (foamflow/commands/mesh/importing.py): this
# dialog's OK and the operation mesh.import.fluent_regions.check refuse with the same sentences.
from foamflow.commands.mesh import importing  # noqa: E402

RESERVED_NAMES = list(importing.RESERVED_REGION_NAMES)
regionNameProblem = importing.region_name_problem


# --------------------------------------------------------------------------- #
# R-MW Q4 (owner decision 2026-11-19): OK of the regions dialog of a waiting import
# calls mesh.import.continue, the operation an API client calls to finish the import:
# it writes constant/cellZonesToRegions and runs the conversion. The dialog's own checks
# and boxes come first, as before. A dialog with no waiting import behind it (the
# window's own import) keeps the former OK (_acceptLocal). EOF override; no line above
# moves.
# --------------------------------------------------------------------------- #
async def _FluentRegionsDialog_accept_routed(self):
    from foamflow.view.main_window import mesh_import_host
    if not mesh_import_host.waitingFor(self.parent(), self):
        return await _ACCEPT_LOCAL_RMW(self)
    problem = regionNameProblem([c.name() for c in self._columns[1:] if not c.isHidden()])
    if problem:
        await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr(problem))
        return
    for col in self._columns[1:]:
        rname = col.name()
        if rname in RESERVED_NAMES:
            await AsyncMessageBox().information(self, self.tr('Input Error'),
                                                self.tr('{} is an unavailable region name').format(rname))
            return
    values = self.values()
    try:
        importing.fluent_regions(values['cell_zones'], values['regions'])
    except importing.ImportInputError as ex:
        await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr(str(ex)))
        return
    from foamflow.commands import CommandError, session
    try:
        session().call('mesh.import.continue', {'fluent_regions': values['regions']})
    except CommandError as exc:
        await AsyncMessageBox().information(self, self.tr('Input Error'), exc.message)
        return
    if self.isVisible():
        self.accept()


_ACCEPT_LOCAL_RMW = getattr(FluentRegionsDialog._accept, '__wrapped__', FluentRegionsDialog._accept)


def _installRMWQ4(cls) -> None:
    # a method rebind (the former OK kept as _acceptLocal), not a store write
    cls._acceptLocal = cls._accept
    cls._accept = cls._FluentRegionsDialog_accept_routed = qasync.asyncSlot()(_FluentRegionsDialog_accept_routed)


_installRMWQ4(FluentRegionsDialog)


# FF-0462 (one code path, 2026-11-20): OK of the dialog of the window's own import (no import waits on
# the host, so mesh.import.continue does not apply) writes constant/cellZonesToRegions through the step
# mesh.import.fluent_regions.write, run as a step of that import. The call line in _accept changed in
# place (FF-H712: no cited line moves).
def _fluentRegionsWriteStep(values):
    from foamflow.commands import CommandError, session
    from foamflow.commands.mesh import window_steps_vf4 as steps
    with steps.window_step():
        try:
            return session().call('mesh.import.fluent_regions.write',
                                  {'cell_zones': list(values['cell_zones']), 'regions': list(values['regions'])})
        except CommandError as err:
            raise (err.cause if getattr(err, 'cause', None) is not None else err) from None


# --------------------------------------------------------------------------- #
# GW.6 widget decision menus/15_fluent_regions (owner-approved 2026-12-07): the same assignment
# matrix with its text added. An instruction line on top and "Add region" on the add button
# (fluent_regions_dialog.ui); row labels "Region name", "Type" and "Cell zone" in the first column;
# each removable region's Delete button moves from under its column into the column header, beside
# the name (the first column still has none). The widgets, objectNames, signals and values are the
# ones built above; the button is only re-parented. EOF override; no line above moves.
# --------------------------------------------------------------------------- #
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy  # noqa: E402

_FluentRegionsDialog_init_before_gw6 = FluentRegionsDialog.__init__
_FluentRegionsDialog_addColumn_before_gw6 = FluentRegionsDialog._addColumn


def _gw6RowHeights():
    """Heights of the header's three rows (name + Delete, type, cell-zone caption)."""
    name = IdentifierEdit('x').sizeHint().height()
    button = FlatPushButton(removeIcon, 'Delete').sizeHint().height()
    return max(name, button), QComboBox().sizeHint().height(), QLabel('x').sizeHint().height()


def _gw6HeaderLayout(layout):
    layout.setContentsMargins(4, 4, 4, 4)
    layout.setSpacing(4)


def _gw6_addColumn(self, phase='fluid'):
    column = _FluentRegionsDialog_addColumn_before_gw6(self, phase)
    header = column.header()
    button = column.removeButton()
    self._table.removeWidget(button)
    button.setText(self.tr('Delete'))
    button.setToolTip(self.tr('Delete this region; its cell zones go to the region on its left'))
    layout = header.layout()
    _gw6HeaderLayout(layout)
    name = header._name
    layout.removeWidget(name)
    nameRow = QHBoxLayout()
    nameRow.setContentsMargins(0, 0, 0, 0)
    nameRow.addWidget(name, 1)
    nameRow.addWidget(button)
    rowName, rowType, rowCaption = _gw6RowHeights()
    holder = QWidget(header)
    holder.setObjectName(f'region_{column._index}_nameRow')
    holder.setFixedHeight(rowName)
    holder.setLayout(nameRow)
    layout.insertWidget(0, holder)
    header._phase.setFixedHeight(rowType)
    caption = QWidget(header)              # lines up with the "Cell zone" caption of the first column
    caption.setFixedHeight(rowCaption)
    layout.addWidget(caption)
    return column


def _gw6_init(self, parent, cellZones):
    _FluentRegionsDialog_init_before_gw6(self, parent, cellZones)
    rowName, rowType, rowCaption = _gw6RowHeights()
    # objectName= keyword: every setObjectName call of this module stays an f-string
    # (tests/test_the_last_four_unproven_obligations.py, FF-H430)
    labels = QWidget(self._ui.table, objectName='regionRowLabels')
    layout = QVBoxLayout(labels)
    _gw6HeaderLayout(layout)
    for text, height, name in ((self.tr('Region name'), rowName, 'regionNameRowLabel'),
                               (self.tr('Type'), rowType, 'regionTypeRowLabel')):
        label = QLabel(text, labels, objectName=name)
        label.setFixedHeight(height)
        layout.addWidget(label)
    caption = self._ui.label                # the empty corner label of the .ui becomes the caption
    self._table.removeWidget(caption)
    caption.setParent(labels)
    caption.setText(self.tr('Cell zone'))
    font = caption.font()
    font.setBold(True)
    caption.setFont(font)
    caption.setFixedHeight(rowCaption)
    layout.addWidget(caption)
    labels.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
    self._table.addWidget(labels, HEADER_ROW, COLUMN_HEADER_ROW, Qt.AlignmentFlag.AlignTop)
    self.adjustSize()


def _installGW6(cls) -> None:
    # a method rebind (the former methods are kept as *_before_gw6), not a store write
    cls.__init__ = _gw6_init
    cls._addColumn = _gw6_addColumn


_installGW6(FluentRegionsDialog)
