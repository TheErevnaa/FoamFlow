# -*- coding: utf-8 -*-
from __future__ import annotations

from pathlib import Path

from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.post_processing.post_file_reader import readPostFile


_OUTPUT_FILE_BY_TYPE = {
    'forces': 'force.dat',
    'forceCoeffs': 'coefficient.dat',
    'power': 'power.dat',
    'fieldMinMax': 'fieldMinMax.dat',
    'fieldAverage': 'fieldAverage.dat',
    'cutLayerAverage': 'cutLayerAverage.dat',
    'surfaceFieldValue': 'surfaceFieldValue.dat',
    'volFieldValue': 'volFieldValue.dat',
}


def expected_output_file(function_object_type: str) -> str:
    return _OUTPUT_FILE_BY_TYPE.get(function_object_type, f'{function_object_type}.dat')


def latest_function_object_output(function_name: str, function_object_type: str, region: str = '') -> Path | None:
    root = FileSystem.postProcessingPath(region) / function_name
    filename = expected_output_file(function_object_type)
    files = sorted(root.glob(f'*/{filename}'), key=lambda path: float(path.parent.name))
    return files[-1] if files else None


def read_latest_function_object_output(function_name: str, function_object_type: str, region: str = ''):
    path = latest_function_object_output(function_name, function_object_type, region)
    if path is None:
        return None
    return readPostFile(path)
