#!/usr/bin/env python
# -*- coding: utf-8 -*-

import numpy as np
from numpy.typing import NDArray

from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType
from foamflow.base.dynamic_mesh.motion_function import MotionFunctionType
from foamflow.base.dynamic_mesh.moving_boundary import MovingBoundaryEntry, PointMotionType
from foamflow.base.xml_helper import Vector
from foamflow.coredb.boundary_db import BoundaryType
from foamflow.coredb.coredb_reader import Region
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition
from foamflow.openfoam.constant.dynamic_mesh_dict import getMotionFunctionDict, writeManualPositionsDataFile
from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
from foamflow_core.natural_name_uuid import uuidToNnstr
from foamflow_core.openfoam.dictionary.dictionary_file import DataClass
from foamflow_core.pfloat import PFloat


# It returns the numbers in string form to keep high precision in resulting OpenFOAM dictionary
# PyFoam makes numbers in a list single precision numbers string.
def normalizedOrientationTensor(otensor: list[PFloat]) -> str:
    orientation: NDArray = np.array([float(i) for i in otensor], dtype=np.float64)
    orientation = orientation * np.sqrt(3) / np.linalg.norm(orientation)
    return '('  + ' '.join([str(f) for f in orientation.tolist()]) + ')'


class PointDisplacement(BoundaryCondition):
    DIMENSIONS = '[0 1 0 0 0 0 0]'

    def __init__(self, region: Region, time, processorNo):
        super().__init__(region, time, processorNo, 'pointDisplacement', DataClass.CLASS_POINT_VECTOR_FIELD)

        self._initialValue = Vector.zero()

        self._dynamicMesh = DynamicMeshService().getDynamicMesh(region.rname)

        if self._dynamicMesh.motionType == MotionType.RIGID_BODY_DYNAMICS:
            self._rigidBodyDynamicsBoundary = set()
            for body in self._dynamicMesh.rigidBodyDynamics.bodies:
                for bcid in body.boundaries:
                    self._rigidBodyDynamicsBoundary.add(bcid)

    def build0(self):
        if self._dynamicMesh.motionType in [MotionType.NONE, MotionType.MOVING_CELL_ZONE]:
            self._data = None
        else:
            self._data = {
                'dimensions': self.DIMENSIONS,
                'internalField': ('uniform', self._initialValue.toFloatList()),
                'boundaryField': self._constructBoundaryField()
            }

        return self

    def _constructBoundaryField(self):
        field = {}

        for bcidInt, name, type_ in self._region.boundaries:
            bcid = str(bcidInt)

            field[name] = {
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.FAR_FIELD_RIEMANN.value:   (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.SUBSONIC_INLET.value:      (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.WALL.value:                (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructCyclic()),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.CYCLIC_ACMI.value:         (lambda: self._constructCyclic()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructPointDisplacement(self, bcid: str):

        if self._dynamicMesh.motionType == MotionType.MOVING_BOUNDARY:
            boundaryEntry = next((be for be in self._dynamicMesh.movingBoundaries if be.boundary == bcid), None)

            if boundaryEntry is None:
                return self._constructFixedValue(Vector.zero().toFloatList())

            if boundaryEntry.pointMotionType == PointMotionType.FIXED:
                return self._constructFixedValue(Vector.zero().toFloatList())

            elif boundaryEntry.pointMotionType == PointMotionType.SLIP:
                if not boundaryEntry.useFixedNormal:
                    return {'type': 'slip'}
                else:
                    return {
                                'type': 'fixedNormalSlip',
                                'n': boundaryEntry.normal.toFloatList()
                            }

            elif boundaryEntry.pointMotionType == PointMotionType.PRESCRIBED_MOTION:
                return self._constructPrescribedMotion(boundaryEntry)

            elif boundaryEntry.pointMotionType == PointMotionType.RIGID_BODY_MOTION:
                return self._constructRigidBodyMotion(boundaryEntry)

        elif self._dynamicMesh.motionType == MotionType.RIGID_BODY_DYNAMICS:
            if bcid in self._rigidBodyDynamicsBoundary:
                return {
                    'type': 'calculated'
                }
            else:
                return self._constructFixedValue(Vector.zero().toFloatList())

    def _constructPrescribedMotion(self, be: MovingBoundaryEntry):
        multiMotionCoeffs = {}
        for mFunction in be.motionFunctions:
            data = getMotionFunctionDict(mFunction)
            multiMotionCoeffs[uuidToNnstr(mFunction.uuid)] = data
            if mFunction.functionType == MotionFunctionType.MANUAL_POSITION:
                writeManualPositionsDataFile(mFunction)

        return {
            'type': 'solidBodyMotionDisplacement',
            'solidBodyMotionFunction': 'multiMotion',
            'multiMotionCoeffs': multiMotionCoeffs
        }

    def _constructRigidBodyMotion(self, be: MovingBoundaryEntry):
        """Six-DoF body patch under OpenFOAM v13.

        v13 has NO 'sixDoFRigidBodyDisplacement' pointPatchField — it does not
        exist in the source, in libsixDoFRigidBodyMotion.so, or in any tutorial.
        A six-DoF body is driven by the 'sixDoFRigidBodyMotion' motionSolver
        mover, which moves the patches named in its own 'patches' entry; the
        canonical v13 case (wingMotion2D_transient) ships no pointDisplacement
        field at all. The displacement on such a patch is therefore an OUTPUT of
        the motion solver, so it is 'calculated' — emitting the old BC here
        would fatal with "Unknown pointPatchField type".
        """
        return {
            'type': 'calculated',
            'value': ('uniform', Vector.zero().toFloatList()),
        }
