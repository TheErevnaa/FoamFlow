#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum, auto; from foamflow.openfoam.generation_report import writer_fault
import logging
import re

from PyFoam.RunDictionary.ParsedParameterFile import ParsedParameterFile

from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile, DataClass

from foamflow.base.material.material import UNIVERSAL_GAS_CONSTANT
from foamflow.coredb.boundary_db import WallMotion, BoundaryDB, FlowDirectionSpecificationMethod, GeometricalType, ShearCondition
from foamflow.coredb.coredb_reader import CoreDBReader, Region
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.turbulence_model_db import TurbulenceModel
from foamflow.openfoam.constant.boundary_data import BoundaryData
from foamflow.openfoam.file_system import FileSystem

logger = logging.getLogger(__name__)

# Sentinel a BC writer can assign to a patch-dict key to mean "this key is
# mutually exclusive with my chosen parameterisation — strip it from my output
# AND delete it from a merged tutorial-seeded patch dict" (see build0 merge).
REMOVE_KEY = object()
# logger.setLevel(logging.INFO)

_LEADING_DECIMAL_RE = re.compile(r'^([+-]?)\.(\d+(?:[eE][+-]?\d+)?)$')

# A mesh patch whose *geometric* type is a constraint (empty/wedge/symmetry/
# cyclic/…) must carry the matching constraint patchField type in EVERY field
# file — OpenFOAM enforces this at read time independently of the user's chosen
# BC. Map the geometric type to its constraint patchField so the unmapped-patch
# fallback below can emit something the solver accepts. Geometric types that are
# NOT constraints (patch/wall/mappedWall) have no universal patchField, so they
# fall back to a safe, field-agnostic 'calculated' instead.
_CONSTRAINT_PATCHFIELD_BY_GEOMETRY = {
    GeometricalType.EMPTY.value: 'empty',
    GeometricalType.WEDGE.value: 'wedge',
    GeometricalType.SYMMETRY.value: 'symmetry',
    GeometricalType.SYMMETRY_PLANE.value: 'symmetryPlane',
    GeometricalType.CYCLIC.value: 'cyclic',
    GeometricalType.CYCLIC_SLIP.value: 'cyclicSlip',
    GeometricalType.CYCLIC_AMI.value: 'cyclic',  # FF-0896: v13 has no cyclicAMI patchField; the pair is a v13 cyclic

    GeometricalType.NON_CONFORMAL_CYCLIC.value: 'nonConformalCyclic',
    GeometricalType.NON_CONFORMAL_ERROR.value: 'nonConformalError',
    GeometricalType.INTERNAL.value: 'internal',
}


def _isBinaryFoamField(path) -> bool:
    """True if an OpenFOAM field file declares 'format binary' in its header.

    The FoamFile header stays ASCII even in binary-format files, so a cheap
    header sniff lets us avoid handing a binary file to PyFoam's ASCII parser —
    which raises and would otherwise trigger the destructive
    regenerate-from-GUI-state fallback (overwriting solver results)."""
    try:
        with open(path, 'rb') as f:
            head = f.read(1024)
    except OSError:
        return False
    return re.search(rb'format\s+binary', head) is not None


_NONUNIFORM_INTERNAL_RE = re.compile(r'^\s*internalField\s+nonuniform\b', re.M)


def _hasNonuniformInternalField(path) -> bool:
    """True if an OpenFOAM field file on disk declares a NONUNIFORM internalField.

    Deliberately a text sniff, not a parse: it is used on the path where the
    parser has ALREADY failed, so it must not depend on the parser. A field
    whose internal values came from `setFields`/`mapFields` cannot be
    reconstructed from GUI state, so a file we cannot read is a file we must
    not replace (FF-0093)."""
    try:
        with open(path, 'r', encoding='utf-8', errors='ignore') as f:
            return _NONUNIFORM_INTERNAL_RE.search(f.read(1 << 20)) is not None
    except OSError:
        return False


# --- user-visible field notices (FF-0093) ------------------------------------
# The openfoam layer has no GUI dependency, so it cannot raise a dialog itself.
# It publishes notices here instead: they are always queued (and logged), and
# the GUI installs a sink at start-up (main_window.MainWindow) so the user is
# TOLD when an initial condition could not be read. Before FF-0093 the only
# record that a field had been discarded was a line in <project>/log.txt.
_fieldNoticeSink = None
_pendingFieldNotices = []


def setFieldNoticeSink(sink):
    """Install the callable the GUI uses to show a field notice, and flush
    anything queued before it existed. Pass None to uninstall."""
    global _fieldNoticeSink
    _fieldNoticeSink = sink
    if sink is not None:
        for message in drainFieldNotices():
            sink(message)


def drainFieldNotices():
    """Return and clear the queued notices (used by the GUI and by tests)."""
    global _pendingFieldNotices
    notices, _pendingFieldNotices = _pendingFieldNotices, []
    return notices


def raiseFieldNotice(message: str):
    """Record a user-visible notice about a field file, and show it if a sink
    is installed. Never lets a GUI failure break case generation."""
    logger.warning('%s', message)
    _pendingFieldNotices.append(message)
    if _fieldNoticeSink is not None:
        try:
            _fieldNoticeSink(message)
        except Exception:
            logger.exception('Field notice sink failed for: %s', message)



def _dropDeadIncludes(loaded):
    """Strip unparsed `#include` directives from a loaded patch entry.

    PyFoam keeps a directive line under an INTEGER key. Once the GUI authors the
    patch the include is dead weight, and in strict mode the file it points at is
    removed as un-authored, so the solver aborts with "Cannot open include file"
    (stackPlume 0/k pulled in system/setAtmBoundaryLayerDict). Any `value` that
    referenced a variable the include defined ($kWind) goes with it, so the
    GUI-authored entry supplies its own.
    """
    dropped = False
    for key in [k for k in list(loaded.keys()) if isinstance(k, int)]:
        if str(loaded[key]).lstrip().startswith('#include'):
            del loaded[key]
            dropped = True
    if dropped:
        value = loaded.get('value')
        if isinstance(value, str) and '$' in value:
            del loaded['value']
    return loaded


class BoundaryCondition(DictionaryFile):
    _custom_bc_store = None

    class TableType(Enum):
        POLYNOMIAL = auto()
        TEMPORAL_SCALAR_LIST = auto()
        TEMPORAL_VECTOR_LIST = auto()

    def __init__(self, region: Region, time, processorNo, field, class_=DataClass.CLASS_VOL_SCALAR_FIELD):
        super().__init__(FileSystem.caseRoot(), self.boundaryLocation(region.rname, time), field, class_)
        self._meshPatchTypes = None  # lazy polyMesh/boundary type cache

        self._initialValue = None
        self._region = region
        self._time = time
        self._processorNo = processorNo
        self._fieldsData = None
        self._preserveExisting = False   # set when a result field must not be overwritten
        self._db = CoreDBReader()

    def _meshPatchType(self, name: str) -> str:
        """Patch type straight from constant/<region>/polyMesh/boundary — the
        MESH is the authority on constraint typing (a zero-face 'internal'
        placeholder may be declared `type wall`, e.g. floatingObject)."""
        if self._meshPatchTypes is None:
            types = {}
            try:
                sub = ('polyMesh' if not self._region.rname
                       else f'{self._region.rname}/polyMesh')
                path = FileSystem.caseRoot() / self.constantLocation(sub) / 'boundary'
                txt = path.read_text(encoding='utf-8', errors='ignore')
                for m in re.finditer(
                        r'^\s*([A-Za-z_][\w.\-]*)\s*\n\s*\{[^{}]*?\btype\s+(\w+)\s*;',
                        txt, re.MULTILINE):
                    types[m.group(1)] = m.group(2)
            except OSError:
                pass
            self._meshPatchTypes = types
        return self._meshPatchTypes.get(name, '')

    def _inWallGroup(self, name: str) -> bool:
        """A boundaryField key 'wall' is the v13 inGroups group of the wall-type patches: it applies to a
        patch the MESH declares as a wall (wallPolyPatch and mappedWall derive from it). Only with no
        mesh on disk to ask does the patch name decide."""
        meshType = self._meshPatchType(name)
        if meshType:
            return meshType in ('wall', 'mappedWall')
        return 'wall' in name.lower()

    def _mappedInternalOffset(self, name: str, leaf: str):
        """The `offset` a mappedInternalValue patch field must carry, or None.

        v13 needs a mapper for mappedInternalValue
        (mappedInternalValueFvPatchField.C:34-55): either the field dictionary
        names one of neighbourRegion/offsetMode/distance/offset
        (mappedInternalPatchBase.C:459-466), or the MESH patch is itself a
        `mappedInternal` patch. Otherwise it is a FatalError. A mappedInternal
        mesh patch carries its own offset (pitzDailyLESDevelopedInlet), so
        nothing is written for it. For every other patch the authored
        `mappedOffset` leaf is written; a single `offset` makes v13 infer
        offsetMode `direction` (mappedInternalPatchBase.C:53-80). A project
        saved before the leaf existed samples at zero offset (FF-P006).
        """
        if self._meshPatchType(name) == 'mappedInternal':
            return None
        if self._db.exists(leaf + '/x'):
            return self._db.getVector(leaf)
        return [0.0, 0.0, 0.0]

    def build0(self):
        raise AssertionError  # This method should be overwritten by descendants

    def build(self):
        self.build0()
        if not self._data:
            self._fieldsData = None
            return self

        # Post-process boundaryField to handle unrecognized constraint/error types.
        # A field writer returns None for a patch it does not explicitly map; we
        # must still emit a VALID patchField type here. The geometric type — not
        # the physical BC type — decides what OpenFOAM will accept: a constraint
        # patch (wedge/empty/symmetry/cyclic/…) needs its constraint patchField in
        # every field, while a plain patch/wall/mappedWall has no universal type
        # and gets a safe 'calculated'. Never emit the geometric/physical type
        # name itself (e.g. 'wall', 'mappedWall') — those are not patchField types
        # and the solver fatals on them at read time.
        if 'boundaryField' in self._data:
            for name, builded in list(self._data['boundaryField'].items()):
                if builded is not None:
                    # An 'internal' geometry (zero-face placeholder, aachenBomb
                    # internalFaces) accepts ONLY the 'internal' constraint —
                    # override whatever physical BC the UI type produced.
                    # BUT the MESH is authoritative: floatingObject's zero-face
                    # 'internal' patch is declared `type wall` (inGroups
                    # internal) in polyMesh/boundary, and v13 fatals on
                    # "patch type 'wall' not constraint type 'internal'" —
                    # only force the constraint when the mesh patch type is
                    # genuinely 'internal'.
                    xpath = BoundaryDB.getXPathByName(self._region.rname, name)
                    if self._db.exists(xpath) and \
                            self._db.getValue(xpath + '/geometricalType') == GeometricalType.INTERNAL.value \
                            and self._meshPatchType(name) == 'internal':
                        self._data['boundaryField'][name] = {'type': 'internal'}
                    # A cyclicSlip MESH patch needs cyclicSlip in every field, volume and point
                    # (cyclicSlipFvPatchField.H, cyclicSlipPointPatchField.C; GAP-V03-9, GAP-V03-63).
                    elif (isinstance(builded, dict) and builded.get('type') == 'cyclic'
                          and self._db.exists(xpath)
                          and self._db.getValue(xpath + '/geometricalType') == GeometricalType.CYCLIC_SLIP.value):
                        builded['type'] = 'cyclicSlip'
                    continue
                if builded is None:
                    xpath = BoundaryDB.getXPathByName(self._region.rname, name)
                    if self._db.exists(xpath):
                        gtype = self._db.getValue(xpath + '/geometricalType')
                        constraint = _CONSTRAINT_PATCHFIELD_BY_GEOMETRY.get(gtype)
                        if constraint is not None:
                            self._data['boundaryField'][name] = {'type': constraint}
                        else:
                            logger.warning(
                                "Boundary '%s' (region '%s', geometry '%s') has no "
                                "mapped %s patchField; emitting safe 'calculated'. "
                                "Assign an explicit boundary condition for it.",
                                name, self._region.rname, gtype,
                                self._header.get('object', '?'))
                            self._data['boundaryField'][name] = {'type': 'calculated'}
                    else:
                        self._data['boundaryField'][name] = {'type': 'calculated'}

        # A symmetryPlane MESH patch (kept as written when FoamMesh's hand-off
        # file describes the mesh) rejects a `symmetry` patchField: every field
        # writer says `symmetry` for the Symmetry type, so follow the mesh.
        if isinstance(self._data.get('boundaryField'), dict):
            for name, entry in self._data['boundaryField'].items():
                if isinstance(entry, dict) and entry.get('type') == 'symmetry' \
                        and self._meshPatchType(name) == 'symmetryPlane':
                    entry['type'] = 'symmetryPlane'

        # Non-conformal Interface pairs (FF-P006 b10-8): the original patches
        # take non-coupled conditions and the patches createNonConformalCouples
        # added take their constraint type, before any user override.
        self._applyNonConformalInterface()

        # Apply custom BC overrides if enabled
        self._apply_custom_bc_overrides()
        # Structured per-phase / per-field BC overrides (typed, coredb-authored):
        # the GUI-native replacement for custom_field_bc raw text (per-phase U/k/
        # omega/alpha/T on bubblePipe/pipeBend/boilingBed).
        self._apply_phase_field_bc_overrides()
        # fvModel fieldSource entries (0/<field> `sources { ... }` trailer) —
        # wallBoiling/phaseChange models REQUIRE them on the PBE/kappai fields.
        self._apply_field_sources()
        self._apply_volume_source_field_sources(); self._apply_mass_source_field_sources()  # GG-236/237 GG-427
        self._apply_zero_d_mass_source_field_sources()  # GAP-V04-14
        self._data = self._normalise_openfoam_numeric_literals(self._data)

        # Collect REMOVE_KEY sentinels: a writer marks keys that are mutually
        # exclusive with its chosen parameterisation (e.g. flowRateInletVelocity
        # massFlowRate vs meanVelocity/profile). They are stripped from the
        # authored dict here and actively DELETED from a merged tutorial-seeded
        # patch dict below — a plain merge keeps such stale keys when the patch
        # type matches, producing a mixed, solver-invalid BC (venturiTube).
        _merge_removals = {}
        if isinstance(self._data, dict) and isinstance(self._data.get('boundaryField'), dict):
            for _pname, _pdict in self._data['boundaryField'].items():
                if isinstance(_pdict, dict):
                    _rem = [k for k, v in _pdict.items() if v is REMOVE_KEY]
                    for k in _rem:
                        del _pdict[k]
                    if _rem:
                        _merge_removals[_pname] = _rem

        path = self.fullPath(self._processorNo)
        if path.is_file():
            # A field we cannot read (corrupt) at a non-zero (result) time must NOT be
            # regenerated/overwritten: that would destroy the solver's output. Only the 0/
            # initial field is (re)generated from GUI state. FF-1114n (R11.14 A2.2, owner
            # decision 2): a binary field (a result time written with writeFormat binary, or a
            # binary 0/) is EDITED, never regenerated: its text entries (boundaryField,
            # dimensions) take the GUI edits through an ASCII stand-in that PyFoam parses and
            # are spliced back binary; the binary internalField is kept byte for byte.
            self._binaryEdit = None
            if _isBinaryFoamField(path) and not self._openBinaryField(path):
                self._fieldsData = None
                return self
            binaryOpened = self._binaryEdit is not None   # _openBinaryField set _fieldsData
            try:
                self._fieldsData = self._fieldsData if binaryOpened else ParsedParameterFile(str(path), debug=None)
            except Exception:
                if self._time != '0':
                    logger.warning('Could not parse existing field %s; preserving '
                                   'it instead of regenerating from GUI state.', path)
                    self._preserveExisting = True
                elif _hasNonuniformInternalField(path):
                    # FF-0093: a field the GUI cannot READ is a field the GUI
                    # cannot safely REPLACE. A nonuniform 0/ field carries
                    # setFields/mapFields data that no GUI state can
                    # reconstruct, so rewriting it uniform does not fail the
                    # run — it converges on different physics. Reason the same
                    # way the binary branch above already does, and TELL the
                    # user: the log line alone went unread for months.
                    logger.exception(
                        'Failed to parse existing OpenFOAM field %s; it has a '
                        'nonuniform internal field, so it is being preserved '
                        'rather than regenerated from GUI state.', path)
                    self._preserveExisting = True
                    raiseFieldNotice(
                        f'The initial field "{path}" could not be read by the '
                        f'GUI. It contains a nonuniform internal field '
                        f'(setFields/mapFields data), so it has been LEFT '
                        f'UNCHANGED rather than regenerated from the GUI '
                        f'settings. Boundary conditions edited in the GUI were '
                        f'NOT applied to this field.')
                else:
                    logger.exception(
                        'Failed to parse existing OpenFOAM field %s; regenerating '
                        'it from GUI state.', path)
                    raiseFieldNotice(
                        f'The initial field "{path}" could not be read by the '
                        f'GUI and has been regenerated from the GUI settings. '
                        f'Any values it carried that the GUI does not hold '
                        f'have been lost.')
                self._fieldsData = None
                return self

            # Fix (2026-06-12, Tests 9/10): the merge path below updates
            # boundaryField entries but used to leave 'internalField' (and
            # 'dimensions') untouched, so a 0/ file seeded from a tutorial or
            # written before the initialization values changed kept a STALE
            # internal field (e.g. buoyantCavity: walls updated to a new
            # absolute pressure while internalField kept the old value,
            # creating a nonphysical jump at every wall and diverging the
            # run). At time 0 the internal field must reflect the current
            # initialization settings; nonuniform internal fields (mapped or
            # setFields data) are preserved.
            if self._time == '0' and 'internalField' in self._data:
                try:
                    existing = self._fieldsData.content.get('internalField', None)
                    isUniform = getattr(existing, 'isUniform', None)
                    if existing is None or not callable(isUniform) or existing.isUniform():
                        self._fieldsData.content['internalField'] = self._data['internalField']
                except Exception as exc:
                    writer_fault('boundary_condition.build', exc); logger.exception('Failed to refresh internalField of %s; keeping existing value.',
                                     self._header.get('object', '?'))
                if 'dimensions' in self._data:
                    self._fieldsData.content['dimensions'] = self._data['dimensions']
                if 'sources' in self._data:
                    self._fieldsData.content['sources'] = self._data['sources']

            import copy
            for name, builded in self._data['boundaryField'].items():
                if dict.__contains__(self._fieldsData.content['boundaryField'], name):
                    loaded = self._fieldsData.content['boundaryField'][name]
                    # A tutorial patch entry may carry NO 'type' of its own when it
                    # is a macro reference to a sibling entry (iglooWithFridges
                    # 0/T: `twoFridgeFreezers_herring_1 { $twoFridgeFreezers_seal_0; }`,
                    # movingCone 0/pointMotionUx). Indexing 'type' there raised
                    # KeyError and aborted the whole case generation. Read through
                    # __getitem__ (NOT dict.get, which would bypass PyFoam's regex
                    # and $-redirect resolution) and treat only a genuinely absent
                    # key as "no match", letting the merge below proceed.
                    def _entry(d, key):
                        try:
                            return d[key]
                        except KeyError:
                            return None

                    _loadedValue = _entry(loaded, 'value')
                    if _entry(loaded, 'type') == _entry(builded, 'type') and _keepsSetFieldsValue(builded) \
                            and hasattr(_loadedValue, 'isUniform') \
                            and (not _loadedValue.isUniform() or _initialisedPatch(self, builded)):
                        builded['value'] = None
                    _dropDeadIncludes(loaded)
                    _mergePatchEntry(self, name, loaded, builded)
                    # Delete keys the writer marked as mutually exclusive with
                    # its parameterisation (REMOVE_KEY sentinels collected above)
                    for _k in _merge_removals.get(name, []):
                        if dict.__contains__(loaded, _k):
                            del loaded[_k]
                else:
                    matched_regex_val = None
                    if hasattr(self._fieldsData.content['boundaryField'], '_regex'):
                        for k, e, v in self._fieldsData.content['boundaryField']._regex:
                            if e.match(name):
                                matched_regex_val = v
                                break

                    generic_source = None
                    if matched_regex_val is not None:
                        generic_source = matched_regex_val
                    elif self._inWallGroup(name) and 'wall' in self._fieldsData.content['boundaryField']:
                        generic_source = self._fieldsData.content['boundaryField']['wall']

                    if generic_source:
                        loaded = copy.deepcopy(generic_source)
                        _dropDeadIncludes(loaded)
                        loaded.update({k: v for k, v in builded.items() if v is not None})
                    else:
                        loaded = builded
                    self._fieldsData.content['boundaryField'][name] = loaded

            # At time 0 the GUI authors an entry for EVERY mesh patch (build0
            # iterates the region's full boundary set). Any boundaryField key
            # the merge kept that the GUI did not author is therefore a stale
            # leftover from a seeded/foamSetupCHT template — e.g. the inGroups
            # group name 'wall' (vs the real patch 'walls'), or an unresolved
            # placeholder — and must not survive: the solver fatals on a
            # patchField for a non-existent patch. Result-time fields
            # (time != 0) are never pruned so solver output is preserved.
            if self._time == '0':
                authored = set(self._data['boundaryField'].keys())
                bf = self._fieldsData.content['boundaryField']
                for key in [k for k in list(bf.keys()) if k not in authored]:
                    try:
                        del bf[key]
                        logger.warning(
                            "Pruned stale boundaryField entry '%s' from 0/%s "
                            "(not an authored mesh patch).", key, self._header.get('object', '?'))
                    except Exception as exc:
                        writer_fault('boundary_condition.build', exc, dropped=True); logger.warning("Could not prune stale boundaryField entry '%s' from %s",
                                       key, self._header.get('object', '?'))

        return self

    def _applyNonConformalInterface(self):
        """Author the field entries of a non-conformal Interface couple.

        See foamflow/openfoam/polymesh/non_conformal_interface.py. Every field
        writer maps an Interface patch to `cyclic`; for a pair v13 couples
        non-conformally the original patches are plain patches, so each gets
        a non-coupled condition, and every patch of type nonConformalCyclic/
        nonConformalError in polyMesh/boundary gets its constraint entry --
        otherwise v13 aborts on the missing entry, and the time-0 prune below
        would delete the entries createNonConformalCouples -fields wrote.
        """
        bf = self._data.get('boundaryField') if isinstance(self._data, dict) else None
        if not isinstance(bf, dict):
            return
        from foamflow.openfoam.polymesh import non_conformal_interface as nci
        caseRoot = FileSystem.caseRoot()
        rname = self._region.rname
        try:
            originals = nci.nonConformalOriginals(self._db, rname, caseRoot)
            added = nci.nonConformalFieldEntries(
                nci.boundaryFile(caseRoot, rname), self._header.get('object', ''),
                str(self._header.get('class', '')).startswith('point'), rname=rname)
        except Exception as exc:
            writer_fault('boundary_condition._applyNonConformalInterface', exc, dropped=True); logger.exception('Could not read the non-conformal Interface pairs of region %r', rname)
            return
        pointField = str(self._header.get('class', '')).startswith('point')
        for name in originals:
            if name in bf:
                bf[name] = nci.originalPatchEntry(self._header.get('object', ''), pointField)
        for name, entry in added.items():
            bf.setdefault(name, entry)

    def _openBinaryField(self, path) -> bool:
        """Parse a binary field for editing (FF-1114n). True: ``self._fieldsData`` holds the ASCII stand-in
        (boundaryField lists exact, internalField left out) and :meth:`write` splices the edits back binary.
        False: the file could not be read; it is kept unchanged and the user is told the edits were not
        applied. A binary field is never regenerated from GUI state."""
        import tempfile
        from pathlib import Path
        from foamflow.openfoam import foam_binary
        try:
            edit = foam_binary.BinaryFieldEdit(path)
            with tempfile.TemporaryDirectory(prefix='ff_binfield_') as tmp:
                standin = Path(tmp) / path.name
                standin.write_bytes(edit.standin_text.encode('latin-1'))
                parsed = ParsedParameterFile(str(standin), debug=None)
            if not isinstance(parsed.content.get('boundaryField'), dict):
                raise foam_binary.FoamBinaryError('no boundaryField')
        except Exception as exc:
            logger.warning('Binary field %s could not be read for editing (%s); it is kept unchanged.',
                           path, exc, exc_info=True)
            self._preserveExisting = True
            raiseFieldNotice(
                f'The field "{path}" is written in binary format and could not be read by the GUI ({exc}). '
                f'It has been LEFT UNCHANGED; boundary conditions edited in the GUI were NOT applied to it. '
                f'Write the case in ASCII (Run Conditions: Data Write Format ASCII, then run '
                f'foamFormatConvert) or correct the file, then generate again.')
            return False
        self._binaryEdit = edit
        self._fieldsData = parsed
        return True

    def fullPath(self, processorNo=None):
        # Boundary Conditions reside in Field Data Files
        # Field Data Files are reconstructed, updated, and decomposed in sequence
        # so that no need to handle the data under processors folders
        timeDirPath = FileSystem.caseRoot() / self._header['location']
        boundaryFilePath = timeDirPath / self._header['object']
        boundaryFieldsPath = timeDirPath / 'boundaryFields' / self._header['object']

        return boundaryFieldsPath if boundaryFieldsPath.exists() else boundaryFilePath

    def write(self):
        if self._preserveExisting:
            # An unreadable result-time field — leave the solver's file intact.
            return
        if self._fieldsData:
            self._fieldsData.content = self._normalise_openfoam_numeric_literals(self._fieldsData.content)
            edit = getattr(self, '_binaryEdit', None)
            if edit is not None:
                # FF-1114n: never PyFoam-writeFile a binary field; splice the edited text entries back
                edit.write(str(self._fieldsData))
                return
            self._fieldsData.writeFile()
        elif self._data:
            self._write(self._processorNo)

    def _normalise_openfoam_numeric_literals(self, value):
        if isinstance(value, dict):
            return {k: self._normalise_openfoam_numeric_literals(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self._normalise_openfoam_numeric_literals(v) for v in value]
        if isinstance(value, tuple):
            return tuple(self._normalise_openfoam_numeric_literals(v) for v in value)
        if isinstance(value, str):
            stripped = value.strip()
            match = _LEADING_DECIMAL_RE.match(stripped)
            if match:
                prefix = '-' if match.group(1) == '-' else ''
                return f'{prefix}0.{match.group(2)}'
        return value

    # Set by the multiphaseEuler adapter on the per-phase field objects of a
    # dispersed granular (kineticTheory) phase. Such a phase carries no
    # eddy-viscosity wall model — its viscosity comes from kinetic theory — so
    # nut/alphat are solver-calculated at walls.
    _granularPhase = False

    def _isGranularPhase(self):
        return bool(getattr(self, '_granularPhase', False))

    def _isPhaseQualified(self):
        """True when this file is a per-phase multiphaseEuler field (k.air,
        nut.water, ...).

        The multiphaseEuler adapter reuses the single-phase writers and renames
        the header before build0() runs, so a dot in the object name is the
        signal that the boundaryField being built belongs to one phase rather
        than the mixture. _constructTurbulentIntensityInletOutletTKE already
        keys off the same thing."""
        return '.' in str((getattr(self, '_header', None) or {}).get('object', ''))

    def _initialValueByTime(self):
        path = self.fullPath(self._processorNo)
        if self._time == '0' or not path.is_file():
            return 'uniform', self._initialValue
        else:
            return None

    def _constructCalculated(self):
        return {
            'type': 'calculated',
            'value': self._initialValueByTime()
        }

    def _constructZeroGradient(self):
        return {
            'type': 'zeroGradient'
        }

    def _constructFixedValue(self, value):
        return {
            'type': 'fixedValue',
            'value': ('uniform', value)
        }

    # _constructFarfieldRiemann / _constructSubsonicInlet removed (T9 R1): no v13 patch field


















    def _constructSymmetry(self):
        return {
            'type': 'symmetry'
        }

    def _constructSlip(self):
        """The mirror condition, spelled the way the tutorials spell it.

        For a SCALAR, slipFvPatchField derives from basicSymmetry, whose
        evaluate() mirrors the internal value onto the patch — arithmetically
        the same as zeroGradient. It is offered as its own entry because a
        tutorial that writes `slip` on every field of a frictionless wall
        (dahl, tank3D, rotorDisk) is saying something about the WALL, and
        splitting that into slip-for-U and zeroGradient-for-everything-else
        loses the statement even though the numbers agree.
        """
        return {
            'type': 'slip'
        }

    def _constructCyclicAMI(self):
        # The field side of an Interface (internal / rotational / translational)
        # pair. The name is historical: OpenFOAM v13 has NO cyclicAMI patch or
        # patchField (src/ has no cyclicAMI*), so the pair is written as a v13
        # `cyclic` in polyMesh/boundary and every field must carry the matching
        # `cyclic` constraint type (FF-P006 F4).
        return {
            'type': 'cyclic'
        }

    def _constructEmpty(self):
        return {
            'type': 'empty'
        }

    def _constructCyclic(self):
        return {
            'type': 'cyclic'
        }







    def _constructNonConformalCyclic(self):
        return {
            'type': 'nonConformalCyclic'
        }

    def _constructWedge(self):
        return {
            'type': 'wedge'
        }

    def _constructExternalMappedScalar(self):
        # timeVaryingMappedFixedValue reading external constant/boundaryData tables
        # (setAverage/offset default to no re-scaling). Scalar-field form used by the
        # turbulence fields (k/epsilon/omega), e.g. pitzDailySteadyExperimentalInlet.
        return {
            'type': 'timeVaryingMappedFixedValue',
            'setAverage': 0,
            'offset': 0
        }

    def _constructExternalMappedVector(self):
        # Vector-field form of the external boundaryData mapping (velocity U).
        return {
            'type': 'timeVaryingMappedFixedValue',
            'offset': [0, 0, 0],
            'setAverage': 'off'
        }

    def _constructTimeVaryingMappedFixedValue(self, rname, bname, field, data):
        points = BoundaryData.write(rname, bname, field, data)

        data = {
            'type': 'timeVaryingMappedFixedValue',
            'points': f'"{points}"'  # v13 reads `points` as a fileName: quoted string only
        }
        if rname:
            # FA-RW2-4: the default dataDir is <case>/constant/boundaryData/<patch>
            # (timeVaryingMappedFvPatchField.C:277-283, expanded at :307); a region's
            # data is written under constant/<region>/boundaryData, so name it.
            data['dataDir'] = f'"$FOAM_CASE/constant/{rname}/boundaryData/{bname}"'
        return data

    def _constructUniformFixedValue(self, xpath, type_):
        if type_ == self.TableType.POLYNOMIAL:
            v = self._db.getValue(xpath).split()

            # v13's Polynomial Function1 reads ONE flat coefficient list in
            # increasing exponent (Polynomial1.C:96-114, Polynomial1.H:36:
            # `<name> polynomial (-1 0 1 2);`). The pre-v13 `((a0 0) (a1 1))`
            # pair form fatals: "wrong token type - expected Scalar" (FF-P006).
            return {
                'type': 'uniformFixedValue',
                'uniformValue': ('polynomial', v)
            }
        elif type_ == self.TableType.TEMPORAL_SCALAR_LIST:
            t = self._db.getValue(xpath + '/t').split()
            v = self._db.getValue(xpath + '/v').split()

            return {
                'type': 'uniformFixedValue',
                'uniformValue': {
                    'type': 'table',
                    'values': [[t[i], v[i]] for i in range(len(t))]
                }
            }
        elif type_ == self.TableType.TEMPORAL_VECTOR_LIST:
            t = self._db.getValue(xpath + '/t').split()
            x = self._db.getValue(xpath + '/x').split()
            y = self._db.getValue(xpath + '/y').split()
            z = self._db.getValue(xpath + '/z').split()

            return {
                'type': 'uniformFixedValue',
                'uniformValue': {
                    'type': 'table',
                    'values': [[t[i], [x[i], y[i], z[i]]] for i in range(len(t))]
                }
            }

    def _constructSurfaceNormalUniformFixedValue(self, xpath, type_):
        values = None

        if type_ == self.TableType.TEMPORAL_SCALAR_LIST:
            t = self._db.getValue(xpath + '/t').split()
            v = self._db.getValue(xpath + '/v').split()

            values = [[t[i], -float(v[i])] for i in range(len(t))]
        elif type_ == self.TableType.TEMPORAL_VECTOR_LIST:
            pass

        return {
            'type': 'surfaceNormalUniformFixedValue',
            'uniformValue': {
                'type': 'table',
                'values': values
            }
        }

    def _constructSurfaceNormalFixedValue(self, value):
        return {
            'type': 'surfaceNormalFixedValue',
            'refValue': ('uniform', -float(value))
        }

    def _construcSlip(self):
        return {
            'type': 'slip'
        }

    def _constructFreeStream(self, value):
        return {
            'type': 'freestream',
            'freestreamValue': ('uniform', value)
        }

    def _slipWallKeepsWallFunction(self, xpath):
        """A slip wall normally drops turbulence wall functions (no wall shear).
        A porous-zone bounding wall (e.g. angledDuct porosityWall) is the
        exception: it is slip for momentum but keeps k/epsilon/nut/alphat wall
        functions. Opt in via wall/applyTurbulenceWallFunctionOnSlip.

        A CHT interface (thermo-coupled wall) always keeps them: reverseBurner's
        slip gas_to_solid carries kqR/epsilon/nutk/alphat wall functions (GG-205)."""
        if self._db.getValue(xpath + '/physicalType') == 'thermoCoupledWall':
            return True
        return (self._db.exists(xpath + '/wall/applyTurbulenceWallFunctionOnSlip')
                and self._db.getBool(xpath + '/wall/applyTurbulenceWallFunctionOnSlip'))

    def _wallTurbulenceExtrapolated(self, xpath):
        """The wall carries NO turbulence wall model — every field extrapolates.

        The `extrapolated` option of the wall dialog's Wall Function combo. An
        explicit user choice, so it outranks the model-derived defaults (the
        resolved-wall LES k, the transition-SST fixed k, the wall functions):
        among the LES kEqn tutorials the corpus splits, pitzDailyLES and
        nozzleFlow2D fixing k at the wall while smallPoolFire 2D/3D extrapolate
        k, nut and alphat there, and nothing in the configuration distinguishes
        them. Unlike forceZeroGradientTurbulence — which is the non-conformal
        remnant-wall case and leaves nut/alphat `calculated` — this leaves every
        field zeroGradient.
        """
        return (xpath
                and self._db.exists(xpath + '/wall/turbulence/wallFunction')
                and self._db.getValue(xpath + '/wall/turbulence/wallFunction') == 'extrapolated')

    def _slipWallMirrorsTurbulence(self, xpath):
        """A frictionless wall whose TURBULENCE fields are written `slip` too.

        Only meaningful where the wall is already slip for momentum. Both
        spellings extrapolate — slipFvPatchField for a scalar is basicSymmetry,
        which mirrors the internal value — so this changes what the file SAYS,
        not what the solver computes. dahl, tank3D and rotorDisk write it;
        T3A, wingMotion2D and engine2Valve2D do not.
        """
        if not xpath:
            return False
        if (self._db.getValue(xpath + '/wall/velocity/shearCondition')
                != ShearCondition.SLIP.value):
            return False
        leaf = xpath + '/wall/velocity/slipTurbulence'
        return self._db.exists(leaf) and self._db.getValue(leaf) == 'slip'

    def _wallForcesZeroGradientTurbulence(self, xpath):
        """A non-conformal-couple remnant wall carries the mesh/no-slip velocity
        but no turbulence wall model — k/epsilon extrapolate (zeroGradient), nut/
        alphat are solver-calculated (impeller nonCouple faces). Opt in via
        wall/forceZeroGradientTurbulence."""
        return (self._db.exists(xpath + '/wall/forceZeroGradientTurbulence')
                and self._db.getBool(xpath + '/wall/forceZeroGradientTurbulence'))

    def _constructInletOutlet(self, inletValue, value=None):
        # `value` seeds the patch field; defaults to the init value. Callers may
        # override it (e.g. Euler-Euler alpha outlet seeds from the boundary
        # fraction rather than the internal field — I5).
        res = {
            'type': 'inletOutlet',
            'inletValue': ('uniform', inletValue),
            'value': ('uniform', value) if value is not None else self._initialValueByTime()
        }
        field_name = self._header.get('object', '')
        if '.' in field_name and self._perPhasePhiExists():
            phase = field_name.split('.', 1)[1]
            res['phi'] = f'phi.{phase}'
        return res

    # MRMP: per region (phi.<phase> is registered by THIS region's module)
    def _perPhasePhiExists(self):
        # phi.<phase> only exists for Euler-Euler solvers. VoF/driftFlux fields
        # may be phase-suffixed (alpha.liquid) but carry a single mixture phi —
        # referencing phi.<phase> there fatals at the first inletOutlet
        # updateCoeffs ("request for surfaceScalarField phi.liquid … failed",
        # verified cases 44/45 compressibleVoF, 2026-07-04). Omitting the key
        # falls back to the correct default 'phi' (matches the tutorials).
        from foamflow.coredb.region_db import RegionDB
        return RegionDB.isEulerEulerRegion(self._region.rname) or _carrierFluxIsPhaseNamed(self._region.rname)

    def _constructViscosityRatioInletOutletTDR(self, viscosityRatio, turbulentIntensity=None, xpath=None):
        # Foundation v13 has no viscosityRatioInletOutletTDR patch. Convert the
        # turbulent viscosity ratio νt/ν to an equivalent turbulence length scale
        # and emit the native turbulentMixingLength{...}Inlet (matched at the
        # reference k); fall back to inletOutlet when ν/k is unavailable.
        field_name = self._header.get('object', '')

        # FA-A05-1: match the ratio at the PATCH k the intensity gives,
        # k = 1.5 (I |U|)^2 (turbulentIntensityKineticEnergyInletFvPatchScalarField.C),
        # not the region initial k: the mixing-length inlets compute epsilon / omega
        # from the patch k (turbulentMixingLengthDissipationRateInletFvPatchScalarField.C,
        # turbulentMixingLengthFrequencyInletFvPatchScalarField.C).
        kRef = self._patchKFromIntensity(turbulentIntensity, xpath)
        res = self._constructMixingLengthTDR(field_name, viscosityRatio, kRef)
        if res is None:
            res = {
                'type': 'inletOutlet',
                'inletValue': ('uniform', self._initialValue),
                'value': self._initialValueByTime()
            }
        if '.' in field_name and self._perPhasePhiExists():
            phase = field_name.split('.', 1)[1]
            res['phi'] = f'phi.{phase}'
        return res

    def _constructTurbulentMixingLength(self, mixingLength):
        """Native v13 mixing-length inlet from a user-supplied turbulence length
        scale (exact, portable). Type chosen by the field (epsilon/omega)."""
        base = self._header.get('object', '').split('.', 1)[0]
        if base == 'epsilon':
            type_ = 'turbulentMixingLengthDissipationRateInlet'
        elif base == 'omega':
            type_ = 'turbulentMixingLengthFrequencyInlet'
        else:
            return None
        return self._namePerPhaseKPhi({  # FF-0091
            'type': type_,
            'mixingLength': float(mixingLength),
            'value': self._initialValueByTime()
        })

    def _patchKFromIntensity(self, turbulentIntensity, xpath):
        """FA-A05-1: 1.5 (I |U_patch|)^2, or None when it cannot be known.

        |U_patch| is the stated constant velocity of a velocity inlet; any other
        patch takes the region's velocity scale (Initialization > scale of velocity).
        """
        if turbulentIntensity is None:
            return None
        try:
            intensity = float(turbulentIntensity) / 100.0
            speed = None
            if xpath:
                from foamflow.coredb.boundary_db import BoundaryType
                base = xpath + '/velocityInlet/velocity'
                try:
                    if self._db.getValue(xpath + '/physicalType') == BoundaryType.VELOCITY_INLET.value:
                        spec = self._db.getValue(base + '/specification')
                        if spec == 'magnitudeNormal' and self._db.getValue(base + '/magnitudeNormal/profile') == 'constant':
                            speed = abs(float(self._db.getValue(base + '/magnitudeNormal/constant')))
                        elif spec == 'component' and self._db.getValue(base + '/component/profile') == 'constant':
                            speed = sum(float(c) ** 2 for c in self._db.getVector(base + '/component/constant')) ** 0.5
                except (LookupError, ValueError, TypeError):
                    speed = None
            if speed is None:
                from foamflow.coredb.initialization_db import InitializationDB
                speed = float(self._db.getValue(
                    InitializationDB.getXPath(self._region.rname) + '/initialValues/scaleOfVelocity'))
            k = 1.5 * (intensity * speed) ** 2
            return k if k > 0 else None
        except (LookupError, ValueError, TypeError, AttributeError):
            return None

    def _constructMixingLengthTDR(self, field_name, viscosityRatio, kRef=None):
        """Native v13 mixing-length inlet equivalent to a turbulent viscosity ratio.

        Returns None when it cannot be computed (non-fluid region, missing ν/k,
        or a phase-suffixed field), so the caller can fall back.
        """
        if '.' in field_name:  # per-phase TDR: keep the simple inletOutlet fallback
            return None

        base = field_name.split('.', 1)[0]
        if base == 'epsilon':
            type_ = 'turbulentMixingLengthDissipationRateInlet'
        elif base in ('omega',):
            type_ = 'turbulentMixingLengthFrequencyInlet'
        else:
            return None

        nu = self._region.kinematicViscosity
        if kRef is None:
            kRef = self._region.initialK
        if nu is None or kRef is None or float(kRef) <= 0.0:
            return None

        from foamflow.openfoam.boundary_conditions.turbulence_inlet_values import (
            mixing_length_from_viscosity_ratio)
        try:
            L = mixing_length_from_viscosity_ratio(float(viscosityRatio), nu, kRef)
        except (ValueError, TypeError):
            return None

        return {
            'type': type_,
            'mixingLength': L,
            'value': self._initialValueByTime()
        }

    def _constructWaveTransmissive(self, xpath, temperature: float, gammaBase=None):
        # Fix (2026-06-12, Test 9): waveTransmissive derives from the
        # advective BC and needs a 'value' entry to evaluate on the first
        # iteration; emitting only type+gamma produced an underspecified BC
        # on freshly generated 0/ files. 'field' is included for parity with
        # the stock tutorials.
        res = {
            'type': 'waveTransmissive',
            'field': self._header.get('object'),
            'gamma': self._waveGamma(  # FF-1119l: Automatic Cp/Cv, or the typed value
                xpath, temperature, gammaBase)
        }
        value = self._initialValueByTime()
        if value is not None and self._initialValue is not None:
            res['value'] = value
        return res

    def _constructAtmBoundaryLayerInlet(self, type, name=None):
        flowDirectionSpecMethod = FlowDirectionSpecificationMethod(
            self._db.getValue(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/flowDirection/specMethod'))
        if flowDirectionSpecMethod == FlowDirectionSpecificationMethod.DIRECT:
            flowDir = self._db.getVector(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/flowDirection/value')
        else:
            flowDir = self._ablSurfaceNormalFlowDir(name)

        _x = BoundaryDB.ABL_INLET_CONDITIONS_XPATH
        # MA-036: atmBoundaryLayer.C:115-130 constants, written only when they differ from the v13
        # default (kappa 0.41 :30, Cmu 0.09 :32, 0 for the rest; `Ulower` PRESENCE switches the
        # offset profile on, :122) so an untouched project writes exactly what it wrote before.
        _profile = {}
        for _k, _d in (('kappa', 0.41), ('Cmu', 0.09), ('Ulower', 0.0), ('kLower', 0.0), ('epsilonLower', 0.0)):
            if self._db.exists(_x + '/' + _k):
                _v = self._db.getValue(_x + '/' + _k)
                if str(_v).startswith('$') or float(_v) != _d:
                    _profile[_k] = _v

        return {
            'type': type,
            'flowDir': flowDir,
            'zDir': self._db.getVector(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/groundNormalDirection'),
            'Uref': self._db.getValue(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/referenceFlowSpeed'),
            'Zref': self._db.getValue(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/referenceHeight'),
            # Foundation-13 atmBoundaryLayer reads z0 and zGround as scalar
            # FIELDS ("z0 uniform 0.1;") — a bare scalar aborts with "attempt
            # to read beyond EOF", and zGround is REQUIRED (no default;
            # turbineSiting). The GUI's minimumZCoordinate is the ground
            # height, i.e. v13's zGround (the NextFOAM ancestor called it d).
            'z0': ('uniform', self._db.getValue(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/surfaceRoughnessLength')),
            'zGround': ('uniform', self._db.getValue(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/minimumZCoordinate')),
            **_profile,
            # NO `value` entry, deliberately. The atmBoundaryLayer patch fields
            # compute their profile from Uref/Zref/z0/zGround AT CONSTRUCTION,
            # and only when `value` is absent from the dict -- supply one and it
            # is taken as final, because these profiles are steady and never
            # recomputed in updateCoeffs(). Seeding it with the field's initial
            # value therefore PINS the inlet to that value: on turbineSiting,
            # whose initial velocity is (0 0 0), that made the momentum equation
            # singular from iteration 1 ("Solving for Ux: solution
            # singularity"), no flow ever started, and k decayed to ~1e-16 and
            # was bounded every iteration. Every ABL tutorial omits `value` for
            # exactly this reason.
        }

    def _ablSurfaceNormalFlowDir(self, name):
        """flowDir for the ABL "Surface-Normal" method: the patch's inward normal.

        v13 atmBoundaryLayer takes one flowDir VECTOR and aborts in init() when
        its magnitude is zero (atmBoundaryLayer.C:37-44, "magnitude of n or z
        must be greater than zero"); the Velocity, K and Epsilon inlets all
        construct it. Writing (0 0 0) for this method therefore aborted every
        run (FF-P006 F1). Compute the direction from the mesh, and refuse with
        a message when it cannot be computed rather than write a vector the
        solver rejects.
        """
        from foamflow.openfoam.polymesh.patch_geometry import inwardPatchNormal, PatchGeometryError
        if not name:
            raise ValueError('ABL inlet: the "Surface-Normal" flow direction needs the patch name')
        try:
            return inwardPatchNormal(FileSystem.caseRoot(), self._region.rname, name)
        except PatchGeometryError as e:
            raise ValueError(
                f'ABL inlet on patch "{name}": the "Surface-Normal" flow direction cannot be computed '
                f'({e}). Specify the flow direction directly.') from e

    def _calculateFreeStreamTurbulentValues(self, xpath, region, model):
        dx, dy, dz = self._db.getFlowDirection(xpath + '/freeStream/flowDirection')
        speed = float(self._db.getValue(xpath + '/freeStream/speed'))
        v = speed

        p = float(self._db.getValue(xpath + '/freeStream/pressure'))
        t = float(self._db.getValue(xpath + '/temperature/constant'))

        if model == TurbulenceModel.K_EPSILON:
            i = float(self._db.getValue(xpath + '/turbulence/k-epsilon/turbulentIntensity')) / 100
            b = float(self._db.getValue(xpath + '/turbulence/k-epsilon/turbulentViscosityRatio'))
        elif model == TurbulenceModel.K_OMEGA:
            i = float(self._db.getValue(xpath + '/turbulence/k-omega/turbulentIntensity')) / 100
            b = float(self._db.getValue(xpath + '/turbulence/k-omega/turbulentViscosityRatio'))
        elif model == TurbulenceModel.LES:
            i = float(self._db.getValue(xpath + '/turbulence/les/turbulentIntensity')) / 100
            b = float(self._db.getValue(xpath + '/turbulence/les/turbulentViscosityRatio'))
        else:
            raise AssertionError

        materials = MaterialDB.getMaterialComposition(xpath + '/species', region.mid)
        rho = self._db.getDensity(materials, t, p)  # Density
        mu = self._db.getViscosity(materials, t)  # Viscosity

        if rho > 0:
            nu = mu / rho  # Kinetic Viscosity
        else:  # To prevent device-by-zero exception. Some configurations may be inconsistent.
            nu = mu

        nut = b * nu

        k = 1.5 * (v*i) ** 2
        e = 0.09 * k ** 2 / nut
        w = k / nut

        return k, e, w

    def _calculateFreeStreamKE(self, xpath, region):
        k, e, w = self._calculateFreeStreamTurbulentValues(xpath, region, TurbulenceModel.K_EPSILON)
        return k, e

    def _calculateFreeStreamKW(self, xpath, region):
        k, e, w = self._calculateFreeStreamTurbulentValues(xpath, region, TurbulenceModel.K_OMEGA)
        return k, w

    def _calculateFreeStreamLES(self, xpath, region):
        k, e, w = self._calculateFreeStreamTurbulentValues(xpath, region, TurbulenceModel.LES)
        return k, w

    def _calculateGamma(self, materials, t: float):
        cp = self._db.getSpecificHeat(materials, t)
        mw = self._db.getMolecularWeight(materials)

        return cp / (cp - UNIVERSAL_GAS_CONSTANT / mw)

    def _isAtmosphericWall(self, xpath):
        return (self._db.getValue(xpath + '/wall/velocity/wallMotion/type') == WallMotion.STATIONARY_WALL.value
                and self._db.getBool(xpath + '/wall/velocity/wallMotion/stationaryWall/atmosphericWall'))

    @staticmethod
    def _get_custom_bc_store():
        """Get or create the CustomBCModel singleton for the current case.

        The cache is validated against the CURRENT case root: a store loaded
        for a previously open case must never leak its per-boundary customs
        into another case's generation (bcids are small integers and collide
        across cases — observed as one case's slip/calculated customs applied
        to the next case's same-numbered walls in batch runs).
        """
        store = getattr(BoundaryCondition, '_custom_bc_store', None)
        current_root = FileSystem.caseRoot()
        if store is not None and getattr(store, 'case_root', None) != current_root:
            store = None
        if store is None:
            from foamflow.openfoam.boundary_conditions.custom_bc_model import CustomBCModel
            store = CustomBCModel(current_root, include_library=True)
            BoundaryCondition._custom_bc_store = store
        return store

    @staticmethod
    def reset_custom_bc_store():
        """Reset the custom BC store (e.g., when case changes)."""
        BoundaryCondition._custom_bc_store = None

    def _apply_field_sources(self):
        """Attach a ``sources { ... }`` trailer to matching field files.

        Driven by eulerEuler/rawFieldSources elements carrying a ``field``
        attribute with an fnmatch pattern against the object name
        (``f*.gas``, ``kappai.gas``) and a YAML body of fvModel fieldSource
        entries (wallBoiling family: interfacialGrowthSizeGroup /
        nucleationSizeGroup). No element -> no change.
        """
        try:
            from foamflow.coredb.coredb import CoreDB
            from foamflow.coredb.region_db import RegionDB
            import fnmatch
            import yaml
            db = CoreDB()
            base = (RegionDB.getXPath(self._region.rname)
                    + '/phaseInteractions/interactionModels/eulerEuler')
            if not db.exists(base + '/rawFieldSources'):
                return
            from foamflow.openfoam.feature_availability import should_emit_feature
            if not should_emit_feature(
                    db, 'field_sources', True,
                    model_name='fieldSources'):
                return
            obj = self._header.get('object', '')
            for el in db.getElements(base + '/rawFieldSources'):
                pat = el.get('field', '')
                if pat and fnmatch.fnmatch(obj, pat) and (el.text or '').strip():
                    data = _fieldSourcesBody(el.text, obj)  # R2-fix C LWB-138
                    if isinstance(data, dict) and isinstance(self._data, dict):
                        data = self._normalise_field_source_names(data, obj, db)
                        self._data['sources'] = data
                    return
        except Exception as exc:
            writer_fault('boundary_condition._apply_field_sources', exc, dropped=True); logger.debug('rawFieldSources skipped for %s',
                         self._header.get('object', '?'), exc_info=True)

    def _apply_volume_source_field_sources(self):
        """GG-236/237: a volumeSource fvModel needs a fieldSource in every
        field it adds to, or v13 aborts ("Cannot find fieldSource entry for
        volumeSource", GeometricFieldSources.C:264). fvTotalSource adds to every
        field without a phase group (fvTotalSource.C:94-99); p takes it through
        continuity and carries none. U gets blockedChannel/0/U's at-rest
        source, any other field `internal` (the local value)."""
        try:
            obj = self._header.get('object', '')
            if (not isinstance(self._data, dict) or '.' in obj
                    or obj in ('p', 'p_rgh', 'ph_rgh')):
                return
            from foamflow.coredb.cell_zone_db import CellZoneDB
            from foamflow.openfoam.constant.fv_models_constant import volume_source_entry_names
            names = volume_source_entry_names(
                self._db, self._region.rname, CellZoneDB.getConstantFvModels)
            if not names:
                return
            sources = self._data.get('sources')
            if not isinstance(sources, dict):
                sources = self._data['sources'] = {}
            # FA-A04-2: one entry per volumeSource fvModel, under its entry name.
            for czid, czname in self._db.getCellZones(self._region.rname):
                if czname not in names:
                    continue
                settings = CellZoneDB.getConstantFvModels(czid, self._db)['volumeSource']
                entry = ({'type': 'uniformFixedValue', 'uniformValue': '(0 0 0)'} if obj == 'U'
                         else {'type': 'internal'})
                # BFS-014/015: the injected fluid's own value for this field, when one was entered
                # (damBreakInjection: U (-1 0 0), k intensity 0.05, epsilon mixingLength 0.0146)
                for fs in settings.get('fieldSources') or ():
                    if fs['field'] == obj:
                        entry = self._mass_source_entry(fs)
                sources.setdefault(names[czname], entry)
        except Exception as exc:
            writer_fault('boundary_condition._apply_volume_source_field_sources', exc, dropped=True); logger.debug('volumeSource fieldSource skipped for %s',
                         self._header.get('object', '?'), exc_info=True)

    # Fields a massSource does not add to (pressure, wall-function and radiation fields).
    _MASS_SOURCE_SKIP = frozenset({'p', 'p_rgh', 'ph_rgh', 'nut', 'alphat', 'G', 'Ydefault'})

    # The value key each v13 fvFieldSource reads (tutorials multicomponentFluid/filter 0/T,U,k,epsilon;
    # src/finiteVolume/fields/fvFieldSources/derived/uniformFixedValue: "uniformValue").
    _MASS_SOURCE_VALUE_KEYS = {
        'uniformInletOutlet': 'uniformInletValue',
        'uniformFixedValue': 'uniformValue',
        'turbulentIntensityKineticEnergy': 'intensity',
        'turbulentMixingLengthDissipationRate': 'mixingLength',
    }

    @classmethod
    def _mass_source_entry(cls, fs):
        key = cls._MASS_SOURCE_VALUE_KEYS.get(fs.get('type'))
        if key is None or not str(fs.get('value', '')).strip():
            return {'type': 'internal'}
        return {'type': fs['type'], key: str(fs['value']).strip()}

    def _apply_mass_source_field_sources(self):
        """GG-427: a massSource fvModel needs a fieldSource in every transported
        field it adds to (multicomponentFluid/filter: H2O, N2, O2, T, U, k,
        epsilon; not p, nut, alphat, G). The injected fluid's own values have no
        widget, so the entry is the v13 `internal` source (the local value),
        named after the fvModel entry. Author-written entries are kept."""
        try:
            obj = self._header.get('object', '')
            # FA-A04-20: fvTotalSource.C:94-99 addsSupToField -- a source with a
            # phase also adds to every field of that phase group (T.water, U.water),
            # and fvTotalSourceTemplates.C:57 looks up field.sources()[name()].
            # alpha.<phase> takes it through continuity (massSourceBase.C:146).
            base, _, group = obj.partition('.')
            if (not isinstance(self._data, dict) or base in self._MASS_SOURCE_SKIP
                    or (group and base == 'alpha')):
                return
            from foamflow.coredb.cell_zone_db import CellZoneDB
            multiphase = False
            if group:
                from foamflow.coredb.region_db import RegionDB
                multiphase = RegionDB.isMultiphaseRegion(self._region.rname)
                if not multiphase:
                    return
            names = {}
            for czid, czname in self._db.getCellZones(self._region.rname):
                settings = CellZoneDB.getConstantFvModels(czid, self._db)['massSource']
                if group and (settings.get('phase') or '') != group:
                    continue
                if settings['enabled']:
                    entry = {'type': 'internal'}
                    for fs in settings.get('fieldSources') or ():  # GG-427 injected values
                        if fs['field'] == obj:
                            entry = self._mass_source_entry(fs)
                    names['massSource' if czname == 'All' else f'massSource_{czname}'] = entry
            if not names:
                return
            sources = self._data.get('sources')
            if not isinstance(sources, dict):
                sources = self._data['sources'] = {}
            for n, entry in names.items():
                sources.setdefault(n, entry)
        except Exception as exc:
            writer_fault('boundary_condition._apply_mass_source_field_sources', exc, dropped=True); logger.debug('massSource fieldSource skipped for %s',
                         self._header.get('object', '?'), exc_info=True)

    def _apply_zero_d_mass_source_field_sources(self):
        """GAP-V04-14: zeroDimensionalMassSource is a massSourceBase
        (zeroDimensionalMassSourceBase.C:181) and "requires a corresponding field
        source to be specified for all solved-for fields" (zeroDimensionalMassSource.H:31-32).
        As for massSource (GG-427) the entry is the v13 `internal` source, keyed by the
        fvModel entry name; entries the author wrote stay."""
        try:
            obj = self._header.get('object', '')
            if (not isinstance(self._data, dict) or '.' in obj
                    or obj in self._MASS_SOURCE_SKIP):
                return
            from foamflow.coredb.models_db import ModelsDB
            from foamflow.openfoam.feature_availability import should_emit_feature
            settings = ModelsDB.getConstantFvModels(self._db).get('zeroDimensionalMassSource', {})
            if not should_emit_feature(self._db, 'zero_d_mass_source', bool(settings.get('enabled')),
                                       model_name='zeroDimensionalMassSource'):
                return
            sources = self._data.get('sources')
            if not isinstance(sources, dict):
                sources = self._data['sources'] = {}
            sources.setdefault('zeroDimensionalMassSource', {'type': 'internal'})
        except Exception as exc:
            writer_fault('boundary_condition._apply_zero_d_mass_source_field_sources', exc,
                         dropped=True)

    def _normalise_field_source_names(self, data, object_name, db):
        """Mirror GUI shorthand source names to generated fvModel entry names.

        Cell-zone mass sources are emitted as ``massSource_<cellZone>`` in
        constant/fvModels. Older/tutorial-authored field source snippets use the
        model type key ``massSource``; OpenFOAM looks up the entry name instead.
        The shorthand is renamed to the generated key for matching phase fields
        (not kept beside it) so 0/<field>/sources matches the solver lookup.
        """
        if 'massSource' not in data:
            return data
        try:
            from foamflow.coredb.cell_zone_db import CellZoneDB

            phase = object_name.split('.', 1)[1] if '.' in object_name else ''
            matches = []
            for czid, czname in db.getCellZones(self._region.rname):
                settings = CellZoneDB.getConstantFvModels(czid, db)['massSource']
                if not settings['enabled']:
                    continue
                source_phase = settings.get('phase', '')
                if source_phase and phase and source_phase != phase:
                    continue
                matches.append('massSource' if czname == 'All' else f'massSource_{czname}')  # FA-RL8-1: fv_models_constant names it so
            if not matches:
                return data
            data = dict(data)
            shorthand = data.pop('massSource')  # WB-133: rename, never duplicate
            for entry_name in matches: data.setdefault(entry_name, shorthand)
            return data
        except Exception as exc:
            writer_fault('boundary_condition._normalise_field_source_names', exc, dropped=True); logger.debug('massSource fieldSource name normalisation skipped for %s',
                         object_name, exc_info=True)
            return data

    def _apply_custom_bc_overrides(self):
        """Emit custom field dicts for fields whose visible state is "Custom".

        Decision D10 (WS-H5): generation uses a custom dictionary for a field
        **iff** that field's on-screen state is "Custom" — i.e. iff the field
        appears in :meth:`CustomBCModel.effective_field_bcs` for the boundary.
        There is no hidden override layer and no separate "enabled" gate: the
        written file equals the visible state, field by field.
        """
        try:
            model = self._get_custom_bc_store()
        except Exception as e:
            raise ValueError(f'Custom boundary conditions could not be read ({FileSystem.caseRoot()}): {e}') from e  # FA-A56-11
        if getattr(model, 'load_error', None): raise ValueError(f'Custom boundary conditions could not be read: {model.load_error}')  # noqa: E701; FA-A56-11

        if 'boundaryField' not in self._data:
            return

        field_name = self._header.get('object', '')

        for bcid, name, _ in self._region.boundaries:
            if name not in self._data['boundaryField']:
                continue

            custom_text = _customTextFor(model.effective_field_bcs(bcid), field_name)
            if not custom_text or not custom_text.strip():
                continue

            parsed = self._parse_custom_bc_text(custom_text)
            if parsed:
                parsed = _seedBoundValue(self, parsed)
                self._data['boundaryField'][name] = _markAuthored(self, name, parsed)
                logger.info(f'Applied custom BC for {field_name}/{name}')

    def _apply_phase_field_bc_overrides(self):
        """Apply structured per-field BC overrides authored on the boundary
        (``phaseFieldBC`` elements carrying a ``field`` attribute and a YAML
        ``{type, <param>: <value>, ...}`` body). This is the typed, coredb-native
        replacement for the raw custom_field_bc text path — used for per-phase
        fields (U.water / alpha.air1 / T.air1 / omega.water ...) that the single
        region BC form cannot express per phase. Values are stored as strings and
        serialise verbatim (``value uniform (0 0 1.6);``)."""
        if 'boundaryField' not in self._data:
            return
        field_name = self._header.get('object', '')
        if not field_name:
            return
        try:
            import yaml
            for bcid, name, _ in self._region.boundaries:
                if name not in self._data['boundaryField']:
                    continue
                xp = BoundaryDB.getXPath(bcid) + f'/phaseFieldBC[@field="{field_name}"]'
                if not self._db.exists(xp):
                    continue
                raw = self._db.getValue(xp)
                if not raw or not raw.strip():
                    continue
                data = yaml.safe_load(raw)
                if isinstance(data, dict) and data.get('type'):
                    def _conv(k, v, nested=False):
                        if isinstance(v, dict):
                            # Recurse into nested Function1 bodies (table p0 /
                            # massFlowRate blocks) so their unit-tagged values
                            # get the same treatment.
                            return {kk: _conv(kk, vv, True) for kk, vv in v.items()}
                        s = _yamlScalarText(v)  # R2-fix C LWB-128: no Python reprs
                        # A quoted-token list ONLY for library keys (libs
                        # ("libX.so")) — kept as a plain string it is single-quoted
                        # by FoamFileGenerator (invalid OpenFOAM), so represent it as
                        # a Python list. Vector/scalar values like `average (0 0 1.6)`
                        # must stay verbatim strings.
                        if k in ('libs', 'functions') and s.startswith('(') and s.endswith(')'):
                            return re.findall(r'"[^"]*"|[^\s()]+', s[1:-1]) or s
                        # Unit-tagged tokens (`units ([CAD] [g/CAD])`) get QUOTED
                        # by FoamFileGenerator, which the solver rejects reading
                        # unitConversions — emit raw (p.py plenum precedent).
                        if '[' in s:
                            from PyFoam.Basics.DataStructures import Unparsed
                            return Unparsed(s)
                        # R2-fix C (LWB-055/LWB-047): a field-valued entry
                        # typed as a bare number or vector (`value 0.9;`) is
                        # not a readable Field -- setFields/the solver stop
                        # with FatalIOError. Prefix `uniform` as the region
                        # writers do.
                        # GAP-V03-11: a sub-dictionary's `value` (a distribution or a
                        # Function1) is a plain number, never a Field.
                        if not nested and k in _FIELD_VALUE_KEYS and _BARE_VALUE.fullmatch(s.strip()):
                            return 'uniform ' + s.strip()
                        return s
                    self._data['boundaryField'][name] = _markAuthored(self, name, {
                        k: _conv(k, v) for k, v in data.items()})
                    logger.info('Applied structured phase field BC for %s/%s', field_name, name)
        except Exception as exc:
            writer_fault('boundary_condition._apply_phase_field_bc_overrides', exc, dropped=True); logger.debug('phase field BC override skipped for %s', field_name, exc_info=True)

    @staticmethod
    def _parse_custom_bc_text(text: str) -> dict:
        """Parse custom BC text into a dictionary for the writer.

        Attempts to parse the text as an OpenFOAM dictionary.
        Falls back to storing as raw text if parsing fails.
        """
        text = text.strip()
        if not text:
            return None

        # If text is wrapped in braces, remove outer braces
        if text.startswith('{') and text.endswith('}'):
            text = text[1:-1].strip()

        # Verbatim code blocks (codedFixedValue / coded Function1):
        #     code
        #     #{
        #         ...C++...
        #     #};
        # The line parser below cannot represent these, so stash each block's
        # content behind a placeholder token and restore it as a PyFoam
        # Codestream after parsing — FoamFileGenerator serialises Codestream
        # back to the exact #{ ... #}; form.
        code_blocks = {}

        def _stash_code(m):
            token = f'__FF_CODESTREAM_{len(code_blocks)}__'
            code_blocks[token] = m.group(2)
            return f'{m.group(1)} {token};'

        text = re.sub(r'([A-Za-z_][A-Za-z0-9_]*)\s*#\{(.*?)#\}\s*;?',
                      _stash_code, text, flags=re.S)

        # Multi-line parenthesised list values (table/List<...>):
        #     values ( (0 1.0) (340 1.5) ... );
        # The line parser below only understands single-line ( ... ) values and
        # sub-dicts, so a table's nested list is otherwise shredded into bogus
        # '(' keys (engine crank-angle BCs, case 31). Stash each `key ( ... )`
        # region (balanced parens, possibly spanning lines / nested tuples) and
        # restore it as nested Python lists — FoamFileGenerator serialises those
        # back to the exact ( ( a b ) ( c d ) ) form.
        list_blocks = {}

        def _tokens_to_nested(tokens, pos):
            # tokens[pos] is '('; return (nested_list, next_pos)
            out = []
            pos += 1
            while pos < len(tokens):
                t = tokens[pos]
                if t == '(':
                    sub, pos = _tokens_to_nested(tokens, pos)
                    out.append(sub)
                elif t == ')':
                    return out, pos + 1
                else:
                    out.append(t)
                    pos += 1
            return out, pos

        # Only match a key immediately followed by a '(' that is NOT part of a
        # single-line short value (those are handled inline). Require the parens
        # to span a newline OR contain a nested '(' so we don't disturb vectors.
        def _stash_multiline_lists(s):
            i, n = 0, len(s)
            out = []
            while i < n:
                mm = re.match(r'([A-Za-z_][A-Za-z0-9_]*)(\s*)\(', s[i:])
                if not mm:
                    out.append(s[i]); i += 1; continue
                key = mm.group(1)
                j = i + mm.end() - 1          # index of the opening '('
                depth = 0
                while j < n:
                    if s[j] == '(':
                        depth += 1
                    elif s[j] == ')':
                        depth -= 1
                        if depth == 0:
                            j += 1
                            break
                    j += 1
                body = s[i + mm.end() - 1:j]   # includes outer parens
                inner = body[1:-1]
                # Leave single-line flat lists (vectors like (0 0 0)) to the
                # inline handler; only stash multi-line or nested-tuple lists.
                if '\n' in body or '(' in inner:
                    toks = re.findall(r'\(|\)|"[^"]*"|[^\s()]+', inner)
                    nested, _ = _tokens_to_nested(['('] + toks + [')'], 0)
                    token = f'__FF_LIST_{len(list_blocks)}__'
                    list_blocks[token] = nested
                    out.append(f'{key} {token};')
                    i = j
                    if i < n and s[i] == ';':   # swallow the original terminator
                        i += 1
                else:
                    out.append(s[i:j]); i = j
            return ''.join(out)

        text = _stash_multiline_lists(text)

        # Key-value parser for OpenFOAM format. Supports nested sub-dictionaries
        # (e.g. uniformFixedValue's `uniformValue { type square; ... }` Function1
        # block, movingCone pointMotionUx) — a sub-dict opens with a line whose
        # key is followed by '{' (same line or the next) and closes with '}'.
        try:
            lines = [ln.strip() for ln in _splitStatements(text).split('\n')]

            def parse_block(i):
                block = {}
                while i < len(lines):
                    line = lines[i]
                    i += 1
                    if not line or line.startswith('//'):
                        continue
                    if line == '}':
                        return block, i
                    if line == '{':
                        continue
                    key, brace, _ = line.partition('{')
                    key = key.strip()
                    # `key {` on one line, or a bare key whose next non-empty
                    # line is '{' -> nested sub-dictionary. A '{' inside a
                    # quoted value (commsDir "${FOAM_CASE}/comms";) or after a
                    # multi-token value line is NOT a block opener.
                    nxt = next((l for l in lines[i:] if l), '')
                    opens_block = bool(key) and ' ' not in key and '"' not in line and ';' not in line
                    if opens_block and (brace or nxt.startswith('{')):
                        if not brace:
                            while i < len(lines) and lines[i].strip() != '{':
                                i += 1
                            i += 1  # skip the '{' line
                        sub, i = parse_block(i)
                        block[key] = sub
                        continue
                    if line.endswith(';'):
                        line = line[:-1].strip()
                    parts = line.split(None, 1)
                    if len(parts) == 2:
                        val = parts[1]
                        # A parenthesized token list (libs ("libwaves.so"))
                        # kept as a plain string gets single-quoted by
                        # FoamFileGenerator (invalid OpenFOAM); represent it
                        # as a Python list so it serialises as ( ... ).
                        if val.startswith('(') and val.endswith(')'):
                            val = re.findall(r'"[^"]*"|[^\s()]+', val[1:-1]) or val
                        block[parts[0]] = _rawIfDimensioned(val)
                    elif len(parts) == 1:
                        block[parts[0]] = ''
                return block, i

            result, _ = parse_block(0)

            if code_blocks or list_blocks:
                from PyFoam.Basics.DataStructures import Codestream

                def restore(block):
                    for k, v in block.items():
                        if isinstance(v, dict):
                            restore(v)
                        elif isinstance(v, str) and v in code_blocks:
                            block[k] = Codestream(code_blocks[v])
                        elif isinstance(v, str) and v in list_blocks:
                            block[k] = list_blocks[v]
                        elif isinstance(v, str):
                            # Function1 form '<word> <token>' (flowRateProfile
                            # table ( ... );) — the stash keyed on the inner
                            # word ('table'), leaving a prefixed placeholder.
                            # Restore as a tuple: FoamFileGenerator emits tuple
                            # items space-separated without wrapping parens.
                            for tok, lst in list_blocks.items():
                                if tok in v:
                                    prefix = v.replace(tok, '').strip()
                                    block[k] = (prefix, lst) if prefix else lst
                                    break
                restore(result)
        except Exception as e:
            writer_fault('boundary_condition._parse_custom_bc_text', e); logger.warning(f'Failed to parse custom BC text: {e}')
            return None

        return result if result else None

    def _namePerPhaseKPhi(self, res):
        """FF-0091. Name the per-phase `k` and `phi` the mixing-length inlets
        read.

        turbulentMixingLength{DissipationRate,Frequency}Inlet read their k and
        their flux from fields they NAME, with bare defaults (`k`, `phi`). In
        a multiphaseEuler case the adapter renames every turbulence field to
        `<field>.<phase>`, so no field called `k` exists and the run stopped at
        the first updateCoeffs() after the case had generated completely.
        Gated on `_perPhasePhiExists()` as the viscosity-ratio sibling is: a
        VoF field can be phase-suffixed while the case has ONE mixture k/phi.
        """
        obj = self._header.get('object', '')
        if '.' in obj and self._perPhasePhiExists():
            phase = obj.split('.', 1)[1]
            res['k'] = f'k.{phase}'
            res['phi'] = f'phi.{phase}'
        return res
# end of file


def _carrierFluxIsPhaseNamed(rname=None):
    """True when the solver names its carrier flux `phi.<phase>`.

    incompressibleDenseParticleFluid builds its flux as
    IOobject::groupName("phi", continuousPhaseName) -- `phi.air` -- and
    registers no plain `phi`. Every v13 tutorial of that module says so on
    its carrier fields (Goldschmidt, GoldschmidtMPPIC and cyclone U.air,
    cyclone k.air, injectionChannel U.air all write `phi phi.air`). The
    flux-reading conditions default to `phi`, so leaving the key out
    aborted the first momentum assembly with "request for
    surfaceScalarField phi from objectRegistry region0 failed" in
    pressureInletOutletVelocity::updateCoeffs (test_28 Goldschmidt).
    The adapter only phase-suffixes the CARRIER's fields, so every
    `<field>.<phase>` it writes is a carrier field.
    """
    from foamflow.openfoam.v13.euler_bc_policy import is_dense_particle_carrier
    return is_dense_particle_carrier(rname=rname)



# --------------------------------------------------------------------------- #
# W4 BC (end-of-file override, API_CONTRACTS §3): case generation refuses a
# stale or compile-failed executable boundary-expression binding (E11) before
# the custom overrides are applied.
# --------------------------------------------------------------------------- #
_ff_bcx_apply_custom_bc_overrides = BoundaryCondition._apply_custom_bc_overrides


def _ff_bcx_checked_apply_custom_bc_overrides(self):
    try:
        model = self._get_custom_bc_store()
    except Exception as exc:  # noqa: BLE001 -- the wrapped method logs this case
        writer_fault('boundary_condition._ff_bcx_checked_apply_custom_bc_overrides', exc, dropped=True); model = None
    if model is not None and 'boundaryField' in getattr(self, '_data', {}):
        from foamflow.openfoam.boundary_conditions.boundary_expression_binding import check_generation
        check_generation(model, self._header.get('object', ''), self._region.boundaries)
    return _ff_bcx_apply_custom_bc_overrides(self)


BoundaryCondition._apply_custom_bc_overrides = _ff_bcx_checked_apply_custom_bc_overrides

# Patch-field entries read as a Field<Type> (needs `uniform`/`nonuniform`).
_FIELD_VALUE_KEYS = frozenset({
    'value', 'inletValue', 'outletValue', 'refValue', 'refGradient',
    'gradient', 'valueFraction', 'p0', 'freestreamValue'})
# A bare scalar or a bare one-line vector/tensor: 0.9, -1e-3, (0 0 1.6).
_BARE_VALUE = re.compile(
    r'[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?'
    r'|\(\s*([-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?\s*)+\)')


def _splitStatements(text: str) -> str:
    """Put each `;`-terminated statement and each brace on its own line.

    R2-fix C (LWB-036, WB-181): the custom-BC parser reads one statement per
    line, so a one-line override `{type waveTransmissive; field p; ...}` was
    written as `type "waveTransmissive; field p; ...";`. Quoted strings and
    `#{ ... #}` code are left whole (code is already stashed by the caller).
    """
    out = []
    quoted = False
    for ch in text:
        if ch == '"':
            quoted = not quoted
            out.append(ch)
        elif quoted:
            out.append(ch)
        elif ch == ';':
            out.append(';\n')
        elif ch in '{}':
            out.append('\n' + ch + '\n')
        else:
            out.append(ch)
    return ''.join(out)


def _rawIfDimensioned(val):
    """A unit-tagged value (`0.1 [g/s]`) is emitted raw: FoamFileGenerator
    quotes a string containing `/` and the solver rejects the quoted scalar
    (R2-fix C, LWB-022/WB-138; same rule as P._constructPlenumPressure)."""
    if isinstance(val, str) and '[' in val:
        from PyFoam.Basics.DataStructures import Unparsed
        return Unparsed(val)
    return val


def _yamlScalarText(v) -> str:
    """OpenFOAM text for a YAML scalar/list (R2-fix C, LWB-128): booleans
    are `true`/`false` and lists `(a b)`, never Python's `True`/`['a']`."""
    if isinstance(v, bool):
        return 'true' if v else 'false'
    if isinstance(v, (list, tuple)):
        return '(' + ' '.join(_yamlScalarText(x) for x in v) + ')'
    return str(v)


def _customTextFor(field_bcs: dict, field_name: str):
    """The custom text for a field file (R2-fix C, LWB-133).

    The Field Overrides store keys by the dialog's field name (`U`, `p`);
    a multiphaseEuler file is phase-qualified (`U.air`), so the override
    never matched and 0/U.air kept noSlip. An exact (phase-qualified) key
    wins; otherwise the base name before the first '.' applies.
    """
    text = field_bcs.get(field_name)
    if text is None and '.' in field_name:
        text = field_bcs.get(field_name.split('.', 1)[0])
    return text


def _seedBoundValue(bc, entry):
    """X1b: the initial ``value`` of a bound codedFixedValue is the field's uniform internalField, not 0.

    The generated entry carries ``value uniform 0;`` (boundary_codegen._ZERO_VALUE); the patch value is only
    replaced at the first updateCoeffs.  An absolute field read at construction (T in hePsiThermo::he) is
    then 0 K and the solver dies on a floating-point exception before the first step.  A bound scalar entry
    is seeded with the internalField when that is a non-zero uniform scalar (vectors keep ``uniform (0 0 0)``).
    """
    try:
        if not isinstance(entry, dict) or entry.get('type') != 'codedFixedValue':
            return entry
        cur = entry.get('value')
        if isinstance(cur, (tuple, list)):
            cur = ' '.join(str(c) for c in cur)
        if re.sub(r'\s+', ' ', str(cur or '')).strip() != 'uniform 0':
            return entry
        internal = (getattr(bc, '_data', None) or {}).get('internalField')
        if isinstance(internal, (tuple, list)) and len(internal) == 2 and str(internal[0]) == 'uniform':
            num = str(internal[1]).strip()
        else:
            m = re.match(r'^\s*uniform\s+([-+]?[0-9.]+(?:[eE][-+]?[0-9]+)?)\s*;?\s*$', str(internal or ''))
            num = m.group(1) if m else ''
        if not re.match(r'^[-+]?[0-9.]+(?:[eE][-+]?[0-9]+)?$', num) or float(num) == 0.0:
            return entry
        return {**entry, 'value': f'uniform {num}'}
    except Exception as exc:  # noqa: BLE001 -- keep the generated zero rather than fail generation
        writer_fault('boundary_condition._seedBoundValue', exc); return entry


def _markAuthored(bc, patch_name, entry):
    """Record that a patch entry is a whole user-authored dictionary."""
    marks = getattr(bc, '_ffAuthoredPatches', None)
    if marks is None:
        marks = set()
        bc._ffAuthoredPatches = marks
    marks.add(patch_name)
    return entry


def _mergePatchEntry(bc, patch_name, loaded, builded):
    """Merge a built patch entry into the one read from an existing 0/ file.

    R2-fix C (LWB-104, LWB-100): a plain update kept every key of the old
    entry, so a key removed from a custom override, or the keys of a patch
    type the user has since changed away from (`refValue` on a fixedValue
    inlet, `p0` on a fixedValue outlet, `intensity` on a fixedValue k
    inlet), stayed in the file. A user-authored entry, or a change of type,
    replaces the old entry; otherwise the merge keeps the file's extras.
    An entry with no `type` of its own (a `$macro` reference) still merges.
    """
    def _type(d):
        try:
            return d['type']
        except (KeyError, TypeError):
            return None
    new = {k: v for k, v in builded.items() if v is not None}
    old_type, new_type = _type(loaded), new.get('type')
    if (patch_name in getattr(bc, '_ffAuthoredPatches', ())
            or (old_type is not None and new_type is not None
                and str(old_type) != str(new_type))):
        keep = {}
        if 'value' not in new and str(old_type) == str(new_type):
            try:
                keep['value'] = loaded['value']  # nonuniform value kept above
            except KeyError:
                pass
        for k in list(loaded.keys()):
            del loaded[k]
        loaded.update(keep)
    loaded.update(new)


def _fieldSourcesBody(text: str, object_name: str = ''):
    """Parse a rawFieldSources body written as YAML or in OpenFOAM syntax.

    R2-fix C (LWB-138): only YAML was accepted. A body in OpenFOAM brace
    syntax (`growth { type interfacialGrowthSizeGroup; }`) loads as a YAML
    string and was dropped silently, leaving the solver without the field
    source it looks up. A non-YAML body is now parsed with the custom-BC
    parser; a body neither form can read is reported as a warning. A `libs`
    written as a YAML scalar becomes a one-entry list (`libs ("x.so");`).
    """
    import yaml
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        data = None
    if not isinstance(data, dict):
        try:
            data = BoundaryCondition._parse_custom_bc_text(text)
        except Exception as exc:
            writer_fault('boundary_condition._fieldSourcesBody', exc); data = None
    if (not isinstance(data, dict) or not data
            or not all(isinstance(v, dict) for v in data.values())):
        logger.warning('Field sources for %s could not be read as YAML or '
                       'OpenFOAM dictionary text; nothing written', object_name)
        return None

    def _libs(d):
        for k, v in d.items():
            if isinstance(v, dict):
                _libs(v)
            elif k == 'libs' and isinstance(v, str):
                d[k] = ['"%s"' % v.strip('"')]  # GW.7 gc: v13 fileNameIO.C:49-58 reads a quoted string only
            elif k == 'libs' and isinstance(v, list):
                d[k] = ['"%s"' % str(x).strip('"') for x in v]  # quoted, as tutorial 0/f7.gas:55 writes it
    _libs(data)
    return data


# ------------------------------------------------- HO3 wave 4 lane W4A (non-conformal jumps; module tail)
# A Fan or Porous Jump pair whose mesh patches are nonConformalCyclic (a .foammesh jump surface FoamMesh
# exported non-conformally; base/boundary/handoff_jumps.py W4A block) is written as v13 TJunctionFan
# Allrun-NCC writes it (system/createNonConformalCouplesDict): the jump field keeps its type with
# `patchType nonConformalCyclic`, and every field the writers give the constraint `cyclic` takes the
# constraint `nonConformalCyclic` (v13 refuses `cyclic` on that patch: fvPatchFieldNew.C "inconsistent
# patch and patchField types"). One rule for every field file, after the non-conformal Interface
# entries, so no field writer changes. Appended so no cited line moves (FF-H712).
_applyNonConformalInterface_noW4A = BoundaryCondition._applyNonConformalInterface


def _applyNonConformalInterface_W4A(self):
    _applyNonConformalInterface_noW4A(self)
    bf = self._data.get('boundaryField') if isinstance(self._data, dict) else None
    if not isinstance(bf, dict):
        return
    try:
        from foamflow.coredb.boundary_db import BoundaryType
        jumpTypes = (BoundaryType.FAN.value, BoundaryType.POROUS_JUMP.value)
        rname = self._region.rname
        for name, entry in bf.items():
            if not isinstance(entry, dict) or self._meshPatchType(name) != 'nonConformalCyclic':
                continue
            xpath = BoundaryDB.getXPathByName(rname, name)
            if not self._db.exists(xpath) or self._db.getValue(xpath + '/physicalType') not in jumpTypes:
                continue
            if entry.get('type') == 'cyclic':
                entry['type'] = 'nonConformalCyclic'
            if entry.get('patchType') == 'cyclic':
                entry['patchType'] = 'nonConformalCyclic'
    except Exception as exc:
        writer_fault('boundary_condition._applyNonConformalJumps', exc, dropped=True)
        logger.exception('Could not write the non-conformal jump entries of region %r', self._region.rname)


_applyNonConformalInterface_W4A.__wrapped__ = _applyNonConformalInterface_noW4A
BoundaryCondition._applyNonConformalInterface = _applyNonConformalInterface_W4A


# ---- FF-1118t (R11.16 w6): a domain-wide setFields default is the internal field Generate writes ----------------------
# A value in the Initialization page's domain-wide scalar table goes to system/setFieldsDict defaultValues
# (set_fields_dict.py, defaultScalars), and v13 setFields sets every cell of the field to it
# (applications/utilities/preProcessing/setFields/setFields.C:206-215 -> setVolFields.C:56-58). Generate rewrote a
# UNIFORM 0/ internal field from the page's own initial value (the time-0 refresh in build()) and keeps only a
# nonuniform one, so the uniform result of an Initialize that applied only defaultValues was replaced on the next
# Generate, and setFields does not run again on an initialised case (case_generator.py, D9 FA-A80-11): the solver
# started from the page value, not the setFields value (t031 engine2Valve2D: 0/p 599997 after Generate where the
# initialised case held 300000). The writer now gives such a field the value setFields gives it, so the 0/ internal
# field is the same before and after Initialize and survives Generate. Sections still act on top through setFields;
# their nonuniform result is preserved as before. Only scalar fields named in the domain-wide table are affected.
_apply_zero_d_mass_source_field_sources_noSetFieldsDefault = BoundaryCondition._apply_zero_d_mass_source_field_sources


def _setFieldsDefaultFor(self):
    """The setFieldsDict defaultValues entry of this field, when it comes from the domain-wide scalar table."""
    obj = self._header.get('object', '')
    if not obj or '@' in obj:
        return None
    from foamflow.coredb.initialization_db import InitializationDB
    if obj not in InitializationDB.getScalarFields(self._region.rname, None):
        return None
    from foamflow.openfoam.system.set_fields_dict import SetFieldsDict
    data = SetFieldsDict(self._region).build()._data or {}
    value = (data.get('defaultValues') or {}).get(obj)
    return None if value is None or str(value).strip().startswith('(') else value


def _apply_zero_d_mass_source_field_sources_and_setFields_default(self):
    _apply_zero_d_mass_source_field_sources_noSetFieldsDefault(self)
    try:
        if self._time != '0' or not isinstance(self._data, dict):
            return
        current = self._data.get('internalField')
        if not (isinstance(current, tuple) and len(current) == 2 and current[0] == 'uniform'):
            return
        value = _setFieldsDefaultFor(self)
        if value is not None:
            self._data['internalField'] = ('uniform', value)
    except Exception as exc:  # noqa: BLE001 - the page value stays
        writer_fault('boundary_condition._setFieldsDefaultInternalField', exc, dropped=True)


_apply_zero_d_mass_source_field_sources_and_setFields_default.__wrapped__ = \
    _apply_zero_d_mass_source_field_sources_noSetFieldsDefault
BoundaryCondition._apply_zero_d_mass_source_field_sources = _apply_zero_d_mass_source_field_sources_and_setFields_default



def _keepsSetFieldsValue(builded) -> bool:
    """FF-1117g (R11.15 D-EXTRAP): the loaded nonuniform patch `value` survives a rewrite of a patch of the same type
    when that value is not a GUI setting: a fixedValue patch (as before), or any patch whose GUI `value` is only the
    uniform initial placeholder. setFields extrapolatePatches (setVolFields.C:71-87) writes the patch values; the
    variableHeightFlowRate outlet lost them to `value uniform 0` and outletPhaseMeanVelocity divided by a zero patch
    alpha at step 1 (rotatingCube, DTCHullMoving, planingHullW3, DTCHullWave)."""
    if builded.get('type') == 'fixedValue':
        return True
    value = builded.get('value')
    if value is None:
        return True
    if isinstance(value, (tuple, list)) and value:  # the writers' ('uniform', '0') form
        value = value[0]
    text = str(value).strip()
    return text.startswith('uniform') or text.startswith('$internalField') or _isNumberText(text)


def _isNumberText(text: str) -> bool:
    try:
        float(text)
    except ValueError:
        return False
    return True
# ------------------------------------------------------- FF-1119l (R11.18 g1, owner YES 2026-12-16; module tail)
def _waveGamma(self, xpath, temperature: float, gammaBase=None):
    """The typed waveTransmissive gamma when the boundary's Automatic box is clear (``gammaBase`` holds
    waveGammaAutomatic / waveGamma), else Cp/Cv of the region gas (v13/wave_gamma.py)."""
    if gammaBase:
        from foamflow.openfoam.v13 import wave_gamma
        automatic, typed = wave_gamma.stored(self._db, gammaBase)
        if not automatic and typed:
            return wave_gamma.typed_text(typed, False)
    return self._calculateGamma(
        MaterialDB.getMaterialComposition(xpath + '/species', self._region.mid), temperature)


BoundaryCondition._waveGamma = _waveGamma


# ------------------------------------------------------- D-EXTRAP (R11.19 r1119-a; module tail, cited lines unmoved)
def _initialisedPatch(self, builded) -> bool:
    """D-EXTRAP: a loaded UNIFORM patch value also survives when the time-0 field was initialised (its internalField
    is nonuniform: setFields / setWaves / mapFields data) and the GUI value is not a setting (a non-fixedValue patch
    whose value is only the placeholder, _keepsSetFieldsValue).  setFields extrapolatePatches (setVolFields.C:71-87)
    writes `value uniform 1` on an outlet that lies wholly in the water; the GUI's `uniform 0` placeholder over it
    left outletPhaseMeanVelocity / variableHeightFlowRate a zero patch alpha at the first step.  A fixedValue patch
    keeps only a nonuniform value (as before): its uniform value is the GUI setting."""
    if self._time != '0' or builded.get('type') == 'fixedValue':
        return False
    try:
        internal = self._fieldsData.content.get('internalField', None)
        isUniform = getattr(internal, 'isUniform', None)
        return callable(isUniform) and not isUniform()
    except Exception:
        return False


# ---- F8 (r1119-g): an `outflow` patch that createNonConformalCouples coupled takes zeroGradient turbulence ----------
# Appended, so no cited line moves. createNonConformalCouples (v13) moves the overlapping faces of its two original
# patches onto the nonConformalCyclic patches it adds; the original patches stay in polyMesh/boundary as the
# `originalPatch` of those patches. v13 tutorials/fluid/annularThermalMixer (createNonConformalCouples nonCouple1
# nonCouple2) gives the originals zeroGradient in 0/k and 0/epsilon (and in every other field); mixerVessel2D does the
# same for k/epsilon/nut. A plan that types the originals `outflow` (no Interface pair in the project) got the outflow
# turbulence rule, inletOutlet with the initial value as the backflow value, which is not what v13 writes: no flow
# leaves the domain through a coupled original patch. The turbulence fields of such a patch are now zeroGradient,
# which with the outflow zeroGradient U/p/T matches the tutorial; any other type keeps its own writer.
_F8_TURBULENCE_FIELDS = ('k', 'epsilon', 'omega', 'nuTilda', 'kl', 'kt', 'v2', 'f')


def _meshNonConformalOriginals(caseRoot, rname) -> set:
    from foamflow.openfoam.polymesh import non_conformal_interface as nci
    entries = nci.readBoundaryEntries(nci.boundaryFile(caseRoot, rname))
    return {e.get('originalPatch') for e in entries.values()
            if e.get('type') in nci.NON_CONFORMAL_PATCH_TYPES and e.get('originalPatch')}


_applyNonConformalInterface_noF8 = BoundaryCondition._applyNonConformalInterface


def _applyNonConformalInterface_F8(self):
    _applyNonConformalInterface_noF8(self)
    header = getattr(self, '_header', None) or {}
    field = str(header.get('object', ''))
    if field not in _F8_TURBULENCE_FIELDS or str(header.get('class', '')).startswith('point'):
        return
    bf = self._data.get('boundaryField') if isinstance(self._data, dict) else None
    if not isinstance(bf, dict):
        return
    try:
        from foamflow.coredb.boundary_db import BoundaryType
        rname = self._region.rname
        for name in _meshNonConformalOriginals(FileSystem.caseRoot(), rname):
            entry = bf.get(name)
            if not isinstance(entry, dict) or entry.get('type') != 'inletOutlet':
                continue
            xpath = BoundaryDB.getXPathByName(rname, name)
            if self._db.exists(xpath) and self._db.getValue(xpath + '/physicalType') == BoundaryType.OUTFLOW.value:
                bf[name] = {'type': 'zeroGradient'}
    except Exception as exc:
        writer_fault('boundary_condition._applyNonConformalOutflowOriginals', exc, dropped=True)
        logger.exception('Could not write the non-conformal original patches of region %r', self._region.rname)


_applyNonConformalInterface_F8.__wrapped__ = _applyNonConformalInterface_noF8
BoundaryCondition._applyNonConformalInterface = _applyNonConformalInterface_F8


# ---- F4 (r1119-g): a field never merges into another field whose name differs only in case ------------------------
# Appended, so no cited line moves. On a case-insensitive case folder `0/Phi` (the velocity potential, volScalarField)
# and `0/phi` (the flux, surfaceScalarField) are ONE directory entry. build() saw the entry as an existing 0/Phi,
# parsed the flux and merged Phi's boundaryField into it: a phi with zeroGradient patches, and v13 stopped "Unknown
# patchField type zeroGradient for patch inlet of type patch for field phi" (diag_r1119h test_44_ballValve). The
# existing file's FoamFile `object` is now read first; when it names another field, nothing is merged and the
# writer's hook decides: keep the other field (this one is not written; the default, a writer never destroys a field
# it does not own) or remove it and write this field fresh (Phi, for a stale volumetric phi: see Phi.py).
def _existingHeader(path) -> dict:
    """`object` and `class` of the FoamFile header of an existing file ({} when unreadable)."""
    try:
        with open(path, 'rb') as fh:
            head = fh.read(4096)
    except OSError:
        return {}
    block = re.search(rb'FoamFile\s*\{([^}]*)\}', head)
    if not block:
        return {}
    out = {}
    for key in ('object', 'class'):
        m = re.search(rb'\b' + key.encode() + rb'\s+"?([^";\s]+)"?\s*;', block.group(1))
        if m:
            out[key] = m.group(1).decode('latin-1')
    return out


def _existingEntryIsAnotherField(self, path) -> bool:
    existing = _existingHeader(path).get('object')
    mine = self._header.get('object')
    return bool(existing and mine and existing != mine and existing.lower() == mine.lower())


def _resolveCaseAliasConflict(self, path) -> str:
    """'preserve': the other field is kept and this one is not written. 'replace': the hook removed the other
    field and this one is written fresh."""
    logger.warning('%s holds the field %r, not %r (case-insensitive folder); it is kept and %r is not written.',
                   path, _existingHeader(path).get('object'), self._header.get('object'), self._header.get('object'))
    return 'preserve'


BoundaryCondition._existingHeader = staticmethod(_existingHeader)
BoundaryCondition._existingEntryIsAnotherField = _existingEntryIsAnotherField
BoundaryCondition._resolveCaseAliasConflict = _resolveCaseAliasConflict

_build_noF4 = BoundaryCondition.build


def _build_F4(self):
    try:
        path = self.fullPath(self._processorNo)
        alias = path.is_file() and self._existingEntryIsAnotherField(path)
    except Exception:   # noqa: BLE001 - no header to read: the build decides as before
        alias = False
    if not alias:
        return _build_noF4(self)
    self.build0()
    if not self._data:
        self._fieldsData = None
        return self
    if self._resolveCaseAliasConflict(path) == 'preserve':
        self._preserveExisting = True
        self._fieldsData = None
        return self
    return _build_noF4(self)


_build_F4.__wrapped__ = _build_noF4
BoundaryCondition.build = _build_F4
