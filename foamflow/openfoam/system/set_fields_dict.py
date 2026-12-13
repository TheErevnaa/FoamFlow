#!/usr/bin/env python
# -*- coding: utf-8 -*-
import re

from PyFoam.Basics.FoamFileGenerator import FoamFileGenerator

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
            # AUD-125: "%g" cut 1234.56789 to 1234.57 (zone corners decide which cells are selected);
            # the shared formatter keeps 15 digits wherever 6 do not round-trip, and is "%g" otherwise.
            return FoamFileGenerator._fixedNumber(x)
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
        ``setFields`` (v13 has no -writeBoundaryFields) preserves boundary overrides.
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

            if kind == 'zoneToFace':
                # FA-A24-2: the faces of a cellZone. `lookup; zoneType face;`
                # would look for a faceZone of the cellZone's name
                # (lookup.C:45-58,95); the `face` generator converts the cellZone
                # named by an empty keyword into a faceZone
                # (face_zoneGenerator.H:28-79; zoneGeneratorList.C:133-158).
                zone = {'type': 'face', str(data.get('zone')): ''}
            elif kind.endswith('ToFace'):
                # zoneType must sit right after type to match the tutorial layout.
                zone = {'type': zone['type'], 'zoneType': 'face',
                        **{k: v for k, v in zone.items() if k != 'type'}}

            zone['values'] = cls._valuesDict(data.get('fieldValues', []))
            # R2-fix C (WB-062/064/081): a section keeps its own name as the
            # zone name (the tutorials name theirs: waterColumn, burnt, ...).
            # A face twin of the same section gets a distinct name so it does
            # not replace the cell zone. Names that are not OpenFOAM words or
            # that collide fall back to the generated <type>_<n>.
            if kind == 'zoneToCell':
                name = data.get('zone')  # lookup: the key IS the cellZone name
            elif kind == 'zoneToFace':
                name = f"{data.get('zone')}Faces"  # FA-A24-2: beside the cell lookup
            else:
                name = data.get('_name')
            # R2-fix5 INIT (GG-199): a face-only section has no cell twin, so
            # its face zone keeps the plain name (ballValve: zones { inlet {
            # zoneType face; } }).
            if (name and kind.endswith('ToFace') and not kind.startswith('zoneTo')
                    and not data.get('_faceOnly')):
                name = f'{name}Faces'
            if kind.startswith('zoneTo') and name in zones:
                # FA-A80-6: a second section on the same cellZone gets its own
                # key and names the zone (zoneGenerator.C:50 reads `name`).
                cellZone = name
                name = data.get('_name')
                if not name or not _WORD.fullmatch(str(name)) or name in zones:
                    name = f"{zone['type']}_{len(zones) + 1}"
                zone = {'type': zone['type'], 'name': cellZone,
                        **{k: v for k, v in zone.items() if k != 'type'}}
            if (not name or not _WORD.fullmatch(str(name))
                    or (name in zones and not kind.startswith('zoneTo'))):
                name = f"{zone['type']}_{len(zones) + 1}"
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

        # FA-A80-2: multiphaseEuler solves U.<phase> / T.<phase>; a plain U or T
        # is not in 0/ and setFields only warns (setVolFields.C:266-270).
        _uNames, _tNames = ['U'], ['T']
        if RegionDB.isEulerEulerRegion(rname):
            from foamflow.openfoam.v13.adapters.multiphase_euler import _stationaryPhase
            _mids = [m for m in [RegionDB.getMaterial(rname)] + RegionDB.getSecondaryMaterials(rname) if m]
            _tNames = ['T.' + MaterialDB.getOpenfoamName(m) for m in _mids]
            _uNames = ['U.' + MaterialDB.getOpenfoamName(m) for m in _mids if not _stationaryPhase(rname, m)]
        # RV-X3-1: defaultValues reach every cell, so a per-phase field's
        # default is that phase's own internalField value, as the 0/ writer
        # (multiphase_euler.field_objects) sets it: U.<phase> vector override,
        # T.<phase>@internal, then T.<phase>, else the region-wide value.
        _phaseU = InitializationDB.getVectorFields(rname, None)
        _allScalars = InitializationDB.getScalarFields(rname, None)

        def _defaultU(_u):
            return _phaseU.get(_u) or db.getVector(ivPath + '/velocity')

        def _defaultT(_t):
            return _allScalars.get(_t + '@internal') or _allScalars.get(_t) or db.getValue(ivPath + '/temperature')

        for name in sectionNames:
            sPath = f'/regions/region[name="{rname}"]/initialization/advanced/sections/section[name="{name}"]'

            fieldValues = []

            if db.getAttribute(sPath+'/velocity', 'disabled') == 'false':
                for _u in _uNames:
                    fieldValues.append(('volVectorFieldValue', _u, db.getVector(sPath + '/velocity')))
                    if _u not in defaultFields:
                        defaultFields.append(_u)
                        defaultFieldValues.append(('volVectorFieldValue', _u, _defaultU(_u)))

            if db.getAttribute(sPath+'/pressure', 'disabled') == 'false':
                fieldName = getSolverFieldName(PRESSURE)
                fieldValues.append(('volScalarFieldValue', fieldName, _fieldPressure(db, fieldName, db.getValue(sPath + '/pressure'), rname)))
                if fieldName not in defaultFields:
                    defaultFields.append(fieldName)
                    defaultFieldValues.append(('volScalarFieldValue', fieldName, _fieldPressure(db, fieldName, db.getValue(ivPath + '/pressure'), rname)))
                # R2-fix2 I (WB-112): a compressible p_rgh case reads p at
                # start-up to evaluate the thermo, so the section sets p too
                # (compressibleVoF/depthCharge3D sets p_rgh and p together in
                # defaultValues and in the bubble zone).
                if fieldName == 'p_rgh' and _isCompressible():
                    fieldValues.append(('volScalarFieldValue', 'p', _fieldPressure(db, 'p', db.getValue(sPath + '/pressure'), rname)))
                    if 'p' not in defaultFields:
                        defaultFields.append('p')
                        defaultFieldValues.append(('volScalarFieldValue', 'p', _fieldPressure(db, 'p', db.getValue(ivPath + '/pressure'), rname)))

            if db.getAttribute(sPath+'/temperature', 'disabled') == 'false':
                for _t in _tNames:
                    fieldValues.append(('volScalarFieldValue', _t, db.getValue(sPath + '/temperature')))
                    if _t not in defaultFields:
                        defaultFields.append(_t)
                        defaultFieldValues.append(('volScalarFieldValue', _t, _defaultT(_t)))

            if db.getAttribute(sPath+'/volumeFractions', 'disabled') == 'false':
                materials: list[str] = db.getList(sPath + '/volumeFractions/volumeFraction/material')
                defaultPrimaryFraction = 1
                sectionPrimaryFraction = 1
                for mid in materials:
                    # R2-fix C (LWB-043): the field is alpha.<OpenFOAM phase
                    # name> (phaseProperties `phases`), not the material's
                    # display name -- setFields skipped alpha.waterLiquid and
                    # the case started with no water.
                    fieldName = 'alpha.' + MaterialDB.getOpenfoamName(mid)
                    fraction = db.getValue(sPath + f'/volumeFractions/volumeFraction[material="{mid}"]/fraction')
                    sectionPrimaryFraction -= float(fraction)
                    fieldValues.append(('volScalarFieldValue', fieldName, fraction))
                    if mid != self._region.mid and fieldName not in defaultFields:
                        defaultFields.append(fieldName)
                        defaultFraction = db.getValue(ivPath + f'/volumeFractions/volumeFraction[material="{mid}"]/fraction')
                        defaultPrimaryFraction -= float(defaultFraction)
                        defaultFieldValues.append(('volScalarFieldValue', fieldName, defaultFraction))

                numPhases = len(RegionDB.getSecondaryMaterials(rname)) + 1  # secondary materials + primary material
                fieldName = 'alpha.' + MaterialDB.getOpenfoamName(self._region.mid)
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
                # R2-fix C (WB-043/084/095/113): a two-phase VoF case writes
                # only 0/alpha.<secondary> (case_generator / vof adapter), so
                # the derived primary fraction names a field that does not
                # exist; every other multiphase family writes all alphas.
                if (self._region.mid not in materials
                        and (numPhases > 2 or not _isVoFFamily(rname))):
                    fieldValues.append(('volScalarFieldValue', fieldName, sectionPrimaryFraction))

            from foamflow.openfoam.system.scalar_transport import written_scalars  # FA-RP4-1
            for scalarID, fieldName in written_scalars(db, rname):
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

            # FF-0368: per-section vector values (e.g. multiphaseEuler U.<phase>), written as
            # volVectorFieldValue in the section's zone (setFields.C:232-276).  A field the section
            # also sets through its velocity group takes the table's value (values is a dict:
            # the later entry is the one written).  defaultValues gets the field's own initial
            # value: the region's vector override, or the region velocity for a phase velocity.
            for fieldName, vec in InitializationDB.getVectorFields(rname, name).items():
                fieldValues.append(('volVectorFieldValue', fieldName, vec))
                if fieldName not in defaultFields:
                    default = _phaseU.get(fieldName) or (_defaultU(fieldName) if fieldName in _uNames else None)
                    if default is not None:
                        defaultFields.append(fieldName)
                        defaultFieldValues.append(('volVectorFieldValue', fieldName, default))

            if db.getValue(sPath + '/overrideBoundaryValue') == 'true':
                overrideBoundaryValue = True
            else:
                overrideBoundaryValue = False

            # R2-fix5 INIT (GG-199, schema v65): faceOnly sets only the boundary
            # faces the shape selects (setFields zoneType face), no cell zone.
            # It implies the face half of overrideBoundaryValue.
            faceOnly = (db.exists(sPath + '/faceOnly')
                        and db.getValue(sPath + '/faceOnly') == 'true')
            if faceOnly:
                overrideBoundaryValue = True

            stype = db.getValue(sPath + '/type')
            if stype == 'hex':
                data = {
                    '_name': name,
                    '_faceOnly': faceOnly,
                    'box': (
                        db.getVector(sPath + '/point1'),
                        db.getVector(sPath + '/point2'),
                    ),
                    'fieldValues': fieldValues
                }
                if not faceOnly:
                    sections.append(('boxToCell', data))
                if overrideBoundaryValue:
                    sections.append(('boxToFace', data))
            elif stype == 'cylinder':
                data = {
                    '_name': name,
                    '_faceOnly': faceOnly,
                    'point1': db.getVector(sPath + '/point1'),
                    'point2': db.getVector(sPath + '/point2'),
                    'radius': db.getValue(sPath + '/radius'),
                    'fieldValues': fieldValues
                }
                if not faceOnly:
                    sections.append(('cylinderToCell', data))
                if overrideBoundaryValue:
                    sections.append(('cylinderToFace', data))
            elif stype == 'sphere':
                data = {
                    '_name': name,
                    '_faceOnly': faceOnly,
                    'origin': db.getVector(sPath + '/point1'),
                    'radius': db.getValue(sPath + '/radius'),
                    'fieldValues': fieldValues
                }
                if not faceOnly:
                    sections.append(('sphereToCell', data))
                if overrideBoundaryValue:
                    sections.append(('sphereToFace', data))
            elif stype == 'cellZone':
                czid = db.getValue(sPath + '/cellZone')
                data = {
                    '_name': name,
                    '_faceOnly': faceOnly,
                    'zone': CellZoneDB.getCellZoneName(czid),
                    'fieldValues': fieldValues
                }
                if not faceOnly:
                    sections.append(('zoneToCell', data))
                if overrideBoundaryValue:
                    sections.append(('zoneToFace', data))

        # FA-A80-3: a section-induced default is the page's uniform value over the
        # whole mesh (setFields.C:206-215 -> setVolFields.C:56-58), so it wiped the
        # field that mapFields / setAtmBoundaryLayer / an imported field had just
        # written everywhere outside the zone.  Leave those fields out of
        # defaultValues (the key is optional, setFields.C:206).
        preset = _presetFields(db, rname)
        if preset:
            kept = [(i, fv) for i, fv in enumerate(defaultFieldValues)
                    if not (preset is ALL_FIELDS or fv[1] in preset)]
            defaultFields = [defaultFields[i] for i, _fv in kept]
            defaultFieldValues = [fv for _i, fv in kept]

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
            # ("Attempt to return dictionary entry as a primitive"), and a list
            # `zones ( );` is fatal too: setFields.C:232-236 takes subDict("zones")
            # whenever the key is found (WB-092). No zone: leave the key out.
            self._data = {
                **({'defaultValues': self._valuesDict(defaultFieldValues)} if defaultFieldValues else {}),
                **({'zones': zones} if zones else {}),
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
                # R2-fix2 I (WB-144/157/160): only beside an open-channel
                # patch. floatingObjectWaves (sides), forcedUpstreamWave
                # (left/right) and mixerVessel (oilInlet) have velocity inlets
                # and no open-channel patch, and extrapolate nothing;
                # DTCHull/planingHullW3/rotatingCube pair the fixedValue inlet
                # with a variableHeightFlowRate outlet ("inlet|outlet").
                _is_vof = _isVoFFamily(rname)
                inlet_types = (BoundaryType.OPEN_CHANNEL_INLET.value,
                               BoundaryType.OPEN_CHANNEL_OUTLET.value)
                _open_channel = any(_b in inlet_types for _i, _n, _b in self._region.boundaries)
                if _is_vof and _open_channel:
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


_WORD = re.compile(r'[A-Za-z_][A-Za-z0-9_.]*')


ALL_FIELDS = object()


def _presetFields(db, rname: str):
    """Fields an earlier initialisation step writes before setFields runs (FA-A80-3).

    ``ALL_FIELDS`` when mapFields maps the region from a previous case; else the
    set written by setAtmBoundaryLayer (U, k, epsilon: setAtmBoundaryLayer.C:63-66)
    and by imported fields; empty when none of them is on.
    """
    from foamflow.openfoam.system.map_fields_dict import mapFieldsSettings
    from foamflow.openfoam.system.set_atm_boundary_layer import atmBoundaryLayerSettings
    from foamflow.coredb.region_db import RegionDB
    if mapFieldsSettings(rname) is not None:
        return ALL_FIELDS
    fields = set()
    if atmBoundaryLayerSettings(rname) is not None:
        fields.update(('U', 'k', 'epsilon'))
    xpath = RegionDB.getXPath(rname) + '/initialization/importedFields'
    try:
        if db.exists(xpath) and (db.getValue(xpath + '/sourceDirectory') or '').strip():
            fields.update((db.getValue(xpath + '/fields') or '').split())
    except LookupError:
        pass
    return fields


def _isVoFFamily(rname=None) -> bool:
    """True when the selected solver module is a VoF family (alpha of the
    primary phase is not a solved field in a two-phase VoF case)."""
    try:
        from foamflow.openfoam.solver import findSolver
        _cmd = findSolver(rname)
        return bool(_cmd) and 'VoF' in (_cmd.solver_module or '')
    except Exception:  # noqa: BLE001 - no solver selected yet
        import logging
        logging.getLogger(__name__).debug('solver lookup failed', exc_info=True)
        return False


def _isCompressible() -> bool:
    from foamflow.coredb.general_db import GeneralDB
    try:
        return bool(GeneralDB.isCompressible())
    except LookupError:
        return False


def _fieldPressure(db, fieldName: str, gauge, rname=None):
    """The value setFields writes into `fieldName` for a stored pressure (FF-0163).

    The Initialization page and the Section dialog store a gauge pressure, and
    the 0/p writer (P.build0) writes `gauge + operating pressure` into an
    absolute `p` on a compressible case. setFields runs after it and resets the
    whole field to `defaultValues`, so writing the stored gauge value raw put
    p = 0 Pa absolute (rho = 0) in every cell outside the sections of
    test_8_shockTube, and v13 stopped with a floating-point exception at the
    first step. The same convention as 0/p: the operating pressure is added
    for `p` on a compressible case only; p_rgh is gauge in v13 and an
    incompressible `p` is kinematic, so both stay as stored. An operating
    pressure of 0 returns the stored text unchanged.
    """
    if fieldName != 'p':
        return gauge
    from foamflow.openfoam.function_objects.case_density import isKinematicPressureModule
    if isKinematicPressureModule():
        # FA-A21-3: kinematic p is p/rho (incompressibleFluid/pitzDaily/0/p:16),
        # divided by the density 0/p and physicalProperties use.
        from types import SimpleNamespace
        from foamflow.openfoam.boundary_conditions.p import _kinematicDensity
        rho = _kinematicDensity(SimpleNamespace(_field='p', _db=db, _region=SimpleNamespace(rname=rname or '')))
        return '%.12g' % (float(gauge) / rho) if rho else gauge
    try:
        from foamflow.coredb.general_db import GeneralDB
        # FA-A80-1: the same predicate as the 0/p writer (p.py:168), so a fluid
        # case whose perfectGas / PengRobinsonGas density reads the absolute p
        # gets it here too (setVolFields.C:56-58 resets the whole field).
        if not GeneralDB.isCompressible() and not _densityFollowsAbsolutePressureIn(db, rname):
            return gauge
        operating = float(db.getValue(GeneralDB.OPERATING_CONDITIONS_XPATH + '/pressure'))
        if operating == 0:
            return gauge
        return '%.12g' % (float(gauge) + operating)
    except (LookupError, ValueError, TypeError):
        return gauge


def _densityFollowsAbsolutePressureIn(db, rname) -> bool:
    """p.py's _densityFollowsAbsolutePressure for a setFields `p` (never p_rgh here)."""
    if rname is None:
        return False
    from types import SimpleNamespace
    from foamflow.openfoam.boundary_conditions.p import _densityFollowsAbsolutePressure
    return _densityFollowsAbsolutePressure(SimpleNamespace(
        _region=SimpleNamespace(rname=rname), _db=db, _field='p', _usePrgh=False))
