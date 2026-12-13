#!/usr/bin/env python
# -*- coding: utf-8 -*-

import tempfile
from enum import Enum
from pathlib import Path
from typing import Any

from PyFoam.Basics.FoamFileGenerator import FoamFileGenerator

from foamflow_core.openfoam.constants import Directory
from resources import resource


VERSION = '2.0'


class Format(Enum):
    FORMAT_ASCII = 'ascii'


class DataClass(Enum):
    CLASS_DICTIONARY = 'dictionary'
    CLASS_VOL_SCALAR_FIELD = 'volScalarField'
    CLASS_VOL_VECTOR_FIELD = 'volVectorField'
    CLASS_VOL_TENSOR_FIELD = 'volTensorField'
    CLASS_VOL_SYMM_TENSOR_FIELD = 'volSymmTensorField'
    CLASS_VECTOR_FIELD = 'vectorField'
    CLASS_POINT_VECTOR_FIELD = 'pointVectorField'
    CLASS_POINT_SCALAR_FIELD = 'pointScalarField'
    CLASS_SURFACE_SCALAR_FIELD = 'surfaceScalarField'
    # OpenFOAM 13 Lagrangian cloud fields (0/Lagrangian/<cloud>/). These are
    # per-parcel fields, not mesh fields, and the solver checks the class on
    # read -- a `volScalarField` header here is rejected.
    CLASS_LAGRANGIAN_SCALAR_FIELD = 'LagrangianScalarField'
    CLASS_LAGRANGIAN_VECTOR_FIELD = 'LagrangianVectorField'


class DictionaryFile:
    def __init__(self, casePath: Path, location:Path, objectName: str,
                 class_=DataClass.CLASS_DICTIONARY, format_=Format.FORMAT_ASCII, data=None):
        self._header = {
            'version': VERSION,
            'format': format_.value,
            'class': class_.value,
            'location': Path(location).as_posix(),  # FF-0892: POSIX separators in FoamFile location on Windows too
            'object': objectName
        }
        self._data: dict[str, Any] = data
        self._casePath: Path = casePath

    def isBuilt(self):
        return self._data is not None

    def constantLocation(cls, subPath=''):
        return Path(Directory.CONSTANT_DIRECTORY_NAME) / subPath

    def boundaryLocation(cls, rname, time):
        return Path(time) / rname

    def systemLocation(cls, subPath=''):
        return Path(Directory.SYSTEM_DIRECTORY_NAME) / subPath

    def polyMeshLocation(cls, rname=''):
        return Path(Directory.CONSTANT_DIRECTORY_NAME) / rname / Directory.POLY_MESH_DIRECTORY_NAME

    def fullPath(self, processorNo=None) -> Path:
        processorDir = '' if processorNo is None else f'processor{processorNo}'
        return self._casePath / processorDir / self._header['location'] / self._header['object']

    def asDict(self):
        return self._data

    def write(self):
        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        if get_backend() == OpenFoamBackend.OPENFOAM_V13 and self._data is not None:
            from foamflow.openfoam.system.writers.forbidden_keywords import validate_v13_dict
            validate_v13_dict(self._data, self._header['object'])
        self._write()

    def writeAtomic(self):
        if self._data:
            with tempfile.NamedTemporaryFile(mode='w', delete=False, dir=self.fullPath().parent) as f:
                f.write(str(FoamFileGenerator(self._data, header=self._header)))
                p = Path(f.name)
            p.replace(self.fullPath())

    def copyFromResource(self, src):
        resource.copy(src, self.fullPath())

    def _setFormat(self, fileFormat: Format):
        self._header['format'] = fileFormat.value

    def _setClass(self, dataClass: DataClass):
        self._header['class'] = dataClass.value

    def _write(self, processorNo=None):
        path = self.fullPath(processorNo)
        if self._data:
            text = str(FoamFileGenerator(self._data, header=self._header))   # FA-A57-3: before the file is truncated
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, 'w', encoding='utf-8') as f:
                f.write(text)
        else:
            path.unlink(missing_ok=True)

    def _boolToYN(self, bool):
        return 'yes' if bool else 'no'
