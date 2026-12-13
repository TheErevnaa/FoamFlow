#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Generic field writers for OpenFOAM v13.

Provides reusable BoundaryCondition subclasses that generate field files
for fields that do not need complex boundary-type-specific logic.  These
are used by adapters for model-gated, dynamic-pattern, or generated-default
fields that do not have their own dedicated BC class.

Classes
-------
GenericScalarField
    volScalarField with configurable dimensions and boundary strategy.
GenericVectorField
    volVectorField with configurable dimensions and boundary strategy.
GenericTensorField
    volTensorField with configurable dimensions and boundary strategy.
PhaseQualifiedField
    Generic scalar field with a phase-qualified object name (e.g. Theta.air).
SpeciesQualifiedField
    Generic scalar field with a species-phase-qualified name (e.g. CH4.air).
"""

from foamflow.coredb.boundary_db import BoundaryType
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition; from foamflow.openfoam.boundary_conditions.constraint_patch_fields import constraint_entry  # noqa: E702
from foamflow_core.openfoam.dictionary.dictionary_file import DataClass


# ─────────────────────────────────────────────────────────────────────────────
# Boundary strategy helpers
# ─────────────────────────────────────────────────────────────────────────────

_ZERO_GRAD_TYPES = {
    BoundaryType.WALL.value,
    BoundaryType.THERMO_COUPLED_WALL.value,
    BoundaryType.FLOW_RATE_OUTLET.value,
    BoundaryType.OUTFLOW.value,
    BoundaryType.OPEN_CHANNEL_OUTLET.value,
    BoundaryType.EXHAUST_FAN.value,
    BoundaryType.SUBSONIC_OUTFLOW.value,
    BoundaryType.SUPERSONIC_OUTFLOW.value,
}

_FIXED_INLET_TYPES = {
    BoundaryType.VELOCITY_INLET.value,
    BoundaryType.FLOW_RATE_INLET.value,
    BoundaryType.PRESSURE_INLET.value,
    BoundaryType.INTAKE_FAN.value,
    BoundaryType.ABL_INLET.value,
    BoundaryType.OPEN_CHANNEL_INLET.value,
    BoundaryType.SUPERSONIC_INFLOW.value,
}

_CONSTRAINT_TYPES = {
    BoundaryType.EMPTY.value: 'empty',
    BoundaryType.SYMMETRY.value: 'symmetry',
    BoundaryType.WEDGE.value: 'wedge',
    BoundaryType.CYCLIC.value: 'cyclic',
    BoundaryType.NON_CONFORMAL_CYCLIC.value: 'nonConformalCyclic',
    # Derived NCC error patches are constraints too — a zeroGradient default
    # there fatals every reader ("patch type nonConformalError and patchField
    # type zeroGradient", ballValve alphat.water).
    BoundaryType.NON_CONFORMAL_ERROR.value: 'nonConformalError',
    BoundaryType.POROUS_JUMP.value: 'cyclic',
    BoundaryType.FAN.value: 'cyclic',
}


def _default_bc_for_type(bc_obj, type_str: str, inlet_value):
    """Return a boundary condition dict using the standard scalar strategy.

    Strategy:
      - Inlets       → fixedValue(inlet_value) or calculated
      - Walls/outlets → zeroGradient
      - Constraint   → empty / symmetry / wedge / cyclic
      - Pressure outlet → zeroGradient
      - FAR_FIELD/FREE_STREAM → calculated
      - Interface    → cyclic (internal/periodic; v13 has no cyclicAMI) or zeroGradient (region)
    """
    if type_str in _CONSTRAINT_TYPES:
        return {'type': _CONSTRAINT_TYPES[type_str]}
    if type_str in _ZERO_GRAD_TYPES:
        return bc_obj._constructZeroGradient()
    if type_str in _FIXED_INLET_TYPES:
        return bc_obj._constructFixedValue(inlet_value)
    if type_str == BoundaryType.PRESSURE_OUTLET.value:
        return bc_obj._constructZeroGradient()
    if type_str in (BoundaryType.FREE_STREAM.value, BoundaryType.SUPERSONIC_FREESTREAM.value):
        return bc_obj._constructFreeStream(inlet_value)
    if type_str in (
        BoundaryType.SUBSONIC_OUTFLOW.value,
    ):
        return bc_obj._constructCalculated()
    return bc_obj._constructZeroGradient()


# ─────────────────────────────────────────────────────────────────────────────
# GenericScalarField
# ─────────────────────────────────────────────────────────────────────────────

class GenericScalarField(BoundaryCondition):
    """
    A volScalarField writer for simple conditional/generated-default fields.

    Parameters
    ----------
    region : RegionProperties
    time : str
    processorNo : int or None
    field_name : str
        The exact OpenFOAM object name (e.g. 'mut', 'ph_rgh', 'Ydefault').
    dimensions : str
        Dimension string (e.g. '[1 -1 -1 0 0 0 0]').
    initial_value : float
        Internal field uniform value.
    inlet_value : float, optional
        Value used on inlet boundaries (defaults to initial_value).
    """

    def __init__(self, region, time, processorNo, field_name: str,
                 dimensions: str, initial_value: float = 0.0,
                 inlet_value: float | None = None,
                 all_calculated: bool = False):
        super().__init__(region, time, processorNo, field_name,
                         class_=DataClass.CLASS_VOL_SCALAR_FIELD)
        self._dimensions = dimensions
        self._initialValue = initial_value
        self._inletValue = inlet_value if inlet_value is not None else initial_value
        # When True, every non-constraint patch is `calculated` (a solver-derived
        # slave field, e.g. compressibleVoF per-phase T.<phase>, which is computed
        # from the mixture energy, not imposed via real BCs). Constraint patches
        # (empty/wedge/cyclic/...) keep their geometric type.
        self._allCalculated = all_calculated

    def build0(self):
        self._data = {
            'dimensions': self._dimensions,
            'internalField': ('uniform', self._initialValue),
            'boundaryField': self._constructBoundaryField(),
        }
        return self

    def _constructBoundaryField(self):
        field = {}
        for bcid, name, type_ in self._region.boundaries:
            if getattr(self, '_allCalculated', False) and constraint_entry(self, bcid, type_) is None:  # FF-0896
                bc = self._constructCalculated()
            else:
                bc = constraint_entry(self, bcid, type_) or _default_bc_for_type(self, type_, self._inletValue)  # FF-0896
            if bc is not None:
                field[name] = bc
        return field


# ─────────────────────────────────────────────────────────────────────────────
# GenericVectorField
# ─────────────────────────────────────────────────────────────────────────────

class GenericVectorField(BoundaryCondition):
    """A volVectorField writer for simple conditional fields."""

    def __init__(self, region, time, processorNo, field_name: str,
                 dimensions: str, initial_value=None, inlet_value=None):
        super().__init__(region, time, processorNo, field_name,
                         class_=DataClass.CLASS_VOL_VECTOR_FIELD)
        self._dimensions = dimensions
        self._initialValue = initial_value or [0, 0, 0]
        self._inletValue = inlet_value or self._initialValue

    def build0(self):
        self._data = {
            'dimensions': self._dimensions,
            'internalField': ('uniform', self._initialValue),
            'boundaryField': self._constructBoundaryField(),
        }
        return self

    def _constructBoundaryField(self):
        field = {}
        for bcid, name, type_ in self._region.boundaries:
            if getattr(self, '_allCalculated', False) and constraint_entry(self, bcid, type_) is None:  # FF-0896
                bc = self._constructCalculated()
            else:
                bc = constraint_entry(self, bcid, type_) or _default_bc_for_type(self, type_, self._inletValue)  # FF-0896
            if bc is not None:
                field[name] = bc
        return field


# ─────────────────────────────────────────────────────────────────────────────
# GenericTensorField
# ─────────────────────────────────────────────────────────────────────────────

class GenericTensorField(BoundaryCondition):
    """A volTensorField writer for conditional turbulence tensor fields."""

    def __init__(self, region, time, processorNo, field_name: str,
                 dimensions: str, initial_value=None, inlet_value=None):
        super().__init__(region, time, processorNo, field_name,
                         class_=DataClass.CLASS_VOL_TENSOR_FIELD)
        self._dimensions = dimensions
        # Default: zero tensor (9-component)
        self._initialValue = initial_value or [0, 0, 0, 0, 0, 0, 0, 0, 0]
        self._inletValue = inlet_value or self._initialValue

    def build0(self):
        self._data = {
            'dimensions': self._dimensions,
            'internalField': ('uniform', self._initialValue),
            'boundaryField': self._constructBoundaryField(),
        }
        return self

    def _constructBoundaryField(self):
        field = {}
        for bcid, name, type_ in self._region.boundaries:
            if getattr(self, '_allCalculated', False) and constraint_entry(self, bcid, type_) is None:  # FF-0896
                bc = self._constructCalculated()
            else:
                bc = constraint_entry(self, bcid, type_) or _default_bc_for_type(self, type_, self._inletValue)  # FF-0896
            if bc is not None:
                field[name] = bc
        return field


# ─────────────────────────────────────────────────────────────────────────────
# PhaseQualifiedField
# ─────────────────────────────────────────────────────────────────────────────

class PhaseQualifiedField(GenericScalarField):
    """
    A GenericScalarField with a phase-qualified object name.

    Example: PhaseQualifiedField(..., base_name='Theta', phase_name='air')
    → writes a field named 'Theta.air'.
    """

    def __init__(self, region, time, processorNo,
                 base_name: str, phase_name: str,
                 dimensions: str, initial_value: float = 0.0,
                 inlet_value: float | None = None,
                 all_calculated: bool = False):
        field_name = f'{base_name}.{phase_name}'
        super().__init__(region, time, processorNo, field_name,
                         dimensions, initial_value, inlet_value,
                         all_calculated=all_calculated)
        self._base_name = base_name
        self._phase_name = phase_name


# ─────────────────────────────────────────────────────────────────────────────
# SpeciesQualifiedField
# ─────────────────────────────────────────────────────────────────────────────

class SpeciesQualifiedField(GenericScalarField):
    """
    A GenericScalarField with a species-phase-qualified object name.

    Example: SpeciesQualifiedField(..., species_name='CH4', phase_name='air')
    → writes a field named 'CH4.air'.
    """

    def __init__(self, region, time, processorNo,
                 species_name: str, phase_name: str,
                 dimensions: str = '[0 0 0 0 0 0 0]',
                 initial_value: float = 0.0,
                 inlet_value: float | None = None,
                 mixture_mid=None, specie_mid=None, primary_mixture=False):
        field_name = f'{species_name}.{phase_name}'
        super().__init__(region, time, processorNo, field_name,
                         dimensions, initial_value, inlet_value)
        self._species_name = species_name
        self._phase_name = phase_name
        self._mixture_mid = mixture_mid
        self._specie_mid = specie_mid
        # A PRIMARY (continuous) phase's species are seeded on every boundary by the
        # material observer (value 0), so a bare per-patch value must NOT force
        # inletOutlet at a backflow outlet — the primary carrier species flow out
        # zeroGradient (titaniaSynthesis vapour). Only a dispersed-phase species with
        # an explicitly authored outlet fraction uses inletOutlet (bubbleColumn gas).
        self._primary_mixture = primary_mixture

    def _patchSpecieValue(self, xpath):
        """Per-patch authored mass fraction for this specie, from the boundary
        species/mixture structure. None when not authored (patch keeps default)."""
        if self._mixture_mid is None or self._specie_mid is None:
            return None
        vp = (f'{xpath}/species/mixture[mid="{self._mixture_mid}"]'
              f'/specie[mid="{self._specie_mid}"]/value')
        if self._db.exists(vp):
            raw = self._db.getValue(vp)
            if raw is not None and str(raw).strip() != '':
                return raw
        return None

    def _constructBoundaryField(self):
        from foamflow.coredb.boundary_db import BoundaryDB
        field = {}
        for bcid, name, type_ in self._region.boundaries:
            xpath = BoundaryDB.getXPath(bcid)
            patch_val = self._patchSpecieValue(xpath)
            if patch_val is None:
                # Not authored for this phase/patch — keep the generic scalar
                # default strategy (init value at inlets, zeroGradient elsewhere).
                bc = constraint_entry(self, bcid, type_) or _default_bc_for_type(self, type_, self._inletValue)  # FF-0896
            elif type_ in _FIXED_INLET_TYPES:
                bc = self._constructFixedValue(patch_val)
            elif type_ == BoundaryType.PRESSURE_OUTLET.value:
                if (not self._primary_mixture
                        and self._db.getValue(xpath + '/pressureOutlet/calculatedBackflow') == 'true'):
                    bc = self._constructInletOutlet(patch_val, patch_val)
                else:
                    bc = self._constructZeroGradient()
            elif type_ in (BoundaryType.PRESSURE_INLET.value,):
                bc = self._constructFixedValue(patch_val)
            else:
                bc = constraint_entry(self, bcid, type_) or _default_bc_for_type(self, type_, patch_val)  # FF-0896
            if bc is not None:
                field[name] = bc
        return field
