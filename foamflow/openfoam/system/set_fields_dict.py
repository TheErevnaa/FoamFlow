#!/usr/bin/env python
# -*- coding: utf-8 -*-
from foamflow.base.field import PRESSURE
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.solver_field import getSolverFieldName
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.base.material.material import MaterialType
from foamflow.coredb.coredb_reader import CoreDBReader, Region
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.cell_zone_db import CellZoneDB

from foamflow.openfoam.file_system import FileSystem


class SetFieldsDict(DictionaryFile):
    def __init__(self, region: Region):
        super().__init__(FileSystem.caseRoot(), self.systemLocation(region.rname), 'setFieldsDict')

        self._region = region

    @staticmethod
    def _num(x):
        """Format a scalar as a clean OpenFOAM number (drops the ``.0`` on ints)."""
        try:
            return '%g' % float(x)
        except (TypeError, ValueError):
            return str(x)

    @classmethod
    def _vec(cls, v):
        """Format a ``[x, y, z]`` vector as an OpenFOAM ``(x y z)`` token."""
        if isinstance(v, (list, tuple)):
            return '(' + ' '.join(cls._num(c) for c in v) + ')'
        return str(v)

    @classmethod
    def _valuesDict(cls, fieldValues):
        """Build a v13 ``values``/``defaultValues`` dict from ``(type, name, value)``
        tuples. Vector fields (e.g. ``U``) are rendered as ``(x y z)`` tokens."""
        out = {}
        for entry in fieldValues:
            if len(entry) < 3:
                continue
            ftype, fname, fval = entry[0], entry[1], entry[2]
            out[fname] = cls._vec(fval) if 'Vector' in ftype else fval
        return out

    @classmethod
    def _toV13Zones(cls, sections):
        """Convert legacy section tuples into v13 ``setFields`` zone dictionaries.

        v13 ``setFields`` uses the shape syntax
        ``zones { <name> { type box; [zoneType face;] box (p1) (p2); values {..}; } }``.
        ``zoneType`` is emitted only for face zones (cell is the default); if a
        cell and face section share a name, the face section wins so
        ``setFields -writeBoundaryFields`` preserves boundary overrides.
        Coordinate tokens are pre-formatted strings so PyFoam renders
        ``(x y z)`` (a Python tuple would render with commas — invalid OpenFOAM).
        """
        zones = {}
        for kind, data in sections:
            if not isinstance(data, dict):
                continue

            if kind.startswith('boxTo'):
                p1, p2 = data.get('box', (None, None))
                zone = {'type': 'box', 'box': f'{cls._vec(p1)} {cls._vec(p2)}'}
            elif kind.startswith('cylinderTo'):
                zone = {
                    'type': 'cylinder',
                    'point1': cls._vec(data.get('point1')),
                    'point2': cls._vec(data.get('point2')),
                    'radius': cls._num(data.get('radius')),
                }
            elif kind.startswith('sphereTo'):
                zone = {
                    'type': 'sphere',
                    'centre': cls._vec(data.get('origin')),
                    'radius': cls._num(data.get('radius')),
                }
            elif kind.startswith('zoneTo'):
                # v13 zoneGenerator type for an existing cellZone is 'lookup'
                # (the zone name is the enclosing dict key); 'cellZone' is not a
                # valid generator type and aborts setFields (membrane pipe zone).
                zone = {'type': 'lookup'}
            else:
                continue

            if kind.endswith('ToFace'):
                # zoneType must sit right after type to match the tutorial layout.
                zone = {'type': zone['type'], 'zoneType': 'face',
                        **{k: v for k, v in zone.items() if k != 'type'}}

            zone['values'] = cls._valuesDict(data.get('fieldValues', []))
            name = data.get('_name') or data.get('zone') or f"{zone['type']}_{len(zones) + 1}"
            zones[name] = zone
        return zones

    def build(self):
        if self._data is not None:
            return self

        defaultFields = []
        defaultFieldValues = []  # "defaultFieldValues" in "setFieldsDict"
        sections = []  # "regions" in "setFieldsDict"

        db = CoreDBReader()

        rname = self._region.rname
        sectionNames: list[str] = db.getList(f'/regions/region[name="{rname}"]/initialization/advanced/sections/section/name')

        ivPath = f'/regions/region[name="{rname}"]/initialization/initialValues'

        # Domain-wide default active-scalar values (v45), read once.
        from foamflow.coredb.initialization_db import InitializationDB
        # '@'-suffixed keys are internal-field-only overrides consumed directly by
        # the per-phase field writers (e.g. T.<phase>@internal); they are not real
        # setFields targets and must not leak a bogus volScalarFieldValue entry.
        defaultScalars = {k: v for k, v in InitializationDB.getScalarFields(rname, None).items()
                          if '@' not in k}

        # Nothing for setFields to do: no geometric sections AND no domain-wide
        # active-scalar defaults. (A domain-wide default alone is enough — it
        # forces a uniform internal field, e.g. a uniform engine charge where the
        # GUI's derived turbulence/pressure cannot reach the target values.)
        if len(sectionNames) == 0 and not defaultScalars:
            return self

        for name in sectionNames:
            sPath = f'/regions/region[name="{rname}"]/initialization/advanced/sections/section[name="{name}"]'

            fieldValues = []

            if db.getAttribute(sPath+'/velocity', 'disabled') == 'false':
                fieldValues.append(('volVectorFieldValue', 'U', db.getVector(sPath + '/velocity')))
                if 'U' not in defaultFields:
                    defaultFields.append('U')
                    defaultFieldValues.append(('volVectorFieldValue', 'U', db.getVector(ivPath + '/velocity')))

            if db.getAttribute(sPath+'/pressure', 'disabled') == 'false':
                fieldName = getSolverFieldName(PRESSURE)
                fieldValues.append(('volScalarFieldValue', fieldName, db.getValue(sPath + '/pressure')))
                if fieldName not in defaultFields:
                    defaultFields.append(fieldName)
                    defaultFieldValues.append(('volScalarFieldValue', fieldName, db.getValue(ivPath + '/pressure')))

            if db.getAttribute(sPath+'/temperature', 'disabled') == 'false':
                fieldValues.append(('volScalarFieldValue', 'T', db.getValue(sPath + '/temperature')))
                if 'T' not in defaultFields:
                    defaultFields.append('T')
                    defaultFieldValues.append(('volScalarFieldValue', 'T', db.getValue(ivPath + '/temperature')))

            if db.getAttribute(sPath+'/volumeFractions', 'disabled') == 'false':
                materials: list[str] = db.getList(sPath + '/volumeFractions/volumeFraction/material')
                defaultPrimaryFraction = 1
                sectionPrimaryFraction = 1
                for mid in materials:
                    fieldName = 'alpha.' + MaterialDB.getName(mid)
                    fraction = db.getValue(sPath + f'/volumeFractions/volumeFraction[material="{mid}"]/fraction')
                    sectionPrimaryFraction -= float(fraction)
                    fieldValues.append(('volScalarFieldValue', fieldName, fraction))
                    if mid != self._region.mid and fieldName not in defaultFields:
                        defaultFields.append(fieldName)
                        defaultFraction = db.getValue(ivPath + f'/volumeFractions/volumeFraction[material="{mid}"]/fraction')
                        defaultPrimaryFraction -= float(defaultFraction)
                        defaultFieldValues.append(('volScalarFieldValue', fieldName, defaultFraction))

                numPhases = len(RegionDB.getSecondaryMaterials(rname)) + 1  # secondary materials + primary material
                fieldName = 'alpha.' + MaterialDB.getName(self._region.mid)
                if numPhases > 2 and fieldName not in defaultFields:
                    defaultFields.append(fieldName)
                    defaultFieldValues.append(('volScalarFieldValue', fieldName, defaultPrimaryFraction))
                    # Only derive the primary fraction when the section has no
                    # explicit row for it. A section row for the primary material
                    # is both emitted by the loop above AND subtracted from
                    # sectionPrimaryFraction, so appending the derived value here
                    # produced a duplicate alpha.<primary> entry of 0.0 that won
                    # as the last key — zeroing the continuous phase inside the
                    # zone (boilingBed/bed packed-bed FPE: moving-phase sum 0).
                if self._region.mid not in materials:
                    fieldValues.append(('volScalarFieldValue', fieldName, sectionPrimaryFraction))

            for scalarID, fieldName in db.getUserDefinedScalarsInRegion(rname):
                scalarXPath = f'{sPath}/userDefinedScalars/scalar[scalarID="{scalarID}"]/value'
                if db.getAttribute(scalarXPath, 'disabled') == 'false':
                    value = db.getValue(scalarXPath)
                    fieldValues.append(('volScalarFieldValue', fieldName, value))
                    if fieldName not in defaultFields:
                        defaultFields.append(fieldName)
                        defaultValue = db.getValue(ivPath + f'/userDefinedScalars/scalar[scalarID="{scalarID}"]/value')
                        defaultFieldValues.append(('volScalarFieldValue', fieldName, defaultValue))

            if ModelsDB.isSpeciesModelOn():
                mid = RegionDB.getMaterial(rname)
                if MaterialDB.getType(mid) == MaterialType.MIXTURE:
                    mixtureXPath = f'{sPath}/species/mixture[mid="{mid}"]'
                    # A section authored before/without a per-species override has
                    # no <mixture mid="..."> child for the region's (possibly
                    # re-imported) mixture — getAttribute raises LookupError and
                    # aborted the whole generation (DLR_A_LTS burnt-zone section).
                    if db.exists(mixtureXPath) and db.getAttribute(mixtureXPath, 'disabled') == 'false':
                        for specie, fieldName in MaterialDB.getSpecies(mid).items():
                            value = db.getValue(f'{mixtureXPath}/specie[mid="{specie}"]/value')
                            fieldValues.append(('volScalarFieldValue', fieldName, value))
                            if fieldName not in defaultFields:
                                defaultFields.append(fieldName)
                                defaultValue = db.getValue(ivPath + f'/species/mixture[mid="{mid}"]/specie[mid="{specie}"]/value')
                                defaultFieldValues.append(('volScalarFieldValue', fieldName, defaultValue))

            # Generic active-scalar section values (v45): any solver scalar field
            # such as the XiFluid regress variable b or mixture fractions ft/fu/egr.
            # A domain-wide default is emitted only when initialValues declares one,
            # otherwise the field keeps its 0/ internalField outside the zone.
            for fieldName, value in InitializationDB.getScalarFields(rname, name).items():
                fieldValues.append(('volScalarFieldValue', fieldName, value))
                if fieldName not in defaultFields and fieldName in defaultScalars:
                    defaultFields.append(fieldName)
                    defaultFieldValues.append(('volScalarFieldValue', fieldName, defaultScalars[fieldName]))

            if db.getValue(sPath + '/overrideBoundaryValue') == 'true':
                overrideBoundaryValue = True
            else:
                overrideBoundaryValue = False

            stype = db.getValue(sPath + '/type')
            if stype == 'hex':
                data = {
                    'box': (
                        db.getVector(sPath + '/point1'),
                        db.getVector(sPath + '/point2'),
                    ),
                    'fieldValues': fieldValues
                }
                sections.append(('boxToCell', data))
                if overrideBoundaryValue:
                    sections.append(('boxToFace', data))
            elif stype == 'cylinder':
                data = {
                    'point1': db.getVector(sPath + '/point1'),
                    'point2': db.getVector(sPath + '/point2'),
                    'radius': db.getValue(sPath + '/radius'),
                    'fieldValues': fieldValues
                }
                sections.append(('cylinderToCell', data))
                if overrideBoundaryValue:
                    sections.append(('cylinderToFace', data))
            elif stype == 'sphere':
                data = {
                    'origin': db.getVector(sPath + '/point1'),
                    'radius': db.getValue(sPath + '/radius'),
                    'fieldValues': fieldValues
                }
                sections.append(('sphereToCell', data))
                if overrideBoundaryValue:
                    sections.append(('sphereToFace', data))
            elif stype == 'cellZone':
                czid = db.getValue(sPath + '/cellZone')
                data = {
                    'zone': CellZoneDB.getCellZoneName(czid),
                    'fieldValues': fieldValues
                }
                sections.append(('zoneToCell', data))
                if overrideBoundaryValue:
                    sections.append(('zoneToFace', data))

        # Domain-wide active-scalar defaults (v45) apply to the whole field even
        # when no geometric section references them (e.g. a uniform engine charge
        # forcing ft/k/epsilon/p to reference values). Emit any not already
        # defaulted by the section loop above.
        for fieldName, value in defaultScalars.items():
            if fieldName not in defaultFields:
                defaultFields.append(fieldName)
                defaultFieldValues.append(('volScalarFieldValue', fieldName, value))

        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        if get_backend() == OpenFoamBackend.OPENFOAM_V13:
            # v13 setFieldsDict uses `defaultValues { .. }` + `zones { <name> { .. } }`
            # (NOT the legacy `defaultFieldValues ( .. )` / `regions ( .. )` syntax).
            zones = self._toV13Zones(sections)
            # An EMPTY zones dict renders as `zones { }`, which setFields aborts on
            # ("Attempt to return dictionary entry as a primitive"). When there are
            # no geometric zones (domain-defaults only), emit an empty LIST so
            # setFields parses `zones ( );` and just applies defaultValues.
            self._data = {
                'defaultValues': self._valuesDict(defaultFieldValues),
                'zones': zones if zones else [],
            }
            # Open-channel boundaries read the phase fraction ON their own
            # faces (variableHeightFlowRateInletVelocity / outletPhase-
            # MeanVelocity divide by the patch alpha sum). setFields only
            # writes cell values, so extrapolate the initialized alpha fields
            # onto those patches — without this an outlet that starts in the
            # liquid gets alpha=0 faces and the solver FPEs on the first
            # boundary evaluation (rotatingCube).
            alpha_fields = sorted({f for _t, f, _v in defaultFieldValues
                                   if str(f).startswith('alpha.')})
            for z in (zones.values() if isinstance(zones, dict) else []):
                for f in (z.get('values') or {}):
                    if str(f).startswith('alpha.') and f not in alpha_fields:
                        alpha_fields.append(f)
            if alpha_fields:
                from foamflow.coredb.boundary_db import BoundaryType
                # Velocity inlets are extrapolated ONLY for VoF free-surface
                # solvers: a gravity-stratified domain (DTCHull towing inlet)
                # must carry the SAME stratified alpha on its inflow faces —
                # those tutorials extrapolate "inlet|outlet". Euler-family
                # phase-injection inlets are the OPPOSITE case: the inlet
                # fraction is a deliberate inflow composition (a gas sparger
                # submerged in liquid, aeratedStirredTankMRF alpha.gas=1 with
                # liquid interior) and extrapolating would zero it — the
                # per-phase flowRateInletVelocity then divides by
                # gSum(alpha*rho*magSf)=0 and FPEs. No multiphaseEuler
                # tutorial uses extrapolatePatches. Open-channel boundaries
                # stay unconditional (their BCs read patch alpha by design).
                from foamflow.openfoam.solver import findSolver
                _cmd = findSolver()
                _is_vof = bool(_cmd) and 'VoF' in (_cmd.solver_module or '')
                inlet_types = (BoundaryType.OPEN_CHANNEL_INLET.value,
                               BoundaryType.OPEN_CHANNEL_OUTLET.value)
                if _is_vof:
                    inlet_types += (BoundaryType.VELOCITY_INLET.value,)
                extrapolate = {}
                for _bcid, _bname, _btype in self._region.boundaries:
                    if _btype in inlet_types:
                        extrapolate[_bname] = sorted(alpha_fields)
                if extrapolate:
                    self._data['extrapolatePatches'] = extrapolate
        else:
            self._data = {
                'defaultFieldValues': defaultFieldValues,
                'regions': sections,
            }

        return self
