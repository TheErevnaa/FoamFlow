# -*- coding: utf-8 -*-
"""Custom function object monitor (R2-fix2 K).

The Monitors page offered only the function objects FoamFlow has a dialog
for, so a case could not ask OpenFOAM v13 for streamlines, a graphCell line
graph, rigidBodyState, phaseMap, a user ``coded`` object, ``tr``,
``writeObjects`` and the other v13 function objects the tutorials use
(round-2 GG-026 ... GG-988).  This monitor lets the user pick any v13
function-object ``type`` and type its entries in OpenFOAM dictionary syntax.

* The type list is v13's own: ``V13_FUNCTION_OBJECT_LIBRARIES`` is the
  functionObject run-time selection table of the v13 registry snapshot
  (``tools/exhaustive_validation/contracts/openfoam_foundation_v13/
  registry_snapshot.json``, ``tables.functionObject``) with each type's
  owning library; ``tests/test_r2w2_K_custom_function_object.py`` re-derives
  it from the snapshot.  Cloud *models* (``libLagrangianCloud.so``) are left
  out: they are clouds, not monitors.
* The starter bodies are the v13 ``etc/caseDicts/functions`` templates with
  their ``#includeEtc`` .cfg files resolved (cited per starter), or, for the
  types that ship no template, the entries the v13 tutorials write.
* The library goes into the case-level ``libs`` (FF-0105): a per-object
  ``libs`` entry is dropped by ``V13ControlDictWriter.adjust_function_object``
  for every type but coded/age/scalarTransport.
"""
from __future__ import annotations

# type -> owning library, for the types v13 registers with
# requiresExplicitLibs true (foamRun links none of them).  Types v13 links by
# default in the solver modules map to ''.
V13_FUNCTION_OBJECT_LIBRARIES: dict[str, str] = {
    **dict.fromkeys((
        'cloudAge', 'cloudBoundaryCollisionForce', 'cloudBoundaryCollisionNumberFlux',
        'cloudGravitationalPotentialEnergy', 'cloudKineticEnergy', 'cloudLagrangianVolumeFraction',
        'cloudMass', 'cloudMassFlux', 'cloudNumberFlux', 'cloudSurfaceArea',
        'cloudSurfaceAreaPerUnitVolume', 'cloudSurfaceDistribution', 'cloudVolume',
        'cloudVolumeFlux', 'cloudVolumeFraction'), 'LagrangianCloudFunctionObjects'),
    **dict.fromkeys(('LagrangianDistribution', 'LagrangianFieldValue'), 'LagrangianFunctionObjects'),
    **dict.fromkeys(('adjustTimeStepToChemistry', 'reactionRates', 'specieReactionRates'), ''),
    **dict.fromkeys(('Qdot', 'adjustTimeStepToCombustion'), ''),
    **dict.fromkeys((
        'CourantNo', 'Lambda2', 'MachNo', 'PecletNo', 'Q', 'XiReactionRate', 'add', 'age',
        'bXiProgress', 'blendingFactor', 'comfort', 'components', 'cutLayerAverage',
        'cylindrical', 'ddt', 'div', 'divide', 'enstrophy', 'fieldAverage',
        'fieldCoordinateSystemTransform', 'fieldValueDelta', 'flowType', 'grad', 'histogram',
        'interfaceHeight', 'layerAverage', 'log', 'mag', 'magSqr', 'multiply', 'nearWallFields',
        'patchCutLayerAverage', 'power', 'pressure', 'processorField', 'randomise', 'readFields',
        'reconstruct', 'regionSizeDistribution', 'scale', 'shearStress', 'specieAdvectiveFlux',
        'specieDiffusiveFlux', 'specieFlux', 'streamFunction', 'streamlines', 'subtract',
        'surfaceFieldValue', 'surfaceInterpolate', 'totalEnthalpy', 'tr', 'turbulenceFields',
        'turbulenceIntensity', 'uniform', 'volField', 'volFieldValue', 'vorticity',
        'wallHeatFlux', 'wallHeatTransferCoeff', 'wallShearStress', 'writeCellCentres',
        'writeCellVolumes', 'yPlus'), 'fieldFunctionObjects'),
    'fvModel': '',
    'fluidMaxDeltaT': '',
    'writeVTK': 'foamToVTK',
    **dict.fromkeys(('forceCoeffs', 'forces', 'movingForces'), 'forces'),
    'multiValveEngineState': 'fvMeshMoversMultiValveEngine',
    **dict.fromkeys(('cloudInfo', 'dsmcFields', 'particles', 'stopAtEmptyClouds'), 'lagrangianFunctionObjects'),
    'meshToMeshAdjustTimeStep': 'meshToMeshTopoChanger',
    **dict.fromkeys(('massFractions', 'moleFractions'), ''),
    **dict.fromkeys((
        'adjustTimeStepToNucleation', 'phaseForces', 'phaseMap', 'populationBalanceMoments',
        'populationBalanceSetSizeDistribution', 'populationBalanceSizeDistribution',
        'wallBoilingProperty'), 'multiphaseEulerFunctionObjects'),
    'rigidBodyForces': 'rigidBodyForces',
    **dict.fromkeys(('rigidBodyPoints', 'rigidBodyState'), 'rigidBodyState'),
    **dict.fromkeys(('patchProbes', 'probes', 'sets', 'surfaces'), ''),
    **dict.fromkeys(('sixDoFRigidBodyControl', 'sixDoFRigidBodyState'), 'sixDoFRigidBodyState'),
    **dict.fromkeys(('phaseScalarTransport', 'scalarTransport'), 'solverFunctionObjects'),
    **dict.fromkeys((
        'checkMesh', 'coded', 'removeObjects', 'residuals', 'setTimeStep', 'setWriteInterval',
        'stopAtClockTime', 'stopAtFile', 'stopAtTimeStep', 'systemCall', 'time',
        'timeActivatedFileUpdate', 'timeStep', 'userTimeStep', 'writeDictionary',
        'writeObjects'), 'utilityFunctionObjects'),
}

V13_FUNCTION_OBJECT_TYPES = tuple(sorted(V13_FUNCTION_OBJECT_LIBRARIES, key=str.lower))


# Starter entries, filled in when the user picks a starter.  Each one is the
# v13 template (etc/caseDicts/functions/<path>) with its .cfg resolved and its
# <placeholders> left for the user, minus the `type` and `libs` lines.
STARTERS: dict[str, tuple[str, str]] = {
    # streamlines/streamlinesLine + streamlines/streamlines.cfg
    'streamlinesLine': ('streamlines', (
        'executeControl  writeTime;\nwriteControl    writeTime;\nsetFormat       vtk;\n'
        'lifeTime        10000;\nnSubCycle       5;\ncloudName       particleTracks;\n'
        'direction       both;\nfields          (U p);\nseedSampleSet\n{\n'
        '    type        lineUniform;\n    start       (0 0 0);\n    end         (1 0 0);\n'
        '    nPoints     20;\n    axis        x;\n}\n')),
    # graphs/graphCell + graphCell.cfg + graph.cfg
    'graphCell': ('sets', (
        'writeControl    writeTime;\ninterpolationScheme cellPoint;\nsetFormat       raw;\n'
        'fields          (U);\nsets\n{\n    line\n    {\n        type    lineCell;\n'
        '        axis    distance;\n        start   (0 0 0);\n        end     (1 0 0);\n    }\n}\n')),
    # graphs/graphUniform + graphUniform.cfg + graph.cfg
    'graphUniform': ('sets', (
        'writeControl    writeTime;\ninterpolationScheme cellPoint;\nsetFormat       raw;\n'
        'fields          (U);\nsets\n{\n    line\n    {\n        type    lineUniform;\n'
        '        axis    distance;\n        start   (0 0 0);\n        end     (1 0 0);\n'
        '        nPoints 100;\n    }\n}\n')),
    # surface/cutPlaneSurface + cutPlaneSurface.cfg + surface.cfg
    'cutPlaneSurface': ('surfaces', (
        'writeControl    writeTime;\nsurfaceFormat   vtk;\ninterpolationScheme cellPoint;\n'
        'fields          (U p);\nsurfaces\n{\n    cutPlane\n    {\n        type        cutPlane;\n'
        '        interpolate true;\n        planeType   pointAndNormal;\n'
        '        point       (0 0 0);\n        normal      (1 0 0);\n    }\n}\n')),
    # surfaceFieldValue/patchFlowRate + patchValue.cfg + surfaceValue.cfg
    'patchFlowRate': ('surfaceFieldValue', (
        'writeControl    timeStep;\nwriteInterval   1;\nwriteFields     false;\n'
        'patch           inlet;\nfields          (phi);\noperation       sum;\n')),
    # fields/tr
    'tr': ('tr', 'field           UPrime2Mean;\nexecuteControl  writeTime;\nwriteControl    writeTime;\n'),
    # fields/enstrophy
    'enstrophy': ('enstrophy', 'field           U;\nexecuteControl  writeTime;\nwriteControl    writeTime;\n'),
    # control/writeObjects
    'writeObjects': ('writeObjects', 'objects         (p);\nwriteControl    writeTime;\n'),
    # multiphase/phaseMap
    'phaseMap': ('phaseMap', 'writeControl    writeTime;\n'),
    # fields/cylindrical + cylindrical.cfg
    'cylindrical': ('cylindrical', (
        'field           U;\norigin          (0 0 0);\naxis            (0 0 1);\n'
        'executeControl  writeTime;\nwriteControl    writeTime;\n')),
    # no template: tutorials/incompressibleVoF/planingHullW3/system/functions
    'rigidBodyState': ('rigidBodyState', 'angleUnits      [deg];\nangularVelocityUnits [deg/s];\n'),
    # no template: tutorials/incompressibleFluid/wingMotion/wingMotion2D_transient
    'sixDoFRigidBodyState': ('sixDoFRigidBodyState', 'angleUnits      [deg];\n'),
    # no template: codedFunctionObject (src/OpenFOAM/db/functionObjects/...codedFunctionObject)
    'coded': ('coded', (
        'codeInclude\n#{\n    #include "volFields.H"\n#};\n'
        'codeWrite\n#{\n    const volScalarField& p = mesh().lookupObject<volScalarField>("p");\n'
        '    Info<< "max(p) = " << gMax(p) << endl;\n#};\nwriteControl    writeTime;\n')),
}


class CustomFunctionObjectError(ValueError):
    pass


def parseEntries(body: str) -> dict:
    """The entries the user typed, as a dict (PyFoam's dictionary parser)."""
    from PyFoam.RunDictionary.ParsedParameterFile import FoamStringParser
    text = (body or '').strip()
    if not text:
        return {}
    try:
        data = FoamStringParser(text).data
    except Exception as e:                                     # noqa: BLE001
        raise CustomFunctionObjectError(f'The entries are not a valid OpenFOAM dictionary: {e}') from e
    return dict(data or {})


def customRefusal(options: dict) -> str:
    """Why these options do not make a v13 function object, or ''."""
    options = options or {}
    foType = str(options.get('type') or '').strip()
    if foType not in V13_FUNCTION_OBJECT_LIBRARIES:
        return (f'"{foType}" is not an OpenFOAM v13 function object type.' if foType
                else 'Choose the function object type.')
    try:
        entries = parseEntries(options.get('entries', ''))
    except CustomFunctionObjectError as e:
        return str(e)
    if 'type' in entries and str(entries['type']) != foType:
        return f'The entries set type {entries["type"]}; the type is chosen above ({foType}).'
    return ''


def foCustomMonitor(options: dict, rname: str = '') -> dict:
    """The ``functions`` entry of a custom function-object monitor."""
    if refusal := customRefusal(options):
        raise CustomFunctionObjectError(refusal)
    entries = parseEntries(options.get('entries', ''))
    entries.pop('type', None)
    # A per-object libs entry the user typed is DROPPED (never written): the
    # library goes to the case-level list, see librariesForCustomTypes.
    entries.pop("libs", None)
    data = {'type': str(options['type']).strip(), **entries}
    if rname and 'region' not in data:
        data['region'] = rname
    return data


def librariesForCustomTypes(types) -> list[str]:
    """Case-level libraries (bare names) the custom types need."""
    out = []
    for t in types:
        lib = V13_FUNCTION_OBJECT_LIBRARIES.get(t)
        if lib and lib not in out:
            out.append(lib)
    return out


# --------------------------------------------------------------------------- fx11 (guard C3, DF-23 extension)
# A custom forceCoeffs monitor is a raw forceCoeffs dict: the case writer refuses it without a pitchAxis, or with a
# zero one (control_dict_writers.py _normalise_v13_fo_selectors -> force_coeffs.rawPitchAxisRefusal; v13
# forceCoeffs.C:167-168 reads pitchAxis with no default and divides it by its magnitude). The monitor's OK
# (commands/monitors/fo_rules.py _options, which the dialog and monitors.function_object.create / .edit both run)
# refuses it with this text, so Generate only backstops a project stored before. Appended: no cited line moves.
def customPitchAxisRefusal(options: dict, name: str | None = None) -> str:
    """Why the custom function object ``options`` (type + typed entries) would be refused by the case writer's
    forceCoeffs pitchAxis rule, or ''. ``name``: the monitor's name (Generate names the dict by its function-object
    word; the text is otherwise the same). Entries that do not parse are customRefusal's."""
    options = options or {}
    if str(options.get('type') or '').strip() != 'forceCoeffs':
        return ''
    try:
        entries = parseEntries(options.get('entries', ''))
    except CustomFunctionObjectError:
        return ''
    from foamflow.openfoam.function_objects.force_coeffs import rawPitchAxisRefusal
    return rawPitchAxisRefusal({'type': 'forceCoeffs', **entries}, name) or ''


# GW.7 n2: the other v13 templates (cellMin, streamlinesPatch, wallsSurface ...). Appended: no cited line moves.
from foamflow.openfoam.function_objects.custom_starters import TEMPLATES as _TEMPLATES  # noqa: E402

STARTERS.update(_TEMPLATES)
