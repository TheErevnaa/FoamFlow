#!/usr/bin/env python
# -*- coding: utf-8 -*-

import json
import logging

import numpy as np
from numpy.typing import NDArray

from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType, resolveMotionSolverFlavor as _flavor  # FF-0899
from foamflow.base.dynamic_mesh.motion_function import MotionFunctionType
from foamflow.base.dynamic_mesh.moving_boundary import DISPLACEMENT_COEFF_TYPES, MovingBoundaryEntry, PointMotionType
from foamflow.base.xml_helper import Vector
from foamflow.coredb.boundary_db import BoundaryType
from foamflow.coredb.coredb_reader import Region
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition
from foamflow.openfoam.constant.dynamic_mesh_dict import (
    _function1Scalar, getMotionFunctionDict, writeManualPositionsDataFile)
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

        if _flavor(self._dynamicMesh) == MotionType.RIGID_BODY_DYNAMICS:
            self._rigidBodyDynamicsBoundary = set()
            for body in self._dynamicMesh.rigidBodyDynamics.bodies:
                for bcid in body.boundaries:
                    self._rigidBodyDynamicsBoundary.add(bcid)

    def _interpolatorReadsPointDisplacement(self) -> bool:
        """AUD-043: the interpolator fvMeshMover reads its `field` from the time directories
        (dynamicMeshPointInterpolator.C:46-67 fatals when no time has it), so a field named
        pointDisplacement needs its 0/ file; every patch stays fixed at zero there."""
        from foamflow.base.dynamic_mesh.dynamic_mesh import MoverType
        adv = getattr(self._dynamicMesh, 'advancedOptions', None)
        return (getattr(self._dynamicMesh, 'moverType', None) == MoverType.INTERPOLATOR
                and getattr(adv, 'interpolatorField', None) == 'pointDisplacement')

    def build0(self):
        if (_flavor(self._dynamicMesh) in [MotionType.NONE, MotionType.MOVING_CELL_ZONE]
                and not (_flavor(self._dynamicMesh) == MotionType.NONE
                         and self._interpolatorReadsPointDisplacement())):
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
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructPointDisplacement(bcid)), BoundaryType.PLENUM.value:      (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructPointDisplacement(bcid)),
                # FA-A22-5: openings like the others (fvMotionSolverTemplates.C:39-48)
                BoundaryType.VELOCITY_OUTLET.value:     (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.WAVE.value:                (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.MAPPED.value:              (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructPointDisplacement(bcid)),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructPointDisplacement(bcid)),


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

                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructPointDisplacement(self, bcid: str):

        if _flavor(self._dynamicMesh) == MotionType.MOVING_BOUNDARY:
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

            elif boundaryEntry.pointMotionType in DISPLACEMENT_COEFF_TYPES:
                return self._constructDisplacementPatchField(boundaryEntry)

            elif boundaryEntry.pointMotionType == PointMotionType.FREE:
                # GAP-V03-68: OpenFOAM 13 src/OpenFOAM/fields/pointPatchFields/basic/
                # zeroGradient/zeroGradientPointPatchField.H:58 (no entries)
                return {'type': 'zeroGradient'}

        elif _flavor(self._dynamicMesh) == MotionType.RIGID_BODY_DYNAMICS:
            if bcid in self._rigidBodyDynamicsBoundary:
                if getattr(self._dynamicMesh.rigidBodyDynamics, 'meshSolver', ''):
                    # rigidBodyMotionSolver: the meshSolver's laplacian needs a fixedValue body patch
                    # (fvMotionSolverTemplates.C:46-49; calculatedFvPatchField.C:170-182 aborts otherwise);
                    # rigidBodyMeshMotionSolver.C:290 sets its value each step.
                    return self._constructFixedValue(Vector.zero().toFloatList())
                return {
                    'type': 'calculated'
                }
            else:
                return self._constructFixedValue(Vector.zero().toFloatList())

        elif self._interpolatorReadsPointDisplacement():  # AUD-043
            return self._constructFixedValue(Vector.zero().toFloatList())

    def _constructDisplacementPatchField(self, be: MovingBoundaryEntry):
        """pointPatchFields/derived/{oscillating,angularOscillating,wave,surfaceSlip}Displacement.

        The first three are fixedValue point patch fields (`value` optional, C:51/54/78); the
        keys each constructor looks up are listed in point_displacement.py."""
        c = be.displacement
        zero = ('uniform', Vector.zero().toFloatList())
        pmt = be.pointMotionType
        if pmt == PointMotionType.OSCILLATING_DISPLACEMENT:
            return {'type': 'oscillatingDisplacement', 'amplitude': c.amplitude.toFloatList(),
                    'omega': float(c.omega), 'value': zero}
        if pmt == PointMotionType.ANGULAR_OSCILLATING_DISPLACEMENT:
            return {'type': 'angularOscillatingDisplacement', 'axis': c.axis.toFloatList(),
                    'origin': c.origin.toFloatList(), 'angle0': float(c.angle0),
                    'amplitude': float(c.angularAmplitude), 'omega': float(c.omega), 'value': zero}
        if pmt == PointMotionType.WAVE_DISPLACEMENT:
            out = {'type': 'waveDisplacement', 'amplitude': c.amplitude.toFloatList(),
                   'omega': float(c.omega), 'waveNumber': c.waveNumber.toFloatList(), 'value': zero}
            for name in ('startRamp', 'endRamp', 'timeRamp'):
                if getattr(c, name) is not None:
                    out[name] = _function1Scalar(getattr(c, name))
            return out
        out = {'type': 'surfaceSlipDisplacement', 'geometry': json.loads(c.geometry or '{}'),
               'projectMode': c.projectMode.value, 'projectDirection': c.projectDirection.toFloatList()}
        if c.wedgePlane != -1:
            out['wedgePlane'] = c.wedgePlane
        if c.frozenPointsZone:
            out['frozenPointsZone'] = c.frozenPointsZone
        return out

    def _constructPrescribedMotion(self, be: MovingBoundaryEntry):
        multiMotionCoeffs = {}
        for mFunction in be.motionFunctions:
            data = getMotionFunctionDict(mFunction)
            if data is None:
                # squareWave is a point-motion VELOCITY profile (velocity
                # motion solvers); a displacement solver cannot take it.
                logging.getLogger(__name__).warning(
                    'Motion function %s of boundary %s has no solid-body form; '
                    'it is left out of pointDisplacement. Use a velocity motion '
                    'solver for it.', mFunction.functionType.value, be.boundary)
                continue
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
