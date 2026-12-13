# -*- coding: utf-8 -*-
"""FF-0105. Which library a function-object type needs before v13 can build it.

`foamRun` does not link `libfieldFunctionObjects.so` or
`libutilityFunctionObjects.so`. Every type registered in them carries
`requiresExplicitLibs: true` and `linkedByDefaultIn: []` in the v13 registry
snapshot, so a `controlDict` that names `volFieldValue` without loading the
library aborts on the first timestep with an unknown-type error -- which is
what a Surface or Volume monitor authored in the GUI used to produce.

The two sets below are the type names those libraries register, taken from
`tools/exhaustive_validation/contracts/openfoam_foundation_v13/
registry_snapshot.json`. They are literals here rather than a read of that file
because the product must not depend on a validation contract at runtime;
`tests/test_the_monitor_the_gui_offers_aborts_the_solver.py` re-derives both
sets from the snapshot and fails if these drift from it.

The library goes in the CASE-LEVEL `libs` list, the way `atmosphericModels` and
`LagrangianCloud` already do, not in a per-function-object `libs` entry:
`V13ControlDictWriter.adjust_function_object` deletes `libs` for every type
outside ('coded', 'age', 'scalarTransport'), and one case-level entry covers
every function object in the case.
"""
from __future__ import annotations

# `lib` and `.so` are added by `ControlDictWriter.adjust_libs`.
FIELD_FUNCTION_OBJECTS_LIB = 'fieldFunctionObjects'
UTILITY_FUNCTION_OBJECTS_LIB = 'utilityFunctionObjects'

FIELD_FUNCTION_OBJECT_TYPES = frozenset({
    'CourantNo', 'Lambda2', 'MachNo', 'PecletNo', 'Q', 'XiReactionRate',
    'add', 'age', 'bXiProgress', 'blendingFactor', 'comfort',
    'components', 'cutLayerAverage', 'cylindrical', 'ddt', 'div',
    'divide', 'enstrophy', 'fieldAverage',
    'fieldCoordinateSystemTransform', 'fieldValueDelta', 'flowType',
    'grad', 'histogram', 'interfaceHeight', 'layerAverage', 'log',
    'mag', 'magSqr', 'multiply', 'nearWallFields',
    'patchCutLayerAverage', 'power', 'pressure', 'processorField',
    'randomise', 'readFields', 'reconstruct', 'regionSizeDistribution',
    'scale', 'shearStress', 'specieAdvectiveFlux',
    'specieDiffusiveFlux', 'specieFlux', 'streamFunction',
    'streamlines', 'subtract', 'surfaceFieldValue',
    'surfaceInterpolate', 'totalEnthalpy', 'tr', 'turbulenceFields',
    'turbulenceIntensity', 'uniform', 'volField', 'volFieldValue',
    'vorticity', 'wallHeatFlux', 'wallHeatTransferCoeff',
    'wallShearStress', 'writeCellCentres', 'writeCellVolumes', 'yPlus',
})

UTILITY_FUNCTION_OBJECT_TYPES = frozenset({
    'checkMesh', 'coded', 'removeObjects', 'residuals', 'setTimeStep',
    'setWriteInterval', 'stopAtClockTime', 'stopAtFile',
    'stopAtTimeStep', 'systemCall', 'time', 'timeActivatedFileUpdate',
    'timeStep', 'userTimeStep', 'writeDictionary', 'writeObjects',
})


def librariesForFunctionObjects(types) -> list:
    """Case-level library names the given function-object types require.

    `types` is whatever the finished `controlDict` actually names, so a type
    the product stops emitting stops pulling its library in, and a type it
    starts emitting brings one without anyone having to remember.

    The utility library is gated on `requires_utilityFunctionObjectsLib`,
    which is what that capability flag has always meant and, until this
    function existed, nothing in production read.
    """
    from foamflow.openfoam.backend_capabilities import get_capabilities

    names = {t for t in types if t}
    libs = []
    if names & FIELD_FUNCTION_OBJECT_TYPES:
        libs.append(FIELD_FUNCTION_OBJECTS_LIB)
    if (names & UTILITY_FUNCTION_OBJECT_TYPES
            and get_capabilities().requires_utilityFunctionObjectsLib):
        libs.append(UTILITY_FUNCTION_OBJECTS_LIB)
    return libs
