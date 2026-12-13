#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
from uuid import UUID

import pandas as pd
import qasync
from PySide6.QtCore import QT_TRANSLATE_NOOP
from PySide6.QtWidgets import QWidget, QStackedWidget

from foamflow_core.natural_name_uuid import uuidToNnstr
from foamflow_core.pfloat import PFloat
from widgets.simple_sheet_dialog import SimpleSheetDialog

from foamflow.base.base import TrackedData
from foamflow.base.boundary.wall import WallHeatTransfer
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import WallHeatTransferMode
from foamflow.coredb.project import Project
from foamflow.view.setup.boundary_conditions.wall_heat_transfer_content_ui import Ui_WallHeatTransferContent


_SMOLUCHOWSKI_UNAVAILABLE = QT_TRANSLATE_NOOP(
    'WallHeatTransferContent',
    'The Smoluchowski temperature jump (smoluchowskiJumpT) exists only in the OpenFOAM v13 '
    'shockFluid solver; select a density-based compressible solver to use it.')
_EMISSIVITY_BLOCKS_LAYERS = QT_TRANSLATE_NOOP(
    'WallHeatTransferContent',
    'OpenFOAM v13 externalTemperature cannot combine wall layers with an external emissivity; '
    'set the External Emissivity to 0 to use wall layers.')
_LAYERS_BLOCK_EMISSIVITY = QT_TRANSLATE_NOOP(
    'WallHeatTransferContent',
    'OpenFOAM v13 externalTemperature cannot combine an external emissivity with wall layers; '
    'disable the wall layers to set an emissivity.')


def _smoluchowskiAvailable() -> bool:
    try:
        from foamflow.openfoam.solver import is_density_based
        return is_density_based()
    except Exception:
        return False


class WallHeatTransferContent(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_WallHeatTransferContent()
        self._ui.setupUi(self)

        # Create stacked widget for thermal sub-mode panels
        self._thermalStack = QStackedWidget(self)

        # Index 0: blank page for Adiabatic mode (shows nothing)
        self._adiabaticPage = QWidget()
        self._thermalStack.addWidget(self._adiabaticPage)

        # Reparent the four sub-mode panels from the UI layout into the stack
        self._thermalStack.addWidget(self._ui.constantTemperature)       # index 1
        self._thermalStack.addWidget(self._ui.temperatureDistribution)   # index 2
        self._thermalStack.addWidget(self._ui.constantHeatFlux)          # index 3
        self._thermalStack.addWidget(self._ui.convection)                # index 4

        # Index 5: external coupled (co-simulation) — built programmatically.
        from PySide6.QtWidgets import QFormLayout, QLineEdit, QComboBox
        self._externalCoupledPage = QWidget()
        ecForm = QFormLayout(self._externalCoupledPage)
        self._ecCommsDir = QLineEdit('${FOAM_CASE}/comms')
        self._ecCommsDir.setObjectName('ecCommsDir')
        self._ecFile = QLineEdit('data')
        self._ecFile.setObjectName('ecFile')
        self._ecInitByExternal = QComboBox()
        self._ecInitByExternal.setObjectName('ecInitByExternal')
        self._ecInitByExternal.addItem(self.tr('Yes'), 'true')
        self._ecInitByExternal.addItem(self.tr('No'), 'false')
        self._ecValue = QLineEdit('300')
        self._ecValue.setObjectName('ecValue')
        ecForm.addRow(self.tr('Comms Directory'), self._ecCommsDir)
        ecForm.addRow(self.tr('Data File'), self._ecFile)
        ecForm.addRow(self.tr('Initialise By External'), self._ecInitByExternal)
        ecForm.addRow(self.tr('Seed Temperature [K]'), self._ecValue)
        self._thermalStack.addWidget(self._externalCoupledPage)          # index 5

        # Index 6: GG-007 compressible::thermalBaffle1D (master carries the layer,
        # the neighbour patch only the type and value).
        self._baffleFields = {}
        self._baffleRole = QComboBox()
        self._baffleRole.setObjectName('baffleRole')
        self._baffleRole.addItem(self.tr('Master (carries the layer)'), 'master')
        self._baffleRole.addItem(self.tr('Neighbour (type and value only)'), 'neighbour')
        self._baffleSeed = QLineEdit('300')
        self._baffleSeed.setObjectName('baffleSeed')
        self._bafflePage = QWidget()
        bForm = QFormLayout(self._bafflePage)
        bForm.addRow(self.tr('Role'), self._baffleRole); self._bafflePair = QComboBox(); self._bafflePair.setObjectName('bafflePair'); bForm.addRow(self.tr('Paired Wall'), self._bafflePair)  # noqa: E702  FA-RF3-1: thermalBaffle1D maps to its partner patch (thermalBaffle1DFvPatchScalarField.C:65-72)
        bForm.addRow(self.tr('Initial Temperature [K]'), self._baffleSeed)
        for leaf, label, default in (
                ('thickness', self.tr('Thickness [m]'), '0.005'),
                ('qs', self.tr('Heat Source qs [W/m2]'), '0'),
                ('kappa', self.tr('Conductivity kappa [W/m/K]'), '1'),
                ('Cv', self.tr('Heat Capacity Cv [J/kg/K]'), '10'),
                ('hf', self.tr('Heat of Formation hf [J/kg]'), '0'),
                ('molWeight', self.tr('Molecular Weight [g/mol]'), '20'),
                ('rho', self.tr('Density rho [kg/m3]'), '10')):
            edit = QLineEdit(default)
            edit.setObjectName('baffle_' + leaf)
            self._baffleFields[leaf] = (label, edit)
            bForm.addRow(label, edit)
        self._baffleRole.currentIndexChanged.connect(self._syncBaffleRole)
        self._thermalStack.addWidget(self._bafflePage)                   # index 6
        self._buildProfilePage()                                         # index 7, GAP-V03-21

        # Add the stacked widget to the main vertical layout
        self.layout().addWidget(self._thermalStack)

        self._temperatureDistributionName = None
        self._temperatureDistribution = TrackedData()

        self._connectSignalsSlots()

        # --- Tab order fix ---
        # QStackedWidget reparenting of thermal sub-mode panels breaks
        # the natural tab chain. Ensure the mode combo leads into the
        # most common panel widgets.
        self.setTabOrder(self._ui.mode, self._ui.temperature)
        self.setTabOrder(self._ui.temperature, self._ui.heatFlux)
        self.setTabOrder(self._ui.heatFlux, self._ui.heatTransferCoefficient)
        self.setTabOrder(self._ui.heatTransferCoefficient, self._ui.freeStreamTemperature)

        self._ui.mode.addItem(self.tr('Adiabatic'), WallHeatTransferMode.ADIABATIC)
        self._ui.mode.addItem(self.tr('Constant Temperature'), WallHeatTransferMode.CONSTANT_TEMPERATURE)
        self._ui.mode.addItem(self.tr('Temperature Distribution'), WallHeatTransferMode.TEMPERATURE_DISTRIBUTION)
        self._ui.mode.addItem(self.tr('Constant Heat Flux'), WallHeatTransferMode.CONSTANT_HEAT_FLUX)
        self._ui.mode.addItem(self.tr('Convection and Radiation'), WallHeatTransferMode.CONVECTION)
        self._ui.mode.addItem(self.tr('External Coupled (co-simulation)'), WallHeatTransferMode.EXTERNAL_COUPLED)
        self._ui.mode.addItem(self.tr('Thermal Baffle 1D (thin baffle layer)'), WallHeatTransferMode.THERMAL_BAFFLE_1D)
        self._ui.mode.addItem(self.tr('Temperature Profile along a Direction'), WallHeatTransferMode.TEMPERATURE_PROFILE)
        # Rarefied-gas Smoluchowski temperature jump. The writer (t.py) reads
        # Twall from the sibling <temperature>, so this mode reuses the same
        # Temperature row as Constant Temperature; its accommodation
        # coefficient and gamma live in the wall dialog's Rarefied Gas group.
        self._ui.mode.addItem(self.tr('Smoluchowski Temperature Jump (rarefied gas)'),
                              WallHeatTransferMode.SMOLUCHOWSKI_JUMP)
        # smoluchowskiJumpT exists ONLY in v13's shockFluid module
        # (applications/modules/shockFluid/derivedFvPatchFields); every other
        # solver aborts reading it as an unknown patchField type (FF-P006 F7).
        # The entry stays listed -- a case saved with it must still show it --
        # but cannot be picked, and validate()/the writer refuse it.
        if not _smoluchowskiAvailable():
            item = self._ui.mode.model().item(self._ui.mode.findData(WallHeatTransferMode.SMOLUCHOWSKI_JUMP))
            if item is not None:
                item.setEnabled(False)
                item.setToolTip(_SMOLUCHOWSKI_UNAVAILABLE)

        parent.layout().addWidget(self)

    def data(self):
        mode=self._ui.mode.currentData()

        data = WallHeatTransfer(mode=self._ui.mode.currentData())
        if mode in (WallHeatTransferMode.CONSTANT_TEMPERATURE,
                    WallHeatTransferMode.SMOLUCHOWSKI_JUMP):
            # smoluchowskiJumpT reads Twall from the same <temperature> leaf.
            data.temperature = str(PFloat(self._ui.temperature.text(), self.tr('Temperature')))
        elif mode == WallHeatTransferMode.TEMPERATURE_DISTRIBUTION:
            if self._temperatureDistribution.isNone() and self._temperatureDistributionName.int == 0:
                raise ValueError(self.tr('Edit Temperature Distribution.'))

            if self._temperatureDistribution.isModified():
                data.temperatureDistribution = pd.DataFrame(self._temperatureDistribution.data())
        elif mode == WallHeatTransferMode.CONSTANT_HEAT_FLUX:
            data.heatFlux = str(PFloat(self._ui.heatFlux.text(), self.tr('Temperature')))
        elif mode == WallHeatTransferMode.CONVECTION:
            data.heatTransferCoefficient = str(
                PFloat(self._ui.heatTransferCoefficient.text(), self.tr('Heat Transfer Coefficient')))
            data.freeStreamTemperature = str(
                PFloat(self._ui.freeStreamTemperature.text(), self.tr('Free Stream Temperature')))
            data.externalEmissivity = str(
                PFloat(self._ui.externalEmissivity.text(), self.tr('External Emissivity'), low=0, high=1))
            self._checkEmissivityLayers()
            data.wallLayers = self._ui.wallLayers.data()
        elif mode == WallHeatTransferMode.EXTERNAL_COUPLED:
            data.commsDir = self._ecCommsDir.text().strip() or '${FOAM_CASE}/comms'
            data.couplingFile = self._ecFile.text().strip() or 'data'
            data.initByExternal = self._ecInitByExternal.currentData()
            data.temperature = str(PFloat(self._ecValue.text(), self.tr('Seed Temperature')))
        elif mode == WallHeatTransferMode.THERMAL_BAFFLE_1D:
            data.temperature = str(PFloat(self._baffleSeed.text(), self.tr('Initial Temperature')))
            baffle = {'role': self._baffleRole.currentData()}
            for leaf, (label, edit) in self._baffleFields.items():
                baffle[leaf] = str(PFloat(edit.text(), label))
            data._baffle = baffle; data._bafflePair = self._bafflePair.currentData() or 0  # noqa: E702  FA-RF3-1
        elif mode == WallHeatTransferMode.TEMPERATURE_PROFILE:
            data._profile = self._profileData()

        return data

    def validate(self):
        mode = self._ui.mode.currentData()

        if mode == WallHeatTransferMode.SMOLUCHOWSKI_JUMP and not _smoluchowskiAvailable():
            raise ValueError(self.tr(_SMOLUCHOWSKI_UNAVAILABLE))
        if mode in (WallHeatTransferMode.CONSTANT_TEMPERATURE,
                    WallHeatTransferMode.SMOLUCHOWSKI_JUMP):
            self._ui.temperature.validate(self.tr('Temperature'), low=0)    # FF-0858: as the op's check
        elif mode == WallHeatTransferMode.TEMPERATURE_DISTRIBUTION:
            if (self._temperatureDistribution.isNone()
                    and (self._temperatureDistributionName is None or self._temperatureDistributionName.int == 0)):
                raise ValueError(self.tr('Edit Temperature Distribution.'))
        elif mode == WallHeatTransferMode.CONSTANT_HEAT_FLUX:
            self._ui.heatFlux.validate(self.tr('Heat Flux'))
        elif mode == WallHeatTransferMode.CONVECTION:
            self._ui.heatTransferCoefficient.validate(self.tr('Heat Transfer Coefficient'))
            self._ui.freeStreamTemperature.validate(self.tr('Free Stream Temperature'), low=0)
            self._ui.externalEmissivity.validate(self.tr('External Emissivity'), low=0, high=1)
            self._ui.wallLayers.validate()
            self._checkEmissivityLayers()
        elif mode == WallHeatTransferMode.EXTERNAL_COUPLED:
            PFloat(self._ecValue.text(), self.tr('Seed Temperature'))
        elif mode == WallHeatTransferMode.THERMAL_BAFFLE_1D:
            PFloat(self._baffleSeed.text(), self.tr('Initial Temperature'))
            for label, edit in self._baffleFields.values():
                PFloat(edit.text(), label)
            if not self._bafflePair.currentData(): raise ValueError(self.tr('Choose the paired wall of the thermal baffle.'))  # noqa: E701  FA-RF3-1
        elif mode == WallHeatTransferMode.TEMPERATURE_PROFILE:
            self._profileData()
    def _connectSignalsSlots(self):
        self._ui.mode.currentIndexChanged.connect(self._onModeChanged)
        self._ui.editTemperatureDistribution.clicked.connect(self._onEditTemperatureDistribution)
        self._ui.wallLayers.toggled.connect(self._syncEmissivityLayers)
        self._ui.externalEmissivity.textChanged.connect(self._syncEmissivityLayers)

    def _emissivityIsNonZero(self) -> bool:
        try:
            return float(self._ui.externalEmissivity.text()) > 0
        except (TypeError, ValueError):
            return False

    def _checkEmissivityLayers(self):
        # v13 externalTemperatureFvPatchScalarField.C:200-205 aborts when
        # emissivity is given together with thicknessLayers/kappaLayers
        # (FF-P006 F6).
        if self._emissivityIsNonZero() and self._ui.wallLayers.isChecked():
            raise ValueError(self.tr(_LAYERS_BLOCK_EMISSIVITY))

    def _syncEmissivityLayers(self, *_):
        """Keep the two mutually exclusive controls from both being set.

        Wall layers on -> emissivity disabled; emissivity > 0 -> wall layers
        disabled. When a saved case already has both, both stay enabled so the
        user can clear either one, and validate() says why it cannot be saved.
        """
        layers = self._ui.wallLayers.isChecked()
        emissive = self._emissivityIsNonZero()
        both = layers and emissive
        self._ui.externalEmissivity.setEnabled(both or not layers)
        self._ui.externalEmissivity.setToolTip(
            self.tr(_LAYERS_BLOCK_EMISSIVITY) if layers else '')
        self._ui.wallLayers.setEnabled(both or not emissive)
        self._ui.wallLayers.setToolTip(
            self.tr(_EMISSIVITY_BLOCKS_LAYERS) if emissive and not layers else '')

    def load(self, xpath):
        db = coredb.CoreDB()

        self._setMode(WallHeatTransferMode(db.getValue(xpath + '/type')))
        self._ui.temperature.setText(db.getValue(xpath + '/temperature'))
        self._temperatureDistributionName = UUID(db.getValue(xpath + '/temperatureDistributionName'))
        self._ui.heatFlux.setText(db.getValue(xpath + '/heatFlux'))
        self._ui.heatTransferCoefficient.setText(db.getValue(xpath + '/heatTransferCoefficient'))
        self._ui.freeStreamTemperature.setText(db.getValue(xpath + '/freeStreamTemperature'))
        self._ui.externalEmissivity.setText(db.getValue(xpath + '/externalEmissivity'))
        self._ui.wallLayers.load(xpath + '/wallLayers')
        self._syncEmissivityLayers()

        ecXpath = xpath + '/externalCoupled'
        if db.exists(ecXpath + '/commsDir'):
            self._ecCommsDir.setText(db.getValue(ecXpath + '/commsDir'))
            self._ecFile.setText(db.getValue(ecXpath + '/file'))
            idx = self._ecInitByExternal.findData(db.getValue(ecXpath + '/initByExternal'))
            if idx >= 0:
                self._ecInitByExternal.setCurrentIndex(idx)
        self._ecValue.setText(db.getValue(xpath + '/temperature'))

        self._baffleSeed.setText(db.getValue(xpath + '/temperature'))
        bpath = xpath + '/thermalBaffle1D'
        if db.exists(bpath + '/role'):
            idx = self._baffleRole.findData(db.getValue(bpath + '/role'))
            if idx >= 0:
                self._baffleRole.setCurrentIndex(idx)
            for leaf, (_, edit) in self._baffleFields.items():
                if db.exists(bpath + '/' + leaf):
                    edit.setText(db.getValue(bpath + '/' + leaf))
        self._syncBaffleRole()
        self._loadBafflePair(db, xpath)
        self._loadProfile(db, xpath)

    def _loadBafflePair(self, db, xpath):
        """FA-RF3-1: the other walls of the region, the saved partner selected."""
        import re
        from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
        m = re.search(r'@bcid="(\d+)"', xpath)
        self._bafflePair.clear()
        if not m:
            return
        bcid = int(m.group(1))
        rname = BoundaryDB.getBoundaryRegion(bcid)
        for other, name, ptype in db.getBoundaryConditions(rname):
            if int(other) != bcid and ptype == BoundaryType.WALL.value:
                self._bafflePair.addItem(name, int(other))
        cp = BoundaryDB.getXPath(bcid) + '/coupledBoundary'
        saved = int(db.getValue(cp) or 0) if db.exists(cp) else 0
        idx = self._bafflePair.findData(saved)
        if idx >= 0:
            self._bafflePair.setCurrentIndex(idx)

    def _syncBaffleRole(self, *_):
        master = self._baffleRole.currentData() == 'master'
        for _label, edit in self._baffleFields.values():
            edit.setEnabled(master)

    def _setMode(self, mode):
        self._ui.mode.setCurrentIndex(self._ui.mode.findData(mode))
        self._onModeChanged()

    def _onModeChanged(self):
        mode = self._ui.mode.currentData()
        page_map = {
            WallHeatTransferMode.ADIABATIC: 0,
            WallHeatTransferMode.CONSTANT_TEMPERATURE: 1,
            WallHeatTransferMode.TEMPERATURE_DISTRIBUTION: 2,
            WallHeatTransferMode.CONSTANT_HEAT_FLUX: 3,
            WallHeatTransferMode.CONVECTION: 4,
            WallHeatTransferMode.EXTERNAL_COUPLED: 5,
            # Smoluchowski shows the same Temperature row (its Twall).
            WallHeatTransferMode.SMOLUCHOWSKI_JUMP: 1,
            WallHeatTransferMode.THERMAL_BAFFLE_1D: 6,
            WallHeatTransferMode.TEMPERATURE_PROFILE: 7,
        }
        self._thermalStack.setCurrentIndex(page_map.get(mode, 0))

    @qasync.asyncSlot()
    async def _onEditTemperatureDistribution(self):
        if self._temperatureDistribution.isNone() and self._temperatureDistributionName.int != 0:
            self._temperatureDistribution = TrackedData(
                Project.instance().fileDB().getDataFrame(uuidToNnstr(self._temperatureDistributionName)).values.tolist())

        dialog = SimpleSheetDialog(
            self, self.tr('Temperature Distribution'), ['x', 'y', 'z', 'T'], self._temperatureDistribution.data())
        try:
            self._temperatureDistribution.setData(await dialog.show())
        except asyncio.exceptions.CancelledError:
            return


def pairThermalBaffle(db, bcid, ht):
    """FA-RF3-1: a thermal baffle names its partner wall, and the partner names it back.

    thermalBaffle1D validates a same-region mapped patch pair
    (thermalBaffle1DFvPatchScalarField.C:65-72; mappedPatchBaseBaseTemplates.C:41-51), as
    circuitBoardCooling/system/fluid/createBafflesDict.baffle1D writes: two mappedWall
    patches naming each other, both with the thermalBaffle1D temperature.
    """
    # The rule is the command layer's (commands/boundary/wall_heat_transfer.py, group
    # wall_heat_transfer of boundary.fields, ``pair_steps``), applied in the host dialog's
    # transaction: the boundary names its partner (0 without one); the partner becomes a
    # thermal baffle of the other role and names the boundary back. The owner is the lower
    # patch index whichever role it has, and only the owner's solid is read
    # (thermalBaffle1DFvPatchScalarField.C:165-170, :59-63): the earlier patch of the pair
    # is the master, the one the T writer gives the layer. The partner's block is read from
    # the document, not the region cache (whose keys are the bcid texts).
    from foamflow.commands.boundary import _bsteps, wall_heat_transfer as _wht
    _bsteps.apply_to_db(db, _wht.pair_steps(db, bcid, ht))


def saveHeatTransfer(db, bcid, ht):
    """The wall's heat transfer block updated with the mode's values and put back whole,
    then the document checked, in the host dialog's transaction (the rule:
    commands/boundary/wall_heat_transfer.py ``heat_transfer_steps``; the other modes'
    stored values are kept, as BoundaryService.updateWallHeatTransferInDB kept them).
    """
    from foamflow.commands.boundary import _bsteps, wall_heat_transfer as _wht
    _bsteps.apply_to_db(db, _wht.heat_transfer_steps(db, bcid, ht))


# GAP-V03-21: wall temperature as a profile along a direction (OpenFOAM 13 fixedProfile,
# src/finiteVolume/fields/fvPatchFields/derived/fixedProfile/fixedProfileFvPatchField.C:39-56:
# profile = Function1 of the distance, origin [m], direction non-zero). The profile is a
# (distance, T) table edited in the same sheet dialog as the Temperature Distribution.
def _buildProfilePage(self):
    from PySide6.QtWidgets import QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton
    self._profileRows = []
    self._profilePage = QWidget()
    form = QFormLayout(self._profilePage)
    self._profileOrigin = QLineEdit('0')
    self._profileOrigin.setObjectName('profileOrigin')
    form.addRow(self.tr('Origin (distance offset) [m]'), self._profileOrigin)
    row = QWidget()
    h = QHBoxLayout(row)
    h.setContentsMargins(0, 0, 0, 0)
    self._profileDirection = []
    for axis, default in zip('xyz', ('1', '0', '0')):
        e = QLineEdit(default)
        e.setObjectName('profileDirection' + axis.upper())
        h.addWidget(QLabel(axis))
        h.addWidget(e)
        self._profileDirection.append(e)
    form.addRow(self.tr('Direction'), row)
    self._profileEdit = QPushButton(self.tr('Edit Profile (distance, T)...'))
    self._profileEdit.setObjectName('profileEdit')
    self._profileEdit.clicked.connect(self._onEditProfile)
    form.addRow(self.tr('Temperature Profile'), self._profileEdit)
    form.addRow(QLabel(self.tr('T is interpolated linearly in the distance along the direction, '
                               'measured from the origin.')))
    self._thermalStack.addWidget(self._profilePage)


def _profileData(self):
    """The stored block; ValueError naming what OpenFOAM would refuse."""
    origin = str(PFloat(self._profileOrigin.text(), self.tr('Origin')))
    direction = [str(PFloat(e.text(), self.tr('Direction'))) for e in self._profileDirection]
    if not any(float(c) for c in direction):
        raise ValueError(self.tr('The profile direction must be non-zero.'))
    rows = [(float(d), float(t)) for d, t in self._profileRows]
    if not rows:
        raise ValueError(self.tr('The temperature profile needs at least one row (distance, T).'))
    for i, (d, t) in enumerate(rows):
        if t <= 0:
            raise ValueError(self.tr('Row {0} of the temperature profile: T must be a positive '
                                     'absolute temperature (K).').format(i + 1))
        if i and d <= rows[i - 1][0]:
            raise ValueError(self.tr('Row {0} of the temperature profile: the distances must '
                                     'increase strictly.').format(i + 1))
    return {'origin': origin, 'direction': ' '.join(direction),
            'values': ' '.join(f'{d:g} {t:g}' for d, t in rows)}


def _loadProfile(self, db, xpath):
    p = xpath + '/temperatureProfile'
    if not db.exists(p):
        return
    self._profileOrigin.setText(db.getValue(p + '/origin'))
    for e, axis in zip(self._profileDirection, 'xyz'):
        e.setText(db.getValue(p + '/direction/' + axis))
    flat = (db.getValue(p + '/values') or '').split()
    self._profileRows = [[flat[i], flat[i + 1]] for i in range(0, len(flat) - 1, 2)]


@qasync.asyncSlot()
async def _onEditProfile(self):
    dialog = SimpleSheetDialog(self, self.tr('Temperature Profile'), ['Distance [m]', 'T [K]'],
                               self._profileRows)
    try:
        self._profileRows = await dialog.show()
    except asyncio.exceptions.CancelledError:
        return


WallHeatTransferContent._buildProfilePage = _buildProfilePage
WallHeatTransferContent._profileData = _profileData
WallHeatTransferContent._loadProfile = _loadProfile
WallHeatTransferContent._onEditProfile = _onEditProfile

# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# A number-conversion refusal names the field, says why and what to enter, as the operation answers
# it (commands/boundary/numbers.py): this module's checks use the family's PFloat (range texts unchanged).
from foamflow.commands.boundary.numbers import PFloat  # noqa: E402,F811


# ------------------------------------------------- GW.6 B3 (widget audit out_D2 bc/19_wall + DF-15, owner approved
# 2026-12-07; module tail). (1) The mode's fields sit directly under Mode: the pages that are not shown are left
# out of the stack's size (QStackedLayout sizes to its largest page, which left a blank band under Adiabatic).
# (2) Units as plain text glyphs (W/m², W/(m²·K)). (3) DF-15: q, h and Ta start empty, show the tutorial value as a
# placeholder only, and an empty one is refused only for the mode that reads it, with the v13 reason and what to
# enter (the operation's own rule: commands/boundary/wall_heat_transfer.blank_refusal).
def _gw6FitStack(self):
    from PySide6.QtWidgets import QSizePolicy
    stack = self._thermalStack
    current = stack.currentIndex()
    for i in range(stack.count()):
        page = stack.widget(i)
        policy = QSizePolicy.Policy.Preferred if i == current else QSizePolicy.Policy.Ignored
        page.setSizePolicy(policy, policy)
    stack.updateGeometry()
    self.updateGeometry()


_onModeChanged_before_gw6 = WallHeatTransferContent._onModeChanged


def _onModeChanged_gw6(self):
    _onModeChanged_before_gw6(self)
    _gw6FitStack(self)


_WallHeatTransferContent_init_before_gw6 = WallHeatTransferContent.__init__


def _WallHeatTransferContent_init_gw6(self, parent):
    _WallHeatTransferContent_init_before_gw6(self, parent)
    from foamflow.commands.boundary.wall_heat_transfer import PLACEHOLDERS
    ui = self._ui
    ui.label_2.setText(self.tr('Heat Flux (W/m²)'))
    ui.label_3.setText(self.tr('Heat Transfer Coefficient (W/(m²·K))'))
    for edit, key in ((ui.heatFlux, 'heat_flux'), (ui.heatTransferCoefficient, 'heat_transfer_coefficient'),
                      (ui.freeStreamTemperature, 'free_stream_temperature')):
        edit.setPlaceholderText(self.tr('e.g. {0} (tutorial value)').format(PLACEHOLDERS[key]))
    _gw6FitStack(self)


def _validate_gw6(self):
    from foamflow.commands.boundary import wall_heat_transfer as _wht
    mode = self._ui.mode.currentData()
    got = _wht.blank_refusal({'mode': getattr(mode, 'value', mode), 'temperature': self._ui.temperature.text(), 'heat_flux': self._ui.heatFlux.text(),
                              'heat_transfer_coefficient': self._ui.heatTransferCoefficient.text(),
                              'free_stream_temperature': self._ui.freeStreamTemperature.text()},
                             {'heat_flux': self.tr('Heat Flux'),
                              'heat_transfer_coefficient': self.tr('Heat Transfer Coefficient'),
                              'free_stream_temperature': self.tr('Free Stream Temperature')})
    if got:
        raise ValueError(got[2])
    return _validate_before_gw6(self)


_validate_before_gw6 = WallHeatTransferContent.validate
_WallHeatTransferContent_init_gw6.__wrapped__ = _WallHeatTransferContent_init_before_gw6
WallHeatTransferContent.__init__ = _WallHeatTransferContent_init_gw6
WallHeatTransferContent._onModeChanged = _onModeChanged_gw6
WallHeatTransferContent.validate = _validate_gw6


# ------------------------------------------------- GW.6 NEW-DF-X1 / NEW-DF-X2 (owner yes 2026-12-07; module tail)
# X1: the wall temperature starts empty with 'e.g. 300' as a placeholder only; Save refuses it empty in the
# fixed-temperature mode, with the v13 reason and what to enter. X2: with the wall layers on (convection), an empty
# layer is refused the same way. Both through the operation's own rule (commands/boundary/wall_heat_transfer.
# blank_refusal), so person and API are refused alike.
def _WallHeatTransferContent_init_x1(self, parent):
    _WallHeatTransferContent_init_before_x1(self, parent)
    from foamflow.commands.boundary.wall_heat_transfer import PLACEHOLDERS
    self._ui.temperature.setPlaceholderText(self.tr('e.g. {0}').format(PLACEHOLDERS['temperature']))


def _validate_x1(self):
    from foamflow.commands.boundary import wall_heat_transfer as _wht
    mode = self._ui.mode.currentData()
    layers = self._ui.wallLayers
    on = bool(layers.isChecked())
    ui = self._ui
    got = _wht.blank_refusal({'mode': getattr(mode, 'value', mode), 'temperature': ui.temperature.text(),
                              'heat_flux': ui.heatFlux.text(),
                              'heat_transfer_coefficient': ui.heatTransferCoefficient.text(),
                              'free_stream_temperature': ui.freeStreamTemperature.text(),
                              'wall_layers_on': on, 'wall_layers': layers.rows() if on else None},
                             {'temperature': self.tr('Temperature'), 'heat_flux': self.tr('Heat Flux'),
                              'heat_transfer_coefficient': self.tr('Heat Transfer Coefficient'),
                              'free_stream_temperature': self.tr('Free Stream Temperature'), **layers.labels()})
    if got:
        raise ValueError(got[2])
    return _validate_before_x1(self)


_WallHeatTransferContent_init_before_x1 = WallHeatTransferContent.__init__
_validate_before_x1 = WallHeatTransferContent.validate
_WallHeatTransferContent_init_x1.__wrapped__ = _WallHeatTransferContent_init_before_x1
_validate_x1.__wrapped__ = _validate_before_x1
WallHeatTransferContent.__init__ = _WallHeatTransferContent_init_x1
WallHeatTransferContent.validate = _validate_x1
