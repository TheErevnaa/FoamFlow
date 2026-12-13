# -*- coding: utf-8 -*-
"""Locate and read a function object's output under ``postProcessing``.

File names are the ones OpenFOAM 13 writes (D-26): ``forces`` writes
``forces.dat`` and ``forceCoeffs`` writes ``forceCoeffs.dat``. Reading goes
through ``post_file_reader`` (W2-B parser contract): column names are those
documented there, and ``read_function_object_output`` returns the whole
restart history combined by rows (later segment wins).
"""
from __future__ import annotations

from pathlib import Path

from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.post_processing.post_file_reader import (outputSegments, readFunctionObjectOutput,
                                                                readPostFile)


_OUTPUT_FILE_BY_TYPE = {
    'forces': 'forces.dat',
    'forceCoeffs': 'forceCoeffs.dat',
    'power': 'power.dat',
    'fieldMinMax': 'fieldMinMax.dat',
    'fieldAverage': 'fieldAverage.dat',
    'cutLayerAverage': 'cutLayerAverage.xy',    # v13 raw profile (GFX-FU-027)
    'surfaceFieldValue': 'surfaceFieldValue.dat',
    'volFieldValue': 'volFieldValue.dat',
}


def expected_output_file(function_object_type: str) -> str:
    return _OUTPUT_FILE_BY_TYPE.get(function_object_type, f'{function_object_type}.dat')


def _function_dir(function_name: str, region: str = '') -> Path:
    return FileSystem.postProcessingPath(region) / function_name


def latest_function_object_output(function_name: str, function_object_type: str, region: str = '') -> Path | None:
    """The newest segment file (by start time; directories that are not a
    time are ignored), or None."""
    files = outputSegments(_function_dir(function_name, region), expected_output_file(function_object_type))
    return files[-1] if files else None


def read_latest_function_object_output(function_name: str, function_object_type: str, region: str = ''):
    """The newest segment only, or None when there is no output."""
    path = latest_function_object_output(function_name, function_object_type, region)
    if path is None:
        return None
    return readPostFile(path)


def read_function_object_output(function_name: str, function_object_type: str, region: str = ''):
    """The whole restart history (empty frame when there is no output)."""
    return readFunctionObjectOutput(_function_dir(function_name, region),
                                    expected_output_file(function_object_type))
