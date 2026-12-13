# -*- coding: utf-8 -*-
"""Cloud function objects of OpenFOAM v13 (R2-fix5 FO, GG-796).

The "Cloud" group of the Function Objects page: the 15 ``cloud*`` reports of
``src/Lagrangian/cloudFunctionObjects`` (library ``libLagrangianCloudFunctionObjects``)
and the two Lagrangian-mesh reports ``LagrangianDistribution`` /
``LagrangianFieldValue`` (``src/Lagrangian/LagrangianFunctionObjects``,
``libLagrangianFunctionObjects``).  They act on v13 Lagrangian clouds only
(``framework == 'v13Lagrangian'``); the legacy ``cloudProperties`` clouds have
their own post-processing.

Entries, read from the v13 sources:

* every ``cloud*`` type: ``cloud <name>`` (cloudFunctionObject.C:69
  ``dict.lookup<word>(cloud::typeName)``); the flux, energy, mass, volume, age
  and surface-area types read nothing else (cloudFlux.C, cloudAge.H ... usage
  tables, ``cloud`` is the only property).
* ``cloudSurfaceDistribution`` (cloudSurfaceDistribution.C:60-210): the face
  selection (``select`` + ``patch`` | ``faceZone`` | ``faceSet``, the type is
  inferred when only one key is present), ``field``/``fields`` (exactly one of
  the two), optional ``weightField``/``weightFields``, ``nBins``, ``setFormat``.
* ``LagrangianDistribution`` (LagrangianDistribution.C:58-107): ``Lagrangian``
  (mesh name = cloud name), ``field``/``fields``, optional weight fields,
  ``nBins``, ``setFormat``.
* ``LagrangianFieldValue`` (LagrangianFieldValue.C:108-154, 507): ``Lagrangian``,
  ``field``/``fields``, optional weight fields, ``operation`` (sum, average,
  min, max, minMag, maxMag), optional ``writeLocation``.

The tutorial incompressibleFluid/TJunction (system/functions) writes
``cloudAge``, a whole-cloud ``LagrangianDistribution`` and one
``cloudSurfaceDistribution`` per patch (inlet ``(d)``, outlet1 / outlet2
``(d U)``, nBins 20, setFormat raw, writeControl writeTime).

Each public ``fo*`` function below is the registry's ``monitor`` writer of one
key (``resources/configurations/openfoam_v13_function_objects.yaml``); the
control-dict generator hands it the monitor's ``patches`` (names), ``fields``,
``region`` and ``options``.
"""
from __future__ import annotations

import re; from foamflow.openfoam.generation_report import writer_fault

CLOUD_KEYS = (
    'cloudAge', 'cloudBoundaryCollisionForce', 'cloudBoundaryCollisionNumberFlux',
    'cloudGravitationalPotentialEnergy', 'cloudKineticEnergy', 'cloudLagrangianVolumeFraction',
    'cloudMass', 'cloudMassFlux', 'cloudNumberFlux', 'cloudSurfaceArea',
    'cloudSurfaceAreaPerUnitVolume', 'cloudSurfaceDistribution', 'cloudVolume',
    'cloudVolumeFlux', 'cloudVolumeFraction')
LAGRANGIAN_KEYS = ('LagrangianDistribution', 'LagrangianFieldValue')
CLOUD_GROUP_KEYS = CLOUD_KEYS + LAGRANGIAN_KEYS

# keys that take fields (and optional weight fields)
FIELD_KEYS = ('cloudSurfaceDistribution', 'LagrangianDistribution', 'LagrangianFieldValue')
# keys that bin their values: nBins + setFormat, and (as in the tutorial) written at writeTime
DISTRIBUTION_KEYS = ('cloudSurfaceDistribution', 'LagrangianDistribution')

SELECTIONS = ('patch', 'faceZone', 'faceSet')
# v13 sampling/sampledSet/writers: raw, gnuplot, csv, vtk, ensight (noSetWriter writes nothing)
SET_FORMATS = ('raw', 'gnuplot', 'csv', 'vtk', 'ensight')
# LagrangianFieldValue.H usage table
OPERATIONS = ('sum', 'average', 'min', 'max', 'minMag', 'maxMag')
WRITE_CONTROLS = ('', 'writeTime')

DEFAULT_N_BINS = 20
DEFAULT_SET_FORMAT = 'raw'
DEFAULT_OPERATION = 'sum'

_WORD = re.compile(r'^[A-Za-z_][A-Za-z0-9_.:-]*$')


class CloudReportError(ValueError):
    pass


def defaultOptions(key: str) -> dict:
    """The options a new monitor of `key` starts from."""
    options: dict = {'cloud': ''}
    if key in FIELD_KEYS:
        options['weightFields'] = ''
    if key == 'cloudSurfaceDistribution':
        options['selection'] = 'patch'
        options['selectionName'] = ''
    if key in DISTRIBUTION_KEYS:
        options['nBins'] = DEFAULT_N_BINS
        options['setFormat'] = DEFAULT_SET_FORMAT
        options['writeControl'] = 'writeTime'      # the TJunction tutorial writes them at writeTime
    if key == 'LagrangianFieldValue':
        options['operation'] = DEFAULT_OPERATION
        options['writeLocation'] = False
    return options


def v13CloudNames() -> list[str]:
    """Names of the v13 Lagrangian clouds of the case (the only clouds these reports can read)."""
    try:
        from foamflow.base.model.DPM_model import DPMModelManager, DPMParticleType
        if DPMModelManager.particleType() == DPMParticleType.NONE:
            return []
        clouds = DPMModelManager.properties().clouds or []
    except Exception as exc:                                              # noqa: BLE001 -- no DPM model: no clouds
        writer_fault('cloud_reports.v13CloudNames', exc); return []
    return [c.name for c in clouds if getattr(c, 'framework', '') == 'v13Lagrangian']


def _words(value) -> list[str]:
    if isinstance(value, str):
        value = value.replace(',', ' ').split()
    return [str(v).strip() for v in (value or []) if str(v).strip()]


def cloudReportRefusal(key: str, options: dict | None, patches=(), fields=(), clouds=None) -> str:
    """Why these settings do not make a v13 `key` function object, or ''.

    `clouds` (names of the case's v13 Lagrangian clouds) is looked up when not given;
    pass `[]`-free None to skip nothing.
    """
    options = dict(options or {})
    if key not in CLOUD_GROUP_KEYS:
        return f'"{key}" is not a cloud report.'
    known = v13CloudNames() if clouds is None else list(clouds)
    cloud = str(options.get('cloud') or '').strip()
    if not known:
        return ('This case has no OpenFOAM v13 Lagrangian cloud. Cloud reports act on those only: '
                'add one in the Discrete Phase Model.')
    if not cloud:
        return 'Choose the cloud.'
    if cloud not in known:
        return f'"{cloud}" is not a v13 Lagrangian cloud of this case ({", ".join(known)}).'
    if key in FIELD_KEYS:
        if not _words(fields):
            return 'Enter the cloud fields (for example d or U).'
        if bad := [f for f in _words(fields) + _words(options.get('weightFields')) if not _WORD.match(f)]:
            return f'Not valid field names: {", ".join(bad)}.'
    if key == 'cloudSurfaceDistribution':
        selection = options.get('selection', 'patch')
        if selection not in SELECTIONS:
            return f'The face selection is one of {", ".join(SELECTIONS)}.'
        if selection == 'patch':
            if len(list(patches)) != 1:
                return 'Select one patch (add a monitor per patch for more).'
        elif not _WORD.match(str(options.get('selectionName') or '').strip()):
            return f'Enter the name of the {selection}.'
    if key in DISTRIBUTION_KEYS:
        try:
            if int(options.get('nBins', DEFAULT_N_BINS)) < 1:
                raise ValueError
        except (TypeError, ValueError):
            return 'The number of bins is a whole number of at least 1.'
        if options.get('setFormat', DEFAULT_SET_FORMAT) not in SET_FORMATS:
            return f'The plot format is one of {", ".join(SET_FORMATS)}.'
    if key == 'LagrangianFieldValue' and options.get('operation', DEFAULT_OPERATION) not in OPERATIONS:
        return f'The operation is one of {", ".join(OPERATIONS)}.'
    if options.get('writeControl', '') not in WRITE_CONTROLS:
        return 'The write control is the default or write time.'
    return ''


def _entries(key: str, options: dict | None, patches=(), fields=(), rname: str = '') -> dict:
    options = dict(options or {})
    # structural checks only; "is this a cloud of the case" is the dialog's / generator's business
    if refusal := cloudReportRefusal(key, options, patches, fields, clouds=[str(options.get('cloud') or '').strip() or '?']):
        raise CloudReportError(refusal)
    cloud = str(options['cloud']).strip()
    data: dict = {'type': key}
    data['Lagrangian' if key in LAGRANGIAN_KEYS else 'cloud'] = cloud
    if key == 'cloudSurfaceDistribution':
        selection = options.get('selection', 'patch')
        data[selection] = list(patches)[0] if selection == 'patch' else str(options['selectionName']).strip()
    if key in FIELD_KEYS:
        data['fields'] = _words(fields)
        if weights := _words(options.get('weightFields')):
            data['weightFields'] = weights
    if key in DISTRIBUTION_KEYS:
        data['nBins'] = int(options.get('nBins', DEFAULT_N_BINS))
        data['setFormat'] = options.get('setFormat', DEFAULT_SET_FORMAT)
    if key == 'LagrangianFieldValue':
        data['operation'] = options.get('operation', DEFAULT_OPERATION)
        if options.get('writeLocation'):
            data['writeLocation'] = 'true'
    if options.get('writeControl'):
        data['writeControl'] = options['writeControl']
    if rname := (c if (c := _carrierRegion(cloud)) is not None else rname):  # FA-RL6-5: the carrier region (cloudFunctionObject.C:66-71)
        data['region'] = rname
    return data


def cloudReportEntries(key: str, options: dict | None, patches=(), fields=(), rname: str = '') -> dict:
    """The ``functions`` entry of a cloud report monitor."""
    return _entries(key, options, patches, fields, rname)


# --- registry writer functions: one per key ---------------------------------------------------
def foCloudAge(options: dict, rname: str = '') -> dict:
    return _entries('cloudAge', options, rname=rname)


def foCloudBoundaryCollisionForce(options: dict, rname: str = '') -> dict:
    return _entries('cloudBoundaryCollisionForce', options, rname=rname)


def foCloudBoundaryCollisionNumberFlux(options: dict, rname: str = '') -> dict:
    return _entries('cloudBoundaryCollisionNumberFlux', options, rname=rname)


def foCloudGravitationalPotentialEnergy(options: dict, rname: str = '') -> dict:
    return _entries('cloudGravitationalPotentialEnergy', options, rname=rname)


def foCloudKineticEnergy(options: dict, rname: str = '') -> dict:
    return _entries('cloudKineticEnergy', options, rname=rname)


def foCloudLagrangianVolumeFraction(options: dict, rname: str = '') -> dict:
    return _entries('cloudLagrangianVolumeFraction', options, rname=rname)


def foCloudMass(options: dict, rname: str = '') -> dict:
    return _entries('cloudMass', options, rname=rname)


def foCloudMassFlux(options: dict, rname: str = '') -> dict:
    return _entries('cloudMassFlux', options, rname=rname)


def foCloudNumberFlux(options: dict, rname: str = '') -> dict:
    return _entries('cloudNumberFlux', options, rname=rname)


def foCloudSurfaceArea(options: dict, rname: str = '') -> dict:
    return _entries('cloudSurfaceArea', options, rname=rname)


def foCloudSurfaceAreaPerUnitVolume(options: dict, rname: str = '') -> dict:
    return _entries('cloudSurfaceAreaPerUnitVolume', options, rname=rname)


def foCloudSurfaceDistribution(patches, fields, options: dict, rname: str = '') -> dict:
    return _entries('cloudSurfaceDistribution', options, patches, fields, rname)


def foCloudVolume(options: dict, rname: str = '') -> dict:
    return _entries('cloudVolume', options, rname=rname)


def foCloudVolumeFlux(options: dict, rname: str = '') -> dict:
    return _entries('cloudVolumeFlux', options, rname=rname)


def foCloudVolumeFraction(options: dict, rname: str = '') -> dict:
    return _entries('cloudVolumeFraction', options, rname=rname)


def foLagrangianDistribution(fields, options: dict, rname: str = '') -> dict:
    return _entries('LagrangianDistribution', options, fields=fields, rname=rname)


def foLagrangianFieldValue(fields, options: dict, rname: str = '') -> dict:
    return _entries('LagrangianFieldValue', options, fields=fields, rname=rname)


def _carrierRegion(cloudName: str):
    """The region that carries the case's cloud `cloudName`, or None when unknown."""
    try:
        from foamflow.base.model.DPM_model import DPMModelManager
        from foamflow.coredb import coredb
        from foamflow.openfoam.lagrangian.cloud_placement import carrier_region
        if not coredb.loaded():
            return None
        for c in DPMModelManager.properties().clouds or []:
            if getattr(c, 'name', None) == cloudName:
                return carrier_region(c, coredb.CoreDB().getRegions())
    except Exception:  # noqa: BLE001 -- no project / no DPM model: keep the given region
        return None
    return None
