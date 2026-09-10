#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PyFoam.RunDictionary.ParsedParameterFile import ParsedBoundaryDict
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.coredb.boundary_db import BoundaryType, BoundaryDB, InterfaceMode, GeometricalType, TYPE_MAP
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.openfoam.file_system import FileSystem
from .polymesh_loader import PolyMeshLoader


class Boundary(DictionaryFile):
    def __init__(self, rname: str, processorNo=None):
        super().__init__(FileSystem.caseRoot(), self.polyMeshLocation(rname), 'boundary')
        self._rname = rname
        self._boundaryDict: ParsedBoundaryDict = None
        self._processorNo = processorNo

        self._db: CoreDBReader = None

    def build(self):
        if self._boundaryDict is not None:
            return self

        self._db = CoreDBReader()

        fullPath = self.fullPath(self._processorNo)

        self._boundaryDict = PolyMeshLoader.loadBoundaryDict(fullPath, longListOutputThreshold=1)
        for bcname in self._boundaryDict.content:
            xpath = BoundaryDB.getXPathByName(self._rname, bcname)
            if self._db.exists(xpath):
                bctype = BoundaryType(self._db.getValue(xpath + '/physicalType'))

                orig_type = self._boundaryDict.content[bcname].get('type')
                preserve_mapped = False
                if orig_type in ('filmWall', 'mappedFilmWall', 'filmSurface',
                                 'internal'):
                    # 'internal': zero/duplicate-face constraint placeholder
                    # (cyclone/floatingObject internalFaces). Rewriting it to
                    # the DB physical type (wall) breaks every field's
                    # 'internal' constraint entry ("patch type 'wall' not
                    # constraint type 'internal'").
                    self._boundaryDict.content[bcname]['type'] = orig_type
                elif orig_type in ('mapped', 'mappedInternal') and not BoundaryDB.needsCoupledBoundary(bctype):
                    # Same-region recycling patch (Grossetete/bubblePipe inlet
                    # mapped from the outlet): the mesh-level 'mapped' type and
                    # its neighbourRegion/neighbourPatch entries are consumed by
                    # mappedValue/mappedInternalValue field BCs — never flatten
                    # to 'patch' or strip the neighbour keys.
                    preserve_mapped = True
                else:
                    self._boundaryDict.content[bcname]['type'] = TYPE_MAP[bctype].value

                if BoundaryDB.needsCoupledBoundary(bctype):
                    couple = self._db.getValue(xpath + '/coupledBoundary')
                    if bctype == BoundaryType.THERMO_COUPLED_WALL:
                        self._generateMappedWall(bcname, xpath, couple)
                    elif bctype == BoundaryType.INTERFACE:
                        spec = self._db.getValue(xpath + '/interface/mode')
                        if spec == InterfaceMode.INTERNAL_INTERFACE.value:
                            self._generateCyclicAmiNoOrdering(bcname, xpath, couple)
                        elif spec == InterfaceMode.ROTATIONAL_PERIODIC.value:
                            self._generateCyclicAmiRotational(bcname, xpath, couple)
                        elif spec == InterfaceMode.TRANSLATIONAL_PERIODIC.value:
                            self._generateCyclicAmiTranslational(bcname, xpath, couple)
                        elif spec == InterfaceMode.REGION_INTERFACE.value:
                            self._generateMappedWall(bcname, xpath, couple)
                    elif bctype == BoundaryType.CYCLIC_ACMI:
                        self._generateCyclicACMI(bcname, xpath, couple)
                    elif bctype == BoundaryType.NON_CONFORMAL_CYCLIC:
                        self._generateNonConformalCyclic(bcname, xpath, couple)
                    else:
                        self._generateCyclic(bcname, xpath, couple)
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

    def _generateMappedWall(self, bcname, xpath, cpid):
        self._removeEntry(bcname, 'transform')
        self._removeEntry(bcname, 'rotationAxis')
        self._removeEntry(bcname, 'rotationCentre')
        self._removeEntry(bcname, 'separationVector')

        orig_type = self._boundaryDict.content[bcname].get('type', 'mapped')
        # mappedFilmWall is v13's film-region wall patch type (isothermalFilm
        # counts its film wall faces on it — rewriting it to plain 'mapped'
        # leaves initFilmMesh with 0 wall faces and the solver aborts).
        if orig_type in ['mappedWall', 'mappedExtrudedWall', 'mappedFilmWall']:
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

    def _generateCyclicAmiNoOrdering(self, bcname, xpath, cpid):
        self._removeEntry(bcname, 'sampleMode')
        self._removeEntry(bcname, 'sampleRegion')
        self._removeEntry(bcname, 'samplePatch')
        self._removeEntry(bcname, 'rotationAxis')
        self._removeEntry(bcname, 'rotationCentre')
        self._removeEntry(bcname, 'separationVector')

        self._boundaryDict.content[bcname]['type'] = GeometricalType.CYCLIC_AMI.value
        self._boundaryDict.content[bcname]['transform'] = 'noOrdering'
        self._boundaryDict.content[bcname]['neighbourPatch'] = BoundaryDB.getBoundaryName(cpid)

    def _generateCyclicAmiRotational(self, bcname, xpath, cpid):
        self._removeEntry(bcname, 'sampleMode')
        self._removeEntry(bcname, 'sampleRegion')
        self._removeEntry(bcname, 'samplePatch')
        self._removeEntry(bcname, 'separationVector')

        self._boundaryDict.content[bcname]['type'] = GeometricalType.CYCLIC_AMI.value
        self._boundaryDict.content[bcname]['transform'] = 'rotational'
        self._boundaryDict.content[bcname]['neighbourPatch'] = BoundaryDB.getBoundaryName(cpid)
        self._boundaryDict.content[bcname]['rotationAxis'] = self._db.getVector(xpath + '/interface/rotationAxisDirection')
        self._boundaryDict.content[bcname]['rotationCentre'] = self._db.getVector(xpath + '/interface/rotationAxisOrigin')

    def _generateCyclicAmiTranslational(self, bcname, xpath, cpid):
        self._removeEntry(bcname, 'sampleMode')
        self._removeEntry(bcname, 'sampleRegion')
        self._removeEntry(bcname, 'samplePatch')
        self._removeEntry(bcname, 'rotationAxis')
        self._removeEntry(bcname, 'rotationCentre')

        self._boundaryDict.content[bcname]['type'] = GeometricalType.CYCLIC_AMI.value
        self._boundaryDict.content[bcname]['transform'] = 'translational'
        self._boundaryDict.content[bcname]['neighbourPatch'] = BoundaryDB.getBoundaryName(cpid)
        self._boundaryDict.content[bcname]['separationVector'] = self._db.getVector(xpath + '/interface/translationVector')

    def _generateCyclicACMI(self, bcname, xpath, cpid):
        self._removeEntry(bcname, 'sampleMode')
        self._removeEntry(bcname, 'sampleRegion')
        self._removeEntry(bcname, 'samplePatch')
        self._removeEntry(bcname, 'rotationAxis')
        self._removeEntry(bcname, 'rotationCentre')
        self._removeEntry(bcname, 'separationVector')

        fallback = self._db.getValue(xpath + '/fallbackBoundary')

        self._boundaryDict.content[bcname]['type'] = GeometricalType.CYCLIC_ACMI.value
        self._boundaryDict.content[bcname]['transform'] = 'unknown'
        self._boundaryDict.content[bcname]['neighbourPatch'] = BoundaryDB.getBoundaryName(cpid)
        self._boundaryDict.content[bcname]['nonOverlapPatch'] = BoundaryDB.getBoundaryName(fallback)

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
        if utility_transform != 'rotational' and 'transform' not in entry:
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

        entry['type'] = GeometricalType.CYCLIC.value
        entry['neighbourPatch'] = BoundaryDB.getBoundaryName(cpid)

    def _removeEntry(self, bcname, keyword):
        if keyword in self._boundaryDict.content[bcname]:
            del self._boundaryDict.content[bcname][keyword]

