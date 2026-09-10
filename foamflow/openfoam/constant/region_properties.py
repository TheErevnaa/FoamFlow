#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PyFoam.RunDictionary.ParsedParameterFile import ParsedParameterFile

from foamflow_core.openfoam.constants import Directory
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.base.material.material import Phase
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.file_system import FileSystem, FileLoadingError
from foamflow_core.openfoam.polymesh import isPolyMesh


class RegionProperties(DictionaryFile):
    def __init__(self):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(), Directory.REGION_PROPERTIES_FILE_NAME)

        self._data = None

    @classmethod
    def loadRegions(cls, path):
        regions = []
        regionPropFile = path / Directory.REGION_PROPERTIES_FILE_NAME

        if regionPropFile.is_file():
            regionsDict = ParsedParameterFile(regionPropFile).content['regions']
            for i in range(1, len(regionsDict), 2):
                for region in regionsDict[i]:
                    if not path.joinpath(region).is_dir():
                        raise FileLoadingError(f'"{region}" directory not found.')
                    regions.append(region)
        else:
            # Fallback for multi-region cases without regionProperties file (e.g. CHT in OF13)
            for entry in path.iterdir():
                if entry.is_dir() and entry.name not in ('polyMesh', 'geometry', 'baffle3D_orig', 'fluid_orig'):
                    if entry.joinpath('polyMesh', 'boundary').is_file() or entry.joinpath('polyMesh', 'boundary.gz').is_file():
                        regions.append(entry.name)

        if regions:
            for g in regions:
                if not isPolyMesh(path.joinpath(f'{g}/polyMesh')):
                    raise FileLoadingError('Cannot find polyMesh files,')

        return regions if regions else ['']

    def setRegions(self, fluids, solids):
        self._data = {
            'regions': [
                'fluid',
                fluids,
                'solid',
                solids
            ]
        }

        return self

    def build(self):
        fluids = []
        solids = []
        for rname in CoreDBReader().getRegions():
            if RegionDB.getPhase(rname) == Phase.SOLID:
                solids.append(rname)
            else:
                fluids.append(rname)

        return self.setRegions(fluids, solids)
