#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PyFoam.RunDictionary.ParsedParameterFile import ParsedParameterFile

from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.openfoam.file_system import FileSystem


class CellZonesToRegions(DictionaryFile):
    def __init__(self):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(), 'cellZonesToRegions')

    def loadCellZones(self):
        return ParsedParameterFile(self.fullPath()).content['fluentCellZones']

    def loadRegions(self):
        """The regions the dialog wrote: {name: {'cellZones': [...], 'type': 'fluid'|'solid'}}."""
        regions = ParsedParameterFile(self.fullPath()).content['regions']

        return {name: {'cellZones': list(info['cellZones']), 'type': info['type']}
                for name, info in dict(regions).items()}

    def setCellZoneTypes(self, cellZones):
        """Record the zones found in the Fluent mesh, before the regions are chosen."""
        self._data = {'fluentCellZones': cellZones}

        return self

    def setCellZoneRegions(self, cellZones, regions):
        self._data = {
            'fluentCellZones': cellZones,
            'regions': regions
        }

        return self

    def setSingleCellZone(self, cellZone):
        self._data = {
            'fluentCellZones': {
                cellZone: 'fluid'
            },
            'regions': {
                'region': {
                    'cellZones': [cellZone],
                    'type': 'fluid'
                }
            }
        }

        return self
