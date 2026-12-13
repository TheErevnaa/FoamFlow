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

            self._ui.nonConformalCyclic: BoundaryType.NON_CONFORMAL_CYCLIC,
            self._ui.wedge:             BoundaryType.WEDGE,
            self._ui.porousJump:        BoundaryType.POROUS_JUMP,
            self._ui.FAN:               BoundaryType.FAN,
        }

        self.setWindowFlags(Qt.WindowType.Popup)

        isCompressible = GeneralDB.isCompressible()
        isEnergyOn = ModelsDB.isEnergyModelOn()
        isMultiphase = ModelsDB.anyMultiphaseRegion()
        isMultiRegion = len(coredb.CoreDB().getRegions()) > 1

        if isCompressible or isMultiphase:
            self._ui.ABLInlet.setVisible(not isMultiphase)  # GG-646: v13 fluid/stackPlume is compressible ABL
            self._ui.freeStream.setVisible(True)  # AB1.C2-FIX2 F1: multiphase too; the case offer below decides (rules)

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
        # shown by the case offer below (T9-W3: rules.offered_boundary_types_now)

        # GG-876: "Mapped" is offered only for a patch whose mesh type is
        # mapped / mappedInternal (open() decides per boundary).
        self._mappedBtn = FlatPushButton(self.tr('Mapped'))
        self._mappedBtn.setObjectName('mappedBtn')
        self._ui.buttonGroup.addButton(self._mappedBtn)
        self._types[self._mappedBtn] = BoundaryType.MAPPED
        self._insertBeforeSpacer(self._mappedBtn)
        self._mappedBtn.setVisible(False)
        # GG-360/GG-439: Supersonic Freestream (v13 supersonicFreestream U),
        # offered with Supersonic Inflow for compressible cases; its schema
        # block and field writers already existed.
        self._supersonicFreestreamBtn = FlatPushButton(self.tr('Supersonic Freestream'))
        self._supersonicFreestreamBtn.setObjectName('supersonicFreestreamBtn')
        self._ui.buttonGroup.addButton(self._supersonicFreestreamBtn)
        self._types[self._supersonicFreestreamBtn] = BoundaryType.SUPERSONIC_FREESTREAM
        self._insertBeforeSpacer(self._supersonicFreestreamBtn)
        # shown by the case offer below (T9-W3: rules.offered_boundary_types_now)

        # FA-RF2-7: Plenum Chamber (v13 plenumPressure, libfiniteVolume;
        # tutorial fluid/helmholtzResonance). It needs a mass flux phi
        # (plenumPressureFvPatchScalarField.C:161-185), so it is offered for a
        # compressible single-phase case; the bc catalogue keeps it out of
        # multiphaseEuler.
        self._plenumBtn = FlatPushButton(self.tr('Plenum Chamber'))
        self._plenumBtn.setObjectName('plenumBtn')
        self._ui.buttonGroup.addButton(self._plenumBtn)
        self._types[self._plenumBtn] = BoundaryType.PLENUM
        self._insertBeforeSpacer(self._plenumBtn)
        # shown by the case offer below (T9-W3: per v13 solver module, the support table)

        # GG-316/GG-317: Wave inlet (v13 libwaves waveVelocity / waveAlpha; the
        # wave train is authored in Multiphase > Wave Conditions, which writes
        # constant/waveProperties). Needs the alpha / p_rgh pair of a free-surface
        # case, so it is not offered for compressible runs.
        self._waveBtn = FlatPushButton(self.tr('Wave'))
        self._waveBtn.setObjectName('waveBtn')
        self._ui.buttonGroup.addButton(self._waveBtn)
        self._types[self._waveBtn] = BoundaryType.WAVE
        self._insertBeforeSpacer(self._waveBtn)
        _showCaseOffer(self)  # T9-W3: every picker type shown iff the case offer has it (one decider)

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
                                     gateable_fields=GATEABLE_FIELDS | {'pointDisplacement'}); entries = _dropMrfPresetsWithoutZone(self, model, entries)  # FA-RL2-4
        except Exception:
            logger.debug('Could not load custom presets for picker', exc_info=True)
            entries = []

        entries = [e for e in entries if e[1] != COMPAT_DISABLED]; self._customHeader.setVisible(bool(entries))  # noqa: E702  FA-A37-2: offer only presets that fit the case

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

    def _bcRegion(self):
        try:
            return BoundaryDB.getBoundaryRegion(int(self._bcid))
        except Exception:
            return ''

    def _isMappedMeshPatch(self) -> bool:
        from foamflow.openfoam.polymesh.mapped_patch import isMappedMeshPatch, meshPatchEntry
        try:
            bcid = int(self._bcid)
            return isMappedMeshPatch(meshPatchEntry(BoundaryDB.getBoundaryRegion(bcid),
                                                    BoundaryDB.getBoundaryName(bcid)))
        except Exception:
            return False

    def open(self, bcid: str, point):
        self._bcid = bcid
        self._mappedBtn.setVisible(self._isMappedMeshPatch())
        # T9-W3: the wave button follows the case offer (_showCaseOffer) and boundary.type.offered per open

        self._populatePresets(geometry=self._boundaryGeometry(),
                              solver_module=self._solverModule(),
                              available_fields=pointMotionCaseFields(
                                  self._caseFields(), self._bcRegion()))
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


_MRF_PATCH_TYPES = ('MRFslip', 'MRFnoSlip')


def _dropMrfPresetsWithoutZone(picker, model, entries):
    """FA-RL2-4: hide presets that set an MRF patch field when the boundary's region
    has no MRF zone; OpenFOAM 13 MRFPatchField::MRFzone stops with
    "There are no MRF zones" (src/finiteVolume/cfdTools/general/MRF/derivedFvPatchFields/MRFPatchField/MRFPatchField.C:73)."""
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.openfoam.boundary_conditions.custom_bc_model import extract_patchfield_type
    from foamflow.openfoam.v13 import wall_bc_availability

    def usesMrf(name):
        bcs = (model.get_preset(name) or {}).get('field_bcs') or {}
        return any(extract_patchfield_type(t) in _MRF_PATCH_TYPES for t in bcs.values())

    if picker._bcid is None or not any(usesMrf(n) for n, _s, _r in entries):
        return entries
    try:
        rname = BoundaryDB.getBoundaryRegion(int(picker._bcid))
        if wall_bc_availability.mrfZoneCount(rname) >= 1:
            return entries
    except Exception:
        return entries
    return [e for e in entries if not usesMrf(e[0])]


def pointMotionCaseFields(fields, region):
    """FA-RL1-12: add pointDisplacement when the region's motion solver reads
    the vector field (displacement*, not the component or velocity solvers;
    OpenFOAM 13 src/motionSolvers/displacement)."""
    if fields is None:
        return None
    try:
        from foamflow.openfoam.v13.point_motion_fields import configured_motion_solver
        configured = configured_motion_solver(region)
    except Exception:
        configured = None
    solver = configured[0] if configured else ''
    if solver.startswith('displacement') and solver != 'displacementComponentLaplacian':
        return list(fields) + ['pointDisplacement']
    return list(fields)


def _showCaseOffer(picker):
    """T9-W3: the constructor shows a picker type iff the case offer has it
    (services/setup_api/rules.offered_boundary_types_now: the case rules and the v13 support table in the
    case's solver module); each open then shows exactly boundary.type.offered for the boundary (below)."""
    from foamflow.services.setup_api import rules
    try:
        offered = set(rules.offered_boundary_types_now())
    except Exception:                                    # noqa: BLE001 - no case: keep the buttons
        logger.debug('the case offer could not answer', exc_info=True)
        return
    for button, bctype in picker._types.items():
        if bctype.value in rules.PICKER_TYPES:
            button.setVisible(bctype.value in offered)


# T9-W2 (one decider): the buttons shown are the types boundary.type.offered offers for this boundary
# (commands/boundary/type_ops.offered_types: the case rules of services/setup_api/rules.py, the mapped and
# FoamMesh constraint-patch rules, and the OpenFOAM v13 support table read through
# commands/boundary/v13_type_support.py). Re-read on every open, after the picker's own per-open rules,
# so a type the operation would refuse is never shown and an offered one is never hidden.
def _BoundaryTypePicker_openOperationOffer(self, bcid: str, point):
    _openBeforeOperationOffer(self, bcid, point)
    from foamflow.commands.boundary import type_ops
    try:
        b = int(self._bcid)
        offered = set(type_ops.offered_types({'bcid': b, 'region': BoundaryDB.getBoundaryRegion(b),
                                               'name': BoundaryDB.getBoundaryName(b)}))
    except Exception:                                    # noqa: BLE001 - no boundary or no case: keep the buttons
        logger.debug('boundary.type.offered could not answer for %r', bcid, exc_info=True)
        return
    changed = False
    for button, bctype in self._types.items():
        show = bctype.value in offered
        if show == button.isHidden():
            button.setVisible(show)
            changed = True
    if changed:
        if self.layout():
            self.layout().activate()
        self.resize(self.sizeHint())


_openBeforeOperationOffer = BoundaryTypePicker.open
_BoundaryTypePicker_openOperationOffer.__wrapped__ = _openBeforeOperationOffer
BoundaryTypePicker.open = _BoundaryTypePicker_openOperationOffer


# ---- FF-P034 (lane C, owner yes 2026-12-02): what Supersonic Inflow is ------------------------------------
# OpenFOAM supersonicFreestream is a far-field condition: it takes the face velocity from the interior tangential
# velocity with a Prandtl-Meyer correction and does not impose UInf, so the interior should start near UInf.
# The button says so (services/setup_api/rules.SUPERSONIC_INFLOW_TOOLTIP). Appended so no cited line moves.
_init_before_ffp034 = BoundaryTypePicker.__init__


def _BoundaryTypePicker_init_ffp034(self, *args, **kwargs):
    _init_before_ffp034(self, *args, **kwargs)
    from foamflow.services.setup_api.rules import SUPERSONIC_INFLOW_TOOLTIP
    self._supersonicInflowBtn.setToolTip(self.tr(SUPERSONIC_INFLOW_TOOLTIP))


_BoundaryTypePicker_init_ffp034.__wrapped__ = _init_before_ffp034
BoundaryTypePicker.__init__ = _BoundaryTypePicker_init_ffp034
