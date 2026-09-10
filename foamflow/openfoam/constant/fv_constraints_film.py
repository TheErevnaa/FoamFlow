# -*- coding: utf-8 -*-
from foamflow.openfoam.file_system import FileSystem
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

class FvConstraintsFilm(DictionaryFile):
    """constant/<region>/fvConstraints for film region."""

    def __init__(self, rname: str):
        super().__init__(
            FileSystem.caseRoot(),
            self.constantLocation(rname),
            'fvConstraints'
        )
        self._rname = rname

    def build(self):
        self._data = {}
        return self
