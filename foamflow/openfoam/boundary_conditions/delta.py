# -*- coding: utf-8 -*-
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
from foamflow.coredb.models_db import ModelsDB
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition

class Delta(BoundaryCondition):
    """Film thickness field delta."""
    DIMENSIONS = '[0 1 0 0 0 0 0]'

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'delta')
        self._initialValue = '1e-4'

    def build0(self):
        fields_cfg = ModelsDB.getFilmFields()
        self._initialValue = str(fields_cfg.get('delta', 1e-4))
        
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

            if type_ in (BoundaryType.EMPTY.value, BoundaryType.SYMMETRY.value, BoundaryType.CYCLIC.value, BoundaryType.WEDGE.value, BoundaryType.CYCLIC_ACMI.value):
                field[name] = {
                    BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                    BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                    BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                    BoundaryType.CYCLIC_ACMI.value:         (lambda: self._constructCyclicACMI()),
                    BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                    BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
                }.get(type_, lambda: self._constructZeroGradient())()
            else:
                film_bc = ModelsDB.getFilmBoundary(bcid)
                delta_type = film_bc.get('delta', 'zeroGradient')
                delta_value = film_bc.get('deltaValue', self._initialValue)
                if delta_type == 'fixedValue':
                    field[name] = {
                        'type': 'fixedValue',
                        'value': ('uniform', delta_value)
                    }
                elif delta_type == 'turbulentInlet':
                    field[name] = {
                        'type': 'turbulentInlet',
                        'fluctuationScale': float(film_bc.get('deltaFluctuationScale', 0.05)),
                        'referenceField': ('uniform', delta_value),
                        'alpha': float(film_bc.get('deltaAlpha', 0.1)),
                        'value': ('uniform', delta_value)
                    }
                elif delta_type in ('constantContactAngle', 'contactAngle', 'constantFilmContactAngle'):
                    # Foundation-13 has no 'constantFilmContactAngle'; the constant
                    # case is the unified 'filmContactAngle' with a constant model.
                    field[name] = {
                        'type': 'filmContactAngle',
                        'contactAngle': {
                            'type': 'constant',
                            'theta0': float(film_bc.get('contactAngle', 90.0)),
                        },
                        'value': ('uniform', delta_value)
                    }
                elif delta_type in ('filmContactAngle', 'gravitationalFilmContactAngle'):
                    field[name] = {
                        'type': 'filmContactAngle',
                        'contactAngle': {
                            'type': film_bc.get('contactAngleModel', 'gravitational'),
                            'theta0': float(film_bc.get('contactAngle', 90.0)),
                            'thetaAdv': float(film_bc.get('advancingContactAngle', 90.0)),
                            'thetaRec': float(film_bc.get('recedingContactAngle', 90.0)),
                            'gTheta': float(film_bc.get('gTheta', 0.1)),
                        },
                        'value': '$internalField'
                    }
                else:
                    field[name] = {
                        'type': 'zeroGradient'
                    }
        return field
