#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum

from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile


class MethodType(Enum):
    NONE         = 'none'
    MANUAL       = 'manual'
    SIMPLE       = 'simple'
    HIERARCHICAL = 'hierarchical'
    KAHIP        = 'kahip'
    METIS        = 'metis'
    SCOTCH       = 'scotch'
    STRUCTURED   = 'structured'
    MULTILEVEL   = 'multiLevel'


class DecomposeParDict(DictionaryFile):
    def __init__(self, casePath, rname: str = '', numCores: int = 1,
                 singleProcessorFaceSets: list[str] = None,
                 method: MethodType = MethodType.SCOTCH):
        super().__init__(casePath, self.systemLocation(rname), 'decomposeParDict')

        self._numCores = int(numCores)
        if self._numCores < 1:
            raise ValueError('numberOfSubdomains must be at least 1.')
        self._rname = rname
        self._method = method if isinstance(method, MethodType) else MethodType(method)

        # V1 intentionally supports only the coefficient-free Scotch method.
        # Other enum members remain for dictionary-reading compatibility.
        if self._method is not MethodType.SCOTCH:
            raise ValueError('FoamFlow V1 supports only the Scotch decomposition method.')

        self._singleProcessorFaceSets = singleProcessorFaceSets if singleProcessorFaceSets is not None else []

    def build(self):
        if self._data is not None:
            return self

        self._data = {
            'numberOfSubdomains': self._numCores,
            'method': self._method.value
        }

        if self._singleProcessorFaceSets:
            self._data.update({
                'constraints': {
                    'processors': {
                        'type': 'singleProcessorFaceSets',
                        'sets': [[s, '-1'] for s in self._singleProcessorFaceSets],
                        'enabled': 'true',
                    }
                }
            })

        return self
