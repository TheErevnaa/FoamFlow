#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging; from foamflow.openfoam.generation_report import writer_fault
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


def _isShockFluid() -> bool:
    from foamflow.openfoam.solver import findSolver
    return findSolver().solver_module == 'shockFluid'


class MRFProperties(DictionaryFile):
    def __init__(self, rname: str):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(rname), 'MRFProperties')

        self._rname = rname

    def build(self):
        if self._data is not None:
            return self

        db = CoreDBReader()
        # FA-A04-5: the solid module constructs no MRF and never reads
        # MRFProperties; only the fluid modules do.
        # DFX-A1: a failed phase lookup is a Generate warning and the frame is
        # still written: a fluid region needs it, a solid region never reads it.
        try:
            from foamflow.base.material.material import Phase
            from foamflow.coredb.region_db import RegionDB
            if RegionDB.getPhase(self._rname) == Phase.SOLID:
                return self
        except Exception as exc:
            writer_fault('MRF_properties.build (solid-region check)', exc, expected=())

        mrfCellZoneConditions = db.getCellZonesByType(self._rname, ZoneType.MRF.value)
        if mrfCellZoneConditions and _isShockFluid():
            # FA-A18-2: shockFluid never constructs an MRF zone list
            # (applications/modules/shockFluid, fluidSolver: no MRF).
            raise ValueError('A Multiple Reference Frame cell zone has no effect with the density-based '
                             'solver (shockFluid) in OpenFOAM 13. Change the cell zone type.')
        if mrfCellZoneConditions:
            self._data = {}

            for czid in mrfCellZoneConditions:
                xpath = CellZoneDB.getXPath(czid)
                name = db.getValue(xpath + '/name')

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
                # MA-051: optional time-varying speed. v13 reads `omega` as a
                # Function1 (Function1s::omega, omega1.C:42-52); the basic unit
                # is rad/s, so the table values are rad/s.
                fnXpath = xpath + '/mrf/rotatingSpeedFunction'
                if db.exists(fnXpath):
                    from foamflow.base.base import Function1Scalar
                    from foamflow.openfoam.dictionary_helper import DictionaryHelper
                    fn = Function1Scalar.fromElement(db.getElement(fnXpath))
                    data['omega'] = DictionaryHelper().function1ScalarValue(fn)
                # MA-058 (user decision "Drop it"): v13's MRFZone never reads
                # nonRotatingPatches, so it is no longer written.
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

        # FA-RG5-7: v13 reads this file only through an #include
        # (tutorials/incompressibleFluid/simpleRushtonMRF/constant/MRFProperties);
        # MRFProperties is inlined, so only authored text can include it.
        if self._data is not None and not _includedByAuthoredText():
            self._data = None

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
        except Exception as exc:
            writer_fault('MRF_properties._fromSolidBodyRotation', exc); logger.debug('solid-body rotatingZone lookup failed', exc_info=True)
        return None


def _includedByAuthoredText() -> bool:
    """FA-RG5-7: True when CoreDB or the Custom BC store names
    rotatingZoneProperties (an #include in a raw BC or dictionary body)."""
    key = 'rotatingZoneProperties'
    try:
        from lxml import etree
        from foamflow.coredb import coredb
        tree = coredb.CoreDB()._xmlTree
        if tree is not None and key in etree.tostring(tree, encoding='unicode'):
            return True
    except Exception:
        logger.debug('CoreDB scan for %s failed', key, exc_info=True)
    try:
        store = FileSystem.caseRoot() / 'custom_boundary_conditions.json'
        return store.is_file() and key in store.read_text(encoding='utf-8')
    except Exception:
        return False
