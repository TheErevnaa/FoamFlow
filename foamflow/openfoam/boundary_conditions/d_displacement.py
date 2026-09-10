#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow_core.openfoam.dictionary.dictionary_file import DataClass
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


class DDisplacement(BoundaryCondition):
    """Displacement vector field D for solidDisplacement.
    
    Supports:
      - fixedValue: clamped (D = 0)
      - tractionDisplacement: applied force/pressure
      - symmetry: symmetry plane
      - zeroGradient: free surface
    """
    
    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'D', DataClass.CLASS_VOL_VECTOR_FIELD)
        self._initialValue = '(0 0 0)'
    
    def build0(self):
        self._data = {
            'dimensions': '[0 1 0 0 0 0 0]',
            'internalField': ('uniform', self._initialValue),
            'boundaryField': self._constructBoundaryField()
        }
        return self

    def _constructBoundaryField(self):
        field = {}
        for bcid, name, type_ in self._region.boundaries:
            xpath = BoundaryDB.getXPath(bcid)
            field[name] = self._constructBoundaryConditionD(bcid, xpath, type_)
        return field

    def _constructBoundaryConditionD(self, bcid, xpath, bctype):
        if bctype == BoundaryType.WALL.value:
            # Check for traction vs fixed
            constraint = self._db.getValue(xpath + '/structural/constraint') or 'clamped'
            if constraint == 'clamped':
                return {
                    'type': 'fixedValue',
                    'value': 'uniform (0 0 0)',
                }
            elif constraint == 'traction':
                tx = self._db.getValue(xpath + '/structural/traction') or '0 0 0'
                pr = self._db.getValue(xpath + '/structural/pressure') or '0'
                return {
                    'type': 'tractionDisplacement',
                    'traction': f'uniform ({tx})',
                    'pressure': f'uniform {pr}',
                    'value': 'uniform (0 0 0)',
                }
            else:  # 'free'
                return {'type': 'zeroGradient'}
        elif bctype in (BoundaryType.SYMMETRY.value, 'symmetryPlane'):
            return self._constructSymmetry()
        elif bctype == BoundaryType.EMPTY.value:
            return self._constructEmpty()
        elif bctype == BoundaryType.CYCLIC.value:
            return self._constructCyclic()
        elif bctype == BoundaryType.WEDGE.value:
            return self._constructWedge()
        else:
            return {'type': 'zeroGradient'}
