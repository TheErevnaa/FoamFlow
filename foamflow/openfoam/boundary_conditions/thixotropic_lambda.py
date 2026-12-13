# -*- coding: utf-8 -*-
"""FA-RL1-16: the lambdaThixotropic structure parameter field.

v13 lambdaThixotropic constructs ``groupName(typedName("lambda"))`` with
MUST_READ (lambdaThixotropic.C:78-90; typedName = "<type>:<name>",
typeInfo.H:71), so the start time needs ``lambdaThixotropic:lambda`` for a
single-phase case and ``lambdaThixotropic:lambda.<phase>`` for a VoF phase.

The initial value is 1, the fully built structure: it is where the lambda
source a(1 - lambda)^b - c lambda (shear rate)^d vanishes at rest
(lambdaThixotropic.C:222-240), and gives nu = nu0 there. Walls and inlets are
zeroGradient, outflow patches inletOutlet 1, constraint patches by the base
class (the same treatment as the sigma field).

A colon in a Windows file name is an NTFS stream separator, so on Windows the
file name carries U+F03A, which the WSL drive mapping gives back as ':'
(solidification alpha1_file_name, the same measurement).
"""
import os

from foamflow.coredb.boundary_db import BoundaryType
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition; from foamflow.openfoam.boundary_conditions.constraint_patch_fields import constraint_entry  # noqa: E702
from foamflow_core.openfoam.dictionary.dictionary_file import DataClass

FIELD = 'lambdaThixotropic:lambda'


def field_name(phase: str = '') -> str:
    return f'{FIELD}.{phase}' if phase else FIELD


class ThixotropicLambda(BoundaryCondition):
    DIMENSIONS = '[0 0 0 0 0 0 0]'
    INITIAL = '1'

    _INLET_OUTLET_TYPES = {
        BoundaryType.PRESSURE_OUTLET.value,
        BoundaryType.OUTFLOW.value,
        BoundaryType.OPEN_CHANNEL_OUTLET.value,
        BoundaryType.FREE_STREAM.value,
    }
    _CONSTRAINT_TYPES = {
        BoundaryType.SYMMETRY.value,
        BoundaryType.CYCLIC.value,
        BoundaryType.NON_CONFORMAL_CYCLIC.value,
        BoundaryType.EMPTY.value,
        BoundaryType.WEDGE.value,
    }

    def __init__(self, region, time, processorNo, phase: str = ''):
        super().__init__(region, time, processorNo, field_name(phase), DataClass.CLASS_VOL_SCALAR_FIELD)
        self._initialValue = self.INITIAL

    def fullPath(self, processorNo=None):
        path = super().fullPath(processorNo)
        if os.name == 'nt':
            path = path.with_name(path.name.replace(':', chr(0xF03A)))
        return path

    def build0(self):
        field = {}
        for _bcid, name, type_ in self._region.boundaries:
            if type_ in self._INLET_OUTLET_TYPES:
                field[name] = self._constructInletOutlet(self.INITIAL)
            elif type_ in self._CONSTRAINT_TYPES:
                field[name] = None  # base class fills the constraint type
            else:
                field[name] = constraint_entry(self, _bcid, type_) or self._constructZeroGradient()  # FF-0896
        self._data = {
            'dimensions': self.DIMENSIONS,
            'internalField': ('uniform', self.INITIAL),
            'boundaryField': field,
        }
        return self
