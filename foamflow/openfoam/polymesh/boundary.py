#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PyFoam.RunDictionary.ParsedParameterFile import ParsedBoundaryDict; from foamflow.openfoam.generation_report import writer_fault
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.coredb.boundary_db import BoundaryType, BoundaryDB, InterfaceMode, GeometricalType, TYPE_MAP
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.openfoam.file_system import FileSystem
from .polymesh_loader import PolyMeshLoader, isUnknownMeshType


# FF-0920: the v13 mapped wall patch types, which read neighbourRegion / neighbourPatch
# (mappedPatchBaseBase) and keep their own type through a thermoCoupledWall rewrite:
# mappedWallPolyPatch.H:73 "mappedWall", mappedExtrudedWallPolyPatch.H:73 "mappedExtrudedWall",
# mappedFilmWallPolyPatch.H:74 "mappedFilmWall", mappedFilmSurfacePolyPatch.H:75 "mappedFilmSurface".
MAPPED_WALL_MESH_TYPES = ('mappedWall', 'mappedExtrudedWall', 'mappedFilmWall', 'mappedFilmSurface')


class Boundary(DictionaryFile):
    def __init__(self, rname: str, processorNo=None, location=None):
        # `location` targets another polyMesh of the same region -- a
        # meshToMesh sequence's constant/meshes/<time>/[<region>/]polyMesh --
        # so its patch types follow the main mesh's (WB-088).
        super().__init__(FileSystem.caseRoot(),
                         location if location is not None else self.polyMeshLocation(rname),
                         'boundary')
        self._rname = rname
        self._boundaryDict: ParsedBoundaryDict = None
        self._processorNo = processorNo

        self._db: CoreDBReader = None

    def build(self):
        if self._boundaryDict is not None:
            return self

        self._db = CoreDBReader()
        try:
            solidRegion = self._db.getRegionProperties(self._rname).isSolid()
        except Exception as exc:
            writer_fault('boundary.build', exc); solidRegion = False

        fullPath = self.fullPath(self._processorNo)

        self._boundaryDict = PolyMeshLoader.loadBoundaryDict(fullPath, longListOutputThreshold=1)
        from foamflow.openfoam.polymesh import foammesh_handoff
        handoff = foammesh_handoff.current()
        for bcname in self._boundaryDict.content:
            xpath = BoundaryDB.getXPathByName(self._rname, bcname)
            handoffBctype = (BoundaryType(self._db.getValue(xpath + '/physicalType'))
                             if handoff is not None and self._db.exists(xpath) else None)
            if (handoff is not None and handoff.patch(self._rname, bcname) is not None
                    and handoffBctype != BoundaryType.MAPPED):
                # FoamMesh owns this patch's type and parameters (relations,
                # transforms, originalPatch, owner): keep them as written. The
                # only change allowed is between the two ordinary types, so a
                # user's inlet-to-wall choice gets a wall patch. (A user's Mapped
                # choice takes the GG-876 path below, which writes the mapping.)
                meshType = handoff.meshType(self._rname, bcname)
                entry = self._boundaryDict.content[bcname]
                entry['type'] = meshType
                if meshType in ('patch', 'wall') and handoffBctype is not None:
                    target = TYPE_MAP[handoffBctype].value
                    if target in ('patch', 'wall') and not (meshType == 'patch' and target == 'wall' and solidRegion):
                        # GG-331: a solid region's plain patch stays a patch.
                        entry['type'] = target
                continue
            if self._db.exists(xpath):
                bctype = BoundaryType(self._db.getValue(xpath + '/physicalType'))

                orig_type = self._boundaryDict.content[bcname].get('type')
                preserve_mapped = False
                if orig_type in ('filmWall', 'mappedFilmWall', 'filmSurface',
                                 'mappedFilmSurface', 'internal') or isUnknownMeshType(orig_type) or _keepsMappedWall(orig_type, bctype):  # FA-A73-5; GW.7 PF-46
                    # RV-X7-2: a film region comes with the mesh (FoamMesh extrudes it);
                    # the mapped film patches keep neighbourRegion / neighbourPatch /
                    # isExtrudedRegion (mappedFilmSurfacePolyPatch.C:179-183).
                    preserve_mapped = orig_type.startswith('mappedFilm') or _keepsMappedWall(orig_type, bctype)
                    # 'internal': zero/duplicate-face constraint placeholder
                    # (cyclone/floatingObject internalFaces). Rewriting it to
                    # the DB physical type (wall) breaks every field's
                    # 'internal' constraint entry ("patch type 'wall' not
                    # constraint type 'internal'").
                    self._boundaryDict.content[bcname]['type'] = orig_type
                elif bctype == BoundaryType.MAPPED:
                    # GG-876: the Mapped type keeps its mesh patch mapped and
                    # writes the mapping the dialog saved.
                    preserve_mapped = True
                    self._applyMappedSettings(bcname, xpath, orig_type)
                elif orig_type in ('mapped', 'mappedInternal') and not BoundaryDB.needsCoupledBoundary(bctype):
                    # Same-region recycling patch (Grossetete/bubblePipe inlet
                    # mapped from the outlet): the mesh-level 'mapped' type and
                    # its neighbourRegion/neighbourPatch entries are consumed by
                    # mappedValue/mappedInternalValue field BCs — never flatten
                    # to 'patch' or strip the neighbour keys.
                    preserve_mapped = True
                elif orig_type == 'patch' and bctype == BoundaryType.WALL and solidRegion:
                    # A solid region's plain patch (heatedDuct metal/heater
                    # metalInlet ...) carries no wall-function field; promoting
                    # it to `wall` only rewrote the mesh (GG-331 / LWB-024).
                    pass
                else:
                    self._boundaryDict.content[bcname]['type'] = TYPE_MAP[bctype].value
                    if orig_type == GeometricalType.CYCLIC_SLIP.value and bctype == BoundaryType.CYCLIC:
                        # v13 cyclicSlipPolyPatch (GAP-V03-70): the mesh's cyclicSlip stays cyclicSlip.
                        self._boundaryDict.content[bcname]['type'] = orig_type

                if BoundaryDB.needsCoupledBoundary(bctype):
                    couple = self._db.getValue(xpath + '/coupledBoundary')
                    if bctype == BoundaryType.THERMO_COUPLED_WALL:
                        self._generateMappedWall(bcname, xpath, couple, orig_type)
                    elif bctype == BoundaryType.INTERFACE:
                        spec = self._db.getValue(xpath + '/interface/mode')
                        if spec == InterfaceMode.INTERNAL_INTERFACE.value:
                            self._generateInterfaceCyclic(bcname, xpath, couple, 'none')
                        elif spec == InterfaceMode.ROTATIONAL_PERIODIC.value:
                            self._generateInterfaceCyclic(bcname, xpath, couple, 'rotational')
                        elif spec == InterfaceMode.TRANSLATIONAL_PERIODIC.value:
                            self._generateInterfaceCyclic(bcname, xpath, couple, 'translational')
                        elif spec == InterfaceMode.REGION_INTERFACE.value:
                            if self._isNonConformalRegionPair(bcname, couple):
                                self._generateNonConformalRegionPatch(bcname)
                            else:
                                self._generateMappedWall(bcname, xpath, couple, orig_type)


                    elif bctype == BoundaryType.NON_CONFORMAL_CYCLIC:
                        self._generateNonConformalCyclic(bcname, xpath, couple)
                    else:
                        self._generateCyclic(bcname, xpath, couple)
                elif bctype == BoundaryType.WALL and self._thermalBafflePartner(xpath):
                    self._generateThermalBaffleWall(bcname, self._thermalBafflePartner(xpath))
                elif not preserve_mapped:
                    self._removeEntry(bcname, 'sampleMode')
                    self._removeEntry(bcname, 'sampleRegion')
                    self._removeEntry(bcname, 'samplePatch')
                    # Patches the GUI does not own — notably the
                    # nonConformalCouple* pairs createNonConformalCouples adds
                    # after the GUI's boundary set — carry their own
                    # `transformType rotational` plus rotationAxis/rotationCentre.
                    # Blanket-stripping those left the transform without its data
                    # and the solver aborted with "keyword rotationAxis is
                    # undefined" (impeller). Only clear what no surviving
                    # transform needs.
                    entry = self._boundaryDict.content[bcname]
                    transform = str(
                        entry.get('transformType', entry.get('transform', '')) or '').strip()
                    if transform not in ('rotational', 'translational'):
                        self._removeEntry(bcname, 'transform')
                        self._removeEntry(bcname, 'neighbourPatch')
                        self._removeEntry(bcname, 'rotationAxis')
                        self._removeEntry(bcname, 'rotationCentre')
                        self._removeEntry(bcname, 'separationVector')
                    elif transform == 'rotational':
                        self._removeEntry(bcname, 'separationVector')
                    else:
                        self._removeEntry(bcname, 'rotationAxis')
                        self._removeEntry(bcname, 'rotationCentre')

        return self

    @classmethod
    def meshSequenceBoundaries(cls, rname: str) -> list:
        """One Boundary per constant/meshes/<time>/[<rname>/]polyMesh/boundary.

        v13 meshToMesh reads each of those meshes at its time and maps the
        fields onto it, so a patch the GUI retypes on the main mesh (patch ->
        wall) must be retyped there too or the two disagree at every mesh-to-
        mesh time (WB-088, movingCone). A region's meshes sit below the time
        folder (D-M2MREG, base.dynamic_mesh.mesh_sequence.mesh_time_poly_mesh).
        """
        from pathlib import Path
        from foamflow.base.dynamic_mesh.mesh_sequence import MESHES_ROOT, mesh_time_poly_mesh
        root = FileSystem.caseRoot()
        if root is None or not (Path(root) / MESHES_ROOT).is_dir():
            return []
        found = []
        for boundary in sorted(Path(root).glob((mesh_time_poly_mesh('*', rname or '') / 'boundary').as_posix())):
            location = boundary.parent.relative_to(FileSystem.caseRoot())
            found.append(cls(rname, location=location))
        return found

    def write(self):
        self._boundaryDict.writeFile()
        import re
        from pathlib import Path
        filepath = Path(self.fullPath(self._processorNo))
        if filepath.exists():
            content = filepath.read_text(encoding="utf-8", errors="replace")
            fixed_content = re.sub(r'inGroups\s+List<word>\s+(\d+)\s+\1\s*\(', r'inGroups List<word> \1 (', content)
            if fixed_content != content:
                filepath.write_text(fixed_content, encoding="utf-8")
        self._syncBlockMeshDict()

    def _syncBlockMeshDict(self):
        """FF-0207: the case's own re-mesh (blockMesh) must not revert a patch-type change."""
        if self._processorNo is not None or self._header['location'] != self.polyMeshLocation(self._rname).as_posix():  # FF-0892
            return
        try:
            from foamflow.openfoam.polymesh.block_mesh_patch_sync import syncBlockMeshPatchTypes
            types = {name: entry.get('type') for name, entry in self._boundaryDict.content.items()
                     if hasattr(entry, 'get')}
            syncBlockMeshPatchTypes(FileSystem.systemPath(self._rname) / 'blockMeshDict', types)
        except Exception:  # a tutorial's own dictionary is best-effort; never block the case write
            import logging
            logging.getLogger(__name__).warning('blockMeshDict patch-type sync failed', exc_info=True)

    def _isNonConformalRegionPair(self, bcname, cpid) -> bool:
        """GG-231: a Region Interface whose two patches do not match face for face
        (or already carry the utility's nonConformalMappedWall) is coupled by
        createNonConformalCouples, not by a mapped wall."""
        if not self._rname or self._processorNo is not None:
            return False
        from foamflow.openfoam.file_system import FileSystem
        from foamflow.openfoam.polymesh import non_conformal_interface as nci
        nbrRegion = BoundaryDB.getBoundaryRegion(cpid)
        if nbrRegion == self._rname:
            return False
        return nci._regionPairNonConformal(FileSystem.caseRoot(), {
            'owner': {'region': self._rname, 'patch': bcname},
            'neighbour': {'region': nbrRegion, 'patch': BoundaryDB.getBoundaryName(cpid)}})

    def _generateNonConformalRegionPatch(self, bcname):
        """The original patch of a cross-region non-conformal couple is a plain patch."""
        for key in ('sampleMode', 'sampleRegion', 'samplePatch', 'neighbourPatch', 'neighbourRegion',
                    'transform', 'transformType', 'matchTolerance', 'rotationAxis', 'rotationCentre',
                    'separationVector'):
            self._removeEntry(bcname, key)
        self._boundaryDict.content[bcname]['type'] = 'patch'

    def _thermalBafflePartner(self, xpath):
        """FA-RF3-1: the paired wall of a thermal baffle (bcid), or None. FA-RF3-5: a
        membrane pair is written the same way (multicomponentFluid/membrane createBafflesDict)."""
        membrane = self._membranePartner(xpath)
        if membrane:
            return membrane
        ht = xpath + '/wall/heatTransfer/type'
        cp = xpath + '/coupledBoundary'
        if not (self._db.exists(ht) and self._db.getValue(ht) == 'thermalBaffle1D' and self._db.exists(cp)):
            return None
        pair = int(self._db.getValue(cp) or 0)
        return pair or None

    def _membranePartner(self, xpath):
        """FA-RF3-5: the wall this membrane names, or the membrane wall naming this one."""
        from foamflow.openfoam.boundary_conditions import gbcs_thermal
        partner = gbcs_thermal.membrane_partner(self._db, xpath)
        if partner:
            return partner
        me = gbcs_thermal._bcid(xpath, self._db)
        if me is None:
            return None
        for other, _n, _t in self._db.getBoundaryConditions(self._rname):
            if int(other) != me and gbcs_thermal.membrane_partner(self._db, BoundaryDB.getXPath(other)) == me:
                return int(other)
        return None

    def _generateThermalBaffleWall(self, bcname, cpid):
        """FA-RF3-1: both baffle patches are mappedWall naming each other, as
        circuitBoardCooling/system/fluid/createBafflesDict.baffle1D writes; thermalBaffle1D
        requires a same-region map to a different patch (thermalBaffle1DFvPatchScalarField.C:65-72,
        mappedPatchBaseBaseTemplates.C:41-51)."""
        entry = self._boundaryDict.content[bcname]
        entry['type'] = 'mappedWall'
        for key in ('neighbourRegion', 'sampleMode', 'sampleRegion', 'samplePatch', 'transform',
                    'rotationAxis', 'rotationCentre', 'separationVector'):
            self._removeEntry(bcname, key)
        entry['neighbourPatch'] = BoundaryDB.getBoundaryName(cpid)

    def _generateMappedWall(self, bcname, xpath, cpid, meshType=None):
        self._removeEntry(bcname, 'transform')
        self._removeEntry(bcname, 'rotationAxis')
        self._removeEntry(bcname, 'rotationCentre')
        self._removeEntry(bcname, 'separationVector')

        # meshType is the type the mesh file declared before build() retyped the entry
        # from the store (thermoCoupledWall -> mappedWall), so a v13 mapped wall type
        # the mesh carries survives the rewrite; any other mesh type keeps the retyped entry.
        orig_type = (meshType if meshType in MAPPED_WALL_MESH_TYPES
                     else self._boundaryDict.content[bcname].get('type', 'mapped'))
        # FF-0920: every v13 mapped wall patch type keeps its type (MAPPED_WALL_MESH_TYPES).
        # mappedFilmWall: isothermalFilm counts its film wall faces on it (plain 'mapped'
        # leaves initFilmMesh with 0 wall faces). mappedFilmSurface / mappedExtrudedWall:
        # the film <-> VoF pair extrudeToRegionMesh writes; flattened to mapped / mappedWall,
        # filmVoFTransfer::correct segfaults (cylinderVoF, AB1 wave 2 I50).
        if orig_type in MAPPED_WALL_MESH_TYPES:
            self._boundaryDict.content[bcname]['type'] = orig_type
            self._removeEntry(bcname, 'sampleMode')
            self._removeEntry(bcname, 'sampleRegion')
            self._removeEntry(bcname, 'samplePatch')
            
            if self._rname:
                self._boundaryDict.content[bcname]['neighbourRegion'] = BoundaryDB.getBoundaryRegion(cpid)
            else:
                self._removeEntry(bcname, 'neighbourRegion')
            self._boundaryDict.content[bcname]['neighbourPatch'] = BoundaryDB.getBoundaryName(cpid)
            if 'transformType' not in self._boundaryDict.content[bcname]:
                self._boundaryDict.content[bcname]['transformType'] = 'none'
            if 'matchTolerance' not in self._boundaryDict.content[bcname]:
                self._boundaryDict.content[bcname]['matchTolerance'] = 0.2
        else:
            self._removeEntry(bcname, 'neighbourPatch')
            self._removeEntry(bcname, 'neighbourRegion')
            self._boundaryDict.content[bcname]['type'] = 'mapped'
            # v13 mappedPatchBase feeds this value to patchToPatch::New, whose
            # valid types are intersection/inverseDistance/matching/nearest —
            # the legacy sampleMode name 'nearestPatchFace' aborts decomposePar
            # ("Unknown patchToPatch type"). 'nearest' is its v13 equivalent.
            self._boundaryDict.content[bcname]['sampleMode'] = 'nearest'
            if self._rname:
                self._boundaryDict.content[bcname]['sampleRegion'] = BoundaryDB.getBoundaryRegion(cpid)
            else:
                self._removeEntry(bcname, 'sampleRegion')
            self._boundaryDict.content[bcname]['samplePatch'] = BoundaryDB.getBoundaryName(cpid)

    def _generateInterfaceCyclic(self, bcname, xpath, cpid, transformType):
        """An Interface pair (internal / rotational / translational periodic).

        These modes used to write `type cyclicAMI` with `transform noOrdering|
        rotational|translational` and `separationVector`. OpenFOAM v13 has no
        cyclicAMI at all -- its constraint patch types are cyclic, cyclicSlip,
        nonConformalCyclic, ... -- and no `noOrdering` transform, so every such
        case aborted at mesh read (FF-P006 F4). v13's `cyclic` reads its
        transform through cyclicTransform: `transformType` none | rotational
        (rotationAxis + rotationCentre required; rotationAngle is computed from
        the geometry when absent) | translational (`separation`, the vector
        that carries the NEIGHBOUR patch onto THIS one; the interface dialog
        stores the couple's vector negated, which is the inverse v13 checks).

        A v13 `cyclic` couples face-to-face, so it needs two conformal patches.
        A pair with different face counts is coupled the only way v13 offers,
        non-conformally: both patches stay plain `patch` entries here and
        createNonConformalCouples adds the nonConformalCyclic pair next to
        them (non_conformal_interface.py; FF-P006 b10-8). The pair also counts
        as non-conformal once the utility has run, since it leaves the face
        counts of the original patches unchanged.
        """
        self._removeEntry(bcname, 'sampleMode')
        self._removeEntry(bcname, 'sampleRegion')
        self._removeEntry(bcname, 'samplePatch')
        self._removeEntry(bcname, 'transform')
        self._removeEntry(bcname, 'separationVector')
        self._removeEntry(bcname, 'separation')
        self._removeEntry(bcname, 'rotationAxis')
        self._removeEntry(bcname, 'rotationCentre')
        self._removeEntry(bcname, 'rotationAngle')

        nbrName = BoundaryDB.getBoundaryName(cpid)
        if self._isNonConformalPair(bcname, nbrName):
            # The original patches of a non-conformal couple are ordinary
            # patches; the coupling lives on the utility's own patches.
            self._removeEntry(bcname, 'neighbourPatch')
            self._removeEntry(bcname, 'transformType')
            self._removeEntry(bcname, 'matchTolerance')
            self._boundaryDict.content[bcname]['type'] = 'patch'
            if transformType == 'translational':
                self._checkSeparationSign(bcname, nbrName, xpath)
            return

        entry = self._boundaryDict.content[bcname]
        entry['type'] = GeometricalType.CYCLIC.value
        entry['neighbourPatch'] = nbrName
        entry['transformType'] = transformType
        if transformType == 'rotational':
            entry['rotationAxis'] = self._db.getVector(xpath + '/interface/rotationAxisDirection')
            entry['rotationCentre'] = self._db.getVector(xpath + '/interface/rotationAxisOrigin')
        elif transformType == 'translational':
            entry['separation'] = self._db.getVector(xpath + '/interface/translationVector')
            self._checkSeparationSign(bcname, nbrName, xpath)

    def _isNonConformalPair(self, bcname, nbrName) -> bool:
        """Different face counts (serial mesh only: a decomposed mesh splits a
        pair unevenly), or the mesh already carries the pair's nonConformalCyclic."""
        content = self._boundaryDict.content
        for name in content:
            e = content[name]
            if (isinstance(e, dict) and e.get('type') == 'nonConformalCyclic'
                    and e.get('originalPatch') in (bcname, nbrName)):
                return True
        nbrEntry = content.get(nbrName)
        if nbrEntry is None or self._processorNo is not None:
            return False
        try:
            return int(content[bcname].get('nFaces')) != int(nbrEntry.get('nFaces'))
        except (TypeError, ValueError):
            return False

    def _checkSeparationSign(self, bcname, nbrName, xpath):
        """Refuse a translation vector that points the wrong way.

        v13 reads `separation` as the vector that carries the NEIGHBOUR onto
        THIS patch: cyclicTransform.C sets separation_ = ctr - nbrCtr when it
        computes it, and checks a given one against the same difference. The
        reversed vector aborts a conformal cyclic ("not geometrically similar
        enough to be coupled") and, on a non-conformal couple, silently couples
        nothing. Say which vector is right while the user can still fix it.
        Only an exact reversal is refused; an unreadable mesh is not checked.
        """
        if self._processorNo is not None:
            return
        from foamflow.openfoam.polymesh.patch_geometry import PatchGeometryError, patchAreaAndCentre
        import numpy as np
        try:
            _, c = patchAreaAndCentre(FileSystem.caseRoot(), self._rname, bcname)
            _, nc = patchAreaAndCentre(FileSystem.caseRoot(), self._rname, nbrName)
        except (PatchGeometryError, OSError):
            return
        d = c - nc
        v = np.asarray(self._db.getVector(xpath + '/interface/translationVector'), dtype=float)
        mag = float(np.linalg.norm(d))
        if mag > 0.0 and float(np.linalg.norm(v + d)) <= 1e-3 * mag < float(np.linalg.norm(v - d)):
            want = ' '.join(f'{x:.6g}' for x in d)
            got = ' '.join(f'{x:.6g}' for x in v)
            raise ValueError(
                f'Interface "{bcname}" / "{nbrName}": the translation vector ({got}) points the wrong '
                f'way. OpenFOAM v13 needs the vector that carries "{nbrName}" onto "{bcname}", i.e. '
                f'centre of "{bcname}" minus centre of "{nbrName}" = ({want}).')
















    def _generateNonConformalCyclic(self, bcname, xpath, cpid):
        # nonConformalCyclic patches are materialised by the
        # `createNonConformalCouples` utility, which writes the `owner`,
        # `originalPatch` and `transform` entries into the polyMesh boundary
        # file.  Here we (re)assert the GUI-owned coupling metadata while
        # preserving any utility-generated keys (owner / originalPatch).
        self._removeEntry(bcname, 'sampleMode')
        self._removeEntry(bcname, 'sampleRegion')
        self._removeEntry(bcname, 'samplePatch')

        entry = self._boundaryDict.content[bcname]
        # createNonConformalCouples records a rotational couple as
        # `transformType rotational` + `rotationAngle` (+ axis/centre). Deleting
        # the axis/centre and then adding `transform none` left the patch
        # self-contradictory and the solver aborted with "keyword rotationAxis
        # is undefined in dictionary nonConformalCouple…" (impeller). Only
        # impose the static default when the utility left NO rotational
        # transform of its own.
        utility_transform = str(entry.get('transformType', '') or '').strip()
        if utility_transform == 'rotational':
            self._removeEntry(bcname, 'separationVector')
            self._removeEntry(bcname, 'transform')
        else:
            self._removeEntry(bcname, 'rotationAxis')
            self._removeEntry(bcname, 'rotationCentre')
            self._removeEntry(bcname, 'separationVector')

        entry['type'] = GeometricalType.NON_CONFORMAL_CYCLIC.value
        entry['neighbourPatch'] = BoundaryDB.getBoundaryName(cpid)
        # The rotating/static coupling is resolved by the mesh motion; a
        # static cyclic transform is the correct default for NCC pairs.
        # v13 cyclicTransform reads `transformType` with `transform` only as its
        # backwards-compatible alias (cyclicTransform.C:260-263); writing both
        # duplicated the entry (WB-091, engine2Valve2D).
        if utility_transform:
            self._removeEntry(bcname, 'transform')
        elif 'transform' not in entry:
            entry['transform'] = 'none'

    def _generateCyclic(self, bcname, xpath, cpid):
        self._removeEntry(bcname, 'sampleMode')
        self._removeEntry(bcname, 'sampleRegion')
        self._removeEntry(bcname, 'samplePatch')

        # A cyclic pair generated by the MESH carries its transform in
        # `transformType` (rotational/translational) plus the data that
        # transform needs — rotationAxis + rotationCentre, or separationVector.
        # Stripping only the lowercase `transform` key left `transformType
        # rotational;` in place with its companions deleted, and the solver
        # aborted with "keyword rotationAxis is undefined in dictionary
        # <patch>" (impeller, mixerSRF, pipeCyclic). Keep a mesh-supplied
        # transform intact; only clear the data when no transform survives.
        entry = self._boundaryDict.content[bcname]
        transform = str(entry.get('transformType', entry.get('transform', '')) or '').strip()
        if transform not in ('rotational', 'translational'):
            self._removeEntry(bcname, 'rotationAxis')
            self._removeEntry(bcname, 'rotationCentre')
            self._removeEntry(bcname, 'separationVector')
            self._removeEntry(bcname, 'transform')
        elif transform == 'rotational':
            self._removeEntry(bcname, 'separationVector')
        else:
            self._removeEntry(bcname, 'rotationAxis')
            self._removeEntry(bcname, 'rotationCentre')

        if entry.get('type') != GeometricalType.CYCLIC_SLIP.value:
            entry['type'] = GeometricalType.CYCLIC.value
        entry['neighbourPatch'] = BoundaryDB.getBoundaryName(cpid)

    def _applyMappedSettings(self, bcname, xpath, orig_type):
        """GG-876: write a Mapped boundary's saved <mapped> block into its
        polyMesh/boundary entry, under the v13 keywords. v13 reads
        neighbourRegion/neighbourPatch (sampleRegion/samplePatch are the
        backwards-compatible aliases, mappedPatchBaseBase.C), `method` (alias
        sampleMode, mappedPatchBase.C) and, for mappedInternal,
        offsetMode/offset/distance (mappedInternalPatchBase.C). Without a saved
        block the mesh entry is left exactly as it is."""
        from foamflow.coredb.boundary_db import MAPPED_MESH_PATCH_TYPES
        entry = self._boundaryDict.content[bcname]
        mx = xpath + '/mapped'

        def leaf(name):
            return (self._db.getValue(mx + '/' + name) or '').strip() if self._db.exists(mx + '/' + name) else ''

        if orig_type not in MAPPED_MESH_PATCH_TYPES:
            entry['type'] = 'mapped' if leaf('neighbourPatch') else 'mappedInternal'
        if not self._db.exists(mx):
            return
        for alias in ('sampleRegion', 'samplePatch', 'sampleMode'):
            self._removeEntry(bcname, alias)
        if leaf('neighbourRegion'):
            entry['neighbourRegion'] = leaf('neighbourRegion')
        else:
            self._removeEntry(bcname, 'neighbourRegion')
        if entry['type'] == 'mapped':
            if leaf('neighbourPatch'):
                entry['neighbourPatch'] = leaf('neighbourPatch')
            if leaf('method'):
                entry['method'] = leaf('method')
            else:
                self._removeEntry(bcname, 'method')
            return
        mode = leaf('offsetMode') or 'direction'
        entry['offsetMode'] = mode
        if mode == 'normal':
            entry['distance'] = float(leaf('distance') or 0)
            self._removeEntry(bcname, 'offset')
        else:
            entry['offset'] = (self._db.getVector(mx + '/offset') if self._db.exists(mx + '/offset/x')
                               else [0.0, 0.0, 0.0])
            self._removeEntry(bcname, 'distance')

    def _removeEntry(self, bcname, keyword):
        if keyword in self._boundaryDict.content[bcname]:
            del self._boundaryDict.content[bcname][keyword]


# Item 24 (owner 2026-12-08), at the tail (FF-H712): the Film Wall / Film Surface Patches of an
# imported film mesh set those patches' type in the film region's boundary file, after the loop
# above has typed every patch from the store. v13 finds the film wall and surface by patch type
# only (isothermalFilm.C:65-112); film_patch_types holds the rule and its v13 sources. A film
# FoamFlow extrudes (mesh mode "Generate from wall patches") is typed by extrudeToRegionMesh.
_Boundary_build_before_film = Boundary.build


def _Boundary_build_film(self):
    built = self._boundaryDict is not None
    _Boundary_build_before_film(self)
    if not built:
        _applyFilmPatchTypes(self)
    return self


def _applyFilmPatchTypes(self):
    try:
        from foamflow.coredb.models_db import ModelsDB
        from foamflow.openfoam.polymesh import film_patch_types as fpt
        if not ModelsDB.isFilmModelOn():
            return
        params = ModelsDB.getFilmParams()
        if self._rname != fpt.filmRegion(params, self._db.getRegions()):
            return
        fpt.apply(self._boundaryDict.content, params)
    except Exception as exc:  # noqa: BLE001 - reported; Generate refuses a film mesh v13 cannot run
        writer_fault('boundary.film_patch_types', exc)


_Boundary_build_film.__wrapped__ = _Boundary_build_before_film
Boundary.build = _Boundary_build_film



# GW.7 PF-46 (FF-0974): a mesh mappedWall (or mappedExtrudedWall) patch whose boundary type is Wall keeps its mesh
# type and mapping. mappedWallPolyPatch is a wall (inGroups wall), so every wall condition applies on it, and a
# mapped condition needs the mapping: semiPermeableBaffleMassFraction and specieTransfer* stop with "cannot apply to
# patch ... of type wall, which should be a mappedPatchBaseBase type" (mappedPatchBaseBase::validateMapForField).
# Replay f27, test_162 membrane: createBaffles made membranePipe/membraneSleeve mappedWall
# (multicomponentFluid/membrane/system/createBafflesDict), the Wall type flattened them to wall at Generate, and
# setFields refused 0/O2. Appended so no cited line moves (FF-H712).
def _keepsMappedWall(orig_type, bctype):
    return orig_type in ('mappedWall', 'mappedExtrudedWall') and bctype == BoundaryType.WALL
