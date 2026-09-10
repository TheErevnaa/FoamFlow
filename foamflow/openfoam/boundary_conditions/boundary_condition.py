#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum, auto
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
    GeometricalType.CYCLIC.value: 'cyclic',
    GeometricalType.CYCLIC_AMI.value: 'cyclicAMI',
    GeometricalType.CYCLIC_ACMI.value: 'cyclicACMI',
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

        # Apply custom BC overrides if enabled
        self._apply_custom_bc_overrides()
        # Structured per-phase / per-field BC overrides (typed, coredb-authored):
        # the GUI-native replacement for custom_field_bc raw text (per-phase U/k/
        # omega/alpha/T on bubblePipe/pipeBend/boilingBed).
        self._apply_phase_field_bc_overrides()
        # fvModel fieldSource entries (0/<field> `sources { ... }` trailer) —
        # wallBoiling/phaseChange models REQUIRE them on the PBE/kappai fields.
        self._apply_field_sources()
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
            # A field we cannot read (binary format, or corrupt) at a non-zero
            # (result) time must NOT be regenerated/overwritten — that would
            # destroy the solver's output. Only the 0/ initial field is
            # (re)generated from GUI state.
            if _isBinaryFoamField(path):
                if self._time != '0':
                    logger.warning('Field %s is binary format (unreadable by the '
                                   'GUI parser); preserving it instead of '
                                   'regenerating from GUI state.', path)
                    self._preserveExisting = True
                self._fieldsData = None
                return self
            try:
                self._fieldsData = ParsedParameterFile(str(path), debug=None)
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
                except Exception:
                    logger.exception('Failed to refresh internalField of %s; keeping existing value.',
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
                    if _entry(loaded, 'type') == _entry(builded, 'type') == 'fixedValue' \
                            and hasattr(_loadedValue, 'isUniform') \
                            and not _loadedValue.isUniform():
                        builded['value'] = None
                    _dropDeadIncludes(loaded)
                    loaded.update({k: v for k, v in builded.items() if v is not None})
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
                    elif 'wall' in name.lower() and 'wall' in self._fieldsData.content['boundaryField']:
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
                    except Exception:
                        logger.warning("Could not prune stale boundaryField entry '%s' from %s",
                                       key, self._header.get('object', '?'))

        return self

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

    def _constructFarfieldRiemann(self, xpath, value):
        return {
            'type': 'farfieldRiemann',
            'flowDir': self._db.getFlowDirection(xpath + '/flowDirection'),
            'MInf': self._db.getValue(xpath + '/machNumber'),
            'pInf': self._db.getValue(xpath + '/staticPressure'),
            'TInf': self._db.getValue(xpath + '/staticTemperature'),
            'value': ('uniform', value)
        }

    def _constructSubsonicInlet(self, xpath):
        return {
            'type': 'subsonicInlet',
            'flowDir': self._db.getVector(xpath + '/flowDirection'),
            'p0': self._db.getValue(xpath + '/totalPressure'),
            'T0': self._db.getValue(xpath + '/totalTemperature'),
            'value': self._initialValueByTime()
        }

    def _constructSubsonicOutflow(self, xpath):
        return {
            'type': 'subsonicOutflow',
            'pExit': self._db.getValue(xpath + '/staticPressure'),
            'value': self._initialValueByTime()
        }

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
        return {
            'type': 'cyclicAMI'
        }

    def _constructEmpty(self):
        return {
            'type': 'empty'
        }

    def _constructCyclic(self):
        return {
            'type': 'cyclic'
        }

    def _constructCyclicACMI(self):
        return {
            'type': 'cyclicACMI',
            'value': self._initialValueByTime()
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

        return {
            'type': 'timeVaryingMappedFixedValue',
            'points': points
        }

    def _constructUniformFixedValue(self, xpath, type_):
        if type_ == self.TableType.POLYNOMIAL:
            v = self._db.getValue(xpath).split()

            return {
                'type': 'uniformFixedValue',
                'uniformValue': ('polynomial', [[v[i], i] for i in range(len(v))])
            }
        elif type_ == self.TableType.TEMPORAL_SCALAR_LIST:
            t = self._db.getValue(xpath + '/t').split()
            v = self._db.getValue(xpath + '/v').split()

            return {
                'type': 'uniformFixedValue',
                'uniformValue': 'table',
                'uniformValueCoeffs': {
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
                'uniformValue': 'table',
                'uniformValueCoeffs': {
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
            'uniformValue': 'table',
            'uniformValueCoeffs': {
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
        functions. Opt in via wall/applyTurbulenceWallFunctionOnSlip."""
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

    @staticmethod
    def _perPhasePhiExists():
        # phi.<phase> only exists for Euler-Euler solvers. VoF/driftFlux fields
        # may be phase-suffixed (alpha.liquid) but carry a single mixture phi —
        # referencing phi.<phase> there fatals at the first inletOutlet
        # updateCoeffs ("request for surfaceScalarField phi.liquid … failed",
        # verified cases 44/45 compressibleVoF, 2026-07-04). Omitting the key
        # falls back to the correct default 'phi' (matches the tutorials).
        from foamflow.coredb.models_db import ModelsDB
        return ModelsDB.isEulerEulerModel()

    def _constructViscosityRatioInletOutletTDR(self, viscosityRatio):
        # Foundation v13 has no viscosityRatioInletOutletTDR patch. Convert the
        # turbulent viscosity ratio νt/ν to an equivalent turbulence length scale
        # and emit the native turbulentMixingLength{...}Inlet (matched at the
        # reference k); fall back to inletOutlet when ν/k is unavailable.
        field_name = self._header.get('object', '')

        res = self._constructMixingLengthTDR(field_name, viscosityRatio)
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
        return {
            'type': type_,
            'mixingLength': float(mixingLength),
            'value': self._initialValueByTime()
        }

    def _constructMixingLengthTDR(self, field_name, viscosityRatio):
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

    def _constructWaveTransmissive(self, xpath, temperature: float):
        # Fix (2026-06-12, Test 9): waveTransmissive derives from the
        # advective BC and needs a 'value' entry to evaluate on the first
        # iteration; emitting only type+gamma produced an underspecified BC
        # on freshly generated 0/ files. 'field' is included for parity with
        # the stock tutorials.
        res = {
            'type': 'waveTransmissive',
            'field': self._header.get('object'),
            'gamma': self._calculateGamma(
                MaterialDB.getMaterialComposition(xpath + '/species', self._region.mid), temperature)
        }
        value = self._initialValueByTime()
        if value is not None and self._initialValue is not None:
            res['value'] = value
        return res

    def _constructPasquillAtmBoundaryLayerInlet(self, type):
        flowDirectionSpecMethod = FlowDirectionSpecificationMethod(
            self._db.getValue(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/flowDirection/specMethod'))
        if flowDirectionSpecMethod == FlowDirectionSpecificationMethod.DIRECT:
            flowDir = self._db.getVector(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/flowDirection/value')
        else:
            flowDir = [0, 0, 0]

        return {
            'type': type,
            'kappa': 0.41,
            'Cmu': 0.09,
            'flowDir': flowDir,
            'zDir': self._db.getVector(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/groundNormalDirection'),
            'Uref': self._db.getValue(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/referenceFlowSpeed'),
            'Zref': self._db.getValue(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/referenceHeight'),
            'z0': self._db.getValue(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/surfaceRoughnessLength'),
            'd': self._db.getValue(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/minimumZCoordinate'),

            'stability': self._db.getValue(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/pasquillStability/stabilityClass'),
            'latitude': self._db.getValue(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/pasquillStability/latitude'),

            'surfaceHeatFlux': self._db.getValue(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/pasquillStability/surfaceHeatFlux'),
            'Cp': self._db.getValue(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/pasquillStability/referenceSpecificHeat'),
            'rho': self._db.getValue(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/pasquillStability/referenceDensity'),
            'Tref': self._db.getValue(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/pasquillStability/referenceTemperature')
        }

    def _constructAtmBoundaryLayerInlet(self, type):
        flowDirectionSpecMethod = FlowDirectionSpecificationMethod(
            self._db.getValue(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/flowDirection/specMethod'))
        if flowDirectionSpecMethod == FlowDirectionSpecificationMethod.DIRECT:
            flowDir = self._db.getVector(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/flowDirection/value')
        else:
            flowDir = [0, 0, 0]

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
                    data = yaml.safe_load(el.text)
                    if isinstance(data, dict) and isinstance(self._data, dict):
                        data = self._normalise_field_source_names(data, obj, db)
                        self._data['sources'] = data
                    return
        except Exception:
            logger.debug('rawFieldSources skipped for %s',
                         self._header.get('object', '?'), exc_info=True)

    def _normalise_field_source_names(self, data, object_name, db):
        """Mirror GUI shorthand source names to generated fvModel entry names.

        Cell-zone mass sources are emitted as ``massSource_<cellZone>`` in
        constant/fvModels. Older/tutorial-authored field source snippets use the
        model type key ``massSource``; OpenFOAM looks up the entry name instead.
        Keep the readable shorthand, and add the generated key for matching
        phase fields so 0/<field>/sources satisfies the solver lookup.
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
                matches.append(f'massSource_{czname}')
            if not matches:
                return data
            data = dict(data)
            for entry_name in matches:
                data.setdefault(entry_name, data['massSource'])
            return data
        except Exception:
            logger.debug('massSource fieldSource name normalisation skipped for %s',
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
            logger.warning(f'Failed to load custom BC model: {e}')
            return  # No custom BC model available

        if 'boundaryField' not in self._data:
            return

        field_name = self._header.get('object', '')

        for bcid, name, _ in self._region.boundaries:
            if name not in self._data['boundaryField']:
                continue

            custom_text = model.effective_field_bcs(bcid).get(field_name)
            if not custom_text or not custom_text.strip():
                continue

            parsed = self._parse_custom_bc_text(custom_text)
            if parsed:
                self._data['boundaryField'][name] = parsed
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
                    def _conv(k, v):
                        if isinstance(v, dict):
                            # Recurse into nested Function1 bodies (table p0 /
                            # massFlowRate blocks) so their unit-tagged values
                            # get the same treatment.
                            return {kk: _conv(kk, vv) for kk, vv in v.items()}
                        s = str(v)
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
                        return s
                    self._data['boundaryField'][name] = {
                        k: _conv(k, v) for k, v in data.items()}
                    logger.info('Applied structured phase field BC for %s/%s', field_name, name)
        except Exception:
            logger.debug('phase field BC override skipped for %s', field_name, exc_info=True)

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
            lines = [ln.strip() for ln in text.split('\n')]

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
                        block[parts[0]] = val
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
            logger.warning(f'Failed to parse custom BC text: {e}')
            return None

        return result if result else None
# end of file
