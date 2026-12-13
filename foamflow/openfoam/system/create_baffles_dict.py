# -*- coding: utf-8 -*-
"""``system/createBafflesDict`` writer.

Driven by the region's baffle workflow (Multi-Region Coupling > Mesh
Interfaces).  ``createBaffles`` runs as a mesh pre-processing step, so this
dict only *creates* the patch pair; their field values are authored
afterwards by the ordinary Boundary Conditions page.
"""
from foamflow.openfoam.file_system import FileSystem
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
from foamflow.coredb.region_db import RegionDB


class CreateBafflesDict(DictionaryFile):
    """createBafflesDict dictionary writer."""

    def __init__(self, rname: str = ''):
        super().__init__(
            FileSystem.caseRoot(),
            self.systemLocation(rname),
            'createBafflesDict'
        )
        self._rname = rname

    def build(self):
        if self._data is not None:
            return self

        workflow = RegionDB.getBaffleWorkflow(self._rname)
        if workflow is None or not workflow.enabled or not workflow.baffles:
            return self

        self._data = workflow.asDict()
        return self
