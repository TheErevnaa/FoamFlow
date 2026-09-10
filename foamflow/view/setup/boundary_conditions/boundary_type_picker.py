#!/usr/bin/env python
# -*- coding: utf-8 -*-


import logging

from PySide6.QtWidgets import QWidget, QLabel
from PySide6.QtCore import Qt, Signal

from widgets.flat_push_button import FlatPushButton

from foamflow.app import app
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryType, BoundaryDB
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.openfoam.boundary_conditions.custom_bc_model import (
    picker_presets, COMPAT_DISABLED, COMPAT_WARNING)
from .boundary_type_picker_ui import Ui_BoundaryTypePicker

logger = logging.getLogger(__name__)

BOTTOM_MARGIN = 10


def setListHeight(widget):
    widget.setFixedHeight(
        24 * len([widget.item(row) for row in range(widget.count()) if not widget.item(row).isHidden()]))


class BoundaryTypePicker(QWidget):
    picked = Signal(str, BoundaryType)
    presetPicked = Signal(str, str)     # (bcid, preset_name) — H3
    manageRequested = Signal()          # open "Manage Custom Types" — H3

    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_BoundaryTypePicker()
        self._ui.setupUi(self)

        self._bcid = None
        self._customModel = None        # injectable for tests; else built lazily
        self._presetButtons = []

        self._types = {
            self._ui.velocityInlet:     BoundaryType.VELOCITY_INLET,
            self._ui.flowRateInlet:     BoundaryType.FLOW_RATE_INLET,
            self._ui.pressureInlet:     BoundaryType.PRESSURE_INLET,
            self._ui.intakeFan:         BoundaryType.INTAKE_FAN,
            self._ui.ABLInlet:          BoundaryType.ABL_INLET,
            self._ui.openChannelInlet:  BoundaryType.OPEN_CHANNEL_INLET,
            self._ui.freeStream:        BoundaryType.FREE_STREAM,
            self._ui.flowRateOutlet:    BoundaryType.FLOW_RATE_OUTLET,
            self._ui.pressureOutlet:    BoundaryType.PRESSURE_OUTLET,
            self._ui.exhaustFan:        BoundaryType.EXHAUST_FAN,
            self._ui.openChannelOutlet: BoundaryType.OPEN_CHANNEL_OUTLET,
            self._ui.outflow:           BoundaryType.OUTFLOW,
            self._ui.wall:              BoundaryType.WALL,
            self._ui.thermoCoupledWall: BoundaryType.THERMO_COUPLED_WALL,
            self._ui.symmetry:          BoundaryType.SYMMETRY,
            self._ui.interface_:        BoundaryType.INTERFACE,
            self._ui.empty:             BoundaryType.EMPTY,
            self._ui.cyclic:            BoundaryType.CYCLIC,
            self._ui.cyclicACMI:        BoundaryType.CYCLIC_ACMI,
            self._ui.nonConformalCyclic: BoundaryType.NON_CONFORMAL_CYCLIC,
            self._ui.wedge:             BoundaryType.WEDGE,
            self._ui.porousJump:        BoundaryType.POROUS_JUMP,
            self._ui.FAN:               BoundaryType.FAN,
        }

        self.setWindowFlags(Qt.WindowType.Popup)

        isCompressible = GeneralDB.isCompressible()
        isEnergyOn = ModelsDB.isEnergyModelOn()
        isMultiphase = ModelsDB.isMultiphaseModelOn()
        isMultiRegion = len(coredb.CoreDB().getRegions()) > 1

        if isCompressible or isMultiphase:
            self._ui.ABLInlet.hide()
            self._ui.freeStream.hide()

        if isCompressible or isEnergyOn or not isMultiphase or isMultiRegion:
            self._ui.openChannelInlet.hide()
            self._ui.openChannelOutlet.hide()

        # Removed for OpenFOAM v13: Far-Field Riemann / Subsonic Inlet /
        # Subsonic Outflow / Supersonic Outflow emit characteristic patch types
        # with no Foundation-v13 equivalent (or are niche scope trims).
        #
        # Velocity Outlet: a fixed-velocity outflow (fixedValue U, fixedFluxPressure
        # p, zeroGradient turbulence/alpha). General-purpose; always offered.
        self._velocityOutletBtn = FlatPushButton(self.tr('Velocity Outlet'))
        self._velocityOutletBtn.setObjectName('velocityOutletBtn')
        self._ui.buttonGroup.addButton(self._velocityOutletBtn)
        self._types[self._velocityOutletBtn] = BoundaryType.VELOCITY_OUTLET
        self._insertBeforeSpacer(self._velocityOutletBtn)

        # Supersonic Inflow is re-offered for compressible (density-based) cases:
        # its schema (supersonicInflowType) and U/p/T/turbulence writers exist,
        # and SupersonicInflowDialog is registered in the page's DIALOGS map.
        self._supersonicInflowBtn = FlatPushButton(self.tr('Supersonic Inflow'))
        self._supersonicInflowBtn.setObjectName('supersonicInflowBtn')
        self._ui.buttonGroup.addButton(self._supersonicInflowBtn)
        self._types[self._supersonicInflowBtn] = BoundaryType.SUPERSONIC_INFLOW
        self._insertBeforeSpacer(self._supersonicInflowBtn)
        self._supersonicInflowBtn.setVisible(isCompressible)

        self._buildCustomSection()

        if self.layout():
            self.layout().activate()
        self.resize(self.sizeHint())

        self._connectSignalsSlots()

    # ----------------------------------------------------------- custom types
    def _buildCustomSection(self):
        """Add the (initially empty) Custom Types header + a Manage launcher.

        Eligible Presets are filled in per-boundary at :meth:`open` time, since
        their compatibility depends on the boundary's geometry/solver (D9.D/D11).
        """
        self._customHeader = QLabel(self.tr('Custom Types'))
        self._customHeader.setStyleSheet('font-weight: bold;')
        self._customHeader.hide()
        self._insertBeforeSpacer(self._customHeader)

        self._manageBtn = FlatPushButton(self.tr('Manage Custom Types…'))
        self._manageBtn.setObjectName('manageBtn')
        self._manageBtn.setStyleSheet('text-align:left')
        self._manageBtn.clicked.connect(self._onManage)
        self._insertBeforeSpacer(self._manageBtn)

    def _insertBeforeSpacer(self, widget):
        layout = self._ui.verticalLayout_6
        layout.insertWidget(layout.count() - 1, widget)

    def setCustomModel(self, model):
        """Inject a CustomBCModel (tests); production builds one from the case."""
        self._customModel = model

    def _resolveModel(self):
        if self._customModel is not None:
            return self._customModel
        from foamflow.openfoam.boundary_conditions.custom_bc_model import CustomBCModel
        from foamflow.openfoam.file_system import FileSystem
        return CustomBCModel(FileSystem.caseRoot(), include_library=True)

    def _populatePresets(self, geometry=None, solver_module=None, available_fields=None):
        """Render normal-picker-eligible Presets for the current boundary (H3)."""
        for btn in self._presetButtons:
            self._ui.verticalLayout_6.removeWidget(btn)
            btn.deleteLater()
        self._presetButtons = []

        try:
            from foamflow.openfoam.v13.case_fields import GATEABLE_FIELDS
            model = self._resolveModel()
            entries = picker_presets(model, geometry=geometry,
                                     solver_module=solver_module,
                                     available_fields=available_fields,
                                     gateable_fields=GATEABLE_FIELDS)
        except Exception:
            logger.debug('Could not load custom presets for picker', exc_info=True)
            entries = []

        self._customHeader.setVisible(bool(entries))

        manage_index = self._ui.verticalLayout_6.indexOf(self._manageBtn)
        for name, state, reason in entries:
            label = name + (' ⚠' if state == COMPAT_WARNING else '')
            btn = FlatPushButton(label)
            btn.setObjectName(f'customBcType_{name}')
            btn.setStyleSheet('text-align:left')
            if reason:
                btn.setToolTip(reason)
            if state == COMPAT_DISABLED:
                btn.setEnabled(False)
            else:
                btn.clicked.connect(lambda _=False, n=name: self._onPresetClicked(n))
            self._ui.verticalLayout_6.insertWidget(manage_index, btn)
            manage_index += 1
            self._presetButtons.append(btn)

        return entries

    def _boundaryGeometry(self):
        if self._bcid is None:
            return None
        try:
            return coredb.CoreDB().getValue(
                BoundaryDB.getXPath(int(self._bcid)) + '/geometricalType')
        except Exception:
            return None

    @staticmethod
    def _solverModule():
        try:
            from foamflow.openfoam.solver import findSolver
            cmd = findSolver()
            return getattr(cmd, 'solver_module', None) if cmd else None
        except Exception:
            return None

    @staticmethod
    def _caseFields():
        try:
            from foamflow.openfoam.v13.case_fields import editable_fields
            return editable_fields()
        except Exception:
            return None

    def open(self, bcid: str, point):
        self._bcid = bcid

        self._populatePresets(geometry=self._boundaryGeometry(),
                              solver_module=self._solverModule(),
                              available_fields=self._caseFields())
        if self.layout():
            self.layout().activate()
        self.resize(self.sizeHint())

        screenHeight = app.window.windowHandle().screen().availableSize().height()
        point.setY(min(screenHeight - self.height() - BOTTOM_MARGIN, point.y()))
        self.move(point)

        self.show()

    def _connectSignalsSlots(self):
        self._ui.buttonGroup.buttonClicked.connect(self._typePicked)

    def _typePicked(self, button):
        self.picked.emit(self._bcid, self._types[button])
        self.hide()

    def _onPresetClicked(self, name):
        self.presetPicked.emit(self._bcid, name)
        self.hide()

    def _onManage(self):
        self.manageRequested.emit()
        self.hide()
