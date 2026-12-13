#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""GG-373: initialise a region from a previous case (mapFields / mapFieldsPar).

The settings live in the optional <initialization>/<mapFields> block of a region
(off when the block is absent or ``enabled`` is false), so a project that never
uses it writes and runs exactly what it did before.

OpenFOAM 13 facts this follows (applications/utilities/preProcessing):
  * mapFields <sourceCase> [-consistent] [-sourceTime <t|latestTime>]
    [-sourceRegion r] [-targetRegion r]. It always maps Lagrangian clouds too
    (mapMeshes.C calls mapLagrangian); it has no -noLagrangian.
  * mapFieldsPar takes the same arguments plus -noLagrangian, and runs serial or
    with -parallel. incompressibleFluid/hopperParticles/hopperEmptying runs
    ``mapFieldsPar ../hopperInitialState -sourceTime latestTime`` in parallel.
  * Without -consistent both read system/mapFieldsDict of the TARGET case root
    (runTimeTarget.system(), not a region subdirectory), MUST_READ, with
    patchMap and cuttingPatches.
"""

from foamflow.coredb import coredb
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.file_system import FileSystem
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile


def mapFieldsXPath(rname: str) -> str:
    return RegionDB.getXPath(rname) + '/initialization/mapFields'


def mapFieldsSettings(rname: str, db=None):
    """The region's mapping settings, or None when mapping is off.

    Off means: no <mapFields> block, ``enabled`` not true, or no source case.
    """
    db = db if db is not None else coredb.CoreDB()
    xpath = mapFieldsXPath(rname)
    try:
        if not db.exists(xpath) or db.getValue(xpath + '/enabled') != 'true':
            return None
        source = (db.getValue(xpath + '/sourceCase') or '').strip()
        if not source:
            return None
        return {
            'sourceCase': source,
            'consistent': db.getValue(xpath + '/consistent') == 'true',
            'sourceTime': (db.getValue(xpath + '/sourceTime') or '').strip() or 'latestTime',
            'mapLagrangian': db.getValue(xpath + '/mapLagrangian') == 'true',
        }
    except LookupError:
        return None


def mapFieldsCommand(rname: str, settings: dict, parallel: bool) -> list[str]:
    """Program and arguments (without -case / -parallel) for one region.

    mapFieldsPar in parallel. In serial, mapFields when Lagrangian clouds are to
    be mapped (it always maps them), otherwise mapFieldsPar -noLagrangian, the
    only v13 utility that can leave the clouds alone.
    """
    program = 'mapFieldsPar' if parallel or not settings['mapLagrangian'] else 'mapFields'
    args = [program, settings['sourceCase'], '-sourceTime', settings['sourceTime']]
    if settings['consistent']:
        args.append('-consistent')
    if program == 'mapFieldsPar' and not settings['mapLagrangian']:
        args.append('-noLagrangian')
    if rname:
        args += ['-sourceRegion', rname, '-targetRegion', rname]
    return args


class MapFieldsDict(DictionaryFile):
    """system/mapFieldsDict, written while any region maps from a previous case.

    An empty patchMap/cuttingPatches maps patches by name, as the
    hopperParticles tutorial does. Removed again (empty data) when no region
    maps, so the file never lingers in a case that stopped using it.
    """

    def __init__(self):
        super().__init__(FileSystem.caseRoot(), self.systemLocation(), 'mapFieldsDict')

    def build(self):
        if self._data is not None:
            return self
        db = coredb.CoreDB()
        if any(mapFieldsSettings(rname, db) for rname in db.getRegions()):
            self._data = {'patchMap': [], 'cuttingPatches': []}
        return self
