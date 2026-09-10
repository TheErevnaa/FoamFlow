#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Dynamic mesh point-motion field writers for OpenFOAM v13.

Fields:
  PointMotionU  : pointVectorField 'pointMotionU'  – for compressible/isothermal moving-mesh
  PointMotionUx : pointScalarField 'pointMotionUx' – for incompressible movingCone-type cases

These fields are distinct from 'pointDisplacement' (which is a structural
displacement field).  OpenFOAM v13 tutorials use pointMotionU/Ux specifically
for mesh-motion boundary velocity fields.

Both fields use pointVectorField / pointScalarField classes and have
velocity dimensions [0 1 -1 0 0 0 0].
"""

from foamflow.coredb.boundary_db import BoundaryType
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition
from foamflow_core.openfoam.dictionary.dictionary_file import DataClass


class _PointMotionBase(BoundaryCondition):
    """Shared base for point-motion fields."""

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
            if type_ == BoundaryType.EMPTY.value:
                field[name] = {'type': 'empty'}
            elif type_ == BoundaryType.SYMMETRY.value:
                field[name] = self._constructSymmetry()
            elif type_ == BoundaryType.WEDGE.value:
                field[name] = self._constructWedge()
            elif type_ in (BoundaryType.CYCLIC.value,
                           BoundaryType.POROUS_JUMP.value,
                           BoundaryType.FAN.value):
                field[name] = self._constructCyclic()
            elif type_ == BoundaryType.CYCLIC_ACMI.value:
                field[name] = self._constructCyclicACMI()
            elif type_ == BoundaryType.NON_CONFORMAL_CYCLIC.value:
                field[name] = self._constructNonConformalCyclic()
            elif type_ == BoundaryType.NON_CONFORMAL_ERROR.value:
                # Constraint patch: the pointPatchField type MUST match the
                # patch type ("inconsistent patch and patchField types" fatal
                # in decomposePar otherwise — ballValve case 13).
                field[name] = {'type': 'nonConformalError'}
            elif type_ == BoundaryType.WALL.value:
                # Stationary walls: fixedValue(zero)
                field[name] = self._constructFixedValue(self._zeroValue)
            elif type_ == BoundaryType.THERMO_COUPLED_WALL.value:
                field[name] = self._constructFixedValue(self._zeroValue)
            else:
                # Inlets / outlets / free-stream: slip (unconstrained mesh motion)
                field[name] = {'type': 'slip'}
        return field


class PointMotionU(_PointMotionBase):
    """
    pointVectorField 'pointMotionU' for compressible / isothermal moving-mesh cases.

    Used in:
      - compressible_isothermal_single_phase (isothermalFluid)
      - density_based_compressible (shockFluid)

    Gate: spec.dynamic_mesh_enabled
    """

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'pointMotionU',
                         class_=DataClass.CLASS_POINT_VECTOR_FIELD)
        self._dimensions = '[0 1 -1 0 0 0 0]'
        self._initialValue = [0, 0, 0]
        self._zeroValue = [0, 0, 0]


class PointMotionUx(_PointMotionBase):
    """
    pointScalarField 'pointMotionUx' for incompressible movingCone-type cases.

    Used in:
      - incompressible_single_phase (incompressibleFluid)

    Gate: spec.dynamic_mesh_enabled
    """

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'pointMotionUx',
                         class_=DataClass.CLASS_POINT_SCALAR_FIELD)
        self._dimensions = '[0 1 -1 0 0 0 0]'
        self._initialValue = 0.0
        self._zeroValue = 0.0
