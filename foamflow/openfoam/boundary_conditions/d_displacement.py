#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow_core.openfoam.dictionary.dictionary_file import DataClass
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition; from foamflow.openfoam.boundary_conditions.constraint_patch_fields import constraint_entry  # noqa: E702


class DDisplacement(BoundaryCondition):
    """Displacement vector field D for solidDisplacement.
    
    Supports:
      - fixedValue: clamped (D = 0)
      - tractionDisplacement: applied force/pressure
      - symmetry: symmetry plane
      - tractionDisplacement with zero traction: free surface (FA-A21-2)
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
            constraint = (self._db.getValue(xpath + '/structural/constraint') if self._db.exists(xpath + '/structural/constraint') else '') or 'clamped'  # FA-A11-1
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
                return _tractionFree()  # FA-A21-2
        elif bctype in (BoundaryType.SYMMETRY.value, 'symmetryPlane'):
            return self._constructSymmetry()
        elif bctype == BoundaryType.EMPTY.value:
            return self._constructEmpty()
        elif bctype == BoundaryType.CYCLIC.value:
            return self._constructCyclic()
        elif bctype == BoundaryType.WEDGE.value:
            return self._constructWedge()
        else:
            return constraint_entry(self, bcid, bctype) or _tractionFree()  # FA-A21-2 free surface; FF-0896 constraint first


def _tractionFree():
    """FA-A21-2: a traction-free solid surface is tractionDisplacement with zero
    traction and pressure (tutorials/solidDisplacement/plateHole/0/D; v13
    tractionDisplacementFvPatchVectorField.C:56-66); zeroGradient is not."""
    return {'type': 'tractionDisplacement', 'traction': 'uniform (0 0 0)',
            'pressure': 'uniform 0', 'value': 'uniform (0 0 0)'}


# ---- FF-0769: the coupled boundaries of a structural solid region ------------------------------------------------
# A thermo-coupled wall or a region interface of a structural region (multi-region case) is free by default (the
# zero-traction tractionDisplacement of the fall-through above; owner Q1: OpenFOAM 13 passes no fluid pressure to the
# solid). Every boundary carries the template's `structural/constraint clamped` (boundary_condition.xml), so the
# coupled boundaries read their own leaf `structural/coupledConstraint` (clamped | traction | free | hydrostatic;
# absent = free), which boundary.structural.set writes; traction and pressure are the shared leaves.
# hydrostatic (restored 12-04, amendment 6) on a plain wall or a coupled boundary writes hydrostaticDisplacement
# (hydrostaticDisplacementFvPatchVectorField.C:41-46, 104-108); the g it reads is registered by the buoyancyForce entry
# FvModelsConstant adds for the region (fv_models_constant.py). Appended so no register-cited line moves.
_constructBoundaryConditionDPlain = DDisplacement._constructBoundaryConditionD


def _is_coupled_boundary(db, xpath, bctype) -> bool:
    from foamflow.coredb.structural_db import StructuralDB  # noqa: F401 - binds the FF-0769 accessors
    from foamflow.coredb.structural_db import _isCoupledStructuralBoundary
    return _isCoupledStructuralBoundary(db, xpath, bctype)


def _hydrostatic(db, xpath) -> dict:
    def leaf(name):
        return str(db.getValue(xpath + '/structural/' + name)).strip()
    return {'type': 'hydrostaticDisplacement', 'rhoLiquid': leaf('rhoLiquid'),
            'liquidSurfacePressure': leaf('liquidSurfacePressure'),
            'liquidSurfacePoint': '(' + ' '.join(leaf('liquidSurfacePoint').split()) + ')',
            'value': 'uniform (0 0 0)'}


def _constructBoundaryConditionDCoupled(self, bcid, xpath, bctype):
    coupled = _is_coupled_boundary(self._db, xpath, bctype)
    if not coupled:
        plain = xpath + '/structural/constraint'
        if (bctype == BoundaryType.WALL.value and self._db.exists(plain)
                and self._db.getValue(plain) == 'hydrostatic'):
            return _hydrostatic(self._db, xpath)
        return _constructBoundaryConditionDPlain(self, bcid, xpath, bctype)
    leaf = xpath + '/structural/coupledConstraint'
    constraint = (self._db.getValue(leaf) if self._db.exists(leaf) else '') or 'free'
    if constraint == 'clamped':
        return {'type': 'fixedValue', 'value': 'uniform (0 0 0)'}
    if constraint == 'hydrostatic':
        return _hydrostatic(self._db, xpath)
    if constraint == 'traction':
        tx = (self._db.getValue(xpath + '/structural/traction') if self._db.exists(xpath + '/structural/traction')
              else '') or '0 0 0'
        pr = (self._db.getValue(xpath + '/structural/pressure') if self._db.exists(xpath + '/structural/pressure')
              else '') or '0'
        return {'type': 'tractionDisplacement', 'traction': f'uniform ({tx})', 'pressure': f'uniform {pr}',
                'value': 'uniform (0 0 0)'}
    return _tractionFree()


_constructBoundaryConditionDCoupled.__wrapped__ = _constructBoundaryConditionDPlain
DDisplacement._constructBoundaryConditionD = _constructBoundaryConditionDCoupled
