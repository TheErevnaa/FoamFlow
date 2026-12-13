#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
from PySide6.QtGui import QColor, QBrush
from PySide6.QtWidgets import QDialog, QHeaderView, QTableWidgetItem
import qasync

from foamflow.base.material.database import materialsBase
from foamflow.base.material.material import DensitySpecification, MaterialType, Phase, SpecificHeatSpecification, TransportSpecification
from foamflow.coredb.material_db import MaterialDB
from foamflow.view.setup.materials.thermos_dialog_ui import Ui_ThermosDialog
from foamflow.view.setup.models.themed_style import themedStyle
from foamflow.view.theming import status_colors, themeManager


def _headerStyle() -> str:
    # bg.elevated2 is the raised-surface token; before the theme is loaded (tests) use bg.elevated
    raised = status_colors.token('bg.elevated2' if themeManager.tokens() else 'bg.elevated')
    border = status_colors.token('border')
    return f"""
        QHeaderView::section {{
            background-color: {raised};
            color: {status_colors.primary()};
            border: 1px solid {border};
            padding: 4px;
            font-weight: bold;
        }}
        QHeaderView::section:horizontal {{
            border-bottom: 2px solid {border};
        }}
        QHeaderView::section:vertical {{
            border-right: 2px solid {border};
        }}
    """


class ThermosDialog(QDialog):
    def __init__(self, mtype: MaterialType, phase:Phase, highlights: tuple[DensitySpecification, SpecificHeatSpecification, TransportSpecification], parent):
        super().__init__(parent)

        self._ui = Ui_ThermosDialog()
        self._ui.setupUi(self)

        self._selected_row = -1
        self._highlighted = []

        headers = ["Density", "Specific Heat", "Transport"]

        if phase == Phase.SOLID:
            thermoType = 'heSolidThermo'
        else:
            thermoType = _premixedThermoType(phase) or 'heRhoThermo'

        self._thermos = []
        thermos = materialsBase.getThermos()
        for thermo in thermos:
            if thermo[0] != thermoType:
                continue

            if thermo[1] != mtype:
                continue

            if thermo[2] not in MaterialDB.availableDensitySpec(mtype, phase):
                continue

            if thermo[3] not in MaterialDB.availableSpecificHeatSpecs(mtype, phase):
                continue

            if thermo[4] not in MaterialDB.availableTransportSpecs(mtype, phase):
                continue

            self._thermos.append((thermo[2], thermo[3], thermo[4]))


        self._ui.thermosTable.setColumnCount(len(headers))
        self._ui.thermosTable.setRowCount(len(self._thermos))

        self._ui.thermosTable.setHorizontalHeaderLabels(headers)
        self._ui.thermosTable.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

        # Excel-like header styling, from the theme tokens (re-applied on a theme switch)
        themedStyle(self, _headerStyle)

        for rowIndex, thermo in enumerate(self._thermos):
            item = QTableWidgetItem(MaterialDB.densitySpecToText(thermo[0]))
            self._ui.thermosTable.setItem(rowIndex, 0, item)
            if thermo[0] == highlights[0]:
                self._highlighted.append(item)

            item = QTableWidgetItem(MaterialDB.specificHeatSpecToText(thermo[1]))
            self._ui.thermosTable.setItem(rowIndex, 1, item)
            if thermo[1] == highlights[1]:
                self._highlighted.append(item)

            item = QTableWidgetItem(MaterialDB.transportSpecToText(thermo[2]))
            self._ui.thermosTable.setItem(rowIndex, 2, item)
            if thermo[2] == highlights[2]:
                self._highlighted.append(item)
        self._paintHighlights()
        themeManager.themeChanged.connect(self._paintHighlights)

        loop = asyncio.get_running_loop()
        self._future = loop.create_future()

        self._connectSignalsSlots()

    def _paintHighlights(self, *_args):
        """Current selection cells: a tint of the warning colour (status.warning)."""
        tint = QColor(status_colors.warning())
        tint.setAlpha(70)
        for item in self._highlighted:
            item.setBackground(QBrush(tint))

    def _connectSignalsSlots(self):
        self._ui.thermosTable.itemClicked.connect(self._onRowClicked)
        self._ui.Ok.setEnabled(False)   # FA-A30-9: nothing to accept until a row is picked
        self._ui.Ok.clicked.connect(self._okClicked)
        self._ui.Cancel.clicked.connect(self._cancelClicked)

    def show(self) -> asyncio.Future:

        super().show()

        return self._future

    def _onRowClicked(self, item):
        self._selected_row = item.row()
        self._ui.Ok.setEnabled(True)

    @qasync.asyncSlot()
    async def _okClicked(self):
        if not self._future.done() and self._selected_row >= 0:
            thermo = self._thermos[self._selected_row]
            self._future.set_result((thermo[0], thermo[1], thermo[2]))

        self.close()

    def _cancelClicked(self):
        if not self._future.cancelled():
            self._future.cancel()

        self.close()

    def closeEvent(self, event):
        if not self._future.done():
            self._future.cancel()

        event.accept()


def _premixedThermoType(phase):
    from foamflow.openfoam.constant.thermophysical_properties import (
        premixedSelectorThermoType)
    return premixedSelectorThermoType(phase)


async def thermosAdmitted(parent, mtype: MaterialType, phase: Phase,
                          density, specificHeat, transport,
                          mixtureModel=None) -> bool:
    """Is this selection in the vocabulary of the table the case will be
    written under?  Says why when it is not (FF-0128).

    `mixtureModel` is FF-0089's multicomponent transport-averaging model,
    passed through to `validateThermos` on both paths; None asks about the
    model the writer would default to.

    Outside a premixed case this is the question the dialogs always asked.
    In one, a fluid material is written under heheuPsiThermo, and a
    combination heRhoThermo admits is no evidence about that table (FF-0088):
    the verdict is `validateThermos` with that `thermoType`, on the
    specifications the writer will emit, and
    `describeUnsupportedSpecifications` names the selector at fault.
    """
    from foamflow.openfoam.constant.thermophysical_properties import (
        premixedEmittedSpecifications)
    from widgets.async_message_box import AsyncMessageBox

    thermoType = _premixedThermoType(phase)
    if thermoType is None:
        return materialsBase.validateThermos(
            mtype, phase, density, specificHeat, transport,
            mixtureModel=mixtureModel)

    density, transport = premixedEmittedSpecifications(
        phase, density, transport)
    if materialsBase.validateThermos(mtype, phase, density, specificHeat,
                                     transport, thermoType,
                                     mixtureModel=mixtureModel):
        return True

    reasons = materialsBase.describeUnsupportedSpecifications(
        thermoType, mtype, density, specificHeat, transport)
    await AsyncMessageBox().information(
        parent, parent.tr('Premixed Combustion'),
        parent.tr('Premixed combustion (XiFluid) writes this material under '
                  '{0}, and the selection is not one it can hold. ').format(thermoType)
        + ' '.join(reasons)
        + parent.tr(' Choose a compatible combination from the list that '
                    'follows.'))
    return False


# FF-0793 (appended so no cited line moves, FF-H712; the Material and Mixture dialogs import this
# name after the module has loaded, so they get this one): a constant-density gas of a compressible
# case is judged as the perfectGas the writer emits (thermophysical_properties.emittedDensitySpecification).
_thermosAdmitted_before_ff0793 = thermosAdmitted


async def thermosAdmitted(parent, mtype: MaterialType, phase: Phase,  # noqa: F811
                          density, specificHeat, transport,
                          mixtureModel=None) -> bool:
    from foamflow.openfoam.constant.thermophysical_properties import emittedDensitySpecification
    return await _thermosAdmitted_before_ff0793(parent, mtype, phase, emittedDensitySpecification(phase, density),
                                                specificHeat, transport, mixtureModel=mixtureModel)
