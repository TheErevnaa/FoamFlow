#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Fluent mesh import on the OpenFOAM v13 runtime.

BARAM's own ``fluentToFoam`` utility (and its TCP "Proceed" handshake, which
paused the utility between reading the cell zones and splitting the regions)
does not exist in v13, which ships only ``fluentMeshToFoam`` and
``fluent3DMeshToFoam`` (FF-0194). The import is therefore two steps:

1. ``waitCellZonesInfo``: convert with ``fluentMeshToFoam -writeSets
   -writeZones``, read the cell zone names from the converted
   ``constant/polyMesh/cellZones`` and each zone's type (fluid or solid) from
   the zone declarations of the Fluent file, and record them in
   ``constant/cellZonesToRegions`` (``fluentCellZones``) for the regions dialog.
2. ``cellZonesToRegions``: once the dialog has written ``regions`` into the same
   file, merge the zones of each region into one cell zone named after the
   region, split with ``splitMeshRegions -cellZonesOnly`` and write
   ``constant/regionProperties``.
"""

import asyncio
import logging
import re
import shutil

from pathlib import Path

from foamflow_core.exception import CanceledException
from foamflow_core.openfoam.constants import Directory
from foamflow_core.run import RunUtility

from foamflow.openfoam.constant.cell_zones_to_regions import CellZonesToRegions
from foamflow.openfoam.constant.region_properties import RegionProperties
from foamflow.openfoam.file_system import FileSystem

logger = logging.getLogger(__name__)

FLUENT_CONVERTER = ('fluentMeshToFoam', '-writeSets', '-writeZones')
SPLIT_COMMAND = ('splitMeshRegions', '-cellZonesOnly', '-noFields')

# fluentMeshToFoam writes the cell zones only when the file has more than one.
# These are written by -writeZones/-writeSets and are rebuilt per region.
_ZONE_ARTIFACTS = ('faceZones', 'boundaryAdjacentCellZones')

# (45 (zone-id type name)()) and the older (39 ...) form; the id is decimal.
_ZONE_DECLARATION = re.compile(rb'\(\s*(?:45|39)\s*\(\s*(\d+)\s+(\S+)\s+([^)\s]+)\s*\)')
# (12 (zone-id first last type element-type)): hex fields; type 0 is the
# declaration section (zone-id 0) or a dead zone, neither of which holds cells.
_CELL_SECTION = re.compile(
    rb'\(\s*(?:12|2012|3012)\s*\(\s*([0-9a-fA-F]+)\s+([0-9a-fA-F]+)\s+([0-9a-fA-F]+)\s+([0-9a-fA-F]+)')

_ZONE_ENTRY = re.compile(
    r'([^\s{}()]+)\s*\{[^{}]*?cellLabels\s+(?:List<label>\s*)?(\d+)\s*\(([^)]*)\)', re.S)


class FluentImportError(RuntimeError):
    pass


def readFluentCellZoneTypes(path) -> dict:
    """Return {zone name: 'fluid' | 'solid'} for the cell zones of a Fluent mesh file.

    Only the zone declarations are read, line by line (the file may be large
    and binary). A zone is a cell zone when a cell section (12/2012/3012) uses its id.
    """
    cellZoneIds = []
    declarations = {}

    with open(path, 'rb') as f:
        for line in f:
            line = line.lstrip()
            if not line.startswith(b'('):
                continue

            match = _CELL_SECTION.match(line)
            if match:
                zoneId = int(match.group(1), 16)
                if zoneId != 0 and int(match.group(4), 16) != 0 and zoneId not in cellZoneIds:
                    cellZoneIds.append(zoneId)
                continue

            match = _ZONE_DECLARATION.match(line)
            if match:
                declarations[int(match.group(1))] = (match.group(2).decode('latin-1').lower(),
                                                     match.group(3).decode('latin-1'))

    zones = {}
    for zoneId in cellZoneIds:
        if zoneId in declarations:
            zoneType, name = declarations[zoneId]
            zones[name] = 'solid' if zoneType == 'solid' else 'fluid'

    return zones


def readCellZoneLabels(path) -> dict:
    """Read an ascii constant/polyMesh/cellZones: {zone name: [cell labels]}."""
    text = Path(path).read_text(encoding='latin-1')
    if re.search(r'format\s+binary\s*;', text[:2000]):
        raise FluentImportError('The converted cellZones file is binary; set writeFormat to ascii.')

    zones = {}
    for match in _ZONE_ENTRY.finditer(text):
        labels = [int(v) for v in match.group(3).split()]
        if len(labels) != int(match.group(2)):
            raise FluentImportError(f'Cell zone "{match.group(1)}" has a malformed cell list.')
        zones[match.group(1)] = labels

    if not zones and 'cellLabels' in text:
        raise FluentImportError('The cellZones file could not be read.')

    return zones


def writeCellZoneLabels(path, zones: dict):
    lines = [
        'FoamFile', '{', '    format      ascii;', '    class       cellZoneList;',
        '    location    "constant/polyMesh";', '    object      cellZones;', '}', '',
        str(len(zones)), '(']
    for name, labels in zones.items():
        lines += [name, '{', '    type            cellZone;',
                  f'    cellLabels      List<label> {len(labels)}({" ".join(str(c) for c in labels)});', '}', '']
    lines += [')', '']

    Path(path).write_text('\n'.join(lines), encoding='utf-8')


def mergeZonesIntoRegions(zoneLabels: dict, regions: dict) -> dict:
    """Return {region name: sorted cell labels} merging the cell zones of each region.

    Raises FluentImportError when a region names an unknown zone, a zone is in
    two regions, or a zone is in no region (its cells would be lost).
    """
    merged = {}
    assigned = {}
    for rname, info in regions.items():
        labels = set()
        for zone in info['cellZones']:
            if zone not in zoneLabels:
                raise FluentImportError(f'Cell zone "{zone}" does not exist in the converted mesh.')
            if zone in assigned:
                raise FluentImportError(f'Cell zone "{zone}" is in both "{assigned[zone]}" and "{rname}".')
            assigned[zone] = rname
            labels.update(zoneLabels[zone])
        merged[rname] = sorted(labels)

    missing = [z for z in zoneLabels if z not in assigned]
    if missing:
        raise FluentImportError('Cell zone(s) not assigned to any region: ' + ', '.join(missing))

    return merged


class FluentMeshConverter:
    def __init__(self, fileName):
        self._cwd = FileSystem.caseRoot()
        self._fileName = fileName
        self._process = None
        self._canceled = False
        self._zones = {}

    def cellZones(self):
        return dict(self._zones)

    def cancel(self):
        self._canceled = True
        if self._process is not None:
            self._process.cancel()

    def isCanceled(self):
        return self._canceled

    async def _run(self, *command):
        if self._canceled:
            raise CanceledException

        self._process = RunUtility(*command, cwd=self._cwd)
        await self._process.start()

        if self._canceled:
            self._process.cancel()

        result = await self._process.wait()
        if self._canceled:
            raise CanceledException

        return result

    def _polyMesh(self):
        return self._cwd / Directory.CONSTANT_DIRECTORY_NAME / Directory.POLY_MESH_DIRECTORY_NAME

    async def waitCellZonesInfo(self):
        """Convert the mesh and record the cell zones. False when the conversion failed."""
        fluentFile = self._cwd / self._fileName
        try:
            if await self._run(*FLUENT_CONVERTER, self._fileName) != 0:
                return False

            fluentTypes = readFluentCellZoneTypes(fluentFile)
        finally:
            fluentFile.unlink(missing_ok=True)

        cellZonesFile = self._polyMesh() / 'cellZones'
        if cellZonesFile.is_file():
            names = list(readCellZoneLabels(cellZonesFile))
            zones = {name: fluentTypes.get(name, 'fluid') for name in names}
        else:
            # Only one cell zone: fluentMeshToFoam writes no cellZones.
            zones = fluentTypes if len(fluentTypes) == 1 else {next(iter(fluentTypes), 'fluid'): 'fluid'}

        if not zones:
            return False

        self._zones = zones
        CellZonesToRegions().setCellZoneTypes(zones).write()

        return True

    async def cellZonesToRegions(self):
        """Split the converted mesh into the regions chosen in the dialog. Returns 0 on success."""
        await asyncio.to_thread(self._planAndPrepare)
        return await self._splitAndFinish()

    # The dialog output is read back from constant/cellZonesToRegions, so the
    # step also works for the single zone path (setSingleCellZone).
    def _planAndPrepare(self):
        self._regions = CellZonesToRegions().loadRegions()
        self._single = len(self._regions) == 1
        self._needsSplit = False

        if len(self._regions) < 1:
            raise FluentImportError('No region was defined.')

        polyMesh = self._polyMesh()
        cellZonesFile = polyMesh / 'cellZones'
        zoneLabels = readCellZoneLabels(cellZonesFile) if cellZonesFile.is_file() else {}

        if len(self._regions) > 1:
            if not zoneLabels:
                raise FluentImportError('The mesh has one cell zone and cannot be split into several regions.')

            merged = mergeZonesIntoRegions(zoneLabels, self._regions)
            for artifact in _ZONE_ARTIFACTS:
                (polyMesh / artifact).unlink(missing_ok=True)
            writeCellZoneLabels(cellZonesFile, merged)
            self._needsSplit = True
        elif zoneLabels:
            mergeZonesIntoRegions(zoneLabels, self._regions)  # validates the assignment

        return 0

    async def _splitAndFinish(self):
        constant = self._cwd / Directory.CONSTANT_DIRECTORY_NAME

        if self._needsSplit:
            if await self._run(*SPLIT_COMMAND) != 0:
                return 1

            for rname in self._regions:
                if not (constant / rname / Directory.POLY_MESH_DIRECTORY_NAME / 'boundary').is_file():
                    raise FluentImportError(f'splitMeshRegions did not create region "{rname}".')

            await asyncio.to_thread(self._removeBaseMesh, constant)
        else:
            ((rname, info),) = self._regions.items()
            if info['type'] != 'solid':
                return 0  # one fluid region: plain polyMesh, same as any single-region import

            await asyncio.to_thread(self._moveBaseMeshInto, constant, rname)

        fluids = [r for r, info in self._regions.items() if info['type'] != 'solid']
        solids = [r for r, info in self._regions.items() if info['type'] == 'solid']
        await asyncio.to_thread(RegionProperties().setRegions(fluids, solids).write)

        return 0

    @staticmethod
    def _removeBaseMesh(constant):
        shutil.rmtree(constant / Directory.POLY_MESH_DIRECTORY_NAME, ignore_errors=True)
        (constant / 'cellToRegion').unlink(missing_ok=True)

    @staticmethod
    def _moveBaseMeshInto(constant, rname):
        target = constant / rname
        target.mkdir(exist_ok=True)
        shutil.move(str(constant / Directory.POLY_MESH_DIRECTORY_NAME),
                    str(target / Directory.POLY_MESH_DIRECTORY_NAME))
