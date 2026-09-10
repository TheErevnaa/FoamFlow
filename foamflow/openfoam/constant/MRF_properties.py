#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging
import math

from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.coredb.cell_zone_db import ZoneType, CellZoneDB
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.region_db import CELL_ZONE_NAME_FOR_REGION
from foamflow.openfoam.file_system import FileSystem

logger = logging.getLogger(__name__)


def _rpm_to_radps(rpm_str: str) -> str:
    rpm = float(rpm_str)
    return f'{rpm * 2.0 * math.pi / 60.0:.10g}'


class MRFProperties(DictionaryFile):
    def __init__(self, rname: str):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(rname), 'MRFProperties')

        self._rname = rname

    def build(self):
        if self._data is not None:
            return self

        db = CoreDBReader()

        mrfCellZoneConditions = db.getCellZonesByType(self._rname, ZoneType.MRF.value)
        if mrfCellZoneConditions:
            self._data = {}

            for czid in mrfCellZoneConditions:
                xpath = CellZoneDB.getXPath(czid)
                name = db.getValue(xpath + '/name')
                boundaries = db.getValue(xpath + '/mrf/staticBoundaries').split()

                # The whole-region pseudo-zone 'All' becomes OpenFOAM's built-in
                # lowercase `cellZone all;` selector (whole-mesh rotating frame,
                # the Single Rotating Frame form — mixerSRF has no mesh sub-zone).
                # generatedCellZone treats "all" case-sensitively as the special
                # whole-mesh keyword; 'All' would look up a nonexistent zone.
                cellZone = 'all' if name == CELL_ZONE_NAME_FOR_REGION else name

                data = {
                    'cellZone': cellZone,
                    'origin': db.getVector(xpath + '/mrf/rotationAxisOrigin'),
                    'axis': db.getVector(xpath + '/mrf/rotationAxisDirection'),
                    'omega': _rpm_to_radps(db.getValue(xpath + "/mrf/rotatingSpeed")),
                }
                nonRotating = [BoundaryDB.getBoundaryName(b) for b in boundaries]
                if nonRotating:
                    data['nonRotatingPatches'] = nonRotating
                self._data[f'MRFCellZone_{cellZone}'] = data

        return self


class RotatingZoneProperties(DictionaryFile):
    """OpenFOAM v13 tutorial companion for MRF zones named rotatingZone.

    Some v13 tutorials keep the angular speed in constant/rotatingZoneProperties
    and include it from MRFProperties. The regular MRFProperties writer inlines
    the same data, which solves, but strict tutorial parity expects this
    companion file when the canonical rotatingZone cellZone is present.
    """

    def __init__(self, rname: str):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(rname), 'rotatingZoneProperties')
        self._rname = rname

    def build(self):
        if self._data is not None:
            return self

        db = CoreDBReader()
        for czid in db.getCellZonesByType(self._rname, ZoneType.MRF.value):
            xpath = CellZoneDB.getXPath(czid)
            name = db.getValue(xpath + '/name')
            if name != 'rotatingZone':
                continue
            self._data = {
                'origin': db.getVector(xpath + '/mrf/rotationAxisOrigin'),
                'axis': db.getVector(xpath + '/mrf/rotationAxisDirection'),
                'omega': f"{db.getValue(xpath + '/mrf/rotatingSpeed')} [rpm]",
            }
            break

        if self._data is None:
            self._data = self._fromSolidBodyRotation()

        return self

    def _fromSolidBodyRotation(self):
        """NCC variant of the same tutorials: the rotatingZone is driven by a
        solidBody ``rotatingMotion`` mover rather than MRF, and dynamicMeshDict
        ``#include``s this identical companion file (simpleRushtonNCC). Same
        parity intent as the MRF branch above.
        """
        try:
            from foamflow.base.dynamic_mesh.motion_function import MotionFunctionType
            from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
            mesh = DynamicMeshService().getDynamicMesh()
            for md in getattr(mesh, 'motionDefinitions', []) or []:
                names = [CellZoneDB.getCellZoneName(czid) for czid in (md.cellZones or [])]
                if 'rotatingZone' not in names or not md.motionFunctions:
                    continue
                f = md.motionFunctions[0]
                if f.functionType != MotionFunctionType.ROTATION:
                    continue
                return {
                    'origin': f.origin.toFloatList(),
                    'axis': f.axis.toFloatList(),
                    'omega': f'{f.rpm} [rpm]',
                }
        except Exception:
            logger.debug('solid-body rotatingZone lookup failed', exc_info=True)
        return None
