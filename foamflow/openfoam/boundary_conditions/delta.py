# -*- coding: utf-8 -*-
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
from foamflow.coredb.models_db import ModelsDB
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition; from foamflow.openfoam.boundary_conditions.constraint_patch_fields import constraint_entry  # noqa: E702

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

    @staticmethod
    def _contactAngleModelDict(film_bc) -> dict:
        """MA-005: the `contactAngle {}` sub-dictionary of the two models
        the writer did not know. v13: dynamicContactAngle.C:45-48 (theta0,
        uTheta, thetaAdv, thetaRec) and temperatureDependentContactAngle.C:54
        (`T` field name, default T; `theta0` is a Function1)."""
        model = film_bc.get('contactAngleModel')
        if model == 'dynamic':
            return {
                'type': 'dynamic',
                'theta0': float(film_bc.get('contactAngle', 90.0)),
                'uTheta': float(film_bc.get('uTheta', 1.0)),
                'thetaAdv': float(film_bc.get('advancingContactAngle', 90.0)),
                'thetaRec': float(film_bc.get('recedingContactAngle', 90.0)),
            }
        data = {'type': 'temperatureDependent'}
        t_name = film_bc.get('contactAngleTName', 'T') or 'T'
        if t_name != 'T':
            data['T'] = t_name
        table = Delta._parseAngleTable(film_bc.get('contactAngleTable', ''))
        if table:
            # FA-A74-6: theta0 is a Function1 of T (temperatureDependentContactAngle.C:55)
            data['theta0'] = {'type': 'table', 'values': table}
        else:
            data['theta0'] = ('constant', float(film_bc.get('contactAngle', 90.0)))
        return data

    @staticmethod
    def _parseAngleTable(text):
        """'273:80; 373:60' -> [[273.0, 80.0], [373.0, 60.0]]; [] unless there are two valid pairs."""
        rows = []
        for part in str(text or '').replace(',', ';').split(';'):
            if not part.strip():
                continue
            try:
                t, a = part.split(':')
                rows.append([float(t), float(a)])
            except ValueError:
                return []
        return rows if len(rows) >= 2 else []

    def _constructBoundaryField(self):
        field = {}

        for bcid, name, type_ in self._region.boundaries:
            xpath = BoundaryDB.getXPath(bcid)

            if constraint_entry(self, bcid, type_) is not None:  # FF-0895: every constraint type, not four
                field[name] = {
                    BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                    BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                    BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),

                    BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                    BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
                }.get(type_, lambda: constraint_entry(self, bcid, type_))()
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
                elif delta_type == 'zeroInletOutlet':
                    # BFS-006: zeroInletOutletFvPatchField.H:74; VoFToFilm 0/film/delta
                    field[name] = {'type': 'zeroInletOutlet'}
                elif delta_type in ('filmContactAngle', 'gravitationalFilmContactAngle') \
                        and film_bc.get('contactAngleModel') in ('dynamic', 'temperatureDependent'):
                    field[name] = {
                        'type': 'filmContactAngle',
                        'contactAngle': self._contactAngleModelDict(film_bc),
                        'value': '$internalField'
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
