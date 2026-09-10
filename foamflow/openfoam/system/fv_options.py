#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.system.writers.base import DictWriter
from foamflow.openfoam.system.writers.fv_options_writers import V13FvOptionsWriter
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile


def generateSourceTermField(czname, xpath, fieldType):
    writer = DictWriter.for_backend(V13FvOptionsWriter)
    data = {
        'type': writer.source_term_type(),
        'cellZone': _cell_zone_value(czname),
        'volumeMode': _generateVolumeMode(xpath),
        'sources': _generateInjectionRate(xpath, fieldType, writer)
    }
    return data


def generateFixedValueField(czname, xpath, fieldType):
    db = CoreDBReader()
    writer = DictWriter.for_backend(V13FvOptionsWriter)
    return {
        'type': writer.fixed_value_type(),
        'cellZone': _cell_zone_value(czname),
        'fieldValues': {
            fieldType: db.getValue(xpath)
        }
    }


def _cell_zone_value(czname):
    return 'all' if czname == 'All' else czname


def _generateVolumeMode(xpath):
    db = CoreDBReader()
    unitValue = db.getValue(xpath + '/unit')

    if unitValue == 'valueForEntireCellZone':
        return 'absolute'
    if unitValue == 'valuePerUnitVolume':
        return 'specific'

    raise ValueError(f'Unsupported source unit: {unitValue}')


def _generateInjectionRate(xpath, fieldType, writer) -> dict:
    db = CoreDBReader()

    if fieldType in ['nuTilda', 'k', 'epsilon', 'omega']:
        valueType = 'constant'
    else:
        valueType = db.getValue(xpath + '/specification')

    return writer.format_injection_rate(fieldType, valueType, xpath, db)


class FvOptions(DictionaryFile):
    """Compatibility writer.

    OpenFOAM Foundation v13 routes cell-zone models to constant/fvModels and
    constraints to system/fvConstraints. This writer intentionally stays empty
    so legacy system/fvModels entries are not emitted.
    """

    def __init__(self, rname: str):
        self._writer = DictWriter.for_backend(V13FvOptionsWriter)
        super().__init__(FileSystem.caseRoot(), self.systemLocation(rname), self._writer.file_name())

    def build(self):
        if self._data is None:
            self._data = {}
        return self
