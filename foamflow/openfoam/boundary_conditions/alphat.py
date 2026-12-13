#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode, WallHeatTransferMode, ShearCondition
from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB, TurbulenceModel
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition; from foamflow.openfoam.boundary_conditions import gbcs_thermal  # noqa: E702


class Alphat(BoundaryCondition):
    DIMENSIONS = '[1 -1 -1  0 0 0 0]'

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'alphat')

        self._initialValue = region.initialAlphat

    def build0(self):
        if TurbulenceModelsDB.getModel() == TurbulenceModel.LAMINAR:
            return None

        if self._region.isFluid():
            self._data = {
                'dimensions': self.DIMENSIONS,
                'internalField': ('uniform', self._initialValue),
                'boundaryField': self._constructBoundaryField()
            }

        return self

    def _constructBoundaryField(self):
        field = {}

        for bcid, name, type_ in self._region.boundaries:
            xpath = BoundaryDB.getXPath(bcid)

            field[name] = {
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructCalculated()),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructCalculated()),
                BoundaryType.FLOW_RATE_OUTLET.value:     (lambda: self._constructCalculated()), BoundaryType.VELOCITY_OUTLET.value: (lambda: self._constructCalculated()), BoundaryType.WAVE.value: (lambda: self._constructCalculated()),  # FA-A05-4
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructCalculated()), BoundaryType.PLENUM.value:      (lambda: self._constructCalculated()),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructPressureOutletAlphat(xpath)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructCalculated()),
                BoundaryType.EXHAUST_FAN.value:          (lambda: self._constructCalculated()),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructCalculated()),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructCalculated()),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructCalculated()),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructZeroGradient()),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructCalculated()),


                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructCalculated()),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructCalculated()),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructCalculated()),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructCalculated()),
                BoundaryType.WALL.value:                (lambda: self._constructWallAlphat(xpath)),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructThermoCoupledWallAlphat(xpath)),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceAlphat(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),

                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.NON_CONFORMAL_ERROR.value: (lambda: {'type': 'nonConformalError'}),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructCompressibleAlphatWallFunction(self):
        return {
            'type': 'compressible::alphatWallFunction',
            'Prt': TurbulenceModelsDB.getWallPrandtlNumber(),
            'value': self._initialValueByTime()
        }

    def _constructCompressibleAlphatJayatillekeWallFunction(self):
        return {
            'type': 'compressible::alphatJayatillekeWallFunction',
            'Prt': TurbulenceModelsDB.getWallPrandtlNumber(),
            'value': self._initialValueByTime()
        }

    def _constructThermoCoupledWallAlphat(self, xpath):
        # GG-010: a CHT interface takes the same per-wall thermal wall-function
        # choice as a wall (wall/turbulence/thermalWallFunction). v13's CHT
        # tutorials (coolingSphere, reverseBurner, circuitBoardCooling) write
        # the plain compressible::alphatWallFunction there; the default stays
        # Jayatilleke so existing projects write what they wrote before.
        leaf = xpath + '/wall/turbulence/thermalWallFunction'
        unmodelled = self._coupledWallAlphatNotWallModelled(xpath)  # SP-004
        if unmodelled is not None:
            return unmodelled
        if xpath and self._db.exists(leaf) and self._db.getValue(leaf) == 'standard':
            return self._constructCompressibleAlphatWallFunction()
        return self._constructCompressibleAlphatJayatillekeWallFunction()

    def _constructPressureOutletAlphat(self, xpath):
        if self._db.getValue(xpath + '/pressureOutlet/calculatedBackflow') == 'true':
            return self._constructCalculated()
        else:
            return self._constructZeroGradient()

    def _constructWallAlphat(self, xpath):
        if self._wallTurbulenceExtrapolated(xpath):
            return self._constructZeroGradient()
        # A granular (kineticTheory) phase has no thermal wall function either —
        # v13 writes "calculated" on alphat.<granular phase> walls (LBend).
        if self._isGranularPhase():
            return self._constructCalculated()
        # A frictionless (slip) wall has no thermal wall function — alphat is
        # solver-calculated there, matching the slip/free-stream convention.
        if (self._db.getValue(xpath + '/wall/velocity/shearCondition') == ShearCondition.SLIP.value
                and not self._slipWallKeepsWallFunction(xpath)):
            if self._slipWallMirrorsTurbulence(xpath):
                return self._constructSlip()
            return self._constructCalculated()
        # PF-23: an atmospheric rough wall (nut nutkAtmRoughWallFunction) keeps the heat transfer and the thermal
        # wall function of any wall: v13 fluid/stackPlume/0 wall has T zeroGradient and alphat
        # compressible::alphatWallFunction.
        # An explicit per-wall wall-function choice governs the THERMAL wall
        # treatment too, not just nut. v13 uses the plain
        # compressible::alphatWallFunction in 30 of its 35 alphat tutorials
        # — including fixed-temperature walls (hotRadiationRoom's `box` is
        # T=500 yet still plain) — so "non-adiabatic implies Jayatilleke"
        # is not the convention. The default is left untouched; selecting
        # the standard wall function opts a wall into the common form.
        # The THERMAL choice wins when it is stated: nut and alphat forms
        # are picked independently across the corpus, so deriving one from
        # the other could only ever be right by coincidence.
        _twf = (self._db.getValue(xpath + '/wall/turbulence/thermalWallFunction')
                if xpath and self._db.exists(
                    xpath + '/wall/turbulence/thermalWallFunction')
                else 'auto')
        if _twf == 'boiling' and gbcs_thermal.multiphase_euler(self._region.rname):  # FA-RF3-3: multiphaseEuler library only
            # BFS-008: multiphaseEuler wall boiling (wallBoilingIATE alphat.liquid)
            return {
                'type': 'alphatBoilingWallFunction',
                'libs': ['"libmultiphaseEulerFvModels.so"'],
                'value': self._initialValueByTime()
            }
        if _twf == 'standard':
            return self._constructCompressibleAlphatWallFunction()
        if _twf == 'jayatilleke':
            return self._constructCompressibleAlphatJayatillekeWallFunction()
        _wf = (self._db.getValue(xpath + '/wall/turbulence/wallFunction')
               if xpath and self._db.exists(xpath + '/wall/turbulence/wallFunction')
               else 'auto')
        if _wf in ('standard', 'nutk', 'wallFunction'):
            return self._constructCompressibleAlphatWallFunction()
        # ...and the reverse choice. Both forms are registered in OpenFOAM
        # 13 (verified in the sources) and the corpus uses both — 92
        # patches take the plain form, 14 take Jayatilleke — so which one
        # applies is a per-wall MODELLING choice, not a default. Without
        # this, a wall that needs the Jayatilleke P-function could only get
        # it by accident, via the adiabatic test below.
        if _wf in ('jayatilleke', 'alphatJayatilleke',
                   'JayatillekeWallFunction'):
            return self._constructCompressibleAlphatJayatillekeWallFunction()
        # The plain form is the default, whatever the heat transfer. This
        # used to read "adiabatic => plain, anything else => Jayatilleke",
        # which the comment above already said was not the convention and
        # which the corpus contradicts outright: of the wall patches whose T
        # is a fixed value, 23 take the plain alphatWallFunction and 4 take
        # Jayatilleke (iglooWithFridges, hotRoom, hotRadiationRoom). kivaTest
        # is one of the 23 and its three engine walls were a P0.
        # Jayatilleke is reached by asking for it — the Thermal Wall Function
        # control above — not by having a non-adiabatic wall.
        return self._constructCompressibleAlphatWallFunction()

    def _constructInterfaceAlphat(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return _regionInterfaceAlphat(self, xpath)  # PF-24
        else:
            return self._constructCyclicAMI()

    def _coupledWallAlphatNotWallModelled(self, xpath):
        """SP-004: the coupled-wall alphat when nut there is NOT a wall function.

        nut.py writes a thermoCoupledWall through _constructWallFunctionByModel,
        which under LES leaves nut zeroGradient unless the wall names a wall
        function. v13's alphatJayatillekeWallFunction casts nut to
        nutWallFunction (alphatJayatillekeWallFunctionFvPatchScalarField.C:162-163,
        nutWallFunctionFvPatchScalarField::nutw), so it dies on that patch; the
        plain compressible::alphatWallFunction only reads turbModel.nut(patchi)
        (alphatWallFunctionFvPatchScalarField.C:109) and runs. Returns None when
        nut is wall-modelled, so the thermal wall-function choice applies.
        """
        if self._wallTurbulenceExtrapolated(xpath):
            return self._constructZeroGradient()
        if TurbulenceModelsDB.getModel() != TurbulenceModel.LES or self._isPhaseQualified():
            return None
        from foamflow.openfoam.boundary_conditions.nut import Nut
        nutType = Nut(self._region, self._time, self._processorNo)._constructWallFunctionByModel(xpath).get('type')
        if nutType == 'zeroGradient':
            return self._constructCompressibleAlphatWallFunction()
        return None

# FF-0894 (module tail, so cited lines above keep their numbers): compressible::alphatJayatillekeWallFunction
# casts nut to nutWallFunction (alphatJayatillekeWallFunctionFvPatchScalarField.C:162-163 ->
# nutWallFunctionFvPatchScalarField::nutw, a refCast at nutWallFunctionFvPatchScalarField.C:129-133) and stops the
# run when nut on the patch is zeroGradient, calculated or slip: an LES `auto` wall or region interface
# (nut.py _constructWallFunctionByModel), an extrapolated / forceZeroGradientTurbulence / slip wall
# (nut.py _constructWallNut). There the plain compressible::alphatWallFunction is written: it only reads
# turbModel.nut(patchi) (alphatWallFunctionFvPatchScalarField.C:109), as SP-004 already does on a
# thermo-coupled wall.
from foamflow.openfoam.boundary_conditions import wall_function_guard as _wfg  # noqa: E402

_JAYATILLEKE = 'compressible::alphatJayatillekeWallFunction'
_constructWallAlphatUnchecked = Alphat._constructWallAlphat
_constructInterfaceAlphatUnchecked = Alphat._constructInterfaceAlphat


def _plainWhenNutNotWallModelled(self, entry, xpath, regionInterface):
    if not isinstance(entry, dict) or entry.get('type') != _JAYATILLEKE or self._isPhaseQualified():
        return entry
    if _wfg.is_nut_wall_function(_wfg.nut_entry_on(self, xpath, regionInterface)):
        return entry
    return self._constructCompressibleAlphatWallFunction()


def _wallAlphatChecked(self, xpath):
    return _plainWhenNutNotWallModelled(self, _constructWallAlphatUnchecked(self, xpath), xpath, False)


def _interfaceAlphatChecked(self, xpath):
    return _plainWhenNutNotWallModelled(self, _constructInterfaceAlphatUnchecked(self, xpath), xpath, True)


Alphat._constructWallAlphat = _wallAlphatChecked
Alphat._constructInterfaceAlphat = _interfaceAlphatChecked


# GW.7 PF-24 (2026-12-11; module tail): the alphat of a region interface. Every v13 multiRegion case with a wall
# function on a coupled patch has the plain compressible::alphatWallFunction (CHT circuitBoardCooling,
# coolingCylinder2D, coolingSphere, heatExchanger, multiphaseCoolingCylinder2D, notchedRoller, reverseBurner,
# VoFcoolingCylinder2D, film/hotBoxes) or, in multiphaseEuler, alphatBoilingWallFunction (CHT/wallBoiling); none has
# Jayatilleke. The plain form is the default, the other forms are the Interface dialog's Thermal Wall Function.
def _regionInterfaceAlphat(self, xpath):
    leaf = xpath + '/wall/turbulence/thermalWallFunction'
    form = self._db.getValue(leaf) if self._db.exists(leaf) else ''
    if form == 'boiling' and gbcs_thermal.multiphase_euler(self._region.rname):
        return {'type': 'alphatBoilingWallFunction', 'libs': ['"libmultiphaseEulerFvModels.so"'],
                'value': self._initialValueByTime()}
    if form == 'jayatilleke':
        return self._constructCompressibleAlphatJayatillekeWallFunction()
    return self._constructCompressibleAlphatWallFunction()
