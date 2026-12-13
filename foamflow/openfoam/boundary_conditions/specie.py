#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode; from foamflow.openfoam.generation_report import writer_fault
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition
from foamflow.openfoam.boundary_conditions import gbcs_thermal


class Specie(BoundaryCondition):
    DIMENSIONS = '[0 0 0 0 0 0 0]'

    def __init__(self, region, time, processorNo, mid, name):
        super().__init__(region, time, processorNo, name)

        self._region = region
        self._mid = mid
        self._name = name
        self._initialValue = self._asMassFraction(region.initialSpecie, mid)

    def build0(self):
        self._data = None

        self._data = {
            'dimensions': self.DIMENSIONS,
            'internalField': ('uniform', self._initialValue),
            'boundaryField': self._constructBoundaryField()
        }

        return self

    def _asMassFraction(self, valueOf, mid):
        """FA-RD-2: v13 solves mass fractions Y (the massFractions function
        object, massFractions.C:148-230, converts X to Y as Y_i = X_i W_i /
        sum_j X_j W_j). With composition input set to mole fraction the stored
        values are X; convert them here with the specie molecular weights."""
        value = valueOf(mid)
        try:
            from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
            mode = SpeciesCombustionModelDB.getSpeciesTransportParams().get('compositionInputMode')
        except Exception:  # noqa: BLE001 - no species model: values are as stored
            return value
        if mode != 'moleFraction':
            return value
        from foamflow.coredb.material_db import MaterialDB
        try:
            xw = {}
            for m in MaterialDB.getSpecies(self._region.mid):
                w = self._db.getValue(MaterialDB.getXPath(m) + '/molecularWeight')
                xw[m] = float(valueOf(m) or 0) * float(w)
            total = sum(xw.values())
            if total <= 0 or mid not in xw:
                raise ValueError('no positive mole-weighted sum')
        except (LookupError, ValueError, TypeError) as exc:
            from foamflow.openfoam.generation_report import GenerationReport
            GenerationReport.current().warn(
                f'Species {self._name}: mole fractions could not be converted to mass '
                f'fractions ({exc}); every specie needs a molecular weight.')
            return value
        return xw[mid] / total

    def _isCalculatedBalancingSpecie(self):
        """This specie is the balancing one AND the user asked for a calculated field.

        WHETHER is a control; WHICH is not (FF-0098, noted at the return).
        `mixture/primarySpecie` alone is NOT a usable proxy for "write this one calculated":
        emitting `calculated` for it matched smallPoolFire 2D/3D but broke nine other
        multicomponent cases (counterFlowFlame, verticalChannel, simplifiedSiwek...), whose
        tutorials prescribe real fixedValue BCs for exactly that specie — -6 rows against +29.
        Measured again over the whole corpus: of the 18 tutorials that name a `defaultSpecie`,
        only 3 leave its field calculated. So the WHETHER is a per-case choice and it gets a
        control — the species dialog's "Write the balancing species as a calculated field"
        checkbox.
        """
        try:
            from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
            params = SpeciesCombustionModelDB.getSpeciesTransportParams()
        except Exception as exc:
            writer_fault('specie._isCalculatedBalancingSpecie', exc); return False
        if not params.get('defaultSpeciesCalculated'):
            return False
        # FF-0098. The WHICH is not a choice, and treating it as one was the
        # defect. It is `mixture/primarySpecie`, the same leaf
        # `constant/physicalProperties` turns into `inertSpecie`, read here
        # through the same `getOpenfoamName` that names it there. It used to be
        # read from `speciesTransport/defaultSpecies` instead -- a second string
        # behind a second control -- so moving the primary specie rewrote the
        # keyword and touched no boundary condition, and v13 aborted on a solved
        # field whose patches were still `calculated`.
        #
        # Read off the REGION'S material rather than off the params dict: the
        # keyword this has to agree with is written per region, from that
        # region's material, and in a multi-region case the species-transport
        # mixture is a single global leaf.
        try:
            from foamflow.coredb.material_db import MaterialDB
            primary = MaterialDB.getPrimarySpecie(self._region.mid)
            if not primary:
                return False
            return str(MaterialDB.getSpecies(self._region.mid).get(primary)) == str(self._name)  # FA-A45-3
        except (LookupError, ValueError, TypeError, AttributeError):
            return False

    def _constructBoundaryField(self):
        field = {}

        # A calculated balancing specie prescribes nothing on any REAL patch.
        # Constraint patches are excluded: empty/wedge/cyclic/symmetry are
        # properties of the mesh, not conditions the solver could calculate, and
        # the tutorials keep them (smallPoolFire2D 0/N2 still has
        # `frontAndBack { type empty; }` alongside calculated everywhere else).
        _calculatedSpecie = self._isCalculatedBalancingSpecie()
        _constraintTypes = {
            BoundaryType.SYMMETRY.value, BoundaryType.EMPTY.value,
            BoundaryType.WEDGE.value, BoundaryType.CYCLIC.value,
            BoundaryType.NON_CONFORMAL_CYCLIC.value,
            BoundaryType.POROUS_JUMP.value, BoundaryType.FAN.value,
        }

        for bcid, name, type_ in self._region.boundaries:
            xpath = BoundaryDB.getXPath(bcid)

            # BFS-010: semi-permeable membrane patch (multicomponentFluid/membrane/0/<specie>)
            _membrane = gbcs_thermal.membrane_specie(self._db, xpath, '$internalField') or _adsorbingWall(self, xpath, type_, _calculatedSpecie)  # RX1-001
            if _membrane is not None:
                field[name] = _membrane
                continue

            if _calculatedSpecie and type_ not in _constraintTypes:
                field[name] = _c if (_c := _constraint_entry(self, bcid, type_)) is not None else self._constructCalculated()  # FF-0896
                continue

            value = self._asMassFraction(
                lambda m, _x=xpath: self._db.getValue(
                    f'{_x}/species/mixture[mid="{self._region.mid}"]/specie[mid="{m}"]/value'),
                self._mid)

            field[name] = {
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructFixedValue(value)),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: _flowRateInletSpecie(self, xpath, value)),  # D9 GAP-V03-51
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.VELOCITY_OUTLET.value:     (lambda: self._constructZeroGradient()),
                BoundaryType.WAVE.value:                (lambda: self._constructInletOutlet(value)),
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructFixedValue(value)), BoundaryType.PLENUM.value:      (lambda: self._constructFixedValue(value)),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructPressureOutletSpecie(xpath, value)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructFixedValue(value)),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructZeroGradient()),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructFixedValue(value)),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructFixedValue(value)),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructZeroGradient()),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructZeroGradient()),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructFreeStream(value)),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructFreeStream(value)),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructFixedValue(value)),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructZeroGradient()),
                BoundaryType.WALL.value:                (lambda: _wallSpecie(self, xpath)),  # D9 GAP-V03-2
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructZeroGradient()),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceSpecie(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructPressureOutletSpecie(self, xpath, value):
        if self._db.getValue(xpath + '/pressureOutlet/calculatedBackflow') == 'true':
            return self._constructInletOutlet(value)
        else:
            return self._constructZeroGradient()

    def _constructInterfaceSpecie(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructZeroGradient()
        else:
            return self._constructCyclicAMI()


# D9 GAP-V03-51: a flow-rate inlet can fix the TOTAL (advective + diffusive) flux
# of each specie instead of its value. v13 totalFlowRateAdvectiveDiffusive reads
# phi, rho and massFluxFraction (totalFlowRateAdvectiveDiffusiveFvPatchScalarField.C:42-46)
# and needs the fluid thermophysical transport model (C:127), so single-phase
# species only. massFluxFraction is the specie's inlet mass fraction.
def total_flow_rate_on(db, xpath):
    from foamflow.openfoam.boundary_conditions.gbcs_thermal import _region_of; from foamflow.coredb.region_db import RegionDB  # noqa: E702
    path = xpath + '/flowRateInlet/speciesTotalFlowRate'
    try:
        if RegionDB.isMultiphaseRegion(_region_of(db, xpath) or ''):
            return False
        return db.exists(path) and db.getValue(path) == 'true'
    except Exception:
        return False


def _flowRateInletSpecie(bc, xpath, value):
    if total_flow_rate_on(bc._db, xpath):
        return {
            'type': 'totalFlowRateAdvectiveDiffusive',
            'massFluxFraction': value,
            'value': ('uniform', value),
        }
    return bc._constructFixedValue(value)


# D9 GAP-V03-2: an adsorbing wall gives each specie its own coefficient c
# (adsorptionMassFractionFvPatchScalarField.H:27-60); otherwise zeroGradient.
def _wallSpecie(bc, xpath):
    from foamflow.openfoam.boundary_conditions import adsorption
    data = adsorption.specie_bc(bc._db, xpath, bc._mid)
    return data if data is not None else bc._constructZeroGradient()


# RX1-001 (T8-S9): an adsorbing wall writes U as specieTransferVelocity, which
# sums phiYp over EVERY specie and is fatal when any specie's condition on the
# patch is not a specieTransferMassFraction subtype
# (src/specieTransfer/derivedFvPatchFields/specieTransferVelocity/
# specieTransferVelocityFvPatchVectorField.C:85-97, fatal at :94; the same check
# in specieTransferTemperatureFvPatchScalarField.C:112). So the "calculated
# balancing specie" choice does not reach such a wall: the balancing specie keeps
# its adsorptionMassFraction entry there (its own c; c = 0 is a non-adsorbing
# specie, specieTransferMassFractionFvPatchScalarField.C:79-84) and stays
# calculated on every other real patch.
# Taken before the calculated rule (beside the membrane, which also fixes a
# patch's entry first); None leaves every other patch to the rules below.
def _adsorbingWall(bc, xpath, type_, calculated):
    if not calculated or type_ != BoundaryType.WALL.value:
        return None
    from foamflow.openfoam.boundary_conditions import adsorption
    return adsorption.specie_bc(bc._db, xpath, bc._mid)


# FF-0896: a calculated balancing specie keeps the constraint patchField on every constraint patch
# (nonConformalError, a non-region interface written as a v13 cyclic) -- v13 fvPatchFieldNew.C refuses
# `calculated` there; the patch falls through to its constraint entry below or the geometry fallback.
def _constraint_entry(bc, bcid, type_):
    from foamflow.openfoam.boundary_conditions.constraint_patch_fields import constraint_entry
    return constraint_entry(bc, bcid, type_)
