# -*- coding: utf-8 -*-
"""constant/physicalProperties.<phase> for a virtual solid phase.

OpenFOAM v13's ``solidThermalEquilibrium`` fvModel (fluid/blockedChannel)
models a stationary solid held in thermal equilibrium with the fluid inside a
volume-blockage region. The solver constructs a full heSolidThermo for the
named ``solidPhase`` and reads it from ``constant/physicalProperties.<phase>``.

The solid's properties come from a GUI-authored solid material whose NAME
matches the fvModel's solidPhase (e.g. a material named 'solid' created on the
Materials page from a solid template with density/specific-heat/conductivity
edited in the real MaterialDialog). The dictionary body is the same
heSolidThermo construction used for CHT solid regions (_constructSolid), just
parameterized by that material.
"""
from foamflow.openfoam.file_system import FileSystem
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile


class SolidPhasePhysicalProperties(DictionaryFile):
    def __init__(self, rname: str, phase: str, mid: str):
        super().__init__(
            FileSystem.caseRoot(),
            self.constantLocation(rname),
            f'physicalProperties.{phase}'
        )
        self._rname = rname
        self._mid = mid

    def build(self):
        if self._data is not None:
            return self
        from foamflow.openfoam.constant.thermophysical_properties import _constructSolid
        self._data = _constructSolid(self._rname, self._mid)
        return self
