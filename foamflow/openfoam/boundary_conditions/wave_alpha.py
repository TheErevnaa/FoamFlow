# -*- coding: utf-8 -*-
"""GG-801: 0/alpha of a single-phase wave case (incompressibleFluid waveSubSurface).

v13 tutorials/incompressibleFluid/waveSubSurface/0/alpha.orig: internalField
uniform 1, `bottom` zeroGradient, the wave patches `waveAlpha` with
`libs ("libwaves.so")`, `front|back` symmetryPlane. setWaves (setWavesDict
`alpha alpha;`) then fills the internal field and the wave patches. The field
is written only when the region has a Wave boundary.
"""
from foamflow.coredb.boundary_db import BoundaryType
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition; from foamflow.openfoam.boundary_conditions.constraint_patch_fields import constraint_entry  # noqa: E702


class WaveAlpha(BoundaryCondition):
    DIMENSIONS = '[0 0 0 0 0 0 0]'

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'alpha')

    @staticmethod
    def needed(region) -> bool:
        return any(type_ == BoundaryType.WAVE.value for _, _, type_ in region.boundaries)

    def build0(self):
        self._data = None
        if self.needed(self._region):
            self._data = {
                'dimensions': self.DIMENSIONS,
                'internalField': ('uniform', 1),
                'boundaryField': self._constructBoundaryField(),
            }
        return self

    def _constructBoundaryField(self):
        field = {}
        for _bcid, name, type_ in self._region.boundaries:
            field[name] = {
                BoundaryType.WAVE.value:                 lambda: {'type': 'waveAlpha', 'libs': ['"libwaves.so"']},
                BoundaryType.SYMMETRY.value:             self._constructSymmetry,
                BoundaryType.EMPTY.value:                self._constructEmpty,
                BoundaryType.CYCLIC.value:               self._constructCyclic,
                BoundaryType.NON_CONFORMAL_CYCLIC.value: self._constructNonConformalCyclic,
                BoundaryType.WEDGE.value:                self._constructWedge,
            }.get(type_, lambda: constraint_entry(self, _bcid, type_) or self._constructZeroGradient())()  # FF-0896
        return field
