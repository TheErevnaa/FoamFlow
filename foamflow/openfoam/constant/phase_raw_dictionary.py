# -*- coding: utf-8 -*-
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
from foamflow.coredb.coredb import CoreDB
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.file_system import FileSystem


class PhaseRawDictionary(DictionaryFile):
    """Raw-driven writer for a per-phase constant/ dictionary.

    Generic carrier for Euler per-phase files that have no first-class
    schema yet (combustionProperties.<phase>, chemistryProperties.<phase> —
    bubbleColumnEvaporatingReacting, titaniaSynthesis). Driven by an
    eulerEuler/<element_tag> element carrying a ``phase`` attribute and a
    YAML body; emits nothing when absent. A '#include' YAML key renders as
    an OpenFOAM include directive (used for chemistryProperties'
    ``#include "reactions.<phase>"``).
    """

    def __init__(self, rname: str, phase_name: str, element_tag: str, object_base: str):
        super().__init__(
            FileSystem.caseRoot(),
            self.constantLocation(rname),
            f'{object_base}.{phase_name}'
        )
        self._rname = rname
        self._phase_name = phase_name
        self._element_tag = element_tag

    def build(self):
        if self._data is not None:
            return self
        try:
            import yaml
            db = CoreDB()
            base = (RegionDB.getXPath(self._rname)
                    + '/phaseInteractions/interactionModels/eulerEuler')
            if not db.exists(base + '/' + self._element_tag):
                return self
            for el in db.getElements(base + '/' + self._element_tag):
                if el.get('phase') == self._phase_name and (el.text or '').strip():
                    data = yaml.safe_load(el.text)
                    if isinstance(data, dict):
                        self._data = data
                    break
        except Exception:
            import logging
            logging.getLogger(__name__).debug(
                '%s raw override skipped for %s',
                self._element_tag, self._phase_name, exc_info=True)
        return self
